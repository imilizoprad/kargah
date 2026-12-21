#!/usr/bin/env python3
"""
connect2mp4 - watch or export an Adobe Connect class recording faithfully.

Reconstructs the session's real room layout, audio/webcam streams, screen
shares, whiteboard vector strokes, slide decks, live chat, and attendee list
from the official offline archive (.zip or extracted folder).

Commands:
    connect2mp4.py
        Launch the interactive studio menu (play, render, inspect, doctor).

    connect2mp4.py play TARGET [options]
        Watch an archive directly in your browser right away - full multi-track
        audio, webcam/screenshare video, slide/chat jump index, and 0.5x-3x
        speed without waiting to render frames to MP4.

    connect2mp4.py render ARCHIVE OUTPUT.mp4 [options]
        Run the full archive -> MP4 pipeline: extract -> parse -> scene model ->
        assets -> deterministic Chromium frame capture -> multi-track audio mux.

    connect2mp4.py course SOURCE [options]
        Batch-build a shareable Course Pack: one folder with library.html (a
        Netflix-style episode shelf with watch progress) + self-contained
        sessions/01..NN players.

    connect2mp4.py shelf PARENT_FOLDER [options]
        Build the multi-course home page over ALL course packs inside a folder
        (index.html with live progress + a cross-course continue hero);
        --build also packs raw archive subfolders first.

    connect2mp4.py gui [options]
        Open Kargah (کارگاه) - the visual workshop: drag/paste a folder,
        watch the live production line build your Course Pack, manage jobs.
        Localhost-only web studio over the exact same engine as the CLI.

    connect2mp4.py doctor
        Verify every required external tool (ffmpeg, poppler, Node, Playwright /
        system browser) and explain how to fix anything missing.

Examples:
    connect2mp4.py
    connect2mp4.py doctor --verbose
    connect2mp4.py play recording.zip
    connect2mp4.py play recording.zip --source 13=slides.pdf --speed 1.5 --start 05:30
    connect2mp4.py render recording.zip class.mp4 --verbose
    connect2mp4.py render recording.zip preview.mp4 --preview 30
    connect2mp4.py render recording.zip class.mp4 \\
        --source 13=math_algs.pdf --document-policy placeholder --fps 10
"""
import argparse
import os
import sys

# Windows note: the default console codepage is often a legacy one (e.g.
# cp1252), not UTF-8 - this CLI prints Unicode symbols (checkmarks, box
# characters for the progress bar) and the pipeline deals with real
# archive content in Persian/Arabic/etc. Reconfigure stdout/stderr to UTF-8
# defensively; swallow failures (e.g. output redirected somewhere that
# doesn't support reconfigure) rather than let a display nicety crash the
# whole tool. See docs/FINDINGS.md for the related subprocess-decode fix.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

# Also nudge any child Python processes (tests, helper scripts) into UTF-8
# mode so they don't re-hit the same codec wall independently.
os.environ.setdefault("PYTHONUTF8", "1")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cli import course, doctor, gui, interactive, play, render, shelf, ui  # noqa: E402


