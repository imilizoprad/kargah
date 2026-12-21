"""`connect2mp4.py render` - the full archive -> MP4 pipeline, wrapping the
5 independently-tested stages (lib.parse_connect_archive, render.scene_model,
render.assets, render.capture, render.mux) in one command, with caching so
re-running after tweaking one option (e.g. --fps) doesn't re-parse a 90
minute archive and re-transcode every segment from scratch.

Each stage's result is reused as long as its *fingerprint* (its real inputs
- source file mtimes/sizes, plus whatever CLI options affect that stage)
is unchanged, rather than a fragile plain mtime check - changing --fps
naturally invalidates the capture stage without needing a --force flag,
but a second render of the exact same archive with the exact same options
reuses everything instantly.
"""
import hashlib
import json
import os
import shutil
import sys
import zipfile

from . import ui

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(REPO_ROOT, "lib") not in sys.path:
    sys.path.insert(0, os.path.join(REPO_ROOT, "lib"))
if os.path.join(REPO_ROOT, "render") not in sys.path:
    sys.path.insert(0, os.path.join(REPO_ROOT, "render"))

import net as net_mod  # noqa: E402


def _natural_key(s):
    """'part2' < 'part10' - human file ordering (sibling project port)."""
    import re
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def expand_archive_targets(archive_path):
    """A single target -> list of concrete archive paths (usually length 1).

    Batch mode (sibling project port): a directory that directly contains
    .zip files expands to all of them in natural order - EXCEPT directories
    that are themselves an extracted archive (they contain mainstream.xml).
    """
    if os.path.isdir(archive_path) and not os.path.exists(
            os.path.join(archive_path, "mainstream.xml")):
        zips = sorted(
            (os.path.join(archive_path, f) for f in os.listdir(archive_path)
             if f.lower().endswith(".zip")),
            key=lambda p: _natural_key(os.path.basename(p)))
        if zips:
            return zips
    return [archive_path]


def _fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _dir_fingerprint(path):
    entries = []
    for root, _, files in os.walk(path):
        for f in sorted(files):
            p = os.path.join(root, f)
            st = os.stat(p)
            entries.append([os.path.relpath(p, path), st.st_size, int(st.st_mtime)])
    return _fingerprint(sorted(entries))


def _sources_fingerprint_payload(sources):
    """Include mtime/size of local `--source` files so replacing a slide deck
    invalidates the `assets` stage cache automatically."""
    out = {}
    for key, path in sorted((sources or {}).items()):
        if path and os.path.exists(path):
            st = os.stat(path)
            out[str(key)] = [os.path.abspath(path), st.st_size, int(st.st_mtime)]
        else:
            out[str(key)] = [str(path), None, None]
    return out


class StageCache:
    """One JSON file in work_dir tracking the fingerprint each stage last
    completed successfully with."""
    def __init__(self, work_dir):
        self.path = os.path.join(work_dir, ".stage_fingerprints.json")
        self.data = json.load(open(self.path, encoding="utf-8")) if os.path.exists(self.path) else {}

    def is_fresh(self, stage, fingerprint, output_path):
        prev = self.data.get(stage)
        exists = os.path.exists(output_path)
        fresh = (prev == fingerprint) and exists
        if ui.is_verbose():
            if fresh:
                ui.vlog(f"stage '{stage}': CACHE HIT (fp={fingerprint}, artifact={output_path})", category="cache")
            else:
                reason = (
                    "no prior cache entry"
                    if prev is None
                    else (f"fingerprint changed ({prev} -> {fingerprint})" if prev != fingerprint else f"missing artifact {output_path}")
                )
                ui.vlog(f"stage '{stage}': CACHE MISS ({reason})", category="cache")
        return fresh

    def mark_done(self, stage, fingerprint):
        self.data[stage] = fingerprint
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)
        ui.vlog(f"stage '{stage}': recorded fingerprint {fingerprint} -> {self.path}", category="cache")


