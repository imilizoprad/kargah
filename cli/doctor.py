"""`connect2mp4.py doctor` - checks every external tool the pipeline needs
and reports exactly what's missing and how to fix it, before you're 40
minutes into a render and it fails on step 4.
"""
import json
import os
import shutil
import subprocess
import time

from . import ui

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run(cmd, timeout=15):
    ui.vcmd(cmd, category="doctor")
    t0 = time.monotonic()
    try:
        # encoding="utf-8"/errors="replace" matter a lot on Windows: Python's
        # subprocess text mode otherwise decodes with the system's legacy
        # console codepage (e.g. cp1252), and a tool (node/npm especially)
        # printing a byte sequence that isn't valid in that codepage crashes
        # the internal reader thread with an uncaught UnicodeDecodeError -
        # which doesn't raise here, it just leaves stdout/stderr as None.
        # Hit for real on a Windows machine the very first time this ran.
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        combined = ((r.stdout or "") + (r.stderr or "")).strip()
        ui.vlog(f"exit={r.returncode} in {elapsed_ms:.1f}ms", category="doctor")
        if ui.is_verbose() and combined:
            for line in combined.splitlines()[:6]:
                ui.vlog(f"  | {line}", category="doctor")
        return r.returncode == 0, combined
    except Exception as e:  # noqa: BLE001 - a dependency-check helper must never itself crash the CLI
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        ui.vlog(f"exception after {elapsed_ms:.1f}ms: {e}", category="doctor")
        return False, str(e)


def check_ffmpeg():
    path = shutil.which("ffmpeg")
    ui.vlog(f"which('ffmpeg') -> {path!r}", category="doctor")
    if not path:
        return False, "not found", "Install ffmpeg (e.g. `apt install ffmpeg` / `brew install ffmpeg` / `winget install Gyan.FFmpeg`)."
    ok, out = _run(["ffmpeg", "-version"])
    version = out.splitlines()[0] if out else "ffmpeg"
    if ui.is_verbose():
        version = f"{version} [{path}]"
    return True, version, None


def check_ffprobe():
    path = shutil.which("ffprobe")
    ui.vlog(f"which('ffprobe') -> {path!r}", category="doctor")
    if not path:
        return False, "not found", "Comes with ffmpeg - reinstall ffmpeg."
    ok, out = _run(["ffprobe", "-version"])
    first = out.splitlines()[0] if out else "available"
    detail = f"{first} [{path}]" if ui.is_verbose() else "available"
    return True, detail, None


def check_poppler():
    found = {t: shutil.which(t) for t in ("pdftoppm", "pdfinfo")}
    for tool, path in found.items():
        ui.vlog(f"which({tool!r}) -> {path!r}", category="doctor")
    missing = [t for t, p in found.items() if not p]
    if missing:
        return False, f"missing: {', '.join(missing)}", \
            "Install poppler-utils (e.g. `apt install poppler-utils` / `brew install poppler`)."
    if ui.is_verbose():
        _, out = _run(["pdftoppm", "-v"])
        ver = out.splitlines()[0] if out else "available"
        return True, f"{ver} [{found['pdftoppm']}]", None
    return True, "available", None


def check_libreoffice():
    path = shutil.which("soffice")
    ui.vlog(f"which('soffice') -> {path!r}", category="doctor")
    if not path:
        return False, "not found (optional)", \
            "Only needed if you ever pass a .pptx --source to assets.py. Install libreoffice-impress if so."
    if ui.is_verbose():
        _, out = _run(["soffice", "--version"])
        ver = out.splitlines()[0] if out else "available"
        return True, f"{ver} [{path}] (needed only for .pptx sources)", None
    return True, "available (needed only for .pptx sources)", None


def check_node():
    path = shutil.which("node")
    ui.vlog(f"which('node') -> {path!r}", category="doctor")
    if not path:
        return False, "not found", "Install Node.js (e.g. from nodejs.org, or `apt install nodejs`)."
    ok, out = _run(["node", "--version"])
    ver = out.strip()
    return True, f"{ver} [{path}]" if ui.is_verbose() else ver, None


def check_playwright():
    node_modules = os.path.join(REPO_ROOT, "render", "node_modules", "playwright")
    pkg_json = os.path.join(node_modules, "package.json")
    ui.vlog(f"checking Playwright directory: {node_modules}", category="doctor")
    if not os.path.isdir(node_modules):
        return False, "not installed", f"Run: cd {os.path.join(REPO_ROOT, 'render')} && npm install"
    ver = None
    if os.path.isfile(pkg_json):
        try:
            ver = json.load(open(pkg_json, encoding="utf-8")).get("version")
        except Exception:  # noqa: BLE001
            ver = None
    if ui.is_verbose() and ver:
        return True, f"installed (v{ver} at {node_modules})", None
    return True, f"installed (v{ver})" if ver else "installed", None


