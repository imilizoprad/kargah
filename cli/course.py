"""`connect2mp4.py course` - batch-build a shareable, offline Course Pack.

Point it at a folder of Adobe Connect archives (or a single archive, or
pre-built scene.json folders) and it produces ONE folder that a student can
double-click:

    <output>/
      library.html          the course shelf - episode cards, posters, watch
                            progress, "continue" button (open this!)
      manifest.json         course + episode metadata (also baked inline)
      fonts/                Vazirmatn (shared by the shelf)
      sessions/01..NN/      fully self-contained players (player + scene +
                            assets + poster), each playable standalone
      start-course.bat/.sh  optional local-server launcher (fixed origin)
      README.txt            bilingual quick usage

Design decisions that make the pack work from file:// with ZERO server:
  - data files get a JSONP twin (`scene.json` -> `scene.js` setting
    `window.C2MP4_DATA.scene`); the player tries fetch() first (HTTP flows
    unchanged) and falls back to the script tag (fetch is blocked on file://)
  - each session's index.html is a copy of the player page with a small
    `window.__C2MP4_BOOT__` payload injected before player.js; it carries the
    scene/assets paths, title, and the course episode map for next/prev
  - watch progress is saved by the player to
    `c2mp4.course:progress:<courseId>:<NN>` and read back by the shelf, so
    progress + v11 prefs survive across episodes (same folder => same origin)

Persian-digit filenames like
    دانش_خانواده_و_جمعيت-s۱۴۰۵۱-۲۷۰۱۳۹۸۸۱-۱_۰.zip
are parsed into a course title + ordered parts; the original files are never
touched. Unreadable archives (e.g. one part of a split download) are reported
and skipped, never silently dropped.
"""
import hashlib
import json
import os
import re
import shutil
import time
import zipfile

from . import ui
from . import course_shelf

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLAYER_DIR = os.path.join(REPO_ROOT, "render", "player")

# Persian + Arabic-Indic digits -> ASCII (some archives mix both)
_DIGIT_MAP = {}
for _i, _ch in enumerate("۰۱۲۳۴۵۶۷۸۹"):
    _DIGIT_MAP[_ch] = str(_i)
for _i, _ch in enumerate("٠١٢٣٤٥٦٧٨٩"):
    _DIGIT_MAP[_ch] = str(_i)
_DIGIT_TABLE = str.maketrans(_DIGIT_MAP)

ARCHIVE_MARKERS = ("mainstream.flv", "mainstream.xml", "transcriptstream.flv", "ftchat0.flv")

# classic <script> (v12+ player pages) and legacy module tag (older copies)
_SCRIPT_PATTERNS = [
    re.compile(r'<script\s+src="player\.js"\s*>\s*</script>'),
    re.compile(r'<script\s+type="module"\s+src="player\.js"\s*>\s*</script>'),
]


def normalize_digits(s):
    return str(s or "").translate(_DIGIT_TABLE)


def to_persian_digits(s):
    return str(s if s is not None else "").translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def parse_session_name(path):
    """Extract (title, series_id, part) from an archive filename.

    Recognizes the common Adobe-Connect-download shape
        <course_name_underscored>-s<sid>-<code>-<n>_<part>.zip
    and reasonable fallbacks; anything unparseable keeps the full stem as the
    title and yields part=None (ordering then falls back to natural sort).
    """
    stem = os.path.splitext(os.path.basename(path))[0]
    norm = normalize_digits(stem)

    m = re.match(r"^(?P<rest>.+?)-s(?P<sid>\d+)-(?P<num>\d+)-(?P<cls>\d+)(?:_(?P<part>\d+))?$", norm)
    if m:
        title = m.group("rest").replace("_", " ").strip()
        title = re.sub(r"\s+", " ", title)
        series = f"s{m.group('sid')}-{m.group('num')}-{m.group('cls')}"
        part = int(m.group("part")) if m.group("part") is not None else None
        return {"title": title or stem, "series_id": series, "part": part, "parsed": True, "stem": stem}

    m = re.match(r"^(?P<rest>.+)_(?P<part>\d+)$", norm)
    if m:
        title = re.sub(r"\s+", " ", m.group("rest").replace("_", " ").strip()) or stem
        return {"title": title, "series_id": None, "part": int(m.group("part")), "parsed": True, "stem": stem}

    title = re.sub(r"\s+", " ", norm.replace("_", " ").strip()) or stem
    return {"title": title, "series_id": None, "part": None, "parsed": False, "stem": stem}


