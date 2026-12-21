#!/usr/bin/env python3
"""
connect2mp4 - frame capture + multi-root HTTP media server:
scene.json + assets.json -> a sequence of PNG frames (+ an optional silent
preview MP4), via headless Chromium stepping the player's seek(t)
deterministically (see docs/ARCHITECTURE.md).

This module also provides `MultiRootHandler` and `serve_roots`, shared with
`connect2mp4.py play` to serve the web player, `scene.json`, and `assets/`
from independent directories with full HTTP Range (`206 Partial Content`)
support so browsers can scrub large WAV/MP4 segments instantaneously.

Serves three independent filesystem roots over one local HTTP server
(player.js can't fetch() local JSON over file:// - Chromium blocks it) so
scene.json/assets.json/the player can each live anywhere, not just under
one shared directory:
    /player/<...>  -> --player-dir   (render/player/ by default)
    /scene/<...>   -> dirname(scene.json)
    /assets/<...>  -> dirname(assets.json)

Usage:
    python3 capture.py <scene.json> <assets.json> <out_dir> [options]
    python3 capture.py scene.json assets.json frames/ --fps 10
    python3 capture.py scene.json assets.json frames/ --start-ms 0 --end-ms 30000
"""
import argparse
import http.server
import json
import os
import re
import shlex
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse

CHUNK_SIZE = 65536
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
}
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _parse_byte_range(range_header, file_size):
    """Parse an HTTP `Range: bytes=...` header against `file_size`.
    Returns `(start, end)` inclusive, or raises ValueError if unsatisfiable."""
    m = _RANGE_RE.match(range_header.strip())
    if not m or file_size == 0:
        raise ValueError("invalid or empty range")
    s_raw, e_raw = m.group(1), m.group(2)
    if not s_raw and not e_raw:
        raise ValueError("empty byte range")
    if s_raw:
        start = int(s_raw)
        end = int(e_raw) if e_raw else file_size - 1
    else:
        suffix_len = int(e_raw)
        if suffix_len <= 0:
            raise ValueError("zero suffix range")
        start = max(0, file_size - suffix_len)
        end = file_size - 1
    if start >= file_size or start > end:
        raise ValueError("range out of bounds")
    end = min(end, file_size - 1)
    return start, end