def _try_launch(node_modules, channel=None):
    opts = f"{{channel: {channel!r}}}" if channel else "{}"
    script = (
        f"const {{ chromium }} = require({node_modules!r});"
        f"(async () => {{ const b = await chromium.launch({opts}); const v = b.version(); await b.close(); console.log('ok:' + v); }})()"
        ".catch(e => { console.error(e.message); process.exit(1); });"
    )
    return _run(["node", "-e", script], timeout=30)


# Channel names Playwright recognizes for browsers *you* already have
# installed, rather than its own bundled download - see
# https://playwright.dev/docs/browsers#chromium-headless-shell and
# 'browser channels'. Checked in roughly most-to-least likely-on-Windows order.
_SYSTEM_CHANNELS = ["chrome", "msedge", "chrome-beta", "msedge-beta"]


def check_chromium_launches():
    """Three-tier check: Playwright's bundled Chromium first (the default,
    no extra flags needed); if that's not installed, try launching via a
    system browser channel instead (chrome/msedge, already on most Windows
    machines) and - if one works - tell the user they can skip the ~120MB
    Chromium download entirely with --browser-channel."""
    node_modules = os.path.join(REPO_ROOT, "render", "node_modules", "playwright")
    if not os.path.isdir(node_modules):
        return False, "skipped (Playwright not installed)", None

    ui.vlog("probing Playwright bundled Chromium...", category="doctor")
    ok, out = _try_launch(node_modules)
    bundled_ver = out.split("ok:", 1)[1].splitlines()[0].strip() if (ok and "ok:" in out) else None
    if ok and not ui.is_verbose():
        return True, "bundled Chromium launches successfully", None

    working_channels = []
    for channel in _SYSTEM_CHANNELS:
        ui.vlog(f"probing system browser channel {channel!r}...", category="doctor")
        ch_ok, ch_out = _try_launch(node_modules, channel)
        if ch_ok:
            ch_ver = ch_out.split("ok:", 1)[1].splitlines()[0].strip() if "ok:" in ch_out else ""
            working_channels.append((channel, ch_ver))
            if not ok and not ui.is_verbose():
                break

    if ok:
        extra = f"; system channels available: {', '.join(c for c, _ in working_channels)}" if working_channels else ""
        ver_str = f" (Chromium {bundled_ver})" if bundled_ver else ""
        return True, f"bundled Chromium launches successfully{ver_str}{extra}", None

    if working_channels:
        channel, ch_ver = working_channels[0]
        extra = f" (also working: {', '.join(c for c, _ in working_channels[1:])})" if len(working_channels) > 1 else ""
        return True, (
            f"bundled Chromium not installed, but your system's '{channel}' works - "
            f"pass --browser-channel {channel} to connect2mp4.py render to use it "
            f"and skip the Chromium download entirely{extra}"
        ), None

    return False, out.splitlines()[-1] if out else "failed to launch", (
        f"Either run: cd {os.path.join(REPO_ROOT, 'render')} && npx playwright install --with-deps chromium\n"
        f"    or, if you already have Chrome/Edge installed, just pass --browser-channel chrome "
        f"(or msedge) to connect2mp4.py render - no download needed, but it has to actually be "
        f"installed and launchable for that to work, which doesn't seem to be the case here either."
    )


CHECKS = [
    ("ffmpeg", check_ffmpeg, True),
    ("ffprobe", check_ffprobe, True),
    ("poppler-utils (pdftoppm/pdfinfo)", check_poppler, True),
    ("libreoffice (soffice)", check_libreoffice, False),
    ("node", check_node, True),
    ("Playwright (npm package)", check_playwright, True),
    ("Chromium / a system browser (via Playwright)", check_chromium_launches, True),
]


def quick_health_summary():
    """Instant (<5ms) binary presence snapshot for the interactive CLI header
    without spawning subprocesses or launching a headless browser."""
    node_modules = os.path.join(REPO_ROOT, "render", "node_modules", "playwright")
    return {
        "ffmpeg": bool(shutil.which("ffmpeg") and shutil.which("ffprobe")),
        "poppler": bool(shutil.which("pdftoppm") and shutil.which("pdfinfo")),
        "node": bool(shutil.which("node")),
        "playwright": os.path.isdir(node_modules),
        "libreoffice": bool(shutil.which("soffice")),
    }


def run_doctor(verbose=None):
    if verbose is not None:
        ui.set_verbose(verbose)
    ui.banner("connect2mp4 doctor")
    ui.print_env_diagnostics(REPO_ROOT)
    print()
    all_required_ok = True
    for name, check_fn, required in CHECKS:
        passed, detail, fix = check_fn()
        if passed:
            ui.ok(f"{name}: {detail}")
        elif required:
            ui.error(f"{name}: {detail}")
            if fix:
                ui.info(fix)
            all_required_ok = False
        else:
            ui.warn(f"{name}: {detail}")
            if fix:
                ui.info(fix)

    print()
    if all_required_ok:
        ui.ok("Everything required is in place - ready to run `connect2mp4.py play` or `connect2mp4.py render`.")
    else:
        ui.error("Some required tools are missing - fix the items above before playing/rendering.")
    return all_required_ok
