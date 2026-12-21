"""`connect2mp4.py gui` - کارگاه (Kargah): the visual workshop over the engine.

A zero-dependency, localhost-only web studio that wraps the SAME functions the
CLI calls (run_course / run_shelf / doctor) - the GUI is a cockpit, never a
second brain, so there is exactly one source of truth for building packs.

    connect2mp4.py gui                 -> http://127.0.0.1:<free-port>/ (auto-opens)
    connect2mp4.py gui --no-open       -> print the URL instead
    connect2mp4.py gui --port 8170     -> fixed port

Architecture (all stdlib):
  ThreadingHTTPServer  GET /            single-page app (cli/gui_assets/)
                       GET /app.css|app.js|font/...
                       GET /api/state   jobs + tool health + capabilities
                       GET /api/events  Server-Sent Events (live job progress)
                       GET /api/jobs/<id>/log?tail=N   console mirror
                       POST /api/discover  parse a folder into wizard data
                       POST /api/build     submit a Course Pack job
                       POST /api/shelf     submit a multi-course home job
                       POST /api/doctor    full environment doctor (as a job)
                       POST /api/inspect   deep-probe one zip/folder/scene.json
                       GET  /api/library   list Course Packs under a folder
                       POST /api/export    submit an Export Station render job
                       GET/POST /api/settings  persisted workshop settings
                       GET  /api/file      stream a local file (posters/downloads)
                       POST /api/jobs/<id>/cancel  cooperative (between episodes)
                       POST /api/open      open pack/folder in Explorer/browser
                       POST /api/pickdir   native folder picker (tkinter, optional)
                       POST /api/shutdown  clean exit

Job progress comes from run_course's structured on_event sink + the
prepare_session_stages on_stage hook, while a stdout tee mirrors every engine
log line into the per-job log buffer (the console stays a live log too).

Security posture: binds 127.0.0.1 only, requires the exact Host header
(anti-DNS-rebinding), and every state-changing POST must carry the custom
`X-Kargah: 1` header - a custom header forces a CORS preflight, which this
server never honors, so foreign web pages cannot drive the workshop.
"""
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import course as course_mod
from . import doctor as doctor_mod
from . import shelf as shelf_mod
from . import ui

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO_ROOT, "render"), os.path.join(REPO_ROOT, "lib")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gui_assets")
FONTS_DIR = os.path.join(REPO_ROOT, "render", "player", "fonts")
PLAYER_DIR = os.path.join(REPO_ROOT, "render", "player")

GUI_VERSION = "kargah/2.1 (connect2mp4 v16)"
MAX_BODY = 1 * 1024 * 1024
_LOG_TAIL_DEFAULT = 400
_LOG_MAX_LINES = 6000

# ---- persisted user settings + job history (both survive GUI restarts) ---- #
SETTINGS_DIR = os.path.join(os.path.expanduser("~"), ".connect2mp4")
SETTINGS_PATH = os.path.join(SETTINGS_DIR, "kargah_settings.json")
HISTORY_PATH = os.path.join(SETTINGS_DIR, "kargah_history.json")
HISTORY_MAX = 60
DEFAULT_SETTINGS = {
    "audio_bitrate": 64,       # AAC kbps, mono - audio-only segments (v15)
    "chain_shelf": True,       # wizard default: build multi-course home after a pack
    "force": False,            # wizard default: ignore stage cache
    "auto_open": False,        # open the finished library/exports automatically
    "lang": "fa",              # ui language (mirrored from localStorage)
    "ui_scale": 100,           # interface zoom % (v16: 85..150, snapped)
    "library_root": "",        # last scanned Library folder
}
AUDIO_BITRATE_CHOICES = (48, 64, 80, 96, 112, 128)
UI_SCALE_CHOICES = (85, 100, 115, 130, 150)


def _norm_settings(out):
    """Coerce every persisted/default setting into its honest type."""
    try:
        out["audio_bitrate"] = int(out["audio_bitrate"])
    except Exception:  # noqa: BLE001
        out["audio_bitrate"] = 64
    if out["audio_bitrate"] not in AUDIO_BITRATE_CHOICES:
        out["audio_bitrate"] = min(AUDIO_BITRATE_CHOICES, key=lambda b: abs(b - out["audio_bitrate"]))
    out["lang"] = "fa" if out.get("lang") not in ("fa", "en") else out["lang"]
    try:
        out["ui_scale"] = int(out.get("ui_scale") or 100)
    except Exception:  # noqa: BLE001
        out["ui_scale"] = 100
    out["ui_scale"] = max(50, min(200, out["ui_scale"]))
    if out["ui_scale"] not in UI_SCALE_CHOICES:
        out["ui_scale"] = min(UI_SCALE_CHOICES, key=lambda b: abs(b - out["ui_scale"]))
    return out


def load_settings():
    out = dict(DEFAULT_SETTINGS)
    try:
        data = json.load(open(SETTINGS_PATH, encoding="utf-8"))
        if isinstance(data, dict):
            out.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
    except Exception:  # noqa: BLE001 - missing/corrupt settings fall back to defaults
        pass
    return _norm_settings(out)


def save_settings(patch):
    cur = load_settings()
    for k, v in (patch or {}).items():
        if k in DEFAULT_SETTINGS:
            cur[k] = v
    _norm_settings(cur)
    try:
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return cur