def _member_markers(names):
    for n in names:
        base = os.path.basename(n.rstrip("/"))
        if base in ARCHIVE_MARKERS:
            return True
    return False


def validate_source(path):
    """(ok, detail) - unreadable/split archives must never become episodes."""
    if os.path.isdir(path):
        if os.path.isfile(os.path.join(path, "scene.json")):
            return True, "scene.json folder"
        if _member_markers(os.listdir(path)):
            return True, "extracted archive folder"
        return False, "folder has no Adobe Connect markers (mainstream.flv / mainstream.xml / ...)"

    if os.path.isfile(path) and path.lower().endswith(".json"):
        try:
            data = json.load(open(path, encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            return False, f"unreadable JSON ({e})"
        if isinstance(data, dict) and "pods" in data and "events" in data and "room" in data:
            return True, "scene.json"
        return False, "JSON is not a connect2mp4 scene.json"

    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
    except zipfile.BadZipFile:
        return False, ("not a readable zip - if this is one part of a split/multi-part "
                       "download, join the parts first (e.g. .z01/.z02 or .part1.rar)")
    except Exception as e:  # noqa: BLE001
        return False, f"cannot open zip ({e})"

    if _member_markers(names):
        return True, "Adobe Connect archive"
    return False, "zip does not look like an Adobe Connect archive (no mainstream/ftchat markers)"


def discover_course_inputs(source):
    """A folder (of zips / extracted archives) or a single target -> ordered list.

    Skips work/cache directories (`<archive>.work` holds an extracted COPY of
    the archive - discovering it made any second `course` run on the same
    folder grow phantom duplicate episodes)."""
    if os.path.isdir(source) and not os.path.isfile(os.path.join(source, "scene.json")):
        entries = []
        for name in sorted(os.listdir(source)):
            if name.startswith(".") or name.endswith(".work") or name == "__pycache__":
                continue
            full = os.path.join(source, name)
            if os.path.isfile(full) and name.lower().endswith(".zip"):
                entries.append(full)
            elif os.path.isdir(full) and (
                _member_markers(os.listdir(full))
                or os.path.isfile(os.path.join(full, "scene.json"))
            ):
                entries.append(full)
        def _nat(s):
            return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]
        entries.sort(key=_nat)
        return entries
    return [source]


def _companion_assets(scene_json_path):
    base_dir = os.path.dirname(os.path.abspath(scene_json_path))
    for cand in (os.path.join(base_dir, "assets", "assets.json"),
                 os.path.join(base_dir, "assets.json")):
        if os.path.isfile(cand):
            return cand
    return None


def _course_id(title):
    return "c2c" + hashlib.sha1(normalize_digits(title).encode("utf-8")).hexdigest()[:8]


def _pick_poster(assets_dir, session_dir):
    """Best-effort slide raster -> <session>/poster.png. Returns 'poster.png' or None."""
    candidates = []
    docs_dir = os.path.join(assets_dir, "docs")
    if os.path.isdir(docs_dir):
        def ctid_key(d):
            m = re.search(r"(\d+)$", d)
            return int(m.group(1)) if m else 10**9
        for d in sorted(os.listdir(docs_dir), key=ctid_key):
            dpath = os.path.join(docs_dir, d)
            if not os.path.isdir(dpath):
                continue
            pages = sorted(
                (f for f in os.listdir(dpath) if re.match(r"page-?\d+\.png$", f.lower())),
                key=lambda f: int(re.search(r"(\d+)", f).group(1)),
            )
            if pages:
                candidates.append(os.path.join(dpath, pages[0]))
                break
    if not candidates:
        for root, _dirs, files in os.walk(assets_dir):
            for f in sorted(files):
                if re.match(r"(page|placeholder)-?\d*\.png$", f.lower()):
                    candidates.append(os.path.join(root, f))
            if candidates:
                break
    if not candidates:
        return None
    try:
        shutil.copyfile(candidates[0], os.path.join(session_dir, "poster.png"))
        return "poster.png"
    except OSError:
        return None


def _self_copy_ignore(out_dir):
    """shutil.copytree ignore for the in-place pack edge case (a course source
    folder that IS the output too, e.g. `shelf --build` on a scene.json folder).
    Without it, copytree(out_dir -> out_dir/sessions/NN/assets) would recurse
    into the half-built pack and drag its own artifacts along."""
    blocked = {"sessions", "fonts", "manifest.json", "manifest.js", "library.html",
               "index.html", "start-course.bat", "start-course.sh", "README.txt",
               "courses.json", "scene.js", "poster.png"}

    def _ignore(directory, entries):
        if os.path.abspath(directory) == os.path.abspath(out_dir):
            return [e for e in entries if e in blocked]
        return []
    return _ignore


def _copy_player(session_dir):
    """Copy the player chrome (html/js/css/modes/fonts) into the session."""
    for name in ("player.js", "player.css"):
        shutil.copyfile(os.path.join(PLAYER_DIR, name), os.path.join(session_dir, name))
    for sub in ("modes", "fonts"):
        src, dst = os.path.join(PLAYER_DIR, sub), os.path.join(session_dir, sub)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)