def _build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "-v", "--verbose", action="store_true", default=argparse.SUPPRESS,
        help="enable detailed diagnostic logging (stage cache reasons, subprocess commands, HTTP range logs, timings)",
    )

    parser = argparse.ArgumentParser(
        prog="connect2mp4.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=[common],
    )
    sub = parser.add_subparsers(dest="command", required=False)

    # ---- doctor ----
    sub.add_parser(
        "doctor",
        parents=[common],
        help="check that all required tools are installed",
        description="Check every required external tool (ffmpeg, ffprobe, poppler, Node, Playwright/Chromium) and report actionable fixes.",
    )

    # ---- play ----
    p_play = sub.add_parser(
        "play",
        parents=[common],
        help="watch a session directly in your browser (with live audio, chat & speed control)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Prepare/reuse cached session media and launch the interactive web player directly\n"
            "in your browser - instant scrubbing, multi-track audio, slides, chat, and 0.5x-3x speed.\n\n"
            "TARGET can be:\n"
            "  - an Adobe Connect .zip archive (e.g. lecture.zip)\n"
            "  - an already-extracted archive directory\n"
            "  - an existing scene.json file (with optional --assets path/to/assets.json)"
        ),
    )
    p_play.add_argument("target", help="Adobe Connect .zip archive, extracted directory, or scene.json")
    p_play.add_argument("--assets", default=None, metavar="PATH",
                         help="explicit assets.json path when TARGET is a scene.json file (auto-detected if omitted)")
    p_play.add_argument("--work-dir", default=None,
                         help="directory for cached extracted/parsed/transcoded files (default: <target>.work/)")
    p_play.add_argument("--host", default="127.0.0.1",
                         help="interface address to bind the HTTP server to (default: 127.0.0.1)")
    p_play.add_argument("-p", "--port", type=int, default=0,
                         help="HTTP port to listen on (default: 0 = choose a free port automatically)")
    p_play.add_argument("--mode", default="studio",
                         help="room theme stylesheet: studio (modern dark room, default) or faithful (original Adobe Connect look)")
    p_play.add_argument("--start", default=None, metavar="TIME",
                         help="initial playback position as HH:MM:SS, MM:SS, seconds, or Nms (e.g. 12:30)")
    p_play.add_argument("--start-ms", type=float, default=None,
                         help="initial playback position in milliseconds")
    p_play.add_argument("--speed", type=float, default=1.0,
                         help="initial playback speed multiplier, e.g. 1.5 or 2.0 (default: 1.0)")
    p_play.add_argument("--no-autoplay", action="store_true",
                         help="load paused at the start timestamp instead of starting playback immediately")
    p_play.add_argument("--no-open", action="store_true",
                         help="start the HTTP player server without launching a browser window automatically")
    p_play.add_argument("--browser-channel", default=None, metavar="NAME",
                         help="preferred browser to launch (e.g. chrome, msedge, firefox)")
    p_play.add_argument("--source", action="append", default=[], metavar="ctID=PATH",
                         help="local PDF/PPTX file for a shared document, e.g. --source 13=slides.pdf (repeatable)")
    p_play.add_argument("--sources-dir", action="append", default=[], metavar="DIR",
                         help="folder to fuzzy-search for a document file by name when no --source matches (repeatable)")
    p_play.add_argument("--cookie", default=None, metavar="HEADER",
                         help="raw Cookie header (e.g. BREEZESESSION=...) for servers that require login (URL targets / PDF fetch)")
    p_play.add_argument("--insecure", action="store_true",
                         help="skip TLS certificate verification (old university servers)")
    p_play.add_argument("--document-policy", default="placeholder",
                         choices=["placeholder", "blank", "fetch", "fetch_or_blank"],
                         help="fallback when a shared document has no --source (default: placeholder)")
    p_play.add_argument("--base-url", default=None,
                         help="Adobe Connect server base URL for --document-policy=fetch* (PDF only)")
    p_play.add_argument("--audio-bitrate", type=int, default=64, metavar="KBPS",
                         help="AAC bitrate (kbps, mono) for audio-only segments (default: 64)")
    p_play.add_argument("--clean-work", action="store_true",
                         help="remove the work directory when the player server stops")
    p_play.add_argument("--force", action="store_true",
                         help="ignore cached intermediate results and re-run parse/scene/assets")

    # ---- render ----
    p_render = sub.add_parser(
        "render",
        parents=[common],
        help="run the full archive -> MP4 pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_render.add_argument("archive", help="the Adobe Connect archive: a .zip file, an already-extracted directory, "
                                           "a recording URL (https://server/<id>/), or a folder of .zip archives (batch)")
    p_render.add_argument("output", help="path to write the final .mp4 to (batch mode: a directory, or a .mp4 path "
                                          "whose stem prefixes each output)")
    p_render.add_argument("--work-dir", default=None,
                           help="where intermediate files go (default: <output>.work/, kept between runs for caching)")
    p_render.add_argument("--fps", type=float, default=10, help="output frame rate (default: 10)")
    p_render.add_argument("--mode", default="faithful", help="render mode / room theme stylesheet (faithful = original AC light room, default; studio = modern dark room)")
    p_render.add_argument("--preview", type=float, default=None, metavar="SECONDS",
                           help="only render the first N seconds - fast way to check a render before committing to the full thing")
    p_render.add_argument("--start-ms", type=float, default=None, help="explicit start of a partial render, in ms")
    p_render.add_argument("--end-ms", type=float, default=None, help="explicit end of a partial render, in ms")
    p_render.add_argument("--source", action="append", default=[], metavar="ctID=PATH",
                           help="a local source PDF/PPTX for a shared document, e.g. --source 13=math_algs.pdf (repeatable)")
    p_render.add_argument("--sources-dir", action="append", default=[], metavar="DIR",
                           help="folder to fuzzy-search for a document file by name when no --source matches (repeatable)")
    p_render.add_argument("--cookie", default=None, metavar="HEADER",
                           help="raw Cookie header (e.g. BREEZESESSION=...) for servers that require login (URL targets / PDF fetch)")
    p_render.add_argument("--insecure", action="store_true",
                           help="skip TLS certificate verification (old university servers)")
    p_render.add_argument("--document-policy", default="placeholder",
                           choices=["placeholder", "blank", "fetch", "fetch_or_blank"],
                           help="what to show for a shared document with no --source (default: placeholder)")
    p_render.add_argument("--base-url", default=None,
                           help="Adobe Connect server base URL, for --document-policy=fetch* (PDF only - see docs/FINDINGS.md)")
    p_render.add_argument("--clean-work", action="store_true",
                           help="delete the work directory after a successful render (default: keep it, for caching)")
    p_render.add_argument("--force", action="store_true",
                           help="ignore cached intermediate results and redo every stage")
    p_render.add_argument("--browser-channel", default=None, metavar="NAME",
                           help="drive an already-installed browser instead of downloading Playwright's bundled "
                                "Chromium (~120MB) - e.g. --browser-channel chrome (or msedge). Still needs "
                                "`npm install` in render/, just skips `npx playwright install chromium`. "
                                "Run `connect2mp4.py doctor` to see which channels are available on your machine.")
    p_render.add_argument("--x264-crf", type=int, default=None,
                           help="libx264 CRF for the encoded video (default: ffmpeg's own default; lower = better quality, bigger file)")
    p_render.add_argument("--x264-preset", default=None,
                           help="x264 speed preset: ultrafast..medium..slow (default: ffmpeg's own default)")
    p_render.add_argument("--audio-bitrate", type=int, default=64, metavar="KBPS",
                           help="AAC bitrate (kbps, mono) for audio-only segments (default: 64; the old lossless WAV mode was ~8x bigger)")

    # ---- interactive ----
    sub.add_parser(
        "interactive",
        parents=[common],
        help="launch the interactive menu (also runs when invoked with no subcommand)",
    )

    # ---- course ----
    p_course = sub.add_parser(
        "course",
        parents=[common],
        help="batch-build a shareable Course Pack (library shelf + self-contained episodes)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Turn a folder of Adobe Connect archives into ONE offline course pack:\n\n"
            "  library.html        episode shelf with posters, watch progress, continue\n"
            "  sessions/01..NN/    fully self-contained players (each works standalone)\n\n"
            "Watch progress and player settings persist across episodes. Persian-digit\n"
            "filenames like '<course>-s14051-270139881-1_0.zip' are parsed and ordered\n"
            "automatically; unreadable/split archives are reported and skipped.\n\n"
            "SOURCE can be a folder of .zip archives, a single archive, an extracted\n"
            "archive folder, or a pre-built scene.json."
        ),
    )
    p_course.add_argument("source", help="folder of archives, a single .zip / extracted folder, or scene.json")
    p_course.add_argument("-o", "--output", default=None, metavar="DIR",
                          help="course pack output directory (default: <source-stem>_course/ next to the source)")
    p_course.add_argument("--title", default=None,
                          help="override the course title parsed from filenames")
    p_course.add_argument("--no-open", action="store_true",
                          help="do not open library.html in the browser when finished")
    p_course.add_argument("--force", action="store_true",
                          help="re-copy/re-build episodes even if already present in the output pack")
    p_course.add_argument("--audio-bitrate", type=int, default=64, metavar="KBPS",
                          help="AAC bitrate (kbps, mono) for audio-only segments (default: 64)")

    # ---- shelf ----
    p_shelf = sub.add_parser(
        "shelf",
        parents=[common],
        help="build the multi-course home page over all your Course Packs",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "One home page (index.html) over every Course Pack inside a folder:\n\n"
            "  index.html         course cards with live progress, cross-course\n"
            "                     continue hero, watched statistics\n"
            "  <each pack>/       untouched - its shelf grows a back-link\n\n"
            "All packs live under one folder tree, hence one browser origin: watch\n"
            "progress and player settings are shared across courses automatically.\n\n"
            "With --build, subfolders that still contain raw archives (.zip /\n"
            "extracted / scene.json) are packed first - one command, a whole\n"
            "semester."
        ),
    )
    p_shelf.add_argument("parent", help="folder containing course packs (each pack = folder with library.html + manifest.json)")
    p_shelf.add_argument("--build", action="store_true",
                         help="also build course packs for subfolders that still contain raw archives")
    p_shelf.add_argument("--force", action="store_true",
                         help="pass --force down to each course build in --build mode")
    p_shelf.add_argument("--no-open", action="store_true",
                         help="do not open index.html in the browser when finished")

    # ---- gui (Kargah workshop) ----
    p_gui = sub.add_parser(
        "gui",
        parents=[common],
        help="open Kargah (کارگاه) - the visual workshop over the engine",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "A localhost-only web studio: paste/choose a folder of archives, watch the\n"
            "live production line (extract -> parse -> scene -> media -> pack), open the\n"
            "finished shelf, manage jobs. Drives the SAME run_course/run_shelf functions\n"
            "as the CLI - one engine, zero drift.\n\n"
            "Binds 127.0.0.1 on a free port and opens your browser automatically."
        ),
    )
    p_gui.add_argument("-p", "--port", type=int, default=0,
                       help="HTTP port to listen on (default: 0 = choose a free port automatically)")
    p_gui.add_argument("--host", default="127.0.0.1",
                       help="interface address to bind (default: 127.0.0.1 - localhost only)")
    p_gui.add_argument("--no-open", action="store_true",
                       help="do not launch a browser window automatically")

    return parser


