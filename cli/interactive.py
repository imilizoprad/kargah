"""`connect2mp4.py` Interactive Studio CLI.

Guides users smoothly through:
  - Playing an Adobe Connect archive directly in the browser (`play`)
  - Rendering an archive (full, preview, or time slice) to MP4 (`render`)
  - Inspecting an archive's timeline, attendees, pods, and shared documents (`ctID`s)
  - Running environment health checks (`doctor`)
  - Toggling complete `--verbose` diagnostics live

Works cleanly on Windows (`msvcrt` + VT ANSI), macOS/Linux (`termios`), and
non-TTY / piped environments alike with zero external Python dependencies.
"""
import os
import sys

from . import course, doctor, gui, play, render, shelf, ui

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SKIP_DIRS = {
    ".git", "__pycache__", "node_modules", ".venv", "venv",
    ".mypy_cache", ".pytest_cache", "Unselected files",
}


def _looks_like_extracted_archive(dir_path):
    for marker in ("mainstream.flv", "mainstream.xml", "transcriptstream.flv", "ftchat0.flv"):
        if os.path.isfile(os.path.join(dir_path, marker)):
            return True
    return False


def discover_targets(extra_dirs=None, allow_scene_json=False, max_depth=3):
    """Scan nearby directories cleanly (shallow walk, skipping `.work` caches)
    for Adobe Connect `.zip` archives, extracted archive folders, and optionally
    `scene.json` files."""
    roots = []
    for d in [os.getcwd(), REPO_ROOT, os.path.join(REPO_ROOT, "sessions")] + list(extra_dirs or []):
        if d and os.path.isdir(d):
            real = os.path.realpath(d)
            if real not in roots:
                roots.append(real)

    seen_real = set()
    items = []  # [{path, kind, label, hint}]

    for base in roots:
        base_depth = base.rstrip(os.sep).count(os.sep)
        for cur, dirs, files in os.walk(base):
            depth = cur.rstrip(os.sep).count(os.sep) - base_depth
            dirs[:] = sorted(
                d for d in dirs
                if d not in _SKIP_DIRS
                and not d.endswith(".work")
                and not d.startswith("._")
                and depth < max_depth
            )

            real_cur = os.path.realpath(cur)
            if real_cur not in seen_real and _looks_like_extracted_archive(cur):
                seen_real.add(real_cur)
                rel = os.path.relpath(cur, os.getcwd())
                disp = rel if not rel.startswith("..") else cur
                work = play.default_work_dir_for(cur)
                cached = os.path.isfile(os.path.join(work, ".stage_fingerprints.json"))
                items.append({
                    "path": cur,
                    "kind": "extracted",
                    "label": disp + os.sep,
                    "hint": "extracted folder" + (" · cached ✓" if cached else ""),
                })
                # Don't descend inside an already-extracted archive directory
                dirs[:] = []
                continue

            for f in sorted(files):
                full = os.path.join(cur, f)
                real_f = os.path.realpath(full)
                if real_f in seen_real:
                    continue
                low = f.lower()
                if low.endswith(".zip"):
                    # Skip unrelated source-code zips if obvious, keep all `.zip` candidates accessible
                    seen_real.add(real_f)
                    rel = os.path.relpath(full, os.getcwd())
                    disp = rel if not rel.startswith("..") else full
                    size_s = ui.human_size(os.path.getsize(full))
                    work = play.default_work_dir_for(full)
                    cached = os.path.isfile(os.path.join(work, ".stage_fingerprints.json"))
                    items.append({
                        "path": full,
                        "kind": "zip",
                        "label": disp,
                        "hint": f"{size_s}" + (" · cached ✓" if cached else ""),
                    })
                elif allow_scene_json and f == "scene.json":
                    seen_real.add(real_f)
                    rel = os.path.relpath(full, os.getcwd())
                    disp = rel if not rel.startswith("..") else full
                    items.append({
                        "path": full,
                        "kind": "scene",
                        "label": disp,
                        "hint": "pre-built scene.json",
                    })
    return items


def _find_local_document_matches(doc_label, archive_path):
    """Look in the archive's folder and CWD for a PDF/PPTX matching `doc_label`."""
    if not doc_label:
        return None
    target_name = os.path.basename(doc_label).lower()
    search_dirs = [os.path.dirname(os.path.abspath(archive_path)), os.getcwd()]
    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        try:
            for entry in os.listdir(d):
                if entry.lower() == target_name and os.path.isfile(os.path.join(d, entry)):
                    return os.path.join(d, entry)
        except OSError:
            continue
    return None


