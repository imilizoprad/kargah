#!/usr/bin/env python3
"""
connect2mp4 - asset resolution: scene.json (+ archive + optional sources) -> assets.json

Produces everything the player needs that isn't already plain JSON data:

  - audio/video: each track's segments (raw archive .flv files, Nellymoser
    audio / On2 VP6 video - see docs/FINDINGS.md) transcoded to clean,
    seekable files a browser <audio>/<video> element can play directly
    (AAC .m4a for audio-only, H.264/AAC MP4 for anything with video). One output
    file PER SEGMENT, deliberately not stitched into one file across
    reconnect gaps - the player decides what to show (or not) during a gap,
    assets.py doesn't invent filler content.
  - documents: for each shareType `document` (PDF/PPTX) or `wb` (whiteboard)
    entry in scene.json, resolve a background image per page actually
    referenced (from drawn shapes and/or PDF navigation history), through an
    explicit, per-document policy chain - see "Missing source document
    policy" in docs/ARCHITECTURE.md:
      1. provided  - a local source file was given -> rasterize it
      2. fetch     - PDF ONLY (see note below), best-effort download from
                     the archive's recorded downloadUrl against a supplied
                     base_url
      3. placeholder - a clean "page N - source not provided" background at
                     the right aspect ratio, so annotation coordinates still
                     line up
      4. blank     - no background image at all

  IMPORTANT, per explicit product decision: PPTX files can only ever come
  from "provided" (a local file you give us) - Adobe Connect's server does
  not expose the original PPTX for download the way it does for PDFs, so
  the `fetch` step is skipped entirely for `.pptx`/`.ppt` regardless of
  `base_url`. Never attempt it; it cannot work.

  A `wb` (pure whiteboard, no source document) entry needs no background
  resolution at all - only `nativeWidth`/`nativeHeight` for the player's
  canvas, which scene.json already carries. Note a PDF's own annotation
  overlay shapes already live under *the PDF's own* document entry in
  scene.json (see docs/FINDINGS.md's pod-continuity/document-model notes) -
  there is no separate "ctID 14" entry to resolve; drawing shapes and PDF
  background share one page entry by design.

  Rasterized/placeholder images are produced at their own natural
  resolution (preserving the real document's aspect ratio) - the PLAYER is
  responsible for fitting that image into the `nativeWidth`x`nativeHeight`
  coordinate space the whiteboard shapes are normalized against (typically
  by letterboxing/pillarboxing), not assets.py. Rendering and asset
  production are kept decoupled on purpose.

Usage:
    python3 assets.py <scene.json> <extracted_archive_dir> <out_dir> [options]
"""
import argparse
import difflib
import json
import os
import re
import shlex
import shutil
import ssl
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parse_connect_archive import sanitize_for_json  # noqa: E402
import share_annotations  # noqa: E402 - the old project's exact annotation logic (parsing + extraction)

DEFAULT_FONT = "DejaVu Sans"
PLACEHOLDER_BG = "0xECEFF4"
PLACEHOLDER_FG = "0x4C566A"

# Connect FLVs are written while the stream is still open, so parts regularly
# end mid-frame or carry damaged VP6 packets (and reconnect blips are a few
# hundred bytes of garbage). These input flags tell ffmpeg to keep decoding
# instead of stopping at the first bad packet, and to rebuild missing/out-of-
# order timestamps - ported from the battle-tested sibling project.
TOLERANT_INPUT_FLAGS = ["-err_detect", "ignore_err", "-fflags", "+genpts+igndts",
                        "-analyzeduration", "100M", "-probesize", "100M"]

# Decoder complaints that are normal noise on damaged Connect streams. When a
# transcode fails, these are NOT the interesting lines - they would otherwise
# drown out the one line that names the real cause.
BENIGN_FFMPEG_MESSAGES = ("error submitting packet to decoder", "end of ac stream",
                          "get_buffer() failed", "invalid data found when processing input",
                          "pic->data[*]!=null", "in get_buffer_internal",
                          "packet corrupt", "corrupt input packet", "corrupt decoded frame",
                          "illegal dc", "illegal ac vlc", "error at mb", "error while decoding",
                          "concealing", "non-monotonous dts", "application provided invalid",
                          "last message repeated", "buffers queued in")


def which(cmd):
    return shutil.which(cmd) is not None


def _fmt_cmd(cmd):
    return subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd)


def run(cmd, timeout=180, log=None):
    if log:
        log(f"$ {_fmt_cmd(cmd)}")
    t0 = time.monotonic()
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if log:
        log(f"  -> exit={r.returncode} in {time.monotonic() - t0:.2f}s")
    return r


# ---------------------------------------------------------------- audio/video

