"""`connect2mp4.py shelf` - one home page over ALL your Course Packs.

A semester means several courses, and every Course Pack has its own
library.html buried in its own folder. The `shelf` command adds the missing
top level: ONE page that lists every pack, with live watch progress, a
"continue watching" hero across courses, and per-course statistics.

    PARENT/
      index.html        <- generated home (double-click this one)
      fonts/            Vazirmatn for the home page
      courses.json      data sidecar (tooling / tests)
      <pack A>/         untouched Course Pack (manifest.json + library.html)
      <pack B>/         ...

Two modes:
  connect2mp4.py shelf PARENT            link existing packs into a home page
  connect2mp4.py shelf PARENT --build    ALSO build packs for subfolders that
                                         still contain raw archives first

Why it works offline from file:// with zero servers:
  - the home page is one self-contained HTML file (data baked inline, same
    pattern as the pack's library.html) - no fetch() needed
  - every pack lives under the same folder tree => the same localStorage
    origin, so the home page reads the exact progress keys the player writes
    (`c2mp4.course:progress:<courseId>:<NN>`) - progress is LIVE, never copied
  - each pack's manifest gets a `home_url` and its library.html is re-rendered
    so the shelf header grows a "همه دوره‌ها" button back to the home page
  - course ids are content hashes (stable across rebuilds and folder moves),
    so the home page survives re-organisation without losing any progress
"""
import json
import os
import shutil
import time

from . import course as course_mod
from . import course_shelf
from . import ui
from .course import PLAYER_DIR

HOME_NAME = "index.html"
FALLBACK_HOME_NAME = "shelf.html"

# folders that never count as packs or course sources
_SKIP_NAMES = {
    "$RECYCLE.BIN", "System Volume Information",
    "fonts", "sessions", "assets", "node_modules", "__pycache__",
}

README_SHELF = """Multi-Course Shelf — connect2mp4
================================

فارسی:
  صفحه اصلی همه دوره‌ها:  index.html  (روی این فایل دوبار کلیک کنید)
  - پیشرفت تماشا، دکمه «ادامه» و آمار همه دوره‌ها در یک صفحه جمع شده است.
  - هر دوره را که باز کنید، دکمه «همه دوره‌ها» بالای صفحه برمی‌گرداند همین‌جا.

English:
  Open index.html (double-click) - the home page over all your course packs:
  live progress, a cross-course continue button and per-course stats. Every
  pack still works fully standalone (open its library.html directly).
"""


def is_pack(path):
    """A folder is a Course Pack when manifest.json + library.html both exist."""
    return (os.path.isdir(path)
            and os.path.isfile(os.path.join(path, "manifest.json"))
            and os.path.isfile(os.path.join(path, "library.html")))


def _iter_subdirs(parent):
    try:
        names = sorted(os.listdir(parent))
    except OSError:
        return
    for name in names:
        full = os.path.join(parent, name)
        if name.startswith(".") or name in _SKIP_NAMES:
            continue
        if os.path.isdir(full):
            yield full


def discover_packs(parent):
    """Subfolders of `parent` that are complete Course Packs (sorted)."""
    return [d for d in _iter_subdirs(parent) if is_pack(d)]


def _under_sessions(path):
    parts = os.path.normpath(str(path)).split(os.sep)
    return "sessions" in parts


def discover_course_folders(parent):
    """Subfolders that still hold raw course material (zips / extracted
    archives / scene.json folders) but are not packs yet -> `--build` targets."""
    out = []
    for full in _iter_subdirs(parent):
        if is_pack(full):
            continue
        try:
            sources = course_mod.discover_course_inputs(full)
        except Exception:  # noqa: BLE001
            sources = []
        # a pack built in-place keeps its sources under sessions/ - never
        # re-discover those (they ARE the episodes)
        sources = [s for s in sources if not _under_sessions(s)]
        if sources:
            out.append(full)
    return out


def read_pack_info(pack_dir):
    """Manifest -> dict for the home page data (paths relative to the parent)."""
    mpath = os.path.join(pack_dir, "manifest.json")
    with open(mpath, encoding="utf-8") as f:
        manifest = json.load(f)
    dir_name = os.path.basename(os.path.normpath(pack_dir)).replace("\\", "/")
    episodes = manifest.get("episodes", []) or []
    eps = []
    for e in episodes:
        rel_url = e.get("url") or f"sessions/{e.get('id') or e.get('n')}/index.html"
        eps.append({
            "n": e.get("n"),
            "id": e.get("id") or f"{int(e.get('n') or 0):02d}",
            "title": e.get("title") or "",
            "dur": round(float(e.get("duration_sec") or 0), 3),
            "url": f"{dir_name}/{rel_url}",
        })
    poster = None
    for e in episodes:
        if e.get("poster"):
            poster = f"{dir_name}/{e['poster']}"
            break
    return {
        "id": manifest.get("course_id") or dir_name,
        "title": manifest.get("title") or dir_name,
        "dir": dir_name,
        "url": f"{dir_name}/library.html",
        "episodes": len(eps),
        "total_sec": round(sum(e["dur"] for e in eps), 3),
        "chat": sum(int(e.get("chat") or 0) for e in episodes),
        "people": max([int(e.get("people") or 0) for e in episodes] or [0]),
        "poster": poster,
        "built_at": manifest.get("built_at") or "",
        "eps": eps,
    }