def summarize_session_card(scene, timeline=None):
    """Render a concise, high-signal overview box for a parsed session."""
    meta = scene.get("meta", {})
    dur_hms = meta.get("duration_hms") or ui.format_hms((meta.get("duration_sec") or 0) * 1000)
    room_sz = scene.get("room", {}).get("size", {})
    n_people = len(scene.get("people", {}))
    n_pods = len([k for k in scene.get("pods", {}) if k != "_unresolved_streams"])

    tracks = scene.get("tracks", {})
    n_audio = len(tracks.get("audio", []))
    n_video = len(tracks.get("video", []))
    n_screen = len(tracks.get("screenshare", []))
    n_chat = sum(1 for e in scene.get("events", []) if e.get("type") == "chat_message")
    docs = scene.get("documents", {})

    lines = [
        f"{ui.c('Duration:', 'bold')}     {dur_hms}   ·   {ui.c('Canvas:', 'dim')} {room_sz.get('w', '?')}×{room_sz.get('h', '?')} ({n_pods} pods)",
        f"{ui.c('People:', 'bold')}       {n_people} attendee(s)   ·   {ui.c('Chat:', 'dim')} {n_chat} message(s)",
        f"{ui.c('Media:', 'bold')}        audio={n_audio} track(s), webcam={n_video}, screenshare={n_screen}",
    ]
    shared_docs = [
        (ctid, d) for ctid, d in sorted(docs.items(), key=lambda kv: str(kv[0]))
        if d.get("shareType") == "document"
    ]
    if shared_docs:
        lines.append(f"{ui.c('Documents:', 'bold')}    {len(shared_docs)} external slide/PDF deck(s) referenced:")
        for ctid, d in shared_docs:
            n_shapes = sum(len(p.get("shapes", [])) for p in d.get("pages", {}).values())
            lines.append(
                f"  · ctID={ui.c(ctid, 'cyan', 'bold')}  {d.get('label') or 'unnamed'}  "
                f"{ui.c(f'({n_shapes} strokes)', 'dim')}"
            )
    else:
        lines.append(f"{ui.c('Documents:', 'bold')}    none requiring external PDF/PPTX files")

    print()
    ui.box_panel("Session Overview", lines, accent="cyan")


def choose_target(prompt_title, session_state, allow_scene_json=False):
    found = discover_targets(allow_scene_json=allow_scene_json)
    last_target = session_state.get("last_target")

    options = []
    if last_target and os.path.exists(last_target):
        options.append((last_target, os.path.relpath(last_target, os.getcwd()), "last selected"))

    for item in found:
        if last_target and os.path.realpath(item["path"]) == os.path.realpath(last_target):
            continue
        options.append((item["path"], item["label"], item["hint"]))

    options.append(("__MANUAL__", "Enter a custom file or folder path...", "supports drag & drop paths"))

    picked = ui.select_option(prompt_title, options, default_index=0, allow_back=True)
    if picked is None:
        return None
    if picked == "__MANUAL__":
        def _exists_validator(val):
            cleaned = ui.clean_user_path(val)
            if os.path.exists(cleaned):
                return True, ""
            return False, f"Path not found: '{cleaned}'"
        raw = ui.prompt_text("Path to archive (.zip / extracted folder)", validator=_exists_validator)
        picked = ui.clean_user_path(raw)

    session_state["last_target"] = picked
    return picked