def _ffmpeg_error_tail(stderr):
    """ffmpeg's stderr is mostly banner/config noise; the old
    r.stderr[-2000:] truncated to the middle of the banner and hid the real
    reason (real-world case: tiny reconnect-blip FLVs failing with
    'Output file does not contain any stream' buried under the banner).
    Keep the lines that actually explain the failure.

    Damaged Connect streams also produce hundreds of per-packet decoder
    complaints that are EXPECTED (see BENIGN_FFMPEG_MESSAGES). They are
    suppressed ONLY while at least one informative non-benign line exists;
    boilerplate wrappers like 'Error opening input file X' don't count as
    informative - when they're all there is, the benign lines ARE the cause
    (e.g. a header-only blip FLV failing to open at all) and stay visible."""
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()]
    keywords = ("error", "invalid", "does not contain", "could not",
                "unable", "corrupt", "no stream")
    interesting = [ln for ln in lines if any(k in ln.lower() for k in keywords)]
    if not interesting:
        return " | ".join(lines[-3:])[-600:]
    benign = [ln for ln in interesting
              if any(b in ln.lower() for b in BENIGN_FFMPEG_MESSAGES)]
    wrappers = [ln for ln in interesting
                if ln.lower().startswith("error opening input file")
                or ln.lower().startswith("error opening output file")]
    informative = [ln for ln in interesting
                   if ln not in benign and ln not in wrappers]
    if informative:
        n_suppressed = len(interesting) - len(informative)
        picked = informative[-6:]
        if n_suppressed:
            picked.append(f"(+{n_suppressed} damaged-packet decoder message(s) suppressed)")
        return " | ".join(picked)[-600:]
    # nothing informative beyond wrappers/benign: show everything (last lines)
    return " | ".join(interesting[-6:])[-600:]


def _duration_from_packets(src_path):
    """End of the last packet - fallback for Connect FLVs whose header
    carries no duration (common on streams cut off mid-write). Reads packet
    headers only, decodes nothing."""
    try:
        r = run(["ffprobe", "-v", "error", "-show_entries", "packet=pts_time,duration_time",
                 "-of", "csv=p=0", src_path], timeout=300)
    except Exception:  # noqa: BLE001
        return 0.0
    last = 0.0
    for line in (r.stdout or "").splitlines():
        values = [v for v in line.split(",") if v and v != "N/A"]
        try:
            if len(values) == 2:
                last = max(last, float(values[0]) + float(values[1]))
            elif values:
                last = max(last, float(values[0]))
        except ValueError:
            continue
    return last


def _probe_segment(src_path):
    """ffprobe once per segment -> (video_codec_name, has_audio_stream,
    duration_s). Returns (None, False, None) if ffprobe is missing or the
    file is unreadable - callers fall back to conservative behavior and
    never crash on a bad probe. Headerless FLVs fall back to a packet scan
    for their duration (affects only the scaled transcode timeout, but a
    real duration beats the 300s floor)."""
    if not which("ffprobe"):
        return None, False, None
    r = run(["ffprobe", "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", src_path], timeout=60)
    if r.returncode != 0 or not r.stdout:
        return None, False, None
    try:
        info = json.loads(r.stdout)
    except ValueError:
        return None, False, None
    video_codec, has_audio = None, False
    for s in info.get("streams", []):
        if s.get("codec_type") == "video" and video_codec is None:
            video_codec = s.get("codec_name")
        elif s.get("codec_type") == "audio":
            has_audio = True
    duration = None
    try:
        duration = float((info.get("format") or {}).get("duration"))
    except (TypeError, ValueError):
        pass
    if not duration or duration <= 0:
        duration = _duration_from_packets(src_path) or None
    return video_codec, has_audio, duration


_HW_ENCODER = {"probed": False, "name": None, "flags": []}


def _pick_hw_encoder(log=None):
    """Probe once per process for a usable hardware H.264 encoder (QSV on
    most laptop iGPUs, NVENC on NVIDIA, AMF on AMD). The probe is a real
    1-frame encode, not just an encoder-name listing, so driver-level
    breakage degrades cleanly to libx264. Set CONNECT2MP4_NO_HW=1 to force
    the software path (support/diagnostics escape hatch)."""
    if _HW_ENCODER["probed"]:
        return _HW_ENCODER["name"]
    _HW_ENCODER["probed"] = True
    if os.environ.get("CONNECT2MP4_NO_HW"):
        if log:
            log("CONNECT2MP4_NO_HW set - hardware encoders disabled")
        return None
    candidates = [
        ("h264_qsv", ["-global_quality", "23"]),                      # Intel iGPU
        ("h264_nvenc", ["-preset", "p4", "-cq", "23", "-b:v", "0"]),  # NVIDIA
        ("h264_amf", ["-quality", "speed"]),                          # AMD
    ]
    for name, flags in candidates:
        r = run(["ffmpeg", "-v", "error", "-f", "lavfi",
                 "-i", "color=c=black:s=64x64:d=0.1", "-frames:v", "1",
                 "-c:v", name] + flags + ["-f", "null", "-"], timeout=30)
        if r.returncode == 0:
            _HW_ENCODER["name"] = name
            _HW_ENCODER["flags"] = flags
            if log:
                log(f"hardware H.264 encoder available: {name}")
            return name
    if log:
        log("no working hardware H.264 encoder - using libx264")
    return None