def link_pack_to_home(pack_dir, home_rel):
    """Write home_url into the pack manifest (+ JSONP twin) and re-render its
    library.html so the header shows the 'همه دوره‌ها' button."""
    mpath = os.path.join(pack_dir, "manifest.json")
    with open(mpath, encoding="utf-8") as f:
        manifest = json.load(f)
    manifest["home_url"] = home_rel
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    course_mod._write_jsonp(mpath, "manifest", os.path.join(pack_dir, "manifest.js"))
    course_shelf.render_library_html(manifest, os.path.join(pack_dir, "library.html"))


def _home_path(parent):
    """index.html unless a foreign index.html already lives there."""
    candidate = os.path.join(parent, HOME_NAME)
    if os.path.isfile(candidate):
        try:
            with open(candidate, encoding="utf-8", errors="replace") as f:
                if "window.__HOME__" in f.read(200000):
                    return candidate
        except Exception:  # noqa: BLE001
            pass
        return os.path.join(parent, FALLBACK_HOME_NAME)
    return candidate


def run_shelf(source, *, build=False, open_browser=True, force=False, verbose=None):
    """Build (and optionally first build the packs for) the multi-course home.
    Returns a summary dict."""
    if verbose is not None:
        ui.set_verbose(verbose)

    source = ui.clean_user_path(source)
    if not os.path.isdir(source):
        raise NotADirectoryError(f"'{source}' is not a folder")

    ui.banner("connect2mp4 shelf", "One home page over all your Course Packs (progress everywhere)")

    # ---- optional: build packs for folders that still hold raw archives ----
    built, failed = [], []
    if build:
        folders = discover_course_folders(source)
        if folders:
            ui.step(1, 3, f"Building packs for {len(folders)} course folder(s)")
            for folder in folders:
                name = os.path.basename(folder.rstrip("/\\"))
                try:
                    ui.section_header(f"Course: {name}")
                    course_mod.run_course(folder, folder, open_browser=False, force=force)
                    built.append(folder)
                except Exception as e:  # noqa: BLE001
                    ui.error(f"  course '{name}' failed: {e}")
                    failed.append({"path": folder, "reason": str(e)})
        else:
            ui.info("  no raw course folders found - nothing to pre-build")

    # ---- discover packs ----
    packs = discover_packs(source)
    if not packs:
        if is_pack(source):
            raise RuntimeError(
                f"'{source}' is itself a single course pack - open its library.html, "
                "or run `connect2mp4.py shelf` on the folder ABOVE it")
        raise RuntimeError(
            f"no course packs found in '{source}' - build one first: "
            "`connect2mp4.py course <folder-of-archives>`")

    ui.step(2, 3, f"Reading {len(packs)} course pack(s)")
    courses = [read_pack_info(p) for p in packs]

    # ---- write the home page ----
    home_path = _home_path(source)
    home_rel = os.path.basename(home_path)
    data = {
        "format": "connect2mp4-shelf/1",
        "generator": "connect2mp4 shelf",
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "courses": courses,
    }
    from . import course_home
    html = (course_home.HOME_TEMPLATE
            .replace("__HOME_JSON__", course_shelf.script_safe_json(data))
            .replace("__TITLE__", "دوره‌های من — connect2mp4")
            .replace("__NOTE_JSON__", course_shelf.script_safe_json({
                "generated": data["generated"],
                "courses": len(courses),
                "episodes": sum(c["episodes"] for c in courses),
            })))
    with open(home_path, "w", encoding="utf-8") as f:
        f.write(html)

    player_fonts = os.path.join(PLAYER_DIR, "fonts")
    if os.path.isdir(player_fonts):
        shutil.copytree(player_fonts, os.path.join(source, "fonts"), dirs_exist_ok=True)

    sidecar = os.path.join(source, "courses.json")
    with open(sidecar, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    # ---- link every pack back to the home page ----
    ui.step(3, 3, "Linking packs to the home page (همه دوره‌ها button)")
    home_rel_for_pack = f"../{home_rel}"
    for p in packs:
        link_pack_to_home(p, home_rel_for_pack)

    readme_p = os.path.join(source, "README-SHELF.txt")
    with open(readme_p, "w", encoding="utf-8") as f:
        f.write(README_SHELF)

    # ---- summary ----
    total_eps = sum(c["episodes"] for c in courses)
    total_sec = sum(c["total_sec"] for c in courses)
    print()
    lines = [
        f"{ui.c('Home page:', 'bold')}     {home_path}",
        f"{ui.c('Courses:', 'bold')}       {len(courses)}  ·  {total_eps} episodes"
        + (f"  ·  newly built {len(built)}" if built else "")
        + (f"  ·  failed {len(failed)}" if failed else ""),
        f"{ui.c('Total time:', 'bold')}    "
        f"{int(total_sec // 3600)}:{int(total_sec % 3600 // 60):02d}:{int(total_sec % 60):02d}",
    ]
    for c in courses:
        eps_label = ui.c(f"({c['episodes']} episodes)", "dim")
        lines.append(f"  · {c['title']}  {eps_label}")
    for f_ in failed:
        lines.append(f"  ✗ {os.path.basename(f_['path'])}: {f_['reason']}")
    ui.box_panel("Multi-course shelf ready", lines, accent="green")

    if open_browser:
        from .play import open_in_browser
        home_url = "file:///" + home_path.replace("\\", "/").lstrip("/")
        launched, note = open_in_browser(home_url)
        ui.ok(f"Home page: {note}" if launched else note)

    return {
        "output": source,
        "home": home_path,
        "courses": len(courses),
        "episodes": total_eps,
        "built": [os.path.basename(b.rstrip("/\\")) for b in built],
        "failed": failed,
    }


__all__ = ["run_shelf", "discover_packs", "discover_course_folders", "read_pack_info",
           "link_pack_to_home", "is_pack"]
