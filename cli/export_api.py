"""In-player Export Center backend.

When `connect2mp4.py play` serves the web player it also mounts this module
at `/api/export/*` (through render/capture.py's MultiRootHandler `api=`
hook), so the player's Export button can drive a REAL render of the very
session being watched - same 5-stage pipeline, same deterministic Chromium
capture, same multi-track audio mux as `connect2mp4.py render`.

Endpoints (all JSON unless downloading):
    GET  /api/export/ping     -> server + tool availability + session info
    GET  /api/export/status   -> current job state/progress
    GET  /api/export/download -> stream the finished file (attachment)
    POST /api/export/start    -> {format, fps, quality, mode, start_ms, end_ms}
    POST /api/export/cancel   -> cancel the running job

Supported formats:
    mp4 / mkv / flv  -> capture + `-c:v copy -c:a aac` mux (H.264 + AAC)
    webm             -> capture + VP9 (realtime deadline) + Opus transcode
    m4a / mp3        -> audio-only: straight multi-track mix, no Chromium
    gif              -> silent palette GIF from the captured video (<= 60s)

Security posture: the server binds 127.0.0.1 (see `play.py`), the client
never supplies filesystem paths (only option enums + milliseconds), bodies
are bounded, and one job runs at a time.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse

from . import ui

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO_ROOT, "render"), os.path.join(REPO_ROOT, "lib")):
    if _p not in __import__("sys").path:
        __import__("sys").path.insert(0, _p)

import capture as capture_mod  # noqa: E402
import mux as mux_mod  # noqa: E402

FORMATS = {
    "mp4":  {"ext": "mp4",  "label": "MP4",  "kind": "video"},
    "mkv":  {"ext": "mkv",  "label": "MKV",  "kind": "video"},
    "flv":  {"ext": "flv",  "label": "FLV",  "kind": "video"},
    "webm": {"ext": "webm", "label": "WebM", "kind": "video"},
    "m4a":  {"ext": "m4a",  "label": "M4A",  "kind": "audio"},
    "mp3":  {"ext": "mp3",  "label": "MP3",  "kind": "audio"},
    "gif":  {"ext": "gif",  "label": "GIF",  "kind": "video"},
}
FPS_OPTIONS = (5, 10, 15, 24)
QUALITY_TIERS = {
    # tier -> (x264 crf, x264 preset, vp9 crf)
    "high":     (19, "medium", 27),
    "balanced": (None, None, 30),   # None = the pipeline's own defaults
    "fast":     (27, "veryfast", 34),
}
MODES = ("studio", "faithful")
GIF_MAX_MS = 60_000
_PROGRESS_RE = re.compile(r"frame (\d+)/(\d+)")


class JobError(RuntimeError):
    pass


class ExportJobManager:
    """One-at-a-time background render jobs for the session being played."""

    def __init__(self, archive_path, scene_json, assets_json, work_dir,
                 duration_ms=None, on_log=None):
        self.archive_path = os.path.abspath(archive_path)
        self.scene_json = os.path.abspath(scene_json)
        self.assets_json = os.path.abspath(assets_json) if assets_json else None
        self.work_dir = os.path.abspath(work_dir)
        self.exports_dir = os.path.join(self.work_dir, "exports")
        self.duration_ms = duration_ms
        self.on_log = on_log or (lambda msg: None)
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._job = None  # dict while a job lifecycle is tracked

    # ------------------------------------------------------------------ logging
    def _log(self, msg):
        try:
            self.on_log(msg)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ validation
    @staticmethod
    def _clamp_window(start_ms, end_ms, duration_ms):
        start = max(0.0, float(start_ms)) if start_ms is not None else 0.0
        end = float(end_ms) if end_ms is not None else None
        if duration_ms:
            end = min(end, float(duration_ms)) if end is not None else float(duration_ms)
            start = min(start, float(duration_ms))
        if end is not None and end - start < 250:
            raise JobError("range too short - end must be at least 0.25s after start")
        return (int(start) if start else None, int(end) if end is not None else None)

    def _validate(self, opts):
        fmt = str(opts.get("format") or "mp4").lower()
        if fmt not in FORMATS:
            raise JobError(f"unsupported format '{fmt}'")
        fps = opts.get("fps", 10)
        try:
            fps = float(fps)
        except (TypeError, ValueError):
            raise JobError("fps must be a number")
        if fps not in FPS_OPTIONS:
            raise JobError(f"fps must be one of {list(FPS_OPTIONS)}")
        quality = str(opts.get("quality") or "balanced").lower()
        if quality not in QUALITY_TIERS:
            raise JobError(f"quality must be one of {list(QUALITY_TIERS)}")
        mode = str(opts.get("mode") or "faithful").lower()
        if mode not in MODES:
            raise JobError(f"mode must be one of {list(MODES)}")
        start_ms, end_ms = self._clamp_window(opts.get("start_ms"), opts.get("end_ms"), self.duration_ms)
        span = (end_ms if end_ms is not None else (self.duration_ms or 0)) - (start_ms or 0)
        if fmt == "gif" and span > GIF_MAX_MS:
            raise JobError(f"GIF export is limited to {GIF_MAX_MS // 1000}s clips (this range is {span // 1000}s)")
        need = ("ffmpeg",) if FORMATS[fmt]["kind"] == "audio" or fmt == "gif" else ("ffmpeg", "node", "playwright")
        tools = self._tools()
        missing = [t for t in need if not tools.get(t)]
        if missing:
            raise JobError("missing tool(s): " + ", ".join(missing) + " - run `connect2mp4.py doctor`")
        return {"format": fmt, "fps": fps, "quality": quality, "mode": mode,
                "start_ms": start_ms, "end_ms": end_ms}

    def _tools(self):
        pw = os.path.isdir(os.path.join(REPO_ROOT, "render", "node_modules", "playwright"))
        return {
            "ffmpeg": bool(shutil.which("ffmpeg")),
            "node": bool(shutil.which("node")),
            "playwright": pw,
        }

    def _output_name(self, opts):
        stem = os.path.splitext(os.path.basename(self.archive_path))[0]
        stem = re.sub(r"[^\w.-]+", "_", stem).strip("_") or "session"
        s_ms, e_ms = opts["start_ms"], opts["end_ms"]
        if s_ms is None and e_ms is None:
            tag = "full"
        else:
            def h(ms):
                ms = ms or 0
                return f"{ms // 3600000:02d}-{(ms // 60000) % 60:02d}-{(ms // 1000) % 60:02d}"
            tag = f"{h(s_ms)}_{h(e_ms)}"
        return f"{stem}__{tag}.{FORMATS[opts['format']]['ext']}"

    # ------------------------------------------------------------------ job lifecycle
    def start(self, opts):
        with self._lock:
            if self._job and self._job["state"] == "running":
                raise JobError("an export job is already running")
            plan = self._validate(opts or {})
            os.makedirs(self.exports_dir, exist_ok=True)
            self._cancel.clear()
            job = {
                "state": "running", "pct": 0.0, "note": "queued",
                "error": None, "opts": plan,
                "output": None, "size": 0,
                "started_at": time.time(),
                "frames_dir": None,
            }
            self._job = job
            t = threading.Thread(target=self._run, args=(job,), daemon=True, name="c2mp4-export")
            t.start()
            return self._public(job)

    def cancel(self):
        with self._lock:
            if not self._job or self._job["state"] != "running":
                return {"ok": False, "note": "no running job"}
            self._cancel.set()
            self._log("cancel requested")
            return {"ok": True}

    def status(self):
        with self._lock:
            return self._public(self._job) if self._job else {"state": "idle", "pct": 0.0}

    def _public(self, job):
        out = {k: job[k] for k in ("state", "pct", "note", "error", "output", "size")}
        out["format"] = job["opts"]["format"] if job.get("opts") else None
        return out

    def _set(self, job, **kw):
        with self._lock:
            job.update(kw)

    # ------------------------------------------------------------------ the actual work
    def _run(self, job):
        opts = job["opts"]
        fmt = opts["format"]
        out_path = os.path.join(self.exports_dir, self._output_name(opts))
        t0 = time.monotonic()
        self._log(f"export job started: {json.dumps(opts)} -> {out_path}")
        frames_dir = None
        try:
            crf, preset, vp9_crf = QUALITY_TIERS[opts["quality"]]

            if FORMATS[fmt]["kind"] == "video":
                frames_dir = os.path.join(self.exports_dir, f".job_frames_{int(time.time())}")
                job["frames_dir"] = frames_dir
                cap_log = lambda msg: self._capture_progress(job, msg)  # noqa: E731
                capture_mod.run_capture(
                    self.scene_json, self.assets_json, frames_dir,
                    fps=opts["fps"], mode=opts["mode"],
                    start_ms=opts["start_ms"], end_ms=opts["end_ms"],
                    make_preview=True, x264_crf=crf, x264_preset=preset,
                    cancel_check=self._cancel.is_set, on_log=cap_log,
                )
                if self._cancel.is_set():
                    raise JobError("export cancelled")
                self._set(job, pct=88.0, note="mixing session audio")

            if self._cancel.is_set():
                raise JobError("export cancelled")

            if fmt in ("mp4", "mkv", "flv"):
                mux_mod.mux_final(self.assets_json, frames_dir, out_path,
                                  on_log=lambda m: self._log(f"[mux] {m}"))
            elif fmt == "webm":
                self._export_webm(job, frames_dir, out_path, vp9_crf)
            elif fmt == "gif":
                self._export_gif(job, frames_dir, out_path, opts)
            else:
                self._export_audio_only(job, out_path, opts, fmt)

            if self._cancel.is_set():
                raise JobError("export cancelled")
            if not os.path.isfile(out_path):
                raise JobError("export finished but no output file was produced")

            # PNG frames are huge and only feed the silent preview - once the
            # standalone output exists, the intermediate frames dir is dead weight.
            if frames_dir and os.path.isdir(frames_dir):
                shutil.rmtree(frames_dir, ignore_errors=True)

            size = os.path.getsize(out_path)
            self._set(job, state="done", pct=100.0, note="done", output=out_path, size=size)
            self._log(f"export finished in {time.monotonic() - t0:.1f}s -> {out_path} ({size:,} B)")
        except Exception as e:  # noqa: BLE001
            cancelled = self._cancel.is_set() or "cancel" in str(e).lower()
            state = "cancelled" if cancelled else "error"
            self._set(job, state=state, note=state, error=str(e))
            self._log(f"export {state}: {e}")
            if frames_dir and os.path.isdir(frames_dir):
                shutil.rmtree(frames_dir, ignore_errors=True)

    def _capture_progress(self, job, msg):
        m = _PROGRESS_RE.search(msg)
        if m:
            frame, total = int(m.group(1)), max(1, int(m.group(2)))
            self._set(job, pct=2.0 + 86.0 * frame / total,
                      note=f"capturing frame {frame}/{total}")
        elif "preview encode" in msg:
            self._set(job, pct=87.0, note="encoding video (x264)")
        else:
            self._log(f"[capture] {msg}")

    def _ffmpeg(self, job, cmd, note, pct_from, pct_to):
        self._set(job, note=note, pct=(pct_from + pct_to) / 2)
        self._log(f"$ {subprocess.list2cmdline(cmd) if os.name == 'nt' else ' '.join(cmd)}")
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise JobError(f"{note} failed:\n{r.stderr[-1500:]}")
        self._set(job, pct=pct_to)

    def _window_and_manifest(self, frames_dir):
        manifest = json.load(open(self.assets_json, encoding="utf-8"))
        cap = json.load(open(os.path.join(frames_dir, "capture_manifest.json"), encoding="utf-8"))
        return manifest, cap["start_ms"], cap["end_ms"]

    def _export_webm(self, job, frames_dir, out_path, vp9_crf):
        assets_manifest, w0, w1 = self._window_and_manifest(frames_dir)
        cap_manifest = json.load(open(os.path.join(frames_dir, "capture_manifest.json"), encoding="utf-8"))
        wav = os.path.join(self.exports_dir, "_export_mix.tmp.wav")
        try:
            ok, err, _ = mux_mod.build_audio_mix(
                assets_manifest, os.path.dirname(self.assets_json), w0, w1, wav,
                log=lambda m: self._log(f"[mux] {m}"))
            if not ok:
                raise JobError(f"audio mixdown failed:\n{err[-1500:]}")
            video = cap_manifest.get("silent_preview")
            self._ffmpeg(job, [
                "ffmpeg", "-y", "-v", "error",
                "-i", video, "-i", wav,
                "-c:v", "libvpx-vp9", "-crf", str(vp9_crf), "-b:v", "0",
                "-deadline", "realtime", "-cpu-used", "8", "-row-mt", "1",
                "-pix_fmt", "yuv420p",
                "-c:a", "libopus", "-b:a", "96k",
                "-shortest", out_path,
            ], "transcoding WebM (VP9 + Opus)", 90.0, 98.0)
        finally:
            if os.path.exists(wav):
                os.remove(wav)

    def _export_gif(self, job, frames_dir, out_path, opts):
        cap_manifest = json.load(open(os.path.join(frames_dir, "capture_manifest.json"), encoding="utf-8"))
        video = cap_manifest.get("silent_preview")
        gif_fps = min(int(opts["fps"]), 12)
        span = (opts["end_ms"] or 0) - (opts["start_ms"] or 0)
        # scale to a fixed 720px width (even), cap at the validated 60s window
        vf = (f"fps={gif_fps},scale='min(720,iw)':-2:flags=lanczos,"
              f"split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4")
        self._ffmpeg(job, [
            "ffmpeg", "-y", "-v", "error",
            "-t", f"{max(0.25, span / 1000.0):.3f}",
            "-i", video,
            "-filter_complex", vf,
            "-loop", "0", out_path,
        ], "building animated GIF", 90.0, 98.0)

    def _export_audio_only(self, job, out_path, opts, fmt):
        if not self.assets_json:
            raise JobError("audio-only export needs assets.json (no media tracks found)")
        assets_manifest = json.load(open(self.assets_json, encoding="utf-8"))
        w0 = opts["start_ms"] or 0
        w1 = opts["end_ms"] if opts["end_ms"] is not None else (self.duration_ms or 0)
        if w1 <= w0:
            raise JobError("empty audio window")
        wav = os.path.join(self.exports_dir, "_export_mix.tmp.wav")
        try:
            ok, err, n = mux_mod.build_audio_mix(
                assets_manifest, os.path.dirname(self.assets_json), w0, w1, wav,
                log=lambda m: self._log(f"[mux] {m}"))
            if not ok:
                raise JobError(f"audio mixdown failed:\n{err[-1500:]}")
            self._log(f"audio-only export: {n} segment(s) in window")
            if fmt == "mp3":
                self._ffmpeg(job, ["ffmpeg", "-y", "-v", "error", "-i", wav,
                                   "-c:a", "libmp3lame", "-q:a", "3", out_path],
                             "encoding MP3", 90.0, 98.0)
            else:
                self._ffmpeg(job, ["ffmpeg", "-y", "-v", "error", "-i", wav,
                                   "-c:a", "aac", "-b:a", "128k", out_path],
                             "encoding M4A (AAC)", 90.0, 98.0)
        finally:
            if os.path.exists(wav):
                os.remove(wav)

    # ------------------------------------------------------------------ ping
    def ping(self):
        with self._lock:
            job = self._public(self._job) if self._job else None
        archive_kind = ("scene" if self.archive_path.lower().endswith(".json")
                        else "dir" if os.path.isdir(self.archive_path) else "zip")
        return {
            "ok": True,
            "api": 1,
            "archive": self.archive_path,
            "archive_basename": os.path.basename(self.archive_path),
            "archive_kind": archive_kind,
            "duration_ms": self.duration_ms,
            "exports_dir": self.exports_dir,
            "tools": self._tools(),
            "formats": sorted(FORMATS),
            "fps_options": list(FPS_OPTIONS),
            "busy": bool(job and job["state"] == "running"),
            "job": job,
        }


# ---------------------------------------------------------------- HTTP glue

class ExportApi:
    """Dispatches /api/export/* for MultiRootHandler (see capture.py)."""

    def __init__(self, manager: ExportJobManager):
        self.manager = manager

    def handle_get(self, handler):
        path = handler.path.split("?", 1)[0]
        if path == "/api/export/ping":
            handler._send_json(self.manager.ping())
        elif path == "/api/export/status":
            handler._send_json(self.manager.status())
        elif path == "/api/export/download":
            self._download(handler)
        else:
            handler._send_json({"ok": False, "error": f"unknown endpoint {path}"}, status=404)

    def handle_post(self, handler):
        path = handler.path.split("?", 1)[0]
        body = handler._read_body_json(cap=4096) or {}
        try:
            if path == "/api/export/start":
                handler._send_json(self.manager.start(body))
            elif path == "/api/export/cancel":
                handler._send_json(self.manager.cancel())
            else:
                handler._send_json({"ok": False, "error": f"unknown endpoint {path}"}, status=404)
        except JobError as e:
            handler._send_json({"ok": False, "error": str(e)}, status=409)
        except Exception as e:  # noqa: BLE001
            handler._send_json({"ok": False, "error": f"{type(e).__name__}: {e}"}, status=500)

    def _download(self, handler):
        job = self.manager.status()
        out = job.get("output") if job else None
        if not out or job.get("state") != "done" or not os.path.isfile(out):
            handler._send_json({"ok": False, "error": "no finished export to download"}, status=404)
            return
        name = os.path.basename(out)
        size = os.path.getsize(out)
        ctype = {
            ".mp4": "video/mp4", ".mkv": "video/x-matroska", ".flv": "video/x-flv",
            ".webm": "video/webm", ".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".gif": "image/gif",
        }.get(os.path.splitext(name)[1].lower(), "application/octet-stream")
        handler.send_response(200)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(size))
        quoted = urllib.parse.quote(name)
        handler.send_header("Content-Disposition",
                            f"attachment; filename=\"{name.encode('ascii', 'replace').decode()}\"; filename*=UTF-8''{quoted}")
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        with open(out, "rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                try:
                    handler.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return
        ui.vlog(f"served export download {name} ({size:,} B)", category="export")