def transcode_segment(src_path, out_path, has_video, log=None, audio_bitrate=64):
    """One archive stream file -> one clean, seekable output file.
    Audio-only -> AAC .m4a (mono, `audio_bitrate` kbps). Nellymoser is a
    ~24 kbps speech codec, so 64 kbps mono AAC is transparent for classroom
    audio while shrinking a 90-minute track from ~476 MB of 44.1 kHz PCM to
    ~43 MB - and every browser (and ffmpeg's amix during mux) decodes AAC
    natively, so the mix path is unchanged. Anything with video -> H.264/AAC
    MP4 (native <video> seeking; VP6-in-FLV is awkward for browsers,
    transcoding once up front is much simpler than asking a player to deal
    with it).

    Speed + robustness (found in the field: a 94-min session whose
    screenshare transcode outran the old flat 180s timeout and, uncaught,
    crashed the entire assets stage):
      - source video already H.264 (newer Connect rooms publish AVC,
        videocodecid 7) -> stream-copy remux; seconds instead of minutes,
        zero generational loss
      - otherwise use a hardware encoder when the machine has one, else
        libx264 -preset superfast -crf 21 (screenshare content is mostly
        static; veryfast/-crf 20 cost 2-4x the time for no visible gain)
      - the subprocess timeout scales with source duration, and a timeout
        is a graceful per-segment failure instead of a pipeline crash
    """
    src_codec, src_has_audio, duration_s = _probe_segment(src_path)

    if has_video:
        if src_codec == "h264":
            vflags = ["-c:v", "copy", "-avoid_negative_ts", "make_zero"]
            how = "remux (source video already H.264)"
        else:
            hw_name = _pick_hw_encoder(log=log)
            if hw_name:
                vflags = (["-c:v", hw_name] + _HW_ENCODER["flags"]
                          + ["-pix_fmt", "yuv420p"])
                how = f"transcode via hardware encoder {hw_name}"
            else:
                vflags = ["-c:v", "libx264", "-preset", "superfast",
                          "-crf", "21", "-pix_fmt", "yuv420p"]
                how = "transcode via libx264 superfast"
        cmd = ["ffmpeg", "-y", "-v", "error", *TOLERANT_INPUT_FLAGS, "-i", src_path] + vflags
        if src_has_audio:
            cmd += ["-c:a", "aac", "-b:a", "96k"]
        cmd += ["-movflags", "+faststart", out_path]
    else:
        br = int(audio_bitrate) if audio_bitrate else 64
        br = max(32, min(192, br))
        cmd = ["ffmpeg", "-y", "-v", "error", *TOLERANT_INPUT_FLAGS, "-i", src_path, "-vn",
               "-c:a", "aac", "-b:a", f"{br}k", "-ar", "44100", "-ac", "1", out_path]
        how = f"audio-only -> m4a (AAC {br}k mono)"

    # 6x realtime + 120s (min 300s) is far above what a healthy encode needs
    # (HW: tens of x realtime; libx264 on ~5-fps screen content: 10-30x)
    # while still catching a genuinely wedged ffmpeg.
    timeout = max(300, int((duration_s or 0) * 6) + 120)
    if log:
        log(f"  {how}, source {duration_s or '?'}s -> timeout {timeout}s")
    try:
        r = run(cmd, timeout=timeout, log=log)
    except subprocess.TimeoutExpired:
        try:
            os.remove(out_path)
        except OSError:
            pass
        return False, (f"transcode exceeded {timeout}s "
                       f"(source duration {duration_s or '?'}s) - killed")
    return r.returncode == 0, None if r.returncode == 0 else _ffmpeg_error_tail(r.stderr)


def resolve_tracks(scene, extracted_dir, out_dir, warnings, log=None, audio_bitrate=64):
    out = {"audio": [], "video": [], "screenshare": []}
    media_dir = os.path.join(out_dir, "media")
    os.makedirs(media_dir, exist_ok=True)

    for kind in ("audio", "video", "screenshare"):
        for track in scene["tracks"][kind]:
            track_out = {"id": track["id"], "streamId": track["streamId"],
                         "publisherPersonId": track.get("publisherPersonId"),
                         "publisherName": track.get("publisherName"),
                         "segments": []}
            if log:
                log(f"resolving {kind} track {track['id']} ({len(track['segments'])} segment(s), publisher={track.get('publisherName')!r})")
            for i, seg in enumerate(track["segments"]):
                src = os.path.join(extracted_dir, f"{seg['streamFile']}.flv")
                seg_out = {"start_ms": seg["start_ms"], "end_ms": seg["end_ms"],
                           "has_video": seg["has_video"], "has_audio": seg["has_audio"],
                           "file": None, "ok": False}
                if not os.path.exists(src):
                    seg_out["error"] = f"source file missing: {src}"
                    warnings.append(seg_out["error"])
                    if log:
                        log(f"  segment #{i} ({seg['streamFile']}.flv): MISSING on disk")
                    track_out["segments"].append(seg_out)
                    continue
                ext = "mp4" if seg["has_video"] else "m4a"
                out_name = f"{track['id']}_seg{i}.{ext}"
                out_path = os.path.join(media_dir, out_name)
                if log:
                    log(f"  segment #{i}: {os.path.basename(src)} ({os.path.getsize(src):,} B) -> {out_name}")
                ok, err = transcode_segment(src, out_path, seg["has_video"], log=log,
                                            audio_bitrate=audio_bitrate)
                seg_out["ok"] = ok
                if ok:
                    seg_out["file"] = os.path.relpath(out_path, out_dir).replace("\\", "/")
                    if log:
                        log(f"  segment #{i} ready: {seg_out['file']} ({os.path.getsize(out_path):,} B)")
                else:
                    seg_out["error"] = err
                    warnings.append(f"{seg['streamFile']}: transcode failed - {err[:200] if err else ''}")
                    if log:
                        log(f"  segment #{i} FAILED: {err}")
                track_out["segments"].append(seg_out)
            out[kind].append(track_out)
    return out