def configure_document_sources(scene, archive_path):
    """If the session references shared PDF/PPTX documents, help the user match
    local files (auto-detecting exact filename matches!) or pick a fallback policy."""
    shared_docs = [
        (ctid, d) for ctid, d in sorted(scene.get("documents", {}).items(), key=lambda kv: str(kv[0]))
        if d.get("shareType") == "document"
    ]
    if not shared_docs:
        return {}, "placeholder"

    auto_matches = {}
    for ctid, d in shared_docs:
        m = _find_local_document_matches(d.get("label"), archive_path)
        if m:
            auto_matches[str(ctid)] = m

    opts = []
    if auto_matches:
        matched_names = ", ".join(f"{cid}={os.path.basename(p)}" for cid, p in auto_matches.items())
        opts.append(("auto", f"Use auto-matched local slide file(s) ({matched_names})", "recommended"))
    opts.extend([
        ("placeholder", "Generate labeled page placeholders automatically", "fast, keeps strokes aligned"),
        ("manual", "Provide local PDF / PPTX file path(s) per ctID...", "crisp original slides"),
        ("blank", "Blank white canvas behind whiteboard strokes", "strokes only"),
    ])

    choice = ui.select_option("Shared document slide policy", opts, default_index=0, allow_back=False)
    if choice == "auto":
        return dict(auto_matches), "placeholder"
    if choice == "blank":
        return {}, "blank"
    if choice == "manual":
        sources = dict(auto_matches)
        for ctid, d in shared_docs:
            lbl = d.get("label") or f"ctID {ctid}"
            default_p = sources.get(str(ctid), "")
            val = ui.prompt_text(
                f"Local PDF/PPTX for ctID={ctid} ({lbl}) [leave blank for placeholder]",
                default=default_p,
                allow_empty=True,
            )
            cleaned = ui.clean_user_path(val)
            if cleaned:
                if os.path.isfile(cleaned):
                    sources[str(ctid)] = cleaned
                else:
                    ui.warn(f"File '{cleaned}' not found - falling back to placeholder for ctID={ctid}.")
        return sources, "placeholder"
    return {}, "placeholder"


def _cli_base_cmd():
    script = os.path.join(REPO_ROOT, "connect2mp4.py")
    rel_script = os.path.relpath(script, os.getcwd())
    prog = rel_script if not rel_script.startswith("..") else script
    cmd = ["python", prog] if os.name == "nt" else ["python3", prog]
    if ui.is_verbose():
        cmd.append("--verbose")
    return cmd


def interactive_inspect(session_state):
    target = choose_target("Select an archive to inspect", session_state, allow_scene_json=True)
    if not target:
        return

    if play._is_scene_json_file(target):
        import json
        scene = json.load(open(target, encoding="utf-8"))
        summarize_session_card(scene)
        return

    work_dir = play.default_work_dir_for(target)
    prep = render.prepare_session_stages(target, work_dir, total_steps=3, include_assets=False)
    scene = prep["scene"]
    timeline = prep["timeline"]
    summarize_session_card(scene, timeline)

    shares = timeline.get("share_segments", [])
    if shares:
        ui.section_header(f"Share Timeline ({len(shares)} segment(s))")
        for seg in shares[:20]:
            end_s = seg.get("end_hms") or "end"
            by_s = f" by {seg['sharerName']}" if seg.get("sharerName") else ""
            ui.info(f"[{seg.get('start_hms', '?')} -> {end_s}] ctID={seg['ctID']} ({seg.get('shareType')}): {seg.get('label')}{by_s}")
        if len(shares) > 20:
            ui.info(f"... and {len(shares) - 20} more share segment(s)")


def interactive_play(session_state):
    target = choose_target("Select a session to play in browser", session_state, allow_scene_json=True)
    if not target:
        return

    is_scene = play._is_scene_json_file(target)
    sources = {}
    doc_policy = "placeholder"
    work_dir = None

    if not is_scene:
        work_dir = play.default_work_dir_for(target)
        prep = render.prepare_session_stages(target, work_dir, total_steps=3, include_assets=False)
        summarize_session_card(prep["scene"], prep["timeline"])
        sources, doc_policy = configure_document_sources(prep["scene"], target)

    launch_mode = ui.select_option(
        "Playback launch configuration",
        [
            ("quick", "Start playing immediately", "auto port · 1x speed · opens browser"),
            ("custom", "Customize port / start timestamp / speed / headless mode...", ""),
        ],
        default_index=0,
        allow_back=True,
    )
    if launch_mode is None:
        return

    host = "127.0.0.1"
    port = 0
    start_ms = None
    speed = 1.0
    theme = "studio"
    open_browser = True

    if launch_mode == "custom":
        raw_start = ui.prompt_text("Start time (e.g. 0, 12:30, 01:05:00)", default="0", allow_empty=True)
        if raw_start and raw_start != "0":
            try:
                start_ms = ui.parse_time_to_ms(raw_start)
            except ValueError as e:
                ui.warn(f"Invalid start time ({e}) - starting from 00:00.")
        speed_choice = ui.select_option(
            "Initial playback speed",
            [("1.0", "1.0× (normal)"), ("1.25", "1.25×"), ("1.5", "1.5×"), ("2.0", "2.0×")],
            default_index=0,
        )
        speed = float(speed_choice)
        theme_choice = ui.select_option(
            "Room theme",
            [
                ("studio", "Studio", "modern dark room - matches the player chrome"),
                ("faithful", "Faithful", "the original Adobe Connect light room, pixel-faithful"),
            ],
            default_index=0,
        )
        if theme_choice is None:
            return
        theme = theme_choice
        raw_port = ui.prompt_text("HTTP port (0 = pick free port automatically)", default="0", allow_empty=True)
        port = int(raw_port) if raw_port.isdigit() else 0
        open_browser = ui.prompt_confirm("Open default browser automatically?", default=True)

    # Preview equivalent CLI invocation
    cli_preview = _cli_base_cmd() + ["play", target]
    for cid, spath in sources.items():
        cli_preview += ["--source", f"{cid}={spath}"]
    if doc_policy != "placeholder":
        cli_preview += ["--document-policy", doc_policy]
    if port:
        cli_preview += ["--port", str(port)]
    if start_ms:
        cli_preview += ["--start-ms", str(int(start_ms))]
    if speed != 1.0:
        cli_preview += ["--speed", str(speed)]
    if theme != "studio":
        cli_preview += ["--mode", theme]
    if not open_browser:
        cli_preview.append("--no-open")
    print()
    ui.command_preview(cli_preview)

    play.run_play(
        target,
        work_dir=work_dir,
        host=host,
        port=port,
        start_ms=start_ms,
        speed=speed,
        mode=theme,
        open_browser=open_browser,
        sources=sources,
        document_policy=doc_policy,
    )


