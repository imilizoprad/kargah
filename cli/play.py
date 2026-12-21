"""`connect2mp4.py play` - play an Adobe Connect recording directly in your
web browser with live synchronized audio, webcam/screenshare video, vector
whiteboard annotations, chat, slide index, and 0.5x-3x playback speed -
without waiting to render frames into an MP4.

Accepts ANY of:
  1. A raw Adobe Connect `.zip` archive (`connect2mp4.py play recording.zip`)
  2. An already-extracted archive folder (`connect2mp4.py play extracted/`)
  3. A pre-built `scene.json` (`connect2mp4.py play scene.json [--assets assets.json]`)

Reuses the exact same per-stage cache (`StageCache`) as `connect2mp4.py render`,
so re-opening a previously played/rendered archive launches in a fraction of a
second with zero re-parsing or re-transcoding.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import webbrowser

from . import render as render_cli
from . import ui

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(REPO_ROOT, "render") not in sys.path:
    sys.path.insert(0, os.path.join(REPO_ROOT, "render"))
if os.path.join(REPO_ROOT, "lib") not in sys.path:
    sys.path.insert(0, os.path.join(REPO_ROOT, "lib"))

import net as net_mod  # noqa: E402


def default_work_dir_for(target_path):
    """Pick a deterministic work dir next to `target_path`, preferring an
    already-populated `.work` directory if `render` already created one."""
    abs_target = os.path.abspath(target_path.rstrip("/\\"))
    stem, _ = os.path.splitext(abs_target)
    candidates = [
        abs_target + ".work",
        stem + ".mp4.work",
        stem + ".work",
    ]
    for cand in candidates:
        if os.path.isfile(os.path.join(cand, ".stage_fingerprints.json")):
            ui.vlog(f"reusing existing stage cache directory '{cand}'", category="cache")
            return cand
    return abs_target + ".work"


def _is_scene_json_file(path):
    if not os.path.isfile(path) or not path.lower().endswith(".json"):
        return False
    try:
        data = json.load(open(path, encoding="utf-8"))
        return isinstance(data, dict) and "pods" in data and "events" in data and "room" in data
    except Exception:  # noqa: BLE001
        return False


def _discover_companion_assets(scene_path):
    base_dir = os.path.dirname(os.path.abspath(scene_path))
    for cand in (
        os.path.join(base_dir, "assets", "assets.json"),
        os.path.join(base_dir, "assets.json"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


def open_in_browser(url, browser_channel=None):
    """Best-effort launch of the user's preferred or system default browser
    across Windows, macOS, and Linux. Never raises if headless."""
    if browser_channel:
        ch = browser_channel.strip().lower()
        ui.vlog(f"attempting browser launch via channel={ch!r}: {url}", category="browser")
        try:
            if os.name == "nt":
                win_names = {
                    "chrome": "chrome",
                    "msedge": "msedge",
                    "edge": "msedge",
                    "firefox": "firefox",
                    "brave": "brave",
                }
                exe = win_names.get(ch, ch)
                subprocess.Popen(
                    ["cmd", "/c", "start", "", exe, url],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                return True, f"requested Windows '{exe}'"
            if sys.platform == "darwin":
                mac_apps = {
                    "chrome": "Google Chrome",
                    "msedge": "Microsoft Edge",
                    "edge": "Microsoft Edge",
                    "firefox": "Firefox",
                    "safari": "Safari",
                    "brave": "Brave Browser",
                }
                app = mac_apps.get(ch, browser_channel)
                r = subprocess.run(["open", "-a", app, url], capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=10)
                if r.returncode == 0:
                    return True, f"opened '{app}'"
            else:
                linux_bins = {
                    "chrome": ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"],
                    "chromium": ["chromium", "chromium-browser"],
                    "msedge": ["microsoft-edge", "microsoft-edge-stable"],
                    "edge": ["microsoft-edge", "microsoft-edge-stable"],
                    "firefox": ["firefox"],
                }
                for cand in linux_bins.get(ch, [ch]):
                    found = shutil.which(cand)
                    if found:
                        subprocess.Popen([found, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        return True, f"launched {found}"
        except Exception as e:  # noqa: BLE001
            ui.vlog(f"channel launch fallback ({e}), trying system default webbrowser", category="browser")

    try:
        opened = webbrowser.open(url, new=2)
        if opened:
            return True, "opened default system browser"
        return False, "no GUI browser detected automatically - open the URL above directly"
    except Exception as e:  # noqa: BLE001
        return False, f"could not auto-open browser ({e}) - open the URL above directly"


def build_player_url(base_url, scene_json_path, assets_json_path=None, *,
                      mode="studio", start_ms=None, speed=None, autoplay=False, title=None):
    params = {
        "scene": f"/scene/{os.path.basename(scene_json_path)}",
        "mode": mode,
    }
    if assets_json_path:
        params["assets"] = f"/assets/{os.path.basename(assets_json_path)}"
    if start_ms is not None and start_ms > 0:
        params["t"] = str(int(round(start_ms)))
    if speed is not None and float(speed) != 1.0:
        params["speed"] = str(speed)
    if autoplay:
        params["autoplay"] = "1"
    if title:
        params["title"] = title
    query = urllib.parse.urlencode(params)
    return f"/player/index.html?{query}", f"{base_url}/player/index.html?{query}"


def run_play(target_path, *, assets_path=None, work_dir=None, host="127.0.0.1", port=0,
              mode="studio", start_ms=None, speed=1.0, autoplay=True,
              open_browser=True, browser_channel=None, sources=None,
              document_policy="placeholder", base_url=None, keep_work=True,
              force=False, player_dir=None, verbose=None, serve_seconds=None,
              on_server_ready=None, sources_dirs=None, cookie=None, insecure=False,
              audio_bitrate=64):
    import capture as capture_mod

    if verbose is not None:
        ui.set_verbose(verbose)

    target_path = ui.clean_user_path(target_path)

    # URL target: download the recording zip once, reuse on re-runs (ported
    # from the sibling project's net layer).
    if net_mod.is_url(target_path):
        url_work = os.path.abspath(work_dir) if work_dir else os.path.join(
            REPO_ROOT, "connect_out")
        os.makedirs(url_work, exist_ok=True)
        target_path = net_mod.obtain_zip(
            target_path, url_work, cookie=cookie, insecure=insecure,
            on_log=lambda m: ui.info(m),
            on_progress=lambda done, total: print(
                f"\r  {done/1e6:8.1f} MB" + (f" / {total/1e6:.1f} MB" if total else ""),
                end="", flush=True) or (print() if total and done >= total else None),
        )

    if not os.path.exists(target_path):
        raise FileNotFoundError(f"'{target_path}' does not exist")

    player_dir = os.path.abspath(player_dir or os.path.join(REPO_ROOT, "render", "player"))
    sources = sources or {}

    ui.banner("connect2mp4 play", "Direct browser playback - zero frame-encoding wait")
    ui.print_env_diagnostics(REPO_ROOT)

    created_work_dir = None
    warnings = []

    if _is_scene_json_file(target_path):
        scene_json = os.path.abspath(target_path)
        assets_json = os.path.abspath(assets_path) if assets_path else _discover_companion_assets(scene_json)
        scene = json.load(open(scene_json, encoding="utf-8"))
        manifest = json.load(open(assets_json, encoding="utf-8")) if (assets_json and os.path.isfile(assets_json)) else None
        session_title = os.path.basename(os.path.dirname(scene_json)) or os.path.basename(scene_json)
        ui.kv_table([
            ("scene", scene_json),
            ("assets", assets_json or "(none - visual timeline only)"),
            ("mode", mode),
            ("bind", f"{host}:{port or 'auto'}"),
            ("verbose", "enabled" if ui.is_verbose() else "off"),
        ])
    else:
        resolved_work = os.path.abspath(work_dir or default_work_dir_for(target_path))
        created_work_dir = resolved_work
        session_title = os.path.basename(os.path.abspath(target_path.rstrip("/\\")))
        ui.kv_table([
            ("archive", target_path),
            ("work dir", resolved_work),
            ("mode", mode),
            ("bind", f"{host}:{port or 'auto'}"),
            ("verbose", "enabled" if ui.is_verbose() else "off"),
        ])
        prep = render_cli.prepare_session_stages(
            target_path, resolved_work, total_steps=5, sources=sources,
            document_policy=document_policy, base_url=base_url, force=force,
            include_assets=True, sources_dirs=sources_dirs,
            cookie=cookie, insecure=insecure, audio_bitrate=audio_bitrate,
        )
        scene = prep["scene"]
        manifest = prep["manifest"]
        scene_json = prep["scene_path"]
        assets_json = prep["assets_json_path"]
        warnings = prep["warnings"]

        ui.step(5, 5, "Starting live HTTP range server & player")

    roots = {
        "player": player_dir,
        "scene": os.path.dirname(scene_json),
    }
    if assets_json and os.path.isfile(assets_json):
        roots["assets"] = os.path.dirname(assets_json)

    # In-player Export Center: mount /api/export/* so the viewer's Export
    # button can render MP4/MKV/FLV/WebM/M4A/MP3/GIF from THIS session with
    # live progress. Optional by construction - if anything here fails the
    # player still plays (it then falls back to copy-able CLI commands).
    export_api = None
    try:
        from .export_api import ExportApi, ExportJobManager
        duration_ms = None
        try:
            duration_ms = int(round(float((scene.get("meta") or {}).get("duration_sec") or 0) * 1000)) or None
        except Exception:  # noqa: BLE001
            pass
        manager = ExportJobManager(
            target_path, scene_json, assets_json,
            work_dir=os.path.dirname(scene_json) if _is_scene_json_file(target_path) else (created_work_dir or os.path.dirname(scene_json)),
            duration_ms=duration_ms,
            on_log=ui.make_stage_logger("export"),
        )
        export_api = ExportApi(manager)
        ui.vlog("export API mounted at /api/export/* (in-player Export Center enabled)", category="export")
    except Exception as e:  # noqa: BLE001
        ui.vlog(f"export API unavailable ({e}) - player falls back to CLI command copy", category="export")

    # First construct relative target path so `/` itself redirects right into the session!
    rel_target, _ = build_player_url(
        "", scene_json, assets_json,
        mode=mode, start_ms=start_ms, speed=speed, autoplay=autoplay, title=session_title,
    )

    httpd, server_base = capture_mod.serve_roots(
        roots,
        host=host,
        port=port,
        default_redirect=rel_target,
        on_log=ui.make_stage_logger("http"),
        api=export_api,
    )
    full_url = f"{server_base}{rel_target}"
    short_url = f"{server_base}/"

    n_audio_segs = (
        sum(len(t["segments"]) for k in ("audio", "video") for t in manifest["tracks"].get(k, []))
        if manifest else 0
    )
    duration_hms = scene.get("meta", {}).get("duration_hms", "?")
    n_people = len(scene.get("people", {}))
    n_docs = len(scene.get("documents", {}))

    print()
    ui.box_panel(
        "Live Session Server Running",
        [
            f"{ui.c('Player URL:', 'bold')}   {ui.c(short_url, 'green', 'bold')}",
            f"{ui.c('Deep Link:', 'dim')}    {ui.c(full_url, 'dim')}",
            f"{ui.c('Session:', 'dim')}      {duration_hms}  ·  {n_people} attendees  ·  {n_docs} doc(s)  ·  {n_audio_segs} audio segment(s)",
            f"{ui.c('Shortcuts:', 'dim')}    Space Play/Pause · ←/→ ±5s · [/] Speed · C Chapters/Chat · F Fullscreen",
            f"{ui.c('Export:', 'dim')}       {ui.c('in-player Export button (E) renders MP4/MKV/FLV/WebM/M4A/MP3/GIF', 'dim') if export_api else 'use connect2mp4.py render (in-player export API not mounted)'}",
        ],
        accent="green",
    )

    if warnings:
        for w in warnings:
            ui.warn(w)

    if open_browser:
        launched, note = open_in_browser(short_url, browser_channel=browser_channel)
        if launched:
            ui.ok(f"Browser: {note}")
        else:
            ui.info(note)
    else:
        ui.info("Browser auto-open disabled (--no-open) - open the Player URL above in your browser.")

    if on_server_ready is not None:
        on_server_ready({"base_url": server_base, "short_url": short_url, "full_url": full_url})

    ui.info("Press Ctrl+C to stop the player server.")

    try:
        if serve_seconds is not None:
            deadline = time.monotonic() + float(serve_seconds)
            while time.monotonic() < deadline:
                time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))
        else:
            while True:
                time.sleep(0.5)
    except KeyboardInterrupt:
        print()
        ui.info("Shutting down live player server...")
    finally:
        httpd.shutdown()
        httpd.server_close()
        if created_work_dir and not keep_work:
            ui.vlog(f"removing work_dir '{created_work_dir}' (--clean-work)", category="cleanup")
            shutil.rmtree(created_work_dir, ignore_errors=True)
        ui.ok("Player server stopped cleanly.")

    return {"url": full_url, "short_url": short_url, "scene_json": scene_json, "assets_json": assets_json,
            "export_api": export_api is not None}