# ---------------------------------------------------------------- documents

def pdf_page_count(pdf_path):
    r = run(["pdfinfo", pdf_path])
    if r.returncode != 0:
        return None
    m = re.search(r"^Pages:\s+(\d+)", r.stdout, re.MULTILINE)
    return int(m.group(1)) if m else None


def pdf_page_sizes(pdf_path):
    """Per-page MEDIA SIZE in PDF points, {0-indexed page: (w, h)} - the
    coordinate space AC's PDF-overlay whiteboard strokes are recorded in
    (v6: pixel registration of a real archive against the AC reference
    proved the page-rect mapping reproduces AC's own layout to ~1.6px,
    e.g. a 16:9 PowerPoint deck exported at 960x540 pt). None when
    pdfinfo is unavailable or parses nothing."""
    try:
        r = run(["pdfinfo", "-f", "1", "-l", "10000", pdf_path])
    except Exception:
        return None
    if r.returncode != 0:
        return None
    sizes = {}
    for m in re.finditer(r"^Page\s+(\d+) size:\s*([\d.]+)\s*x\s*([\d.]+)\s+pts",
                         r.stdout, re.MULTILINE):
        sizes[int(m.group(1)) - 1] = (float(m.group(2)), float(m.group(3)))
    return sizes or None


def rasterize_pdf(pdf_path, out_dir, basename, width_px=1600, log=None):
    """All pages (we don't know in advance which ones will be scrubbed to -
    poppler is fast enough that rasterizing a whole deck is cheap)."""
    os.makedirs(out_dir, exist_ok=True)
    prefix = os.path.join(out_dir, basename)
    r = run(["pdftoppm", "-png", "-scale-to-x", str(width_px), "-scale-to-y", "-1", pdf_path, prefix], log=log)
    if r.returncode != 0:
        return None, r.stderr[-2000:]
    pages = {}
    for f in sorted(os.listdir(out_dir)):
        m = re.match(re.escape(os.path.basename(basename)) + r"-(\d+)\.png$", f)
        if m:
            pages[int(m.group(1)) - 1] = os.path.join(out_dir, f)  # 0-indexed, matches scene.json pages
    return pages, None


def convert_pptx_to_pdf(pptx_path, out_dir, log=None):
    """LibreOffice headless. Needs SAL_USE_VCLPLUGIN=svp and an isolated
    profile dir to run reliably/concurrently in a minimal/sandboxed
    environment - see docs/FINDINGS.md for the validation that found this."""
    os.makedirs(out_dir, exist_ok=True)
    profile_dir = os.path.join(out_dir, f".lo_profile_{os.getpid()}")
    env = dict(os.environ, SAL_USE_VCLPLUGIN="svp")
    cmd = ["soffice", "--headless", "--invisible", "--nologo",
           f"-env:UserInstallation=file://{profile_dir}",
           "--convert-to", "pdf", "--outdir", out_dir, pptx_path]
    if log:
        log(f"$ {_fmt_cmd(cmd)}")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, env=env)
    finally:
        shutil.rmtree(profile_dir, ignore_errors=True)
    out_pdf = os.path.join(out_dir, os.path.splitext(os.path.basename(pptx_path))[0] + ".pdf")
    if r.returncode == 0 and os.path.exists(out_pdf):
        return out_pdf, None
    return None, (r.stderr or r.stdout)[-2000:]


def _sanitize_for_drawtext(text):
    """ffmpeg filtergraph syntax treats ':' ''' '\\' ',' '[' ']' as special -
    a label/filename can contain any of these. Replace rather than attempt
    full escaping, since this is a best-effort placeholder, not content
    that needs to render byte-perfect."""
    for ch in ("\\", "'", ":", ",", "[", "]"):
        text = text.replace(ch, " ")
    return " ".join(text.split())