def interactive_render(session_state):
    target = choose_target("Select an archive to render to MP4", session_state, allow_scene_json=False)
    if not target:
        return

    work_dir = play.default_work_dir_for(target)
    prep = render.prepare_session_stages(target, work_dir, total_steps=3, include_assets=False)
    scene = prep["scene"]
    summarize_session_card(scene, prep["timeline"])
    sources, doc_policy = configure_document_sources(scene, target)

    dur_hms = scene.get("meta", {}).get("duration_hms", "full length")
    range_choice = ui.select_option(
        "Render time range",
        [
            ("full", f"Full session ({dur_hms})", "complete recording"),
            ("preview30", "Quick 30-second preview", "fast check before full render"),
            ("slice", "Custom start / end time slice...", "supports MM:SS or HH:MM:SS"),
        ],
        default_index=0,
        allow_back=True,
    )
    if range_choice is None:
        return

    preview_sec = None
    start_ms, end_ms = None, None
    stem = os.path.splitext(os.path.abspath(target.rstrip("/\\")))[0]

    if range_choice == "preview30":
        preview_sec = 30.0
        default_out = f"{stem}_preview.mp4"
    elif range_choice == "slice":
        def _time_validator(v):
            try:
                ui.parse_time_to_ms(v)
                return True, ""
            except ValueError as err:
                return False, str(err)
        s_str = ui.prompt_text("Start time (e.g. 05:00 or 00:12:30)", default="00:00", validator=_time_validator)
        e_str = ui.prompt_text("End time (e.g. 10:00 or 00:15:00)", default="00:30", validator=_time_validator)
        start_ms = ui.parse_time_to_ms(s_str)
        end_ms = ui.parse_time_to_ms(e_str)
        default_out = f"{stem}_slice.mp4"
    else:
        default_out = f"{stem}.mp4"

    fps_choice = ui.select_option(
        "Output frame rate",
        [
            ("10", "10 fps (Recommended)", "crisp slides, cursor & webcam with fast encode"),
            ("5", "5 fps (Fastest)", "ideal for slide/whiteboard lectures"),
            ("15", "15 fps (Smooth)", "higher frame count"),
            ("24", "24 fps (Video heavy)", "slowest capture, smoothest screen motion"),
        ],
        default_index=0,
        allow_back=True,
    )
    if fps_choice is None:
        return
    fps = float(fps_choice)

    rel_default_out = os.path.relpath(default_out, os.getcwd())
    shown_default = rel_default_out if not rel_default_out.startswith("..") else default_out
    out_raw = ui.prompt_text("Output MP4 path", default=shown_default)
    output_mp4 = ui.clean_user_path(out_raw)

    cli_preview = _cli_base_cmd() + ["render", target, output_mp4, "--work-dir", work_dir]
    if fps != 10:
        cli_preview += ["--fps", str(int(fps) if fps.is_integer() else fps)]
    if preview_sec is not None:
        cli_preview += ["--preview", str(int(preview_sec))]
    if start_ms is not None:
        cli_preview += ["--start-ms", str(int(start_ms))]
    if end_ms is not None:
        cli_preview += ["--end-ms", str(int(end_ms))]
    for cid, spath in sources.items():
        cli_preview += ["--source", f"{cid}={spath}"]
    if doc_policy != "placeholder":
        cli_preview += ["--document-policy", doc_policy]

    print()
    ui.command_preview(cli_preview)
    if not ui.prompt_confirm("Start render now?", default=True):
        ui.info("Render cancelled.")
        return

    render.run_pipeline(
        target,
        output_mp4,
        work_dir=work_dir,
        fps=fps,
        start_ms=start_ms,
        end_ms=end_ms,
        preview_seconds=preview_sec,
        sources=sources,
        document_policy=doc_policy,
    )