def main():
    parser = _build_parser()
    args = parser.parse_args()

    verbose = bool(getattr(args, "verbose", False))
    ui.set_verbose(verbose)

    if args.command in (None, "interactive"):
        sys.exit(interactive.run_interactive())

    if args.command == "doctor":
        sys.exit(0 if doctor.run_doctor() else 1)

    if args.command == "course":
        try:
            course.run_course(
                args.source,
                args.output,
                title=args.title,
                open_browser=not args.no_open,
                force=args.force,
                audio_bitrate=args.audio_bitrate,
            )
        except Exception as e:  # noqa: BLE001
            print()
            ui.error(f"Course build failed: {e}")
            ui.info("Run `connect2mp4.py doctor` if this looks like a missing-tool problem.")
            sys.exit(1)
        return

    if args.command == "shelf":
        try:
            shelf.run_shelf(
                args.parent,
                build=args.build,
                open_browser=not args.no_open,
                force=args.force,
            )
        except Exception as e:  # noqa: BLE001
            print()
            ui.error(f"Shelf build failed: {e}")
            ui.info("Build a course pack first: connect2mp4.py course <folder-of-archives>")
            sys.exit(1)
        return

    if args.command == "gui":
        try:
            gui.serve(host=args.host, port=args.port, open_browser=not args.no_open)
        except KeyboardInterrupt:
            pass
        except OSError as e:
            ui.error(f"could not bind {args.host}:{args.port or '(auto)'} - {e}")
            sys.exit(1)
        return

    if args.command == "play":
        start_ms = args.start_ms
        if start_ms is None and args.start is not None:
            try:
                start_ms = ui.parse_time_to_ms(args.start)
            except ValueError as e:
                ui.error(f"Invalid --start timestamp '{args.start}': {e}")
                sys.exit(2)
        try:
            play.run_play(
                args.target,
                assets_path=args.assets,
                work_dir=args.work_dir,
                host=args.host,
                port=args.port,
                mode=args.mode,
                start_ms=start_ms,
                speed=args.speed,
                autoplay=not args.no_autoplay,
                open_browser=not args.no_open,
                browser_channel=args.browser_channel,
                sources=render.parse_sources(args.source),
                document_policy=args.document_policy,
                base_url=args.base_url,
                keep_work=not args.clean_work,
                force=args.force,
                sources_dirs=args.sources_dir,
                cookie=args.cookie,
                insecure=args.insecure,
                audio_bitrate=args.audio_bitrate,
            )
        except Exception as e:  # noqa: BLE001
            print()
            ui.error(f"Play failed: {e}")
            ui.info("Run `connect2mp4.py doctor` if this looks like a missing-tool problem.")
            sys.exit(1)
        return

    if args.command == "render":
        try:
            targets = render.expand_archive_targets(args.archive)
            batch = len(targets) > 1
            if batch and args.preview is not None:
                ui.warn("--preview applies to every archive in a batch - "
                        "each output will be a preview clip")
            for t_idx, target in enumerate(targets):
                if batch:
                    stem = os.path.splitext(os.path.basename(target))[0]
                    out_arg = os.path.abspath(args.output)
                    if out_arg.lower().endswith(".mp4"):
                        out_i = os.path.join(
                            os.path.dirname(out_arg),
                            f"{os.path.splitext(os.path.basename(out_arg))[0]}_{stem}.mp4")
                    else:
                        os.makedirs(out_arg, exist_ok=True)
                        out_i = os.path.join(out_arg, f"{stem}.mp4")
                    if t_idx:
                        print()
                    ui.info(f"batch {t_idx + 1}/{len(targets)}: {os.path.basename(target)} -> {os.path.basename(out_i)}")
                else:
                    out_i = args.output
                render.run_pipeline(
                    target, out_i,
                    # batch mode: one shared --work-dir would collide across
                    # archives - give each target its own default work dir
                    work_dir=None if batch else args.work_dir,
                    fps=args.fps, mode=args.mode,
                    start_ms=args.start_ms, end_ms=args.end_ms, preview_seconds=args.preview,
                    sources=render.parse_sources(args.source), document_policy=args.document_policy,
                    base_url=args.base_url, keep_work=not args.clean_work, force=args.force,
                    browser_channel=args.browser_channel,
                    sources_dirs=args.sources_dir,
                    cookie=args.cookie, insecure=args.insecure,
                    x264_crf=args.x264_crf, x264_preset=args.x264_preset,
                    audio_bitrate=args.audio_bitrate,
                )
        except Exception as e:  # noqa: BLE001
            print()
            ui.error(f"Render failed: {e}")
            ui.info("Run `connect2mp4.py doctor` if this looks like a missing-tool problem.")
            sys.exit(1)


if __name__ == "__main__":
    main()