def generate_placeholder_image(out_path, width_px, height_px, text, log=None):
    """ffmpeg's drawtext does not wrap or auto-shrink text to fit - a long
    filename (confirmed real: 'Database-System-Concepts-7th-Edition-
    www.EBooksWorld.ir.pdf', session 3) silently overflows the canvas and
    gets cut off at both edges. Caught by actually screenshotting a
    rendered frame, not by reading the code - see docs/FINDINGS.md. Fixed
    two ways: shrink the font to fit the estimated text width, and wrap
    onto a second line if it would still be too small to read."""
    width_px, height_px = max(int(width_px or 800), 100), max(int(height_px or 600), 100)
    avg_char_width_ratio = 0.56  # DejaVu Sans, rough average advance width / fontsize
    max_text_width = width_px * 0.9
    min_fontsize = 12
    max_fontsize = max(width_px // 28, min_fontsize)

    fontsize = max_fontsize
    lines = [text]
    est_width = len(text) * fontsize * avg_char_width_ratio
    if est_width > max_text_width:
        fontsize = max(min_fontsize, int(max_text_width / (len(text) * avg_char_width_ratio)))
        if fontsize == min_fontsize and len(text) > 40:
            # still won't fit even at the minimum readable size - wrap once
            mid = len(text) // 2
            split_at = text.rfind(" ", 0, mid) if " " in text[:mid] else -1
            split_at = split_at if split_at > 0 else mid
            lines = [text[:split_at].strip(), text[split_at:].strip()]
            longest = max(len(l) for l in lines)
            fontsize = max(min_fontsize, min(max_fontsize, int(max_text_width / (longest * avg_char_width_ratio))))

    line_gap = int(fontsize * 1.3)
    total_h = line_gap * len(lines)
    draw_filters = []
    for i, line in enumerate(lines):
        y_offset = f"(h-{total_h})/2+{i * line_gap}"
        draw_filters.append(
            f"drawtext=font='{DEFAULT_FONT}':text='{line}':fontcolor={PLACEHOLDER_FG}:"
            f"fontsize={fontsize}:x=(w-text_w)/2:y={y_offset}:"
            f"box=1:boxcolor=0xFFFFFF@0.6:boxborderw=14")
    vf = ",".join(draw_filters)
    r = run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={PLACEHOLDER_BG}:s={width_px}x{height_px}",
             "-vf", vf, "-frames:v", "1", "-update", "1", out_path], log=log)
    return r.returncode == 0, r.stderr[-1000:] if r.returncode != 0 else None


def fetch_pdf(download_url_path, base_url, out_path, cookie=None, insecure=False):
    """PDF ONLY - see this module's docstring for why PPTX never reaches
    here. Best-effort: the original server is very likely gone, and some
    Connect servers require a login session - pass the browser's
    BREEZESESSION cookie (--cookie) and/or --insecure for ancient TLS.
    The download is atomic (.part + rename) and a server that answers with
    an HTML login page instead of a PDF is reported as such."""
    if not base_url:
        return False, "no base_url supplied"
    url = base_url.rstrip("/") + "/" + download_url_path.lstrip("/")
    headers = {"User-Agent": "connect2mp4/0.1"}
    if cookie:
        headers["Cookie"] = cookie
    ctx = None
    if insecure:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            ctx.minimum_version = ssl.TLSVersion.TLSv1
            ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
        except Exception:  # noqa: BLE001
            pass
    part = out_path + ".part"
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype:
                return False, f"server returned HTML (login page?) instead of a file for {url}"
            with open(part, "wb") as f:
                shutil.copyfileobj(resp, f)
        if os.path.getsize(part) == 0:
            return False, f"server returned an empty file for {url}"
        os.replace(part, out_path)
        return True, None
    except Exception as e:  # noqa: BLE001
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
        return False, str(e)


def guess_extension(doc):
    label = (doc.get("label") or "").lower()
    dd = doc.get("documentDescriptor") or {}
    for candidate in (label, str(dd.get("downloadUrl", "")).lower()):
        if candidate.endswith(".pptx") or candidate.endswith(".ppt"):
            return "pptx"
        if candidate.endswith(".pdf"):
            return "pdf"
    return None


def referenced_pages(doc):
    pages = {int(p) for p in doc["pages"].keys()}
    for st in doc.get("pdf_state", []):
        memento = st.get("memento") or {}
        for key in ("tPgNum", "bPgNum"):
            if key in memento:
                try:
                    pages.add(int(memento[key]))
                except (TypeError, ValueError):
                    pass
    return pages or {0}