def resolve_extracted_dir(archive_path, work_dir):
    """Accepts either a .zip archive or an already-extracted directory."""
    if os.path.isdir(archive_path):
        dir_fp = _dir_fingerprint(archive_path)
        fp = _fingerprint({"kind": "dir", "fp": dir_fp})
        ui.vlog(f"input directory '{archive_path}' -> dir_fp={dir_fp}, archive_fp={fp}", category="extract")
        ui.skipped(f"'{archive_path}' is already a directory - using it directly, no extraction needed")
        return archive_path, fp

    if not os.path.isfile(archive_path):
        raise FileNotFoundError(f"'{archive_path}' is neither a directory nor a file")

    st = os.stat(archive_path)
    zip_fp = _fingerprint({
        "kind": "zip", "path": os.path.abspath(archive_path),
        "size": st.st_size, "mtime": int(st.st_mtime),
    })
    extracted_dir = os.path.join(work_dir, "extracted")
    marker = os.path.join(extracted_dir, ".extracted_from")
    ui.vlog(
        f"archive '{archive_path}' ({ui.human_size(st.st_size)}, mtime={int(st.st_mtime)}) -> fp={zip_fp}",
        category="extract",
    )
    if os.path.isdir(extracted_dir) and os.path.exists(marker) and open(marker, encoding="utf-8").read().strip() == zip_fp:
        ui.vlog(f"extraction cache hit at '{extracted_dir}'", category="extract")
        ui.skipped("extraction (cached, unchanged since last run)")
        return extracted_dir, zip_fp

    with ui.timed(f"Extracting {os.path.basename(archive_path)}"):
        os.makedirs(extracted_dir, exist_ok=True)
        with zipfile.ZipFile(archive_path) as zf:
            infos = zf.infolist()
            total_uncomp = sum(i.file_size for i in infos)
            ui.vlog(
                f"extracting {len(infos)} member(s) ({ui.human_size(total_uncomp)} uncompressed) -> '{extracted_dir}'",
                category="extract",
            )
            zf.extractall(extracted_dir)
        open(marker, "w", encoding="utf-8").write(zip_fp)
    return extracted_dir, zip_fp