def _patch_session_index(session_dir, boot_obj):
    """index.html for a pack session: classic player.js + __C2MP4_BOOT__ first."""
    with open(os.path.join(PLAYER_DIR, "index.html"), encoding="utf-8") as f:
        html = f.read()
    boot = "<script>\n" + f"window.__C2MP4_BOOT__ = {course_shelf.script_safe_json(boot_obj)};\n" + "</script>"
    script_tag = '<script src="player.js"></script>'
    patched = html.replace('<script type="module" src="player.js"></script>', boot + "\n  " + script_tag)
    if patched == html:
        patched = html.replace(script_tag, boot + "\n  " + script_tag)
    if boot not in patched:
        ui.warn("player index.html shape changed upstream - boot payload appended before </body> instead")
        patched = html.replace("</body>", boot + "\n" + script_tag + "\n</body>")
    with open(os.path.join(session_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(patched)


def _write_jsonp(json_path, key, out_path):
    """Twin of a .json file loadable via <script> on file:// origins."""
    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("window.C2MP4_DATA = window.C2MP4_DATA || {};\n")
        f.write(f"window.C2MP4_DATA[{json.dumps(key)}] = " + course_shelf.script_safe_json(data) + ";\n")


def _write_launchers(out_dir):
    bat = "\n".join([
        "@echo off", 'cd /d "%~dp0"',
        "echo Serving the course at http://127.0.0.1:8140/  (Ctrl+C to stop)",
        'start "" "http://127.0.0.1:8140/library.html"',
        "python -m http.server 8140 --bind 127.0.0.1", "",
    ])
    with open(os.path.join(out_dir, "start-course.bat"), "w", encoding="utf-8") as f:
        f.write(bat)
    sh = "\n".join([
        "#!/bin/sh", 'cd "$(dirname "$0")"',
        'echo "Serving the course at http://127.0.0.1:8140/  (Ctrl+C to stop)"',
        '( sleep 1; xdg-open http://127.0.0.1:8140/library.html '
        '|| open http://127.0.0.1:8140/library.html ) >/dev/null 2>&1 &',
        "python3 -m http.server 8140 --bind 127.0.0.1", "",
    ])
    with open(os.path.join(out_dir, "start-course.sh"), "w", encoding="utf-8") as f:
        f.write(sh)
    try:
        os.chmod(os.path.join(out_dir, "start-course.sh"), 0o755)
    except OSError:
        pass


_README = """Course Pack — connect2mp4
=========================

فارسی:
  کتابخانه را باز کنید:  library.html  (روی فایل دوبار کلیک کنید)
  - همه قسمت‌های دوره آنجاست؛ پیشرفت تماشا و تنظیمات پخش‌کننده ذخیره می‌شود.
  - اگر مرورگر شما چیزی را محدود کرد، start-course.bat را اجرا کنید
    (یک سرور محلی کوچک روی http://127.0.0.1:8140 بالا می‌آورد؛ پایتون لازم است).

English:
  Open library.html (double-click). Every episode lives there; watch progress
  and player settings persist automatically. If your browser restricts local
  files, run start-course.bat / start-course.sh (tiny local server; needs Python).

Episodes: sessions/01..NN each contain a full standalone player - you can copy
any single session folder out of the pack and it will still play by itself.
"""


def play_is_scene(path):
    try:
        data = json.load(open(path, encoding="utf-8"))
        return isinstance(data, dict) and "pods" in data and "events" in data and "room" in data
    except Exception:  # noqa: BLE001
        return False


def _resolve_scene_source(source):
    """A scene.json file, or a directory containing one -> its path, else None."""
    if os.path.isdir(source):
        cand = os.path.join(source, "scene.json")
        return cand if (os.path.isfile(cand) and play_is_scene(cand)) else None
    if os.path.isfile(source) and source.lower().endswith(".json") and play_is_scene(source):
        return os.path.abspath(source)
    return None


def _prepare_episode_media(source, work_dir, *, force, on_stage=None, audio_bitrate=64):
    """-> (scene, scene_path, assets_dir, warnings) using the shared StageCache.

    Pre-built scene sources (a scene.json file or a folder containing one) skip
    the parse/scene/assets stages entirely - their media ships as-is."""
    from . import render as render_cli

    scene_json = _resolve_scene_source(source)
    if scene_json:
        scene = json.load(open(scene_json, encoding="utf-8"))
        assets_json = _companion_assets(scene_json)
        assets_dir = os.path.dirname(os.path.abspath(assets_json)) if assets_json else None
        return scene, os.path.abspath(scene_json), assets_dir, []

    prep = render_cli.prepare_session_stages(
        source, work_dir, total_steps=3, include_assets=True, force=force,
        on_stage=on_stage, audio_bitrate=audio_bitrate,
    )
    return prep["scene"], prep["scene_path"], prep["assets_dir"], prep["warnings"]


def _emit(on_event, etype, **data):
    """Fire a structured progress event (consumed by the `gui` workshop's
    production line). Never lets a broken sink fail a CLI build."""
    if not on_event:
        return
    try:
        on_event({"type": etype, **data})
    except Exception:  # noqa: BLE001
        pass


def run_course(source, output=None, *, title=None, open_browser=True, force=False,
               browser_channel=None, verbose=None, on_event=None, order=None,
               cancel_check=None, audio_bitrate=64):
    """Build the Course Pack. Returns a summary dict.

    Optional integration hooks (all default None -> CLI behavior unchanged):
      on_event(event)    structured progress events for the `gui` workshop:
                         course_start / episode_start / episode_stage /
                         episode_pack / episode_done / episode_fail / course_done
      order              explicit list of episode source paths (the `gui`
                         wizard's manual ordering); must cover the same sources
      cancel_check()     polled before each episode - True stops the loop and
                         the pack is finished with the episodes built so far
      audio_bitrate      AAC kbps for audio-only segments (v15, default 64)
    """
    from . import play as play_cli

    if verbose is not None:
        ui.set_verbose(verbose)

    source = ui.clean_user_path(source)
    if not os.path.exists(source):
        raise FileNotFoundError(f"'{source}' does not exist")

    sources = discover_course_inputs(source)
    if not sources:
        raise FileNotFoundError(f"no .zip archives or extracted archives found in '{source}'")

    ui.banner("connect2mp4 course", "Batch-build a shareable Course Pack (shelf + self-contained episodes)")
    ui.print_env_diagnostics(REPO_ROOT)

    # ---- validate every input BEFORE building anything ----
    ui.step(1, 4, "Validating sources")
    valid, rejected = [], []
    for path in sources:
        ok, detail = validate_source(path)
        name = os.path.basename(path.rstrip("/\\"))
        if ok:
            ui.info(f"  ✓ {name}  {ui.c(f'({detail})', 'dim')}")
            valid.append(path)
        else:
            ui.warn(f"  ✗ {name}: {detail}")
            rejected.append({"path": path, "reason": detail})
    if not valid:
        raise RuntimeError("no valid episode sources - nothing to build")

    # ---- parse names -> order ----
    metas = []
    for path in valid:
        meta = parse_session_name(path)
        meta["path"] = path
        metas.append(meta)
    if all(m["part"] is not None for m in metas):
        metas.sort(key=lambda m: (m["part"], m["stem"]))
        order_note = "by parsed part number"
    else:
        def _nat(m):
            return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", m["stem"])]
        metas.sort(key=_nat)
        order_note = "natural filename order"

    # the gui wizard may send an explicit manual ordering
    if order:
        want = [os.path.abspath(ui.clean_user_path(p)) for p in order]
        have = {os.path.abspath(m["path"]): m for m in metas}
        if len(want) == len(metas) and all(p in have for p in want):
            metas = [have[p] for p in want]
            order_note = "manual order (gui)"
        else:
            ui.warn("gui order list did not match the discovered sources - keeping the automatic order")

    course_title = (title or metas[0]["title"]).strip()
    if not title and len({m["title"] for m in metas}) > 1:
        course_title = "دوره من"
        ui.warn("episode titles differ - using generic course title 'دوره من' (override with --title)")
    cid = _course_id(course_title)

    out_dir = os.path.abspath(output) if output else os.path.join(
        os.path.dirname(os.path.abspath(metas[0]["path"].rstrip("/\\"))),
        re.sub(r'[<>:"/\\|?*]+', "_", metas[0]["stem"])[:60] + "_course",
    )
    os.makedirs(out_dir, exist_ok=True)

    ui.kv_table([
        ("course", course_title),
        ("course id", cid),
        ("episodes", f"{len(metas)} ({order_note})"),
        ("output", out_dir),
        ("audio", f"AAC {int(audio_bitrate or 64)}k mono (audio-only segments)"),
        ("verbose", "enabled" if ui.is_verbose() else "off"),
    ])

    # ---- build each episode into sessions/NN ----
    episodes, skipped = [], []
    n_steps = len(metas)
    canceled = False
    _emit(on_event, "course_start", total=n_steps, title=course_title,
          course_id=cid, output=out_dir, order_note=order_note)
    for idx, meta in enumerate(metas, 1):
        if cancel_check:
            try:
                if cancel_check():
                    ui.warn("cancel requested - finishing the pack with the episodes built so far")
                    canceled = True
                    break
            except Exception:  # noqa: BLE001
                pass
        nn = f"{idx:02d}"
        session_dir = os.path.join(out_dir, "sessions", nn)
        base_title = meta["title"]
        if meta["part"] is not None:
            ep_title = f"{base_title} — بخش {to_persian_digits(meta['part'])}"
        elif n_steps > 1:
            ep_title = f"{base_title} — قسمت {to_persian_digits(idx)}"
        else:
            ep_title = base_title
        ui.section_header(f"Episode {idx}/{n_steps} — {ep_title}")
        _emit(on_event, "episode_start", n=idx, total=n_steps, title=ep_title,
              source=os.path.basename(meta["path"]))

        is_scene_src = _resolve_scene_source(meta["path"]) is not None
        work_dir = None if is_scene_src else play_cli.default_work_dir_for(meta["path"])
        try:
            scene, scene_path, assets_dir, warnings = _prepare_episode_media(
                meta["path"], work_dir, force=force,
                on_stage=(lambda stage, _n=idx: _emit(on_event, "episode_stage", n=_n, stage=stage))
                if on_event else None,
                audio_bitrate=audio_bitrate)
        except Exception as e:  # noqa: BLE001
            ui.error(f"  episode {idx} failed: {e}")
            skipped.append({"path": meta["path"], "reason": str(e)})
            _emit(on_event, "episode_fail", n=idx, error=str(e))
            continue
        for w in warnings:
            ui.warn(f"  {w}")

        cached = os.path.isfile(os.path.join(session_dir, "scene.json")) and not force
        if cached:
            ui.skipped(f"episode {nn} (already built - keep, --force to rebuild)")
        else:
            os.makedirs(session_dir, exist_ok=True)
            ui.step(2, 3, f"Copying player + media into sessions/{nn}")
            _emit(on_event, "episode_stage", n=idx, stage="pack")
            _copy_player(session_dir)
            shutil.copyfile(scene_path, os.path.join(session_dir, "scene.json"))
            if assets_dir and os.path.isdir(assets_dir):
                shutil.copytree(assets_dir, os.path.join(session_dir, "assets"),
                                dirs_exist_ok=True, ignore=_self_copy_ignore(out_dir))
            elif not is_scene_src:
                ui.warn(f"  no assets dir for episode {idx} - visual timeline only")

        # always refresh these (cheap, keeps pack consistent across re-runs)
        assets_json = os.path.join(session_dir, "assets", "assets.json")
        if assets_json and os.path.isfile(assets_json):
            _write_jsonp(assets_json, "assets", os.path.join(session_dir, "assets", "assets.js"))
        _write_jsonp(os.path.join(session_dir, "scene.json"), "scene", os.path.join(session_dir, "scene.js"))

        poster = _pick_poster(os.path.join(session_dir, "assets"), session_dir)

        duration_sec = float((scene.get("meta") or {}).get("duration_sec") or 0)
        ep = {
            "n": idx,
            "id": nn,
            "dir": f"sessions/{nn}",
            "url": f"sessions/{nn}/index.html",
            "title": ep_title,
            "part": meta["part"],
            "source": os.path.basename(meta["path"].rstrip("/\\")),
            "duration_sec": round(duration_sec, 3),
            "duration_hms": (scene.get("meta") or {}).get("duration_hms", "?"),
            "people": len(scene.get("people", {})),
            "chat": sum(1 for e in scene.get("events", []) if e.get("type") == "chat_message"),
            "poster": f"sessions/{nn}/poster.png" if poster else None,
        }
        episodes.append(ep)
        _emit(on_event, "episode_done", n=idx, title=ep_title, cached=cached,
              duration_sec=ep["duration_sec"], duration_hms=ep["duration_hms"],
              poster=ep["poster"])

    if not episodes:
        raise RuntimeError("every episode failed to build - see errors above")

    # ---- course boot payload per session (episode map for next/prev) ----
    ui.step(3, 4, "Writing course boot payloads + JSONP data twins")
    for ep in episodes:
        session_dir = os.path.join(out_dir, "sessions", ep["id"])
        boot = {
            "scene": "scene.json",
            "assets": "assets/assets.json",
            "title": ep["title"],
            "autoplay": True,
            "course": {
                "id": cid,
                "title": course_title,
                "shelf": "../../library.html",
                "episode": ep["n"],
                "episodes": [
                    {
                        "n": e["n"], "title": e["title"], "dur": e["duration_sec"],
                        "url": f"../{e['id']}/index.html",
                        "poster": f"../{e['id']}/poster.png" if e["poster"] else None,
                    }
                    for e in episodes
                ],
            },
        }
        _patch_session_index(session_dir, boot)

    # ---- shelf + manifest + launchers ----
    manifest = {
        "format": "connect2mp4-course/1",
        "course_id": cid,
        "title": course_title,
        "series_id": next((m["series_id"] for m in metas if m["series_id"]), None),
        "built_at": time.strftime("%Y-%m-%d %H:%M"),
        "generator": "connect2mp4 course",
        "episodes": episodes,
    }
    # a previous `shelf` run may have linked this pack to a multi-course home -
    # keep that link alive across course rebuilds
    try:
        prev = json.load(open(os.path.join(out_dir, "manifest.json"), encoding="utf-8"))
        if isinstance(prev, dict) and prev.get("home_url"):
            manifest["home_url"] = prev["home_url"]
    except Exception:  # noqa: BLE001
        pass
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    _write_jsonp(os.path.join(out_dir, "manifest.json"), "manifest", os.path.join(out_dir, "manifest.js"))

    player_fonts = os.path.join(PLAYER_DIR, "fonts")
    if os.path.isdir(player_fonts):
        shutil.copytree(player_fonts, os.path.join(out_dir, "fonts"), dirs_exist_ok=True)

    course_shelf.render_library_html(manifest, os.path.join(out_dir, "library.html"))

    _write_launchers(out_dir)
    with open(os.path.join(out_dir, "README.txt"), "w", encoding="utf-8") as f:
        f.write(_README)

    # ---- summary ----
    total_sec = sum(e["duration_sec"] for e in episodes)
    ui.step(4, 4, "Done")
    print()
    lines = [
        f"{ui.c('Course Pack:', 'bold')} {course_title}",
        f"{ui.c('Shelf:', 'bold')}        {os.path.join(out_dir, 'library.html')}",
        f"{ui.c('Episodes:', 'bold')}     {len(episodes)}"
        + (f"  ·  skipped {len(skipped)}" if skipped else ""),
        f"{ui.c('Total time:', 'bold')}   {(int(total_sec // 3600))}:{int(total_sec % 3600 // 60):02d}:{int(total_sec % 60):02d}",
    ]
    if rejected:
        lines.append(ui.c("Rejected sources:", "bold"))
        for r in rejected:
            lines.append(f"  ✗ {os.path.basename(r['path'])}: {r['reason']}")
    ui.box_panel("Course Pack ready", lines, accent="green")

    if open_browser:
        from .play import open_in_browser
        shelf_url = "file:///" + os.path.join(out_dir, "library.html").replace("\\", "/").lstrip("/")
        launched, note = open_in_browser(shelf_url)
        ui.ok(f"Shelf: {note}" if launched else note)

    summary = {"output": out_dir, "course_id": cid, "title": course_title,
               "episodes": len(episodes), "skipped": skipped, "rejected": rejected,
               "canceled": canceled, "order_note": order_note}
    _emit(on_event, "course_done", summary=summary)
    return summary