def _natural_key(s):
    """'part2' < 'part10' - human file ordering, ported from the sibling project."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def _norm_label(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def fuzzy_find_source(label, sources_dirs, log=None):
    """Best pdf/pptx in `sources_dirs` whose filename resembles the document
    label (difflib ratio on normalized stems), or None. Ported from the
    sibling project's slide-picker search: recordings name documents after
    the uploaded file, so a filename similarity match is usually exactly the
    deck the teacher showed."""
    if not sources_dirs or not label:
        return None, 0.0
    target = _norm_label(label)
    if len(target) < 4:
        return None, 0.0
    best_path, best_ratio = None, 0.0
    for d in sources_dirs:
        d = os.path.expanduser(d)
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if not f.lower().endswith((".pdf", ".pptx", ".ppt")):
                continue
            ratio = difflib.SequenceMatcher(None, target, _norm_label(os.path.splitext(f)[0])).ratio()
            if ratio > best_ratio:
                best_path, best_ratio = os.path.join(d, f), ratio
    if best_path and best_ratio >= 0.60:
        if log:
            log(f"  fuzzy source match: '{best_path}' (similarity {best_ratio:.2f} vs '{label}')")
        return best_path, best_ratio
    return None, best_ratio


def _cached_raster(doc_dir, source_pdf, width_px):
    """Return {page_idx: path} from a previous pdftoppm run if the recorded
    source file (path/size/mtime) and width still match - skips re-rasterizing
    an unchanged deck on every re-render. Marker file records the inputs."""
    marker = os.path.join(doc_dir, ".raster_cache.json")
    if not os.path.isfile(marker):
        return None
    try:
        meta = json.load(open(marker, encoding="utf-8"))
        st = os.stat(source_pdf)
        now = [os.path.abspath(source_pdf), st.st_size, int(st.st_mtime), int(width_px)]
        if meta.get("input") != now:
            return None
        pages = {int(k): os.path.join(doc_dir, v) for k, v in (meta.get("pages") or {}).items()}
        if not pages or not all(os.path.isfile(p) for p in pages.values()):
            return None
        return pages
    except Exception:  # noqa: BLE001
        return None


def _write_raster_marker(doc_dir, source_pdf, width_px, pages):
    try:
        st = os.stat(source_pdf)
        meta = {"input": [os.path.abspath(source_pdf), st.st_size, int(st.st_mtime), int(width_px)],
                "pages": {str(k): os.path.basename(v) for k, v in pages.items()}}
        with open(os.path.join(doc_dir, ".raster_cache.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f)
    except Exception:  # noqa: BLE001
        pass


def resolve_document(ctid, doc, out_dir, sources, policy, base_url, warnings, log=None,
                     sources_dirs=None, cookie=None, insecure=False):
    entry = {
        "shareType": doc["shareType"], "label": doc.get("label"),
        "nativeWidth": doc.get("nativeWidth"), "nativeHeight": doc.get("nativeHeight"),
        "resolution": None, "pages": {},
    }

    if doc["shareType"] == "wb":
        # Pure whiteboard - no background needed UNLESS the user supplied a
        # source for it (the old project let every Share-pod document,
        # whiteboards included, go through the slide chain: whiteboards drawn
        # on top of a PDF/PPT deck are common). If a source exists, rasterize
        # it into pages exactly like a `document` share; otherwise the legacy
        # renderer draws its own white page + "slide N not available" label,
        # exactly like the old project.
        provided_path = sources.get(str(ctid)) or sources.get(doc.get("label"))
        fuzzy_path = None
        if not provided_path and sources_dirs:
            fuzzy_path, _ratio = fuzzy_find_source(doc.get("label"), sources_dirs, log=log)
        source = provided_path if provided_path and os.path.exists(provided_path) else fuzzy_path
        if not source:
            entry["resolution"] = "n/a (pure whiteboard, no source document)"
            if log:
                log(f"document ctID={ctid} ({doc.get('label')!r}): pure whiteboard -> no background image needed")
            return entry
        if log:
            log(f"document ctID={ctid} ({doc.get('label')!r}): whiteboard with user-provided source '{source}'")
        doc_dir = os.path.join(out_dir, "docs", f"ctID_{ctid}")
        source_pdf = None
        if str(source).lower().endswith((".pptx", ".ppt")):
            source_pdf, err = convert_pptx_to_pdf(source, doc_dir, log=log)
            if not source_pdf:
                warnings.append(f"ctID {ctid}: provided PPTX failed to convert - {err}")
        else:
            source_pdf = source
        if source_pdf:
            pages, err = rasterize_pdf(source_pdf, doc_dir, "page", log=log)
            if pages:
                entry["resolution"] = "provided (whiteboard source)"
                for idx, path in pages.items():
                    entry["pages"][str(idx)] = {"background": os.path.relpath(path, out_dir).replace("\\", "/"),
                                                "source": entry["resolution"]}
            else:
                warnings.append(f"ctID {ctid}: whiteboard source rasterization failed - {err}")
        return entry
    if doc["shareType"] != "document":
        entry["resolution"] = f"n/a (shareType={doc['shareType']!r} has no document background)"
        if log:
            log(f"document ctID={ctid}: shareType={doc['shareType']!r} -> skipping background")
        return entry

    doc_dir = os.path.join(out_dir, "docs", f"ctID_{ctid}")
    ext = guess_extension(doc)
    pages_needed = referenced_pages(doc)
    source_pdf = None
    if log:
        log(f"document ctID={ctid} ({doc.get('label')!r}): ext={ext} policy={policy} referenced_pages={sorted(pages_needed)}")

    # 1. provided
    provided_path = sources.get(str(ctid)) or sources.get(doc.get("label"))
    if provided_path and os.path.exists(provided_path):
        if log:
            log(f"  ctID={ctid}: using provided local source '{provided_path}'")
        if provided_path.lower().endswith((".pptx", ".ppt")):
            source_pdf, err = convert_pptx_to_pdf(provided_path, doc_dir, log=log)
            if not source_pdf:
                warnings.append(f"ctID {ctid}: provided PPTX failed to convert - {err}")
        else:
            source_pdf = provided_path
        if source_pdf:
            entry["resolution"] = "provided"

    # 1.5 fuzzy local search - the sibling project's slide-picker idea: look
    # in user-supplied folders for a file whose NAME resembles the document
    # label (recordings name documents after the uploaded file).
    if not source_pdf and sources_dirs:
        fuzzy_path, ratio = fuzzy_find_source(doc.get("label"), sources_dirs, log=log)
        if fuzzy_path:
            if fuzzy_path.lower().endswith((".pptx", ".ppt")):
                converted, err = convert_pptx_to_pdf(fuzzy_path, doc_dir, log=log)
                if converted:
                    source_pdf, entry["resolution"] = converted, f"fuzzy-matched ({ratio:.2f})"
                else:
                    warnings.append(f"ctID {ctid}: fuzzy-matched PPTX failed to convert - {err}")
            else:
                source_pdf, entry["resolution"] = fuzzy_path, f"fuzzy-matched ({ratio:.2f})"

    # 2. fetch - PDF only, never PPTX (see module docstring)
    if not source_pdf and ext == "pdf" and policy in ("fetch", "fetch_or_placeholder", "fetch_or_blank"):
        dd = doc.get("documentDescriptor") or {}
        download_url = dd.get("downloadUrl")
        if download_url:
            os.makedirs(doc_dir, exist_ok=True)
            candidate = os.path.join(doc_dir, "fetched.pdf")
            if log:
                log(f"  ctID={ctid}: attempting PDF fetch from base_url={base_url!r} path={download_url!r}")
            ok, err = fetch_pdf(download_url, base_url, candidate, cookie=cookie, insecure=insecure)
            if ok:
                source_pdf, entry["resolution"] = candidate, "fetched"
                if log:
                    log(f"  ctID={ctid}: fetched PDF ok ({os.path.getsize(candidate):,} B)")
            else:
                warnings.append(f"ctID {ctid}: fetch failed - {err}")
                if log:
                    log(f"  ctID={ctid}: fetch failed - {err}")
    elif not source_pdf and ext == "pptx" and policy.startswith("fetch"):
        warnings.append(f"ctID {ctid}: fetch requested but this is a PPTX - "
                         f"the server never exposes the original PPTX for download, skipping fetch")
        if log:
            log(f"  ctID={ctid}: skipping server fetch (PPTX originals are never exposed by Adobe Connect)")

    # Rasterize whatever we found (with a per-document raster cache: an
    # unchanged source at the same width is never re-rasterized)
    if source_pdf:
        # v6: the page's own point size - the coordinate space the PDF
        # overlay's whiteboard strokes are recorded in. Attached to every
        # page entry regardless of the raster cache state (pdfinfo is cheap).
        page_sizes = pdf_page_sizes(source_pdf)
        if page_sizes and log:
            sample = sorted(page_sizes.items())[0]
            log(f"  ctID={ctid}: page point size {sample[1][0]:g}x{sample[1][1]:g} "
                f"(pdfinfo, {len(page_sizes)} page(s)) - overlay stroke space")
        cached_pages = _cached_raster(doc_dir, source_pdf, 1600)
        if cached_pages:
            if log:
                log(f"  ctID={ctid}: raster cache hit ({len(cached_pages)} page(s), source unchanged)")
            for idx, path in cached_pages.items():
                entry["pages"][str(idx)] = {"background": os.path.relpath(path, out_dir).replace("\\", "/"),
                                             "source": entry["resolution"]}
                if page_sizes and idx in page_sizes:
                    entry["pages"][str(idx)]["nativeW"] = page_sizes[idx][0]
                    entry["pages"][str(idx)]["nativeH"] = page_sizes[idx][1]
            return entry
        pages, err = rasterize_pdf(source_pdf, doc_dir, "page", log=log)
        if pages:
            _write_raster_marker(doc_dir, source_pdf, 1600, pages)
            for idx, path in pages.items():
                entry["pages"][str(idx)] = {"background": os.path.relpath(path, out_dir).replace("\\", "/"),
                                             "source": entry["resolution"]}
                if page_sizes and idx in page_sizes:
                    entry["pages"][str(idx)]["nativeW"] = page_sizes[idx][0]
                    entry["pages"][str(idx)]["nativeH"] = page_sizes[idx][1]
            if log:
                log(f"  ctID={ctid}: rasterized {len(pages)} page(s) via pdftoppm")
            return entry
        warnings.append(f"ctID {ctid}: rasterization failed - {err}")
        source_pdf = None

    # 3/4. placeholder or blank. Note: a PPTX skipping the fetch *attempt*
    # above (it can never work - see module docstring) does not change this
    # decision; `policy="fetch"` still means "fall back to a placeholder",
    # same as a PDF whose fetch attempt failed. Only an explicit *_blank
    # policy, or "blank" itself, produces no background image at all.
    use_blank = policy in ("blank", "fetch_or_blank")
    width = doc.get("nativeWidth") or 800
    height = doc.get("nativeHeight") or 600
    entry["resolution"] = "blank" if use_blank else "placeholder"
    if log:
        log(f"  ctID={ctid}: falling back to {entry['resolution']} ({width}x{height}) for {len(pages_needed)} page(s)")
    for page_idx in sorted(pages_needed):
        if use_blank:
            entry["pages"][str(page_idx)] = {"background": None, "source": "blank"}
            continue
        os.makedirs(doc_dir, exist_ok=True)
        img_path = os.path.join(doc_dir, f"placeholder-{page_idx}.png")
        label = doc.get("label") or f"ctID {ctid}"
        text = _sanitize_for_drawtext(f"Page {page_idx + 1} of {label} - source not provided")
        ok, err = generate_placeholder_image(img_path, width, height, text, log=log)
        if ok:
            entry["pages"][str(page_idx)] = {
                "background": os.path.relpath(img_path, out_dir).replace("\\", "/"),
                "source": "placeholder",
            }
        else:
            warnings.append(f"ctID {ctid} page {page_idx}: placeholder generation failed - {err}")
            entry["pages"][str(page_idx)] = {"background": None, "source": "blank (placeholder generation failed)"}
    return entry


def resolve_assets(scene, extracted_dir, out_dir, sources=None, document_policy="placeholder",
                    base_url=None, verbose=False, on_log=None, sources_dirs=None,
                    cookie=None, insecure=False, audio_bitrate=64):
    """`sources` maps ctID (as string) or document label -> local file path
    (.pdf or .pptx/.ppt). `sources_dirs` is an optional list of folders to
    fuzzy-search for a document file by label when no explicit source matches
    (the sibling project's slide-picker idea). `document_policy` is the
    fallback chain to use once "provided" doesn't apply: 'fetch' (PDF only,
    then placeholder for anything that still has no background),
    'fetch_or_blank', 'placeholder', or 'blank'. `cookie`/`insecure` apply to
    server fetches (--cookie / --insecure)."""
    log = on_log if on_log is not None else ((lambda msg: print(f"  [assets] {msg}")) if verbose else None)
    sources = sources or {}
    sources_dirs = sources_dirs or []
    os.makedirs(out_dir, exist_ok=True)
    warnings = []

    tracks = resolve_tracks(scene, extracted_dir, out_dir, warnings, log=log,
                            audio_bitrate=audio_bitrate)

    documents = {}
    for ctid, doc in scene["documents"].items():
        documents[ctid] = resolve_document(
            ctid, doc, out_dir, sources, document_policy, base_url, warnings, log=log,
            sources_dirs=sources_dirs, cookie=cookie, insecure=insecure,
        )

    # Share pod ANNOTATIONS: the old project's exact annotation logic (verbatim
    # regex parsing + per-(document, page) shape-state attribution), emitted as
    # JSON shape events. The slide/page TIMELINE itself stays the new project's
    # (scene documents[].page_changes + the player's computeCurrentPage); only
    # the strokes come from the old engine - see render/share_annotations.py.
    try:
        annotations = share_annotations.extract_annotations(scene, extracted_dir, log=log)
    except Exception as e:  # noqa: BLE001 - a broken annotation extraction must not kill assets
        annotations = None
        warnings.append(f"annotation extraction failed: {e}")
        if log:
            log(f"annotation extraction FAILED: {e}")

    return {"tracks": tracks, "documents": documents, "annotations": annotations,
            "warnings": warnings}


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # see lib/parse_connect_archive.py __main__ note
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scene_json")
    ap.add_argument("extracted_dir")
    ap.add_argument("out_dir")
    ap.add_argument("--source", action="append", default=[], metavar="ctID=PATH",
                     help="local source document for a ctID, e.g. --source 13=math_algs.pdf (repeatable)")
    ap.add_argument("--sources-dir", action="append", default=[], metavar="DIR",
                     help="folder to fuzzy-search for a document file by name when no --source matches (repeatable)")
    ap.add_argument("--cookie", default=None, metavar="HEADER",
                     help="raw Cookie header (e.g. BREEZESESSION=...) for servers that require login (fetch)")
    ap.add_argument("--insecure", action="store_true",
                     help="skip TLS certificate verification (old university servers)")
    ap.add_argument("--document-policy", default="placeholder",
                     choices=["placeholder", "blank", "fetch", "fetch_or_blank"])
    ap.add_argument("--base-url", default=None, help="Adobe Connect server base URL, for --document-policy=fetch*")
    ap.add_argument("--audio-bitrate", type=int, default=64, metavar="KBPS",
                    help="AAC bitrate (kbps, mono) for audio-only segments (default: 64)")
    ap.add_argument("-v", "--verbose", action="store_true", help="log detailed transcode + rasterization diagnostics")
    args = ap.parse_args()

    sources = {}
    for s in args.source:
        ctid, _, path = s.partition("=")
        sources[ctid] = path

    scene = json.load(open(args.scene_json, encoding="utf-8"))
    manifest = resolve_assets(scene, args.extracted_dir, args.out_dir,
                               sources=sources, document_policy=args.document_policy,
                               base_url=args.base_url, verbose=args.verbose,
                               sources_dirs=args.sources_dir, cookie=args.cookie,
                               insecure=args.insecure, audio_bitrate=args.audio_bitrate)

    out_path = os.path.join(args.out_dir, "assets.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(sanitize_for_json(manifest), f, ensure_ascii=False, indent=2, allow_nan=False)

    for kind in ("audio", "video", "screenshare"):
        n_ok = sum(1 for t in manifest["tracks"][kind] for s in t["segments"] if s["ok"])
        n_total = sum(len(t["segments"]) for t in manifest["tracks"][kind])
        print(f"{kind}: {n_ok}/{n_total} segments transcoded ok across {len(manifest['tracks'][kind])} track(s)")
    for ctid, doc in manifest["documents"].items():
        print(f"document ctID={ctid} [{doc['shareType']}] resolution={doc['resolution']} pages={len(doc['pages'])}")
    ann = manifest.get("annotations")
    if ann:
        pods = [k for k in ann.get("byPod", {}) if k != "_default"]
        n_shapes = sum(1 for p in ann["byPod"].values() for e in p["events"] if e["action"] == "add")
        print(f"share pod: old-project annotations for pods {pods} "
              f"({n_shapes} shape event(s), coordinate spaces: {ann.get('content') or '{}'})")
    else:
        print("share pod: no annotation data (no share-pod events in the archive)")
    if manifest["warnings"]:
        print(f"\n{len(manifest['warnings'])} warning(s):")
        for w in manifest["warnings"][:20]:
            print(" -", w)
    print(f"\nWrote {out_path}")