def prepare_session_stages(archive_path, work_dir, *, total_steps=5, sources=None,
                            document_policy="placeholder", base_url=None, force=False,
                            include_assets=True, sources_dirs=None, cookie=None,
                            insecure=False, on_stage=None, audio_bitrate=64):
    """Run (with StageCache reuse) steps 1..3 or 1..4 shared by `render`,
    `play`, and `interactive` inspect mode.

    `on_stage(stage_key)` fires once at the start of each pipeline stage with
    one of: "extract", "parse", "scene", "assets" (the visual `gui` workshop
    maps these onto its production-line stations; CLI behavior is untouched
    when it is None).

    Returns dict with `extracted_dir`, `timeline`, `timeline_path`, `scene`,
    `scene_path`, `scene_fp`, and (when `include_assets=True`) `manifest`,
    `assets_json_path`, `assets_fp`, plus `warnings`.
    """
    import parse_connect_archive as pca
    import scene_model
    import assets as assets_mod

    sources = sources or {}
    work_dir = os.path.abspath(work_dir)
    os.makedirs(work_dir, exist_ok=True)
    cache = StageCache(work_dir)
    warnings = []

    # ---- 1. extract ----
    ui.step(1, total_steps, "Extracting archive")
    if on_stage:
        try: on_stage("extract")
        except Exception: pass  # noqa: BLE001 - a progress sink must never kill a build
    extracted_dir, archive_fp = resolve_extracted_dir(archive_path, work_dir)

    # ---- 2. parse ----
    ui.step(2, total_steps, "Parsing archive (AMF0/FLV -> timeline.json)")
    if on_stage:
        try: on_stage("parse")
        except Exception: pass  # noqa: BLE001
    timeline_path = os.path.join(work_dir, "timeline.json")
    parse_fp = _fingerprint({"archive": archive_fp})
    if not force and cache.is_fresh("parse", parse_fp, timeline_path):
        ui.skipped("parse (cached, unchanged since last run)")
        timeline = json.load(open(timeline_path, encoding="utf-8"))
    else:
        if force:
            ui.vlog("forcing re-parse (--force)", category="cache")
        with ui.timed("Parsed archive"):
            timeline = pca.parse_archive(extracted_dir, on_log=ui.make_stage_logger("parse"))
            pca.write_timeline_json(timeline, timeline_path)
            ui.vlog(f"wrote timeline.json ({ui.human_size(os.path.getsize(timeline_path))})", category="parse")
        cache.mark_done("parse", parse_fp)
    if timeline.get("parse_errors"):
        warnings.append(f"{len(timeline['parse_errors'])} parse warning(s) - see timeline.json's parse_errors")
        limit = None if ui.is_verbose() else 5
        for e in timeline["parse_errors"][:limit]:
            ui.warn(f"parse: {e.get('stream')}: {e.get('error')}")
    ui.info(f"{len(timeline.get('people', {}))} attendees, "
            f"duration {timeline.get('meta', {}).get('duration_hms', '?')}")

    # ---- 3. scene ----
    ui.step(3, total_steps, "Building scene model (mode-independent state)")
    if on_stage:
        try: on_stage("scene")
        except Exception: pass  # noqa: BLE001
    scene_path = os.path.join(work_dir, "scene.json")
    scene_fp = _fingerprint({"parse": parse_fp})
    if not force and cache.is_fresh("scene", scene_fp, scene_path):
        ui.skipped("scene model (cached, unchanged since last run)")
        scene = json.load(open(scene_path, encoding="utf-8"))
    else:
        if force:
            ui.vlog("forcing scene rebuild (--force)", category="cache")
        with ui.timed("Built scene model"):
            scene = scene_model.build_scene(timeline, on_log=ui.make_stage_logger("scene"))
            with open(scene_path, "w", encoding="utf-8") as f:
                json.dump(pca.sanitize_for_json(scene), f, ensure_ascii=False, indent=2, allow_nan=False)
            ui.vlog(f"wrote scene.json ({ui.human_size(os.path.getsize(scene_path))})", category="scene")
        cache.mark_done("scene", scene_fp)
    n_docs = len(scene.get("documents", {}))
    ui.info(f"{len(scene.get('pods', {})) - 1} pods, {n_docs} document(s) shared")

    out = {
        "cache": cache,
        "extracted_dir": extracted_dir,
        "archive_fp": archive_fp,
        "timeline": timeline,
        "timeline_path": timeline_path,
        "parse_fp": parse_fp,
        "scene": scene,
        "scene_path": scene_path,
        "scene_fp": scene_fp,
        "warnings": warnings,
    }
    if not include_assets:
        return out

    # ---- 4. assets ----
    ui.step(4, total_steps, "Resolving media + document assets")
    if on_stage:
        try: on_stage("assets")
        except Exception: pass  # noqa: BLE001
    assets_dir = os.path.join(work_dir, "assets")
    assets_json_path = os.path.join(assets_dir, "assets.json")
    assets_fp = _fingerprint({
        "scene": scene_fp,
        "sources": _sources_fingerprint_payload(sources),
        "document_policy": document_policy,
        "base_url": base_url,
        "sources_dirs": sorted(os.path.abspath(os.path.expanduser(d)) for d in (sources_dirs or [])),
        "cookie_set": bool(cookie), "insecure": bool(insecure),
        # v15: audio-only segments are AAC .m4a (was WAV) - the chosen bitrate
        # is a REAL input of this stage, so changing it re-transcodes once and
        # old WAV-era caches invalidate automatically.
        "audio_bitrate": int(audio_bitrate or 64),
        # the annotation extractor's output changed -> re-extract even inside
        # an existing work dir (same stale-cache guard the frame renderer used)
        "annotations_version": getattr(assets_mod.share_annotations, "ANNOTATIONS_VERSION", 0),
    })
    if not force and cache.is_fresh("assets", assets_fp, assets_json_path):
        ui.skipped("assets (cached, unchanged since last run)")
        manifest = json.load(open(assets_json_path, encoding="utf-8"))
    else:
        if force:
            ui.vlog("forcing asset re-resolution (--force)", category="cache")
        with ui.timed("Resolved assets"):
            manifest = assets_mod.resolve_assets(
                scene, extracted_dir, assets_dir, sources=sources,
                document_policy=document_policy, base_url=base_url,
                on_log=ui.make_stage_logger("assets"),
                sources_dirs=sources_dirs, cookie=cookie, insecure=insecure,
                audio_bitrate=audio_bitrate,
            )
            os.makedirs(assets_dir, exist_ok=True)
            with open(assets_json_path, "w", encoding="utf-8") as f:
                json.dump(pca.sanitize_for_json(manifest), f, ensure_ascii=False, indent=2, allow_nan=False)
            ui.vlog(f"wrote assets.json ({ui.human_size(os.path.getsize(assets_json_path))})", category="assets")
        cache.mark_done("assets", assets_fp)
    if manifest.get("warnings"):
        warnings.append(f"{len(manifest['warnings'])} asset warning(s) - see assets.json's warnings")
        limit = None if ui.is_verbose() else 5
        for w in manifest["warnings"][:limit]:
            ui.warn(f"assets: {' '.join(str(w).split())}")
    for ctid, doc in manifest.get("documents", {}).items():
        if doc["resolution"] in ("placeholder", "blank"):
            ui.warn(f"document ctID={ctid} ({doc['label']}): using {doc['resolution']} - no source provided")

    out.update({
        "manifest": manifest,
        "assets_dir": assets_dir,
        "assets_json_path": assets_json_path,
        "assets_fp": assets_fp,
    })
    return out