def load_history():
    try:
        data = json.load(open(HISTORY_PATH, encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def append_history(entry):
    try:
        hist = load_history()
        hist.insert(0, entry)
        hist = hist[:HISTORY_MAX]
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        with open(HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(hist, f, ensure_ascii=False, indent=2)
    except Exception:  # noqa: BLE001 - history must never break a build
        pass


# --------------------------------------------------------------------------- #
# stdout tee: mirror engine console output into the owning job's log buffer.
# Jobs run in worker threads named "kargah-job-<id>"; every print() from such
# a thread is appended to that job's log (and still forwarded to the real
# stdout, so the terminal keeps showing the live engine log as with the CLI).
class _JobLogTee:
    def __init__(self, real):
        self._real = real
        self._by_thread = {}
        self._partials = {}
        self._lock = threading.Lock()

    def register(self, job):
        with self._lock:
            self._by_thread[threading.get_ident()] = job
            self._partials.pop(threading.get_ident(), None)

    def unregister(self):
        with self._lock:
            self._by_thread.pop(threading.get_ident(), None)
            self._partials.pop(threading.get_ident(), None)

    def write(self, s):
        job = self._by_thread.get(threading.get_ident())
        if job is not None and s:
            with self._lock:
                buf = self._partials.get(threading.get_ident(), "")
                buf += s
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    line = ui.strip_ansi(line).rstrip()
                    if line.strip():
                        job.log.append(line)
                self._partials[threading.get_ident()] = buf
        try:
            self._real.write(s)
        except Exception:  # noqa: BLE001
            pass

    def flush(self):
        try:
            self._real.flush()
        except Exception:  # noqa: BLE001
            pass

    def isatty(self):
        try:
            return self._real.isatty()
        except Exception:  # noqa: BLE001
            return False

    def __getattr__(self, name):  # pass-through (encoding, buffer, ...)
        return getattr(self._real, name)


_TEE_INSTALLED = False


def _install_tee():
    global _TEE_INSTALLED
    if _TEE_INSTALLED:
        return
    global _REAL_STDOUT
    _REAL_STDOUT = sys.stdout
    sys.stdout = _JobLogTee(sys.stdout)
    _TEE_INSTALLED = True


# --------------------------------------------------------------------------- #
class Job:
    def __init__(self, jid, kind, title, params):
        self.id = jid
        self.kind = kind            # course | shelf | doctor
        self.title = title
        self.params = params
        self.status = "queued"      # queued|running|done|failed|canceled
        self.created = time.time()
        self.started = None
        self.ended = None
        self.error = None
        self.result = None
        self.episodes = {}          # n -> {title, stage, status, error, duration_hms, cached}
        self.progress = {"done": 0, "failed": 0, "total": 0}
        self.log = []
        self.cancel = False
        self.queued_before = 0      # queue position when submitted

    def summary(self):
        return {
            "id": self.id, "kind": self.kind, "title": self.title,
            "params": {k: v for k, v in self.params.items() if k != "order"},
            "status": self.status,
            "created": self.created, "started": self.started, "ended": self.ended,
            "error": self.error, "result": self.result,
            "episodes": self.episodes, "progress": self.progress,
            "queued_before": self.queued_before,
        }


class Workshop:
    """Job runner + SSE bus. One worker: builds are ffmpeg-bound, and honest
    sequencing beats hidden parallelism on a student laptop."""

    def __init__(self):
        self.jobs = {}
        self.jobs_lock = threading.Lock()
        self.q = queue.Queue()
        self.subs = []
        self.subs_lock = threading.Lock()
        self.shutting_down = False
        self._seq = 0
        self.history = load_history()      # finished jobs, persisted across restarts
        self.settings = load_settings()

    # ---- ids / jobs ----
    def _next_id(self):
        with self.jobs_lock:
            self._seq += 1
            return f"j{self._seq:04d}"

    def submit(self, kind, title, params):
        job = Job(self._next_id(), kind, title, params)
        with self.jobs_lock:
            pending = sum(1 for j in self.jobs.values() if j.status == "queued")
            job.queued_before = pending
            self.jobs[job.id] = job
        self.q.put(job.id)
        self.publish({"event": "job", "job": job.summary()})
        return job

    def clear_finished(self):
        """Drop every finished job from memory + the persisted history."""
        with self.jobs_lock:
            for jid in [jid for jid, j in self.jobs.items()
                        if j.status not in ("queued", "running")]:
                del self.jobs[jid]
        self.history = []
        try:
            if os.path.exists(HISTORY_PATH):
                os.remove(HISTORY_PATH)
        except OSError:
            pass

    def get(self, jid):
        with self.jobs_lock:
            return self.jobs.get(jid)

    def list_history(self):
        return list(self.history)[:40]

    def list_jobs(self):
        with self.jobs_lock:
            return [self.jobs[k] for k in sorted(self.jobs, reverse=True)]

    # ---- SSE bus ----
    def subscribe(self):
        sub = queue.Queue(maxsize=512)
        with self.subs_lock:
            self.subs.append(sub)
        return sub

    def unsubscribe(self, sub):
        with self.subs_lock:
            try:
                self.subs.remove(sub)
            except ValueError:
                pass

    def publish(self, payload):
        with self.subs_lock:
            subs = list(self.subs)
        for s in subs:
            try:
                s.put_nowait(payload)
            except queue.Full:
                pass

    # ---- event sink fed by run_course(on_event=...) ----
    def _make_emit(self, job):
        def emit(ev):
            t = ev.get("type")
            if t == "course_start":
                job.progress["total"] = int(ev.get("total") or 0)
            elif t == "episode_start":
                n = int(ev.get("n") or 0)
                job.episodes[str(n)] = {
                    "title": ev.get("title") or f"#{n}",
                    "source": ev.get("source") or "",
                    "stage": None, "status": "running",
                    "error": None, "duration_hms": None, "cached": False,
                }
            elif t == "episode_stage":
                ep = job.episodes.get(str(ev.get("n")))
                if ep is not None:
                    ep["stage"] = ev.get("stage")
            elif t == "episode_done":
                ep = job.episodes.get(str(ev.get("n")))
                if ep is not None:
                    ep["status"] = "cached" if ev.get("cached") else "done"
                    ep["duration_hms"] = ev.get("duration_hms")
                    ep["stage"] = "done"
                job.progress["done"] += 1
            elif t == "episode_fail":
                ep = job.episodes.get(str(ev.get("n")))
                if ep is not None:
                    ep["status"] = "failed"
                    ep["error"] = ev.get("error") or "failed"
                    ep["stage"] = "failed"
                job.progress["failed"] += 1
            self.publish({"event": "job", "job": job.summary()})
        return emit

    # ---- worker ----
    def start_worker(self):
        t = threading.Thread(target=self._worker_loop, name="kargah-worker", daemon=True)
        t.start()
        return t

    def _worker_loop(self):
        while True:
            jid = self.q.get()
            job = self.get(jid)
            if job is None:
                continue
            if job.cancel:
                job.status = "canceled"
                job.ended = time.time()
                self.publish({"event": "job", "job": job.summary()})
                continue
            job.status = "running"
            job.started = time.time()
            self.publish({"event": "job", "job": job.summary()})
            ui.vlog(f"job {job.id} ({job.kind}) started", category="gui")
            tee = getattr(sys.stdout, "register", None)
            if tee:
                tee(job)
            try:
                if job.kind == "course":
                    result = course_mod.run_course(
                        job.params["source"],
                        job.params.get("output") or None,
                        title=(job.params.get("title") or "").strip() or None,
                        open_browser=False,
                        force=bool(job.params.get("force")),
                        on_event=self._make_emit(job),
                        order=job.params.get("order") or None,
                        cancel_check=lambda: job.cancel,
                        audio_bitrate=int(job.params.get("audio_bitrate") or 64),
                    )
                    if result.get("canceled"):
                        job.status = "canceled"
                    else:
                        job.status = "done"
                    job.result = result
                    if job.status == "done" and job.params.get("chain_shelf"):
                        parent = os.path.dirname(os.path.abspath(result["output"]))
                        follow = self.submit(
                            "shelf",
                            ui.clean_user_path(parent) or "home page",
                            {"source": parent, "build": False, "force": False})
                        job.result["shelf_job"] = follow.id
                elif job.kind == "shelf":
                    result = shelf_mod.run_shelf(
                        job.params["source"],
                        build=bool(job.params.get("build")),
                        open_browser=False,
                        force=bool(job.params.get("force")))
                    job.status = "done"
                    job.result = result
                elif job.kind == "doctor":
                    ok = doctor_mod.run_doctor()
                    job.status = "done"
                    job.result = {"ok": bool(ok)}
                elif job.kind == "export":
                    self._run_export(job)
                    # _run_export sets status/result itself
                else:
                    raise RuntimeError(f"unknown job kind {job.kind!r}")
            except Exception as e:  # noqa: BLE001
                if job.cancel:
                    job.status = "canceled"
                else:
                    job.status = "failed"
                    job.error = str(e)
                import traceback
                for line in traceback.format_exc().splitlines()[-12:]:
                    job.log.append(line)
            finally:
                untee = getattr(sys.stdout, "unregister", None)
                if untee:
                    untee()
                job.ended = time.time()
                if job.status in ("done", "failed", "canceled"):
                    append_history(job.summary())
                    self.history = load_history()
                self._maybe_auto_open(job)
                self.publish({"event": "job", "job": job.summary()})
                ui.vlog(f"job {job.id} -> {job.status}", category="gui")

    def _maybe_auto_open(self, job):
        """Settings.auto_open: pop the finished artifact without a click.
        Best-effort only - an open failure must never surface as an error."""
        try:
            if not self.settings.get("auto_open") or job.status != "done":
                return
            r = job.result or {}
            if job.kind == "course" and r.get("output"):
                lib = os.path.join(r["output"], "library.html")
                if os.path.isfile(lib):
                    _open_path(lib)
            elif job.kind == "shelf" and r.get("home"):
                _open_path(r["home"])
            elif job.kind == "export" and r.get("output"):
                _open_path(r["output"])
        except Exception:  # noqa: BLE001
            pass

    def _run_export(self, job):
        """Export Station job: drive cli/export_api.ExportJobManager and mirror
        its state/progress onto the Kargah job (pct + note + log)."""
        from . import export_api as export_api_mod
        p = job.params
        mgr = export_api_mod.ExportJobManager(
            p.get("archive_path") or p.get("source"), p["scene_json"], p["assets_json"],
            p["work_dir"], duration_ms=p.get("duration_ms"),
            on_log=lambda m: job.log.append(str(m)))
        job._export_mgr = mgr
        opts = {k: p[k] for k in ("format", "fps", "quality", "mode", "start_ms", "end_ms")
                if k in p}
        try:
            mgr.start(opts)
        except export_api_mod.JobError as e:
            job.status = "failed"
            job.error = str(e)
            job.log.append(f"export rejected: {e}")
            return
        last_published = None
        while True:
            if job.cancel and not mgr._cancel.is_set():
                mgr.cancel()
                job.log.append("cancel requested")
            st = mgr.status()
            state = st.get("state")
            pct = round(float(st.get("pct") or 0), 1)
            note = st.get("note") or state
            marker = (pct, note, state)
            if marker != last_published:
                job.progress = {"done": 0, "failed": 0, "total": 1,
                                "pct": pct, "note": note, "state": state}
                self.publish({"event": "job", "job": job.summary()})
                last_published = marker
            if state != "running":
                break
            time.sleep(0.35)
        st = mgr.status()
        job.progress = {"done": 1, "failed": 0, "total": 1,
                        "pct": 100.0 if st.get("state") == "done" else pct,
                        "note": st.get("note"), "state": st.get("state")}
        if st.get("state") == "done":
            job.status = "done"
            job.result = {"output": st.get("output"), "size": st.get("size"),
                          "format": st.get("format"),
                          "exports_dir": os.path.join(p["work_dir"], "exports")}
        elif st.get("state") in ("cancelled", "canceled") or job.cancel:
            job.status = "canceled"
        else:
            job.status = "failed"
            job.error = st.get("error") or "export failed"


# --------------------------------------------------------------------------- #
def _discover_payload(raw_path):
    """Folder -> wizard data (mirrors what `course`/`shelf` would find)."""
    path = ui.clean_user_path(raw_path or "")
    if not path:
        return {"ok": False, "error": "empty path"}
    path = os.path.abspath(path)
    if not os.path.exists(path):
        return {"ok": False, "error": f"path does not exist: {path}", "path": path}
    if os.path.isfile(path):
        # a single zip / extracted folder / scene.json is a valid course source
        if path.lower().endswith(".zip") or os.path.isdir(path) or path.lower().endswith(".json"):
            sources = [path]
        else:
            return {"ok": False, "error": "not a zip / folder / scene.json", "path": path}
    else:
        sources = course_mod.discover_course_inputs(path)

    sessions = []
    settings = load_settings()
    for i, src in enumerate(sources):
        ok, detail = course_mod.validate_source(src)
        meta = course_mod.parse_session_name(src)
        try:
            size = os.path.getsize(src) if os.path.isfile(src) else None
        except OSError:
            size = None
        # v15: probe each source (zip members' onMetaData - no extraction) for
        # duration/codecs, then estimate the output size at the settings'
        # bitrate. Capped so a folder of hundreds of archives stays snappy.
        probe = estimate = None
        if ok and i < 40:
            try:
                probe = _probe_source(src)
                estimate = _estimate_output(probe, settings["audio_bitrate"], size)
            except Exception:  # noqa: BLE001 - probing must never break discovery
                probe = estimate = None
        sessions.append({
            "path": src,
            "name": os.path.basename(src.rstrip("/\\")),
            "valid": bool(ok),
            "detail": detail,
            "size": size,
            "probe": probe,
            "estimate": estimate,
            "title": meta["title"],
            "part": meta["part"],
            "series_id": meta["series_id"],
            "parsed": meta["parsed"],
        })

    packs, raw_folders = [], []
    if os.path.isdir(path):
        packs = [shelf_mod.read_pack_info(p) for p in shelf_mod.discover_packs(path)]
        raw_folders = [os.path.basename(f.rstrip("/\\")) for f in shelf_mod.discover_course_folders(path)]

    is_pack = bool(shelf_mod.is_pack(path))
    titles = {s["title"] for s in sessions if s["valid"]}
    kind = "empty"
    if sessions:
        kind = "course" if len(sessions) > 1 or os.path.isdir(path) else "single"
    elif packs:
        kind = "shelf"

    return {
        "ok": True,
        "path": path,
        "kind": "pack" if is_pack else kind,
        "is_pack": is_pack,
        "sessions": sessions,
        "packs": packs,
        "raw_folders": raw_folders,
        "suggested_title": (next(iter(titles)) if len(titles) == 1 else None),
        "default_output": (
            os.path.join(os.path.dirname(os.path.abspath(sources[0].rstrip("/\\"))),
                         re.sub(r'[<>:"/\\|?*]+', "_",
                                os.path.splitext(os.path.basename(sources[0]))[0])[:60] + "_course")
            if kind == "single" and sources else None),
    }


def _capabilities():
    native_pick = True
    try:
        import tkinter  # noqa: F401
    except Exception:  # noqa: BLE001
        native_pick = False
    if os.environ.get("CONNECT2MP4_NO_TK"):
        native_pick = False
    caps = {"native_pick": native_pick, "platform": sys.platform, "version": GUI_VERSION,
            "audio_bitrate_choices": list(AUDIO_BITRATE_CHOICES),
            "overhead_bytes": _player_overhead_bytes()}
    # export formats/options come from the same table the in-player Export
    # Center uses - one source of truth (import lazily: capture/mux are heavier)
    try:
        from . import export_api as export_api_mod
        caps["export"] = {
            "formats": sorted(export_api_mod.FORMATS),
            "format_kinds": {k: v["kind"] for k, v in export_api_mod.FORMATS.items()},
            "fps_options": list(export_api_mod.FPS_OPTIONS),
            "quality_options": list(export_api_mod.QUALITY_TIERS),
            "modes": list(export_api_mod.MODES),
            "gif_max_ms": export_api_mod.GIF_MAX_MS,
        }
    except Exception:  # noqa: BLE001
        caps["export"] = {"formats": ["mp4", "mkv", "flv", "webm", "m4a", "mp3", "gif"],
                           "fps_options": [5, 10, 15, 24], "quality_options": ["high", "balanced", "fast"],
                           "modes": ["studio", "faithful"], "gif_max_ms": 60000}
    return caps


def _open_path(path, reveal=False):
    path = os.path.abspath(ui.clean_user_path(path or ""))
    if not os.path.exists(path):
        return False, f"does not exist: {path}"
    try:
        if os.name == "nt":
            if reveal and os.path.isdir(path):
                subprocess.Popen(["explorer", path])
            elif reveal:
                subprocess.Popen(["explorer", "/select,", path])
            else:
                os.startfile(path)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path] if not reveal else ["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True, "opened"
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def _pick_dir_threaded():
    """Native folder chooser on its own thread (tkinter dialog threads are
    happiest freshly created). Returns (ok, path|error)."""
    result = {"path": None, "error": None}

    def _dialog():
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            path = filedialog.askdirectory(title="کارگاه — انتخاب پوشه")
            root.destroy()
            result["path"] = path or None
        except Exception as e:  # noqa: BLE001
            result["error"] = str(e)

    t = threading.Thread(target=_dialog, daemon=True)
    t.start()
    t.join(timeout=300)
    if result["error"]:
        return False, result["error"]
    return True, result["path"]


# --------------------------------------------------------------------------- #
# Media probe (v15 inspector): read just the first ~256 KB of each FLV stream
# (the onMetaData tag lives at the file start) straight out of the zip, so the
# inspector can show duration/codecs WITHOUT extracting anything.
SOUND_FORMATS = {0: "PCM", 1: "ADPCM", 2: "MP3", 3: "PCM-LE", 4: "Nellymoser 16kHz",
                 5: "Nellymoser 8kHz", 6: "Nellymoser", 7: "G.711 A-law", 8: "G.711 mu-law",
                 10: "AAC", 11: "Speex", 14: "MP3 8kHz", 15: "Device-specific"}
VIDEO_CODECS = {1: "JPEG", 2: "Sorenson H.263", 3: "Screen Video", 4: "On2 VP6",
                5: "On2 VP6 (alpha)", 6: "Screen Video 2", 7: "H.264/AVC"}


def _sniff_flv(fh, max_bytes=262144):
    """-> {duration_sec, audiocodecid, videocodecid, width, height} | None.
    Parses the FLV tag stream from a file-like object, stopping after the
    onMetaData script tag (always among the first tags in Connect archives)."""
    try:
        buf = fh.read(max_bytes)
    except Exception:  # noqa: BLE001
        return None
    if len(buf) < 13 or buf[:3] != b"FLV":
        return None
    pos = struct.unpack(">I", buf[5:9])[0]
    n = len(buf)
    out = {}
    while pos + 15 <= n:
        pos += 4  # PreviousTagSize0/previous tag size
        if pos + 11 > n:
            break
        tag_type = buf[pos]
        data_size = int.from_bytes(buf[pos + 1:pos + 4], "big")
        body = buf[pos + 11:pos + 11 + data_size]
        pos = pos + 11 + data_size
        if tag_type != 18 or not body:
            continue
        try:
            import amf0 as amf0_mod
            values, p = [], 0
            while p < len(body):
                v, p = amf0_mod.read_amf0(body, p)
                values.append(v)
        except Exception:  # noqa: BLE001 - one malformed tag must not kill the probe
            continue
        if not values or values[0] != "onMetaData":
            continue
        meta = values[1] if len(values) > 1 else None
        if isinstance(meta, dict):
            src = meta
        elif isinstance(meta, list) and meta and isinstance(meta[0], dict):
            src = meta[0]
        else:
            src = {}
        out = {
            "duration_sec": src.get("duration") if isinstance(src.get("duration"), (int, float)) else None,
            "audiocodecid": src.get("audiocodecid"),
            "videocodecid": src.get("videocodecid"),
            "width": src.get("width") if isinstance(src.get("width"), (int, float)) else None,
            "height": src.get("height") if isinstance(src.get("height"), (int, float)) else None,
        }
        break  # onMetaData found - nothing more is worth reading
    return out or None


def _probe_flvs(flvs):
    """Merge _sniff_flv over up to 8 representative FLVs ({name, opener} dicts;
    mainstream.flv first - it carries the session-level onMetaData - then the
    rest by size). Reads at most ~256 KB per stream, stopping at onMetaData."""
    merged = {"duration_sec": None, "audiocodecid": None, "videocodecid": None,
              "width": None, "height": None, "flv_probed": 0}
    streams = {}
    for item in flvs[:8]:
        name = item.get("name") or ""
        opener = item.get("opener")
        if not callable(opener):
            continue
        try:
            with opener() as fh:
                sniff = _sniff_flv(fh)
        except Exception:  # noqa: BLE001
            sniff = None
        if not sniff:
            continue
        merged["flv_probed"] += 1
        for k in ("duration_sec", "audiocodecid", "videocodecid", "width", "height"):
            v = sniff.get(k)
            if v in (None, ""):
                continue
            if k == "duration_sec":
                if v and (merged[k] is None or v > merged[k]):
                    merged[k] = v
            elif merged[k] is None:
                merged[k] = v
            elif k == "audiocodecid" and merged[k] in (0, 0.0):
                # mainstream.flv says audiocodecid=0 ("none") but a voice
                # stream in the same session says 6 (Nellymoser) -> believe 6
                merged[k] = v
        streams[name] = sniff
    merged["streams"] = streams
    return merged


def _probe_source(path):
    """zip / extracted folder / scene.json -> media probe dict (no extraction)."""
    probe = {"kind": None, "duration_sec": None, "has_audio": False, "has_video": False,
             "audio_codec": None, "video_codec": None, "width": None, "height": None,
             "flv_files": 0, "zip": None, "error": None}
    try:
        if os.path.isfile(path) and path.lower().endswith(".zip"):
            probe["kind"] = "zip"
            with zipfile.ZipFile(path) as zf:
                infos = zf.infolist()
                probe["zip"] = {
                    "members": len(infos),
                    "uncompressed": sum(i.file_size for i in infos),
                    "mainstream_xml": any(i.filename.endswith("mainstream.xml") for i in infos),
                }
                flv_infos = [i for i in infos if i.filename.lower().endswith(".flv") and not i.is_dir()]
                probe["flv_files"] = len(flv_infos)
                # mainstream.flv first (session-level onMetaData), then biggest
                picks = [i for i in flv_infos if os.path.basename(i.filename) == "mainstream.flv"]
                picks += [i for i in sorted(flv_infos, key=lambda i: -i.file_size)
                          if i not in picks]
                flvs = [{"name": os.path.basename(i.filename),
                         "opener": (lambda i=i: zf.open(i))} for i in picks]
                # zf is closed when the with-block exits -> probe inside it
                merged = _probe_flvs(flvs)
        elif os.path.isdir(path):
            probe["kind"] = "dir"
            flv_paths = []
            for root, dirs, files in os.walk(path):
                rel = os.path.relpath(root, path)
                if rel != "." and (rel.startswith(".") or ".work" in rel.split(os.sep) or "__pycache__" in rel):
                    dirs[:] = []
                    continue
                if rel.count(os.sep) >= 2:
                    dirs[:] = []
                    continue
                for f in files:
                    if f.lower().endswith(".flv"):
                        flv_paths.append(os.path.join(root, f))
            probe["flv_files"] = len(flv_paths)
            flv_paths.sort(key=lambda p: -os.path.getsize(p))
            mains = [p for p in flv_paths if os.path.basename(p) == "mainstream.flv"]
            ordered = mains + [p for p in flv_paths if p not in mains]
            flvs = [{"name": os.path.basename(p), "opener": (lambda p=p: open(p, "rb"))} for p in ordered]
            merged = _probe_flvs(flvs)
        elif os.path.isfile(path) and path.lower().endswith(".json"):
            probe["kind"] = "scene"
            scene = json.load(open(path, encoding="utf-8"))
            meta = scene.get("meta") or {}
            probe["duration_sec"] = meta.get("duration_sec")
            has_a = has_v = False
            for kind, tracks in (scene.get("tracks") or {}).items():
                for tr in tracks or []:
                    for seg in tr.get("segments") or []:
                        has_a = has_a or bool(seg.get("has_audio"))
                        has_v = has_v or bool(seg.get("has_video"))
            probe["has_audio"], probe["has_video"] = has_a, has_v
            probe["people"] = len(scene.get("people") or {})
            probe["chat"] = sum(1 for e in scene.get("events") or [] if e.get("type") == "chat_message")
            return probe
        else:
            probe["error"] = "not a zip / folder / scene.json"
            return probe
    except Exception as e:  # noqa: BLE001 - a broken zip must degrade, not kill the GUI
        probe["error"] = str(e)
        return probe

    probe["duration_sec"] = merged.get("duration_sec")
    probe["has_audio"] = merged.get("audiocodecid") not in (None, 0, "0", False)
    probe["has_video"] = merged.get("videocodecid") not in (None, 0, "0", False)

    def _codec_name(cid, table):
        if cid in (None, 0, 0.0, "0"):
            return None
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            return str(cid)
        return table.get(cid, f"unknown({cid})")

    probe["audio_codec"] = _codec_name(merged.get("audiocodecid"), SOUND_FORMATS)
    probe["video_codec"] = _codec_name(merged.get("videocodecid"), VIDEO_CODECS)
    probe["audiocodecid"] = merged.get("audiocodecid")
    probe["videocodecid"] = merged.get("videocodecid")
    w, h = merged.get("width"), merged.get("height")
    probe["width"] = int(w) if w else None
    probe["height"] = int(h) if h else None
    probe["streams"] = merged.get("streams") or {}
    return probe


_OVERHEAD_CACHE = {}


def _player_overhead_bytes():
    """Rough per-episode shipping overhead: player + fonts + scene/assets JSON
    + poster. Measured from the real player dir once, then cached."""
    if "v" in _OVERHEAD_CACHE:
        return _OVERHEAD_CACHE["v"]
    total = 0
    for base in (PLAYER_DIR,):
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d != "node_modules"]
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
    _OVERHEAD_CACHE["v"] = total or 3_200_000
    return _OVERHEAD_CACHE["v"]


def _estimate_output(probe, audio_bitrate, source_size=None):
    """Honest size estimate from measured duration + chosen AAC bitrate.
    Audio-only sessions are near-exact (bitrate-driven). Video sessions give
    a range (H.264 CRF-21 screenshare at 10 fps lands roughly 40-250 kbps
    depending on how static the content is). Returns {low, high, audio_only}
    in bytes, or None when the duration is unknown."""
    dur = probe.get("duration_sec")
    if not dur:
        return None
    overhead = _player_overhead_bytes()
    ab = int(audio_bitrate or 64) * 1000 // 8
    if probe.get("has_video"):
        vb_low, vb_high = 40_000, 250_000
        return {
            "low": int(dur * (vb_low + ab) / 8) + overhead,
            "high": int(dur * (vb_high + ab) / 8) + overhead * 2,
            "audio_only": False,
        }
    # audio-only (or silent) session: AAC mono at the chosen bitrate
    est = int(dur * ab) + overhead
    return {"low": est, "high": int(est * 1.06) + 262144, "audio_only": True}


def _inspect_payload(raw_path):
    """One zip / extracted folder / scene.json -> full inspector report."""
    path = ui.clean_user_path(raw_path or "")
    if not path:
        return {"ok": False, "error": "empty path"}
    path = os.path.abspath(path)
    if not os.path.exists(path):
        return {"ok": False, "error": f"path does not exist: {path}", "path": path}
    name = os.path.basename(path.rstrip("/\\"))
    meta = course_mod.parse_session_name(path)
    valid, detail = course_mod.validate_source(path)
    probe = _probe_source(path)
    settings = load_settings()
    size = None
    try:
        size = os.path.getsize(path) if os.path.isfile(path) else None
    except OSError:
        pass
    est = _estimate_output(probe, settings["audio_bitrate"], size)
    payload = {
        "ok": True, "path": path, "name": name,
        "title": meta["title"], "part": meta["part"], "series_id": meta["series_id"],
        "parsed": meta["parsed"], "valid": bool(valid), "detail": detail,
        "size": size, "probe": probe, "estimate": est,
        "audio_bitrate": settings["audio_bitrate"],
        "overhead_bytes": _player_overhead_bytes(),
    }
    if probe["kind"] == "scene":
        try:
            scene = json.load(open(path, encoding="utf-8"))
            payload["scene_summary"] = {
                "people": len(scene.get("people") or {}),
                "chat": sum(1 for e in scene.get("events") or [] if e.get("type") == "chat_message"),
                "documents": len(scene.get("documents") or {}),
                "pods": len(scene.get("pods") or {}),
            }
        except Exception:  # noqa: BLE001
            pass
    return payload


def _library_payload(raw_path):
    """Folder -> its Course Packs (+ raw folders still waiting to be packed)."""
    path = ui.clean_user_path(raw_path or "") or os.getcwd()
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        return {"ok": False, "error": f"not a folder: {path}", "path": path}
    packs = []
    for p in shelf_mod.discover_packs(path):
        try:
            info = shelf_mod.read_pack_info(p)
        except Exception as e:  # noqa: BLE001 - one broken manifest must not kill the scan
            info = {"dir": p, "title": os.path.basename(p.rstrip("/\\")), "error": str(e)}
        info["path"] = p
        lib = os.path.join(p, "library.html")
        info["library"] = lib if os.path.isfile(lib) else None
        info["name"] = os.path.basename(p.rstrip("/\\"))
        # read_pack_info paths are relative to the pack's PARENT - make the
        # poster absolute so the UI can stream it via /api/file
        if info.get("poster"):
            info["poster_abs"] = os.path.normpath(
                os.path.join(os.path.dirname(p.rstrip("/\\")), info["poster"]))
            if not os.path.isfile(info["poster_abs"]):
                info["poster_abs"] = None
        else:
            info["poster_abs"] = None
        packs.append(info)
    raw_folders = [os.path.basename(f.rstrip("/\\")) for f in shelf_mod.discover_course_folders(path)]
    return {"ok": True, "path": path, "packs": packs, "raw_folders": raw_folders,
            "home": os.path.join(path, "index.html") if os.path.isfile(os.path.join(path, "index.html")) else None}


def _resolve_export_source(body):
    """Export Station source resolution: accept
      - a Course Pack folder (+ optional episode number),
      - a session folder (scene.json inside; pack's sessions/NN),
      - a scene.json file (with its companion assets.json).
    -> (error | dict with scene_json/assets_json/work_dir/duration_ms/title)"""
    src = ui.clean_user_path(body.get("source") or "")
    if not src or not os.path.exists(src):
        return None, "source does not exist"
    src = os.path.abspath(src)
    session_dir = None
    if os.path.isdir(src) and os.path.isfile(os.path.join(src, "manifest.json")) and \
            os.path.isdir(os.path.join(src, "sessions")):
        # a Course Pack: pick the episode (default 1)
        try:
            n = int(body.get("episode") or 1)
        except (TypeError, ValueError):
            n = 1
        session_dir = os.path.join(src, "sessions", f"{n:02d}")
        if not os.path.isfile(os.path.join(session_dir, "scene.json")):
            return None, f"episode {n} not built in that pack (no sessions/{n:02d}/scene.json)"
        work_dir = src
        title = f"{os.path.basename(src.rstrip('/\\'))} · EP{n:02d}"
    elif os.path.isdir(src) and os.path.isfile(os.path.join(src, "scene.json")):
        session_dir = src
        parent = os.path.dirname(src.rstrip("/\\"))
        work_dir = src if os.path.basename(parent) == "sessions" else parent
        title = os.path.basename(src.rstrip("/\\"))
    elif os.path.isfile(src) and src.lower().endswith(".json"):
        session_dir = os.path.dirname(src)
        parent = os.path.dirname(session_dir)
        work_dir = session_dir if os.path.basename(parent) == "sessions" else session_dir
        title = os.path.splitext(os.path.basename(src))[0]
    else:
        return None, "not an exportable source - point at a built pack, a session folder, or a scene.json"
    scene_json = os.path.join(session_dir, "scene.json")
    assets_json = None
    for cand in (os.path.join(session_dir, "assets", "assets.json"),
                 os.path.join(session_dir, "assets.json")):
        if os.path.isfile(cand):
            assets_json = cand
            break
    if not assets_json:
        return None, "that session has no assets/assets.json - build it first (Export renders from built sessions)"
    duration_ms = None
    try:
        scene = json.load(open(scene_json, encoding="utf-8"))
        duration_ms = int(float((scene.get("meta") or {}).get("duration_sec") or 0) * 1000) or None
    except Exception:  # noqa: BLE001
        pass
    return {"scene_json": scene_json, "assets_json": assets_json, "work_dir": work_dir,
            "duration_ms": duration_ms, "title": title,
            "session_dir": session_dir,
            "archive_path": os.path.join(session_dir, "scene.json")}, None


# --------------------------------------------------------------------------- #
class GuiHandler(BaseHTTPRequestHandler):
    server_version = "Kargah/2"
    workshop = None  # injected via serve()

    # ---- plumbing ----
    def log_message(self, fmt, *args):  # console quiet; verbose shows requests
        ui.vlog(f"{self.address_string()} {fmt % args}", category="http")

    def _send(self, code, body, ctype="application/json; charset=utf-8", cache="no-store"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        return host in ("127.0.0.1", "localhost", "::1")

    def _guard_post(self):
        if not self._host_ok():
            self._send(403, {"ok": False, "error": "forbidden host"})
            return False
        if (self.headers.get("X-Kargah") or "") != "1":
            # no CORS preflight support + custom header required => cross-site
            # pages can neither read us nor drive us
            self._send(403, {"ok": False, "error": "missing X-Kargah header"})
            return False
        return True

    def _read_json(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            return None
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:  # noqa: BLE001
            return None

    def _serve_file(self, fs_path, ctype, cache="no-store"):
        try:
            with open(fs_path, "rb") as f:
                data = f.read()
        except OSError:
            self._send(404, {"ok": False, "error": "not found"})
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---- GET ----
    def do_GET(self):
        if not self._host_ok():
            self._send(403, {"ok": False, "error": "forbidden host"})
            return
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path

        if route in ("/", "/index.html"):
            self._serve_file(os.path.join(ASSETS_DIR, "index.html"),
                             "text/html; charset=utf-8")
            return
        if route == "/app.css":
            self._serve_file(os.path.join(ASSETS_DIR, "app.css"), "text/css; charset=utf-8")
            return
        if route == "/app.js":
            self._serve_file(os.path.join(ASSETS_DIR, "app.js"),
                             "text/javascript; charset=utf-8")
            return
        if route == "/favicon.svg":
            self._serve_file(os.path.join(ASSETS_DIR, "favicon.svg"), "image/svg+xml", cache="max-age=3600")
            return
        m = re.fullmatch(r"/font/([A-Za-z0-9._-]+\.woff2)", route)
        if m and os.path.isdir(FONTS_DIR):
            self._serve_file(os.path.join(FONTS_DIR, m.group(1)),
                             "font/woff2", cache="max-age=604800")
            return
        if route == "/api/state":
            jobs = [j.summary() for j in self.workshop.list_jobs()]
            self._send(200, {
                "ok": True,
                "version": GUI_VERSION,
                "capabilities": _capabilities(),
                "tools": doctor_mod.quick_health_summary(),
                "cwd": os.getcwd(),
                "jobs": jobs,
                "history": self.workshop.list_history(),
                "settings": load_settings(),
            })
            return
        if route == "/api/settings":
            self._send(200, {"ok": True, "settings": load_settings()})
            return
        if route == "/api/library":
            qs = urllib.parse.parse_qs(parsed.query)
            self._send(200, _library_payload((qs.get("path") or [""])[0]))
            return
        if route == "/api/export/info":
            qs = urllib.parse.parse_qs(parsed.query)
            resolved, err = _resolve_export_source({"source": (qs.get("source") or [""])[0],
                                                     "episode": (qs.get("episode") or [None])[0]})
            if err:
                self._send(200, {"ok": False, "error": err})
                return
            info = {"ok": True, **resolved}
            # pack source: list its episodes for the episode selector
            src = os.path.abspath(ui.clean_user_path((qs.get("source") or [""])[0]))
            if os.path.isdir(src) and os.path.isfile(os.path.join(src, "manifest.json")):
                try:
                    man = json.load(open(os.path.join(src, "manifest.json"), encoding="utf-8"))
                    info["episodes"] = [
                        {"n": e.get("n"), "title": e.get("title"),
                         "duration_hms": e.get("duration_hms")}
                        for e in man.get("episodes", [])]
                except Exception:  # noqa: BLE001
                    info["episodes"] = []
            self._send(200, info)
            return
        if route == "/api/file":
            self._serve_local_file(parsed)
            return
        m = re.fullmatch(r"/api/jobs/([a-z0-9]+)/log", route)
        if m:
            job = self.workshop.get(m.group(1))
            if job is None:
                self._send(404, {"ok": False, "error": "no such job"})
                return
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                tail = max(10, min(int((qs.get("tail") or [_LOG_TAIL_DEFAULT])[0]), _LOG_MAX_LINES))
            except ValueError:
                tail = _LOG_TAIL_DEFAULT
            lines = list(job.log)[-tail:]
            self._send(200, {"ok": True, "lines": lines, "status": job.status})
            return
        if route == "/api/events":
            self._handle_sse()
            return
        self._send(404, {"ok": False, "error": "not found"})

    # ---- local file streaming (posters, export downloads) ----
    _FILE_TYPES = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".gif": "image/gif", ".svg": "image/svg+xml", ".webp": "image/webp",
        ".mp4": "video/mp4", ".mkv": "video/x-matroska", ".webm": "video/webm",
        ".flv": "video/x-flv", ".m4a": "audio/mp4", ".mp3": "audio/mpeg",
    }

    def _serve_local_file(self, parsed):
        """Stream one local file to the localhost UI - library posters inline,
        anything else (export outputs) as an attachment. Path must be exact
        (no globbing); the endpoint is Host-guarded like every other route."""
        qs = urllib.parse.parse_qs(parsed.query)
        raw = (qs.get("path") or [""])[0]
        path = os.path.abspath(ui.clean_user_path(raw))
        if not raw or not os.path.isfile(path):
            self._send(404, {"ok": False, "error": "not found"})
            return
        ext = os.path.splitext(path)[1].lower()
        ctype = self._FILE_TYPES.get(ext)
        if ctype is None:
            self._send(403, {"ok": False, "error": f"unsupported file type: {ext or '(none)'}"})
            return
        inline = ext in (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")
        try:
            size = os.path.getsize(path)
            fh = open(path, "rb")
        except OSError:
            self._send(404, {"ok": False, "error": "not found"})
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        if inline:
            self.send_header("Content-Disposition", "inline")
        else:
            quoted = urllib.parse.quote(os.path.basename(path))
            self.send_header("Content-Disposition",
                             f"attachment; filename=\"{os.path.basename(path).encode('ascii', 'replace').decode()}\"; "
                             f"filename*=UTF-8''{quoted}")
        self.end_headers()
        try:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            fh.close()

    # ---- SSE ----
    def _handle_sse(self):
        sub = self.workshop.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            self.wfile.write(b"retry: 3000\n\n")
            self.wfile.write(("data: " + json.dumps({"event": "hello", "version": GUI_VERSION},
                                                    ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    payload = sub.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                data = json.dumps(payload, ensure_ascii=False)
                self.wfile.write(("data: " + data + "\n\n").encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.workshop.unsubscribe(sub)

    # ---- POST ----
    def do_POST(self):
        if not self._guard_post():
            return
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        body = self._read_json()
        if body is None:
            body = {}

        ws = self.workshop
        if route == "/api/discover":
            self._send(200, _discover_payload(body.get("path")))
            return

        if route == "/api/build":
            disc = _discover_payload(body.get("path") or "")
            if not disc.get("ok") or not disc.get("sessions"):
                self._send(400, {"ok": False,
                                 "error": disc.get("error") or "no course sources found there"})
                return
            valid = [s["path"] for s in disc["sessions"] if s["valid"]]
            if not valid:
                self._send(400, {"ok": False, "error": "none of the sources is a readable Adobe Connect archive"})
                return
            order = body.get("order") or None
            if order:
                order = [p for p in order if os.path.abspath(p) in {os.path.abspath(v) for v in valid}]
                if len(order) != len(valid):
                    order = None
            # audio bitrate: request value wins, else the workshop setting
            try:
                audio_bitrate = int(body.get("audio_bitrate") or 0) or None
            except (TypeError, ValueError):
                audio_bitrate = None
            if audio_bitrate is None:
                audio_bitrate = load_settings()["audio_bitrate"]
            title_src = disc["suggested_title"] or os.path.basename(disc["path"].rstrip("/\\"))
            job = ws.submit("course", title_src, {
                "source": disc["path"],
                "output": ui.clean_user_path(body.get("output") or "") or None,
                "title": (body.get("title") or "").strip() or None,
                "force": bool(body.get("force")),
                "order": order,
                "chain_shelf": bool(body.get("chain_shelf")),
                "audio_bitrate": audio_bitrate,
            })
            self._send(200, {"ok": True, "job": job.summary()})
            return

        if route == "/api/shelf":
            path = ui.clean_user_path(body.get("path") or "")
            if not os.path.isdir(path):
                self._send(400, {"ok": False, "error": f"not a folder: {path}"})
                return
            job = ws.submit("shelf", os.path.basename(path.rstrip("/\\")) or path, {
                "source": os.path.abspath(path),
                "build": bool(body.get("build")),
                "force": bool(body.get("force")),
            })
            self._send(200, {"ok": True, "job": job.summary()})
            return

        if route == "/api/doctor":
            job = ws.submit("doctor", "doctor", {})
            self._send(200, {"ok": True, "job": job.summary()})
            return

        if route == "/api/inspect":
            self._send(200, _inspect_payload(body.get("path")))
            return

        if route == "/api/settings":
            patch = body if isinstance(body, dict) else {}
            if not patch:
                self._send(400, {"ok": False, "error": "empty settings patch"})
                return
            cur = save_settings(patch)
            ws.settings = cur
            self._send(200, {"ok": True, "settings": cur})
            return

        if route == "/api/export":
            resolved, err = _resolve_export_source(body)
            if err:
                self._send(400, {"ok": False, "error": err})
                return
            fmt = str(body.get("format") or "mp4").lower()
            try:
                from . import export_api as export_api_mod
                fmts = export_api_mod.FORMATS
                fps_options = export_api_mod.FPS_OPTIONS
                qualities = export_api_mod.QUALITY_TIERS
                modes = export_api_mod.MODES
            except Exception:  # noqa: BLE001
                fmts = {"mp4": 1, "mkv": 1, "flv": 1, "webm": 1, "m4a": 1, "mp3": 1, "gif": 1}
                fps_options, qualities, modes = (5, 10, 15, 24), ["high", "balanced", "fast"], ("studio", "faithful")
            if fmt not in fmts:
                self._send(400, {"ok": False, "error": f"unsupported format '{fmt}'"})
                return
            try:
                fps = float(body.get("fps") or 10)
            except (TypeError, ValueError):
                fps = 10.0
            if fps not in fps_options:
                self._send(400, {"ok": False, "error": f"fps must be one of {list(fps_options)}"})
                return
            quality = str(body.get("quality") or "balanced").lower()
            if quality not in qualities:
                self._send(400, {"ok": False, "error": f"quality must be one of {qualities}"})
                return
            mode = str(body.get("mode") or "faithful").lower()
            if mode not in modes:
                self._send(400, {"ok": False, "error": f"mode must be one of {modes}"})
                return
            def _ms(v):
                try:
                    return max(0, int(float(v))) if v is not None and v != "" else None
                except (TypeError, ValueError):
                    return None
            start_ms, end_ms = _ms(body.get("start_ms")), _ms(body.get("end_ms"))
            duration_ms = resolved["duration_ms"]
            if duration_ms:
                if end_ms is None or end_ms > duration_ms:
                    end_ms = duration_ms
                if start_ms is None:
                    start_ms = 0
                if start_ms >= end_ms - 249:
                    self._send(400, {"ok": False, "error": "range too short - end must be at least 0.25s after start"})
                    return
            job = ws.submit("export", f"{fmt.upper()} — {resolved['title']}", {
                "source": body.get("source"), "episode": body.get("episode"),
                "scene_json": resolved["scene_json"], "assets_json": resolved["assets_json"],
                "work_dir": resolved["work_dir"], "duration_ms": duration_ms,
                "archive_path": resolved["archive_path"],
                "format": fmt, "fps": fps, "quality": quality, "mode": mode,
                "start_ms": start_ms, "end_ms": end_ms,
            })
            self._send(200, {"ok": True, "job": job.summary()})
            return

        if route == "/api/jobs/clear":
            ws.clear_finished()
            self._send(200, {"ok": True, "message": "history cleared"})
            return

        m = re.fullmatch(r"/api/jobs/([a-z0-9]+)/cancel", route)
        if m:
            job = ws.get(m.group(1))
            if job is None:
                self._send(404, {"ok": False, "error": "no such job"})
                return
            if job.status in ("queued", "running"):
                job.cancel = True
                if job.status == "queued":
                    job.status = "canceled"
                    job.ended = time.time()
                ws.publish({"event": "job", "job": job.summary()})
            self._send(200, {"ok": True, "job": job.summary()})
            return

        if route == "/api/open":
            ok, msg = _open_path(body.get("path") or "", reveal=bool(body.get("reveal")))
            self._send(200, {"ok": ok, "message": msg})
            return

        if route == "/api/pickdir":
            ok, val = _pick_dir_threaded()
            self._send(200, {"ok": ok, "path": val, "error": None if ok else val})
            return

        if route == "/api/shutdown":
            ws.shutting_down = True
            self._send(200, {"ok": True, "message": "shutting down"})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return

        self._send(404, {"ok": False, "error": "not found"})


# --------------------------------------------------------------------------- #
def serve(*, host="127.0.0.1", port=0, open_browser=True):
    """Start the workshop HTTP server. Blocks the calling thread (the main
    thread) until Ctrl+C or POST /api/shutdown."""
    _install_tee()
    ws = Workshop()
    ws.start_worker()

    GuiHandler.workshop = ws
    httpd = ThreadingHTTPServer((host, port), GuiHandler)
    httpd.daemon_threads = True
    actual_port = httpd.server_address[1]
    base = f"http://{host}:{actual_port}/"

    ui.banner("کارگاه — connect2mp4 workshop", "Visual studio over the same engine the CLI drives")
    tools = doctor_mod.quick_health_summary()
    missing = [k for k in ("ffmpeg", "poppler", "node", "playwright") if not tools.get(k)]
    if missing:
        ui.warn("missing tools: " + ", ".join(missing) + " - run the full doctor inside the workshop")
    print()
    settings = ws.settings
    ui.box_panel("Kargah is running", [
        f"{ui.c('URL:', 'bold')}        {ui.c(base, 'green', 'bold')}",
        f"{ui.c('Bind:', 'dim')}        {host} (localhost only)",
        f"{ui.c('Engine:', 'dim')}      course / shelf / doctor / export - same code paths as the CLI",
        f"{ui.c('Audio:', 'dim')}      AAC {settings['audio_bitrate']}k mono (change it in the workshop's Settings tab)",
        f"{ui.c('Stop:', 'dim')}        Ctrl+C here, or the power button in the web UI",
    ], accent="green")

    if open_browser:
        from .play import open_in_browser
        launched, note = open_in_browser(base)
        ui.ok(f"Browser: {note}" if launched else note)
    ui.info("Press Ctrl+C to close the workshop.")

    try:
        httpd.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print()
        ui.info("Ctrl+C - closing the workshop...")
    finally:
        httpd.shutdown()
        httpd.server_close()
        ui.ok("Workshop closed cleanly.")
    return {"url": base}


if __name__ == "__main__":
    serve()