def interactive_course(session_state):
    """Batch-build a Course Pack from a folder of archives."""
    def _exists_validator(val):
        cleaned = ui.clean_user_path(val)
        if os.path.exists(cleaned):
            return True, ""
        return False, f"Path not found: '{cleaned}'"

    raw = ui.prompt_text(
        "Folder containing session archives (.zip), or a single archive / scene.json",
        validator=_exists_validator,
    )
    source = ui.clean_user_path(raw)

    try:
        found = course.discover_course_inputs(source)
    except Exception as e:  # noqa: BLE001
        ui.error(f"Cannot read source: {e}")
        return
    if not found:
        ui.error("No .zip archives or extracted archives found there.")
        return

    ui.section_header(f"Discovered sessions ({len(found)})")
    valid = []
    for p in found:
        ok, detail = course.validate_source(p)
        meta = course.parse_session_name(p)
        mark = ui.c("✓", "green") if ok else ui.c("✗", "red")
        part = f" · part {meta['part']}" if meta["part"] is not None else ""
        ui.info(f"  {mark} {os.path.basename(p)}  {ui.c(f'{detail}{part}', 'dim')}")
        if ok:
            valid.append(p)
    if not valid:
        ui.error("Nothing valid to build - nothing to do.")
        return

    out_raw = ui.prompt_text(
        "Output course pack folder",
        default=os.path.splitext(source.rstrip("/\\"))[0] + "_course" if os.path.isfile(source) else source.rstrip("/\\") + "_course",
        allow_empty=True,
    )
    output = ui.clean_user_path(out_raw) if out_raw else None

    cli_preview = _cli_base_cmd() + ["course", source, "-o", output or "<default>"]
    print()
    ui.command_preview(cli_preview)
    if not ui.prompt_confirm("Build the course pack now?", default=True):
        ui.info("Course build cancelled.")
        return

    course.run_course(source, output, open_browser=True)


def interactive_shelf(session_state):
    """Build the multi-course home page over existing course packs."""
    def _exists_validator(val):
        cleaned = ui.clean_user_path(val)
        if os.path.isdir(cleaned):
            return True, ""
        return False, f"Folder not found: '{cleaned}'"

    raw = ui.prompt_text(
        "Folder that contains your course packs (each pack = a folder with library.html)",
        validator=_exists_validator,
    )
    parent = ui.clean_user_path(raw)

    packs = shelf.discover_packs(parent)
    build = False
    to_build = []
    if not packs:
        to_build = shelf.discover_course_folders(parent)
        if not to_build:
            if shelf.is_pack(parent):
                ui.error("This folder is itself a single course pack - open its library.html,")
                ui.info("or run the shelf on the folder ABOVE it (the one containing this pack).")
            else:
                ui.error("No course packs found there.")
                ui.info("Build one first: menu item 'Build Course Pack' or `connect2mp4.py course <folder>`.")
            return
        ui.section_header(f"Found {len(to_build)} course folder(s) without packs")
        for f in to_build:
            ui.info(f"  · {os.path.basename(f.rstrip('/\\'))}")
        if not ui.prompt_confirm("Build course packs for these first, then the home page?", default=True):
            ui.info("Shelf cancelled.")
            return
        build = True

    if packs:
        ui.section_header(f"Discovered course packs ({len(packs)})")
        for p in packs:
            try:
                info = shelf.read_pack_info(p)
                eps_label = ui.c(f"({info['episodes']} episodes)", "dim")
                ui.info(f"  ✓ {info['title']}  {eps_label}")
            except Exception as e:  # noqa: BLE001
                ui.warn(f"  ✗ {os.path.basename(p.rstrip('/\\'))}: unreadable manifest ({e})")
        extra = shelf.discover_course_folders(parent) if not build else []
        if extra:
            ui.info(ui.c(f"  + {len(extra)} more folder(s) with raw archives (use --build to pack them too)", "dim"))

    cli_preview = _cli_base_cmd() + ["shelf", parent] + (["--build"] if build else [])
    print()
    ui.command_preview(cli_preview)
    if not ui.prompt_confirm("Build the multi-course home page now?", default=True):
        ui.info("Shelf cancelled.")
        return

    shelf.run_shelf(parent, build=build, open_browser=True)