class MultiRootHandler(http.server.BaseHTTPRequestHandler):
    """Routes /<prefix>/<rest> to roots[prefix]/<rest> on disk with full
    RFC 7233 byte-range streaming (`206 Partial Content`) so Chrome/Edge/
    Firefox `<audio>` and `<video>` elements seek instantly across large
    WAV/MP4 media segments without reading whole files into memory."""
    roots = {}
    default_redirect = None
    on_request = None
    api = None  # optional object with handle_get(handle)/handle_post(handle);
                # receives every /api/* request (used by the in-player export API).
                # None (default) = pure static file server, unchanged behavior.

    def log_message(self, fmt, *args):
        pass  # keep default output clean; use `on_request` in --verbose mode

    def _emit_log(self, status, extra=""):
        cb = type(self).on_request
        if cb:
            cb(f"{self.command} {self.path} -> {status}{extra}")

    def _serve(self, send_body=True):
        t0 = time.monotonic()
        raw_path = self.path.split("?", 1)[0]

        if raw_path in ("", "/"):
            target = type(self).default_redirect
            if target:
                self.send_response(302)
                self.send_header("Location", target)
                self.end_headers()
                self._emit_log(302, f" -> {target}")
                return
            self.send_error(404, "no root index configured")
            self._emit_log(404)
            return

        if raw_path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            self._emit_log(204)
            return

        parts = raw_path.lstrip("/").split("/", 1)
        prefix = parts[0]
        rest = urllib.parse.unquote(parts[1] if len(parts) > 1 else "").replace("\\", "/")
        root = self.roots.get(prefix)
        if not root:
            self.send_error(404, f"unknown root '{prefix}'")
            self._emit_log(404, f" (unknown root '{prefix}')")
            return

        root_real = os.path.realpath(root)
        full_real = os.path.realpath(os.path.join(root_real, rest))
        try:
            inside = os.path.commonpath([root_real, full_real]) == root_real
        except ValueError:
            inside = False
        if not inside or full_real == root_real:
            if not inside:
                self.send_error(403, "path escapes root")
                self._emit_log(403, " (blocked path escape)")
                return
        if not os.path.isfile(full_real):
            self.send_error(404, "not found")
            self._emit_log(404)
            return

        file_size = os.path.getsize(full_real)
        ctype = CONTENT_TYPES.get(os.path.splitext(full_real)[1].lower(), "application/octet-stream")
        range_header = self.headers.get("Range")

        start, end, status = 0, max(0, file_size - 1), 200
        if range_header and file_size > 0:
            try:
                start, end = _parse_byte_range(range_header, file_size)
                status = 206
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self._emit_log(416, f" (Range: {range_header})")
                return

        content_len = (end - start + 1) if file_size > 0 else 0
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.send_header("Content-Length", str(content_len))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

            if send_body and content_len > 0:
                remaining = content_len
                with open(full_real, "rb") as fh:
                    fh.seek(start)
                    while remaining > 0:
                        chunk = fh.read(min(CHUNK_SIZE, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)

            elapsed_ms = (time.monotonic() - t0) * 1000.0
            range_info = f" [{start}-{end}/{file_size}]" if status == 206 else f" ({content_len:,} B)"
            self._emit_log(status, f"{range_info} {elapsed_ms:.1f}ms")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # Normal when a browser aborts an in-flight media fetch mid-scrub.
            self._emit_log("aborted", " (client closed connection during stream)")

    def _read_body_json(self, cap=65536):
        """Read a bounded JSON request body (or None). Never raises."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > cap:
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))
        except Exception:  # noqa: BLE001
            return None

    def _send_json(self, payload, status=200, headers=None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_GET(self):
        api = type(self).api
        if api and self.path.split("?", 1)[0].startswith("/api/"):
            api.handle_get(self)
            return
        self._serve(send_body=True)

    def do_HEAD(self):
        api = type(self).api
        if api and self.path.split("?", 1)[0].startswith("/api/"):
            api.handle_get(self)
            return
        self._serve(send_body=False)

    def do_POST(self):
        api = type(self).api
        if api:
            api.handle_post(self)
            return
        self.send_error(501, "POST not supported")


class _ReusableThreadingTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


def serve_roots(roots, host="127.0.0.1", port=0, default_redirect=None, on_log=None, api=None):
    """`roots`: {prefix: local_dir}. Returns `(httpd, base_url)`.
    `api`: optional request-dispatch object (handle_get/handle_post) mounted at
    /api/*; None keeps the plain static-file server behavior."""
    handler = type(
        "Handler",
        (MultiRootHandler,),
        {"roots": roots, "default_redirect": default_redirect, "on_request": on_log, "api": api},
    )
    httpd = _ReusableThreadingTCPServer((host, port), handler)
    bound_port = httpd.server_address[1]
    url_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    base_url = f"http://{url_host}:{bound_port}"
    if on_log:
        on_log(f"HTTP server listening on {host}:{bound_port} (client URL {base_url})")
        for pfx, directory in sorted(roots.items()):
            on_log(f"  route /{pfx}/ -> {directory}")
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, base_url


def _fmt_cmd(cmd):
    return subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd)


def _encode_preview(out_dir, fps, summary, log=None, x264_crf=None, x264_preset=None):
    """Encode the silent preview MP4 from the captured frames.

    Two paths:
      - dirty-frame dedup active (frames.json with unique < total): build an
        ffmpeg concat list with per-frame durations (the sibling project's
        '300 frames, not 72,000' idea) and encode from it. A 94-minute
        slide class encodes ~1% of the PNGs the old -framerate path fed in.
      - nothing deduped: the classic constant -framerate image2 sequence.
    Both produce the same constant-fps H.264 preview.
    """
    preview_path = os.path.join(out_dir, "silent_preview.mp4")
    frames_json = os.path.join(out_dir, "frames.json")
    unique = summary.get("unique_frames")
    total = summary.get("frame_count")
    use_concat = bool(unique is not None and total and unique < total and os.path.isfile(frames_json))

    if use_concat:
        meta = json.load(open(frames_json, encoding="utf-8"))
        concat_path = os.path.join(out_dir, "frames_concat.txt")
        with open(concat_path, "w", encoding="utf-8") as f:
            fr = meta["frames"]
            for entry in fr:
                f.write(f"file '{entry['file']}'\n")
                f.write(f"duration {max(0.001, (entry['end_ms'] - entry['start_ms']) / 1000.0):.3f}\n")
            # concat demuxer quirk: the last file must be repeated
            f.write(f"file '{fr[-1]['file']}'\n")
        # ...and that repeated last file contributes its intrinsic (arbitrary)
        # duration on top of the real one - clamp the output to the exact
        # window length so the preview never runs long.
        total_s = (fr[-1]["end_ms"] - fr[0]["start_ms"]) / 1000.0
        # Optional quality overrides (in-player Export Center 'quality tier').
        # Both default to None -> the exact same ffmpeg command as always.
        enc_extra = []
        if x264_crf is not None:
            enc_extra += ["-crf", str(int(x264_crf))]
        if x264_preset:
            enc_extra += ["-preset", str(x264_preset)]

        cmd = ["ffmpeg", "-y", "-v", "error",
               "-f", "concat", "-safe", "0", "-i", concat_path,
               # H.264 requires even width/height - pad defensively (see docs/FINDINGS.md)
               "-vf", f"fps={fps},pad=ceil(iw/2)*2:ceil(ih/2)*2,format=yuv420p",
               "-c:v", "libx264", *enc_extra, "-t", f"{total_s:.3f}", preview_path]
        how = f"concat demuxer ({unique} unique frame(s) instead of {total})"
    else:
        enc_extra = []
        if x264_crf is not None:
            enc_extra += ["-crf", str(int(x264_crf))]
        if x264_preset:
            enc_extra += ["-preset", str(x264_preset)]
        cmd = ["ffmpeg", "-y", "-v", "error", "-framerate", str(fps),
               "-i", os.path.join(out_dir, "frame_%06d.png"),
               "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
               "-c:v", "libx264", *enc_extra, "-pix_fmt", "yuv420p", preview_path]
        how = "constant framerate image sequence"

    if log:
        log(f"preview encode: {how}")
        log(f"$ {_fmt_cmd(cmd)}")
    t_enc = time.monotonic()
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        print("!! silent preview encode failed:", r.stderr[-1000:])
        return None
    if log:
        log(f"encoded silent_preview.mp4 ({os.path.getsize(preview_path):,} B) in {time.monotonic() - t_enc:.2f}s")
    return preview_path


def run_capture(scene_json, assets_json, out_dir, fps=10, mode="faithful",
                 start_ms=None, end_ms=None, player_dir=None, make_preview=True,
                 browser_channel=None, verbose=False, on_log=None,
                 x264_crf=None, x264_preset=None, cancel_check=None):
    log = on_log if on_log is not None else ((lambda msg: print(f"  [capture] {msg}")) if verbose else None)
    here = os.path.dirname(os.path.abspath(__file__))
    player_dir = player_dir or os.path.join(here, "player")
    node_modules = os.path.join(here, "node_modules", "playwright")
    if not shutil.which("node") or not os.path.isdir(node_modules):
        raise RuntimeError(
            "node + Playwright are required (cd render && npm install). "
            "See docs/ARCHITECTURE.md for why this project uses headless Chromium.")

    os.makedirs(out_dir, exist_ok=True)
    scene_json, assets_json = os.path.abspath(scene_json), os.path.abspath(assets_json)

    httpd, base_url = serve_roots(
        {
            "player": player_dir,
            "scene": os.path.dirname(scene_json),
            "assets": os.path.dirname(assets_json),
        },
        on_log=(lambda msg: log(f"[http] {msg}")) if log else None,
    )
    try:
        player_url = f"{base_url}/player/index.html?mode={mode}&chrome=0"
        scene_url = f"{base_url}/scene/{os.path.basename(scene_json)}"
        assets_url = f"{base_url}/assets/{os.path.basename(assets_json)}"

        driver = os.path.join(here, "capture_driver.js")
        cmd = ["node", driver, player_url, scene_url, assets_url, out_dir,
               str(fps), "" if start_ms is None else str(start_ms), "" if end_ms is None else str(end_ms),
               browser_channel or ""]
        if log:
            log(f"$ {_fmt_cmd(cmd)}")
        t_cap0 = time.monotonic()
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        summary = None
        for line in proc.stdout:
            if cancel_check and cancel_check():
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except Exception:  # noqa: BLE001
                    proc.kill()
                raise RuntimeError("capture cancelled by request")
            line = line.strip()
            if not line:
                continue
            if line.startswith("SUMMARY:"):
                summary = json.loads(line[len("SUMMARY:"):])
            else:
                try:
                    msg = json.loads(line)
                    if msg.get("info") and log:
                        log(f"driver: {msg['info']}")
                    elif msg.get("progress"):
                        pct = 100 * msg["frame"] / msg["total"]
                        elapsed = max(0.001, time.monotonic() - t_cap0)
                        rate = msg["frame"] / elapsed
                        uniq = f", {msg['unique']} unique" if msg.get("unique") is not None else ""
                        if log:
                            log(f"progress: frame {msg['frame']}/{msg['total']} ({pct:.1f}%{uniq}) t={msg['t_ms']}ms ({rate:.1f} frames/s)")
                        else:
                            print(f"\r  frame {msg['frame']}/{msg['total']} ({pct:.1f}%, {msg.get('unique', '?')} unique) t={msg['t_ms']}ms", end="", flush=True)
                except json.JSONDecodeError:
                    if log:
                        log(f"driver stdout: {line}")
                    else:
                        print(" ", line)
        if not log:
            print()
        proc.wait()
        if summary is None:
            raise RuntimeError("capture_driver.js produced no summary - it likely crashed; see output above")
        if summary.get("fatal_error"):
            raise RuntimeError(f"capture_driver.js failed: {summary['fatal_error']}")
        if summary.get("page_errors"):
            print(f"!! {len(summary['page_errors'])} page/console error(s) during capture:")
            for e in summary["page_errors"][:20]:
                print("   -", e)
        if log:
            total_s = time.monotonic() - t_cap0
            uniq = summary.get("unique_frames")
            uniq_info = f", {uniq} unique frame(s)" if uniq is not None else ""
            log(
                f"captured {summary['frame_count']} frame(s){uniq_info} at {summary['stage_width']}x{summary['stage_height']} "
                f"in {total_s:.2f}s ({summary['frame_count'] / max(0.001, total_s):.2f} frames/s)"
            )
    finally:
        httpd.shutdown()
        httpd.server_close()

    manifest = {
        "frame_count": summary["frame_count"], "fps": summary["fps"],
        "start_ms": summary["start_ms"], "end_ms": summary["end_ms"],
        "duration_ms": summary["duration_ms"], "mode": mode,
        "stage_width": summary["stage_width"], "stage_height": summary["stage_height"],
        "unique_frames": summary.get("unique_frames"),
        "frames_dir": out_dir,
    }
    with open(os.path.join(out_dir, "capture_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    if cancel_check and cancel_check():
        raise RuntimeError("capture cancelled by request")

    if make_preview and shutil.which("ffmpeg") and summary["frame_count"] > 0:
        preview_path = _encode_preview(out_dir, fps, summary, log=log,
                                       x264_crf=x264_crf, x264_preset=x264_preset)
        if preview_path:
            manifest["silent_preview"] = preview_path
            with open(os.path.join(out_dir, "capture_manifest.json"), "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2)

    return manifest


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # see lib/parse_connect_archive.py __main__ note
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scene_json")
    ap.add_argument("assets_json")
    ap.add_argument("out_dir")
    ap.add_argument("--fps", type=float, default=10)
    ap.add_argument("--mode", default="faithful")
    ap.add_argument("--start-ms", type=float, default=None)
    ap.add_argument("--end-ms", type=float, default=None, help="e.g. render just the first 30s: --end-ms 30000")
    ap.add_argument("--player-dir", default=None)
    ap.add_argument("--no-preview", action="store_true", help="skip the silent_preview.mp4 convenience encode")
    ap.add_argument("--x264-crf", type=int, default=None, help="override libx264 CRF for the silent preview encode (default: ffmpeg's own default)")
    ap.add_argument("--x264-preset", default=None, help="libx264 preset for the silent preview encode (e.g. veryfast/medium/slow)")
    ap.add_argument("--browser-channel", default=None, metavar="NAME",
                     help="drive an already-installed browser instead of downloading Playwright's bundled "
                          "Chromium, e.g. --browser-channel chrome (or msedge). Requires `npm install` in "
                          "render/ still, just skips `npx playwright install chromium`.")
    ap.add_argument("-v", "--verbose", action="store_true", help="log detailed HTTP + Chromium capture diagnostics")
    args = ap.parse_args()

    manifest = run_capture(
        args.scene_json, args.assets_json, args.out_dir, fps=args.fps, mode=args.mode,
        start_ms=args.start_ms, end_ms=args.end_ms, player_dir=args.player_dir,
        make_preview=not args.no_preview, browser_channel=args.browser_channel,
        verbose=args.verbose, x264_crf=args.x264_crf, x264_preset=args.x264_preset,
    )
    print(json.dumps(manifest, indent=2))