def run_pipeline(archive_path, output_path, *, work_dir=None, fps=10, mode="faithful",
                  start_ms=None, end_ms=None, preview_seconds=None, sources=None,
                  document_policy="placeholder", base_url=None, keep_work=True, force=False,
                  browser_channel=None, verbose=None, sources_dirs=None, cookie=None,
                  insecure=False, x264_crf=None, x264_preset=None, audio_bitrate=64):
    import capture as capture_mod
    import mux as mux_mod

    if verbose is not None:
        ui.set_verbose(verbose)

    sources = sources or {}
    sources_dirs = sources_dirs or []
    if preview_seconds is not None:
        start_ms, end_ms = 0, preview_seconds * 1000

    output_path = os.path.abspath(output_path)
    work_dir = os.path.abspath(work_dir or (output_path + ".work"))
    os.makedirs(work_dir, exist_ok=True)

    # URL target: download once into work_dir, reuse forever after (sibling
    # project port; a killed download can never poison the cache - lib/net
    # writes atomically and a half-downloaded zip is never cached).
    if net_mod.is_url(archive_path):
        archive_path = net_mod.obtain_zip(
            archive_path, work_dir, cookie=cookie, insecure=insecure,
            on_log=lambda m: ui.info(m),
            on_progress=lambda done, total: print(
                f"\r  {done/1e6:8.1f} MB" + (f" / {total/1e6:.1f} MB" if total else ""),
                end="", flush=True) or (print() if total and done >= total else None),
        )

    ui.banner("connect2mp4 render")
    ui.print_env_diagnostics(REPO_ROOT)
    ui.kv_table([
        ("archive", archive_path), ("output", output_path), ("work dir", work_dir),
        ("mode", mode), ("fps", fps),
        ("range", "full session" if start_ms is None and end_ms is None else f"{start_ms or 0}ms - {end_ms}ms"),
        ("x264", f"crf {x264_crf}, preset {x264_preset}" if x264_crf is not None or x264_preset else "ffmpeg defaults"),
        ("audio", f"AAC {int(audio_bitrate or 64)}k mono (audio-only segments)"),
        ("verbose", "enabled" if ui.is_verbose() else "off"),
    ])

    total_steps = 5
    prep = prepare_session_stages(
        archive_path, work_dir, total_steps=total_steps, sources=sources,
        document_policy=document_policy, base_url=base_url, force=force, include_assets=True,
        sources_dirs=sources_dirs, cookie=cookie, insecure=insecure,
        audio_bitrate=audio_bitrate,
    )
    cache = prep["cache"]
    scene_path = prep["scene_path"]
    assets_json_path = prep["assets_json_path"]
    assets_fp = prep["assets_fp"]
    warnings = prep["warnings"]

    # ---- 5. capture + mux ----
    ui.step(5, total_steps, "Rendering frames + muxing final video")
    frames_dir = os.path.join(work_dir, "frames")
    capture_fp = _fingerprint({"assets": assets_fp, "fps": fps, "mode": mode, "start_ms": start_ms, "end_ms": end_ms,
                               "x264_crf": x264_crf, "x264_preset": x264_preset})
    capture_manifest_path = os.path.join(frames_dir, "capture_manifest.json")
    if not force and cache.is_fresh("capture", capture_fp, capture_manifest_path):
        ui.skipped("frame capture (cached, unchanged since last run)")
    else:
        if force:
            ui.vlog("forcing frame capture (--force)", category="cache")
        with ui.timed("Captured frames"):
            capture_mod.run_capture(
                scene_path, assets_json_path, frames_dir, fps=fps, mode=mode,
                start_ms=start_ms, end_ms=end_ms, make_preview=True,
                browser_channel=browser_channel, on_log=ui.make_stage_logger("capture"),
                x264_crf=x264_crf, x264_preset=x264_preset,
            )
        cache.mark_done("capture", capture_fp)

    with ui.timed("Muxed final video"):
        result = mux_mod.mux_final(
            assets_json_path, frames_dir, output_path, on_log=ui.make_stage_logger("mux")
        )

    if not keep_work:
        ui.vlog(f"removing work_dir '{work_dir}' (--clean-work)", category="cleanup")
        shutil.rmtree(work_dir, ignore_errors=True)

    ui.banner("Done")
    ui.kv_table([
        ("output", output_path),
        ("size", ui.human_size(os.path.getsize(output_path))),
        ("window rendered", f"{result['window_start_ms']}ms - {result['window_end_ms']}ms"),
        ("audio segments mixed", result["audio_segments_mixed"]),
        ("work dir", "removed" if not keep_work else work_dir),
    ])
    if warnings:
        print()
        ui.warn(f"{len(warnings)} warning category(ies) during this render - review above before trusting the output blindly:")
        for w in warnings:
            ui.info(w)
    return result


def parse_sources(pairs):
    sources = {}
    for s in pairs or []:
        ctid, _, path = s.partition("=")
        sources[ctid.strip()] = ui.clean_user_path(path)
    return sources