def _status_line():
    h = doctor.quick_health_summary()
    def badge(name, present, optional=False):
        if present:
            return f"{name} {ui.c('✓', 'green', 'bold')}"
        if optional:
            return f"{ui.c(name + ' ○', 'dim')}"
        return f"{name} {ui.c('✗', 'red', 'bold')}"

    verb = ui.c("ON", "magenta", "bold") if ui.is_verbose() else ui.c("OFF", "dim")
    return (
        f"  {badge('ffmpeg', h['ffmpeg'])}  ·  "
        f"{badge('poppler', h['poppler'])}  ·  "
        f"{badge('node', h['node'])}  ·  "
        f"{badge('playwright', h['playwright'])}  ·  "
        f"{badge('soffice', h['libreoffice'], optional=True)}  │  "
        f"verbose: {verb}"
    )


def run_interactive():
    """Launch the main interactive loop."""
    session_state = {"last_target": None}
    ui.banner(
        "connect2mp4 studio",
        "Play recordings instantly in browser or export faithful MP4 videos",
    )
    ui.print_env_diagnostics(REPO_ROOT)

    while True:
        print()
        print(_status_line())
        verb_label = "Verbose Logging: ON  (click to turn OFF)" if ui.is_verbose() else "Verbose Logging: OFF (click to turn ON)"

        try:
            action = ui.select_option(
                "What would you like to do?",
                [
                    ("gui", "🏭 Open Kargah Workshop (GUI)", "visual studio: drop a folder, live production line, jobs"),
                    ("play", "▶  Play Archive in Browser", "instant playback · audio · slides · chat · 0.5x-3x"),
                    ("render", "🎬 Render Archive to MP4", "offline video export · full / preview / custom slice"),
                    ("course", "📚 Build Course Pack", "folder of archives → one shareable shelf with progress"),
                    ("shelf", "🏠 Build Multi-Course Shelf", "one home page over ALL your packs · progress everywhere"),
                    ("inspect", "🔍 Inspect Session Archive", "attendees, duration, share segments & document ctIDs"),
                    ("doctor", "🩺 Run Environment Doctor", "verify ffmpeg, poppler, Node, Playwright & browsers"),
                    ("verbose", f"⚙  {verb_label}", "--verbose diagnostics"),
                    ("quit", "✕  Exit", ""),
                ],
                default_index=0,
                allow_back=False,
            )
        except (KeyboardInterrupt, EOFError):
            print()
            ui.info("Goodbye!")
            return 0

        if action == "quit" or action is None:
            ui.info("Goodbye!")
            return 0
        if action == "verbose":
            ui.set_verbose(not ui.is_verbose())
            state_txt = "ENABLED" if ui.is_verbose() else "DISABLED"
            ui.ok(f"Verbose diagnostic logging is now {state_txt}.")
            if ui.is_verbose():
                ui.print_env_diagnostics(REPO_ROOT)
            continue

        try:
            if action == "gui":
                ui.ok("Launching the Kargah workshop - close the browser tab's power button or Ctrl+C to return here.")
                gui.serve()
                continue
            if action == "doctor":
                doctor.run_doctor()
            elif action == "inspect":
                interactive_inspect(session_state)
            elif action == "play":
                interactive_play(session_state)
            elif action == "render":
                interactive_render(session_state)
            elif action == "course":
                interactive_course(session_state)
            elif action == "shelf":
                interactive_shelf(session_state)
        except (KeyboardInterrupt, EOFError):
            print()
            ui.warn("Interrupted - returned to main menu.")
        except Exception as e:  # noqa: BLE001
            print()
            ui.error(f"Action failed: {e}")
            if ui.is_verbose():
                import traceback
                traceback.print_exc()
            ui.info("Tip: run 'Doctor' from the menu if an external dependency is missing.")
