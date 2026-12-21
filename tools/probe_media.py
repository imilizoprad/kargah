#!/usr/bin/env python3
"""
connect2mp4 - local media probe (run this yourself, send back the JSON report)

Point this at a single .flv file or a whole extracted-archive directory and
it reports everything needed to validate the renderer's media pipeline
*without* needing to upload the file itself:

  - FLV tag histogram (audio/video/script-data counts+bytes), via our own
    amf0.py - no external deps needed for this part
  - onMetaData duration + video/audio codec ids (see docs/FINDINGS.md s.9)
  - the first audio and video tag's raw codec header byte, decoded
  - if `ffprobe`/`ffmpeg` are installed locally: full stream info, plus a
    cheap decode smoke-test (`-f null -`) that proves real frames/samples
    decode cleanly, with no file written anywhere
  - for a video stream: one small JPEG thumbnail of the first frame,
    base64-embedded directly in the JSON report (capped at a few KB) so it
    can be inspected without ever sending the source video

Nothing here is uploaded or sent anywhere automatically - this just prints a
JSON report to stdout (or writes it to a file with -o). Send *that* back.

Usage:
    python3 tools/probe_media.py path/to/file.flv
    python3 tools/probe_media.py path/to/extracted_archive_dir
    python3 tools/probe_media.py path/to/extracted_archive_dir -o report.json
"""
import argparse
import base64
import glob
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from amf0 import iter_flv_tags  # noqa: E402

TAG_TYPE_NAMES = {8: "audio", 9: "video", 18: "script-data"}
# FLV spec tables (see docs/FINDINGS.md section 9's codec-id note)
SOUND_FORMATS = {0: "LinearPCM-platform", 1: "ADPCM", 2: "MP3", 3: "LinearPCM-LE",
                  4: "Nellymoser-16kHz", 5: "Nellymoser-8kHz", 6: "Nellymoser",
                  7: "G711-A", 8: "G711-mu", 10: "AAC", 11: "Speex", 14: "MP3-8kHz"}
VIDEO_CODECS = {1: "JPEG", 2: "Sorenson-H263", 3: "ScreenVideo", 4: "On2-VP6",
                5: "On2-VP6-alpha", 6: "ScreenVideoV2", 7: "AVC/H264"}


def which(cmd):
    return shutil.which(cmd) is not None


def probe_flv_tags(path):
    counts, sizes = {}, {}
    first_audio_header = None
    first_video_header = None
    for ts, tag_type, body in iter_flv_tags(path):
        name = TAG_TYPE_NAMES.get(tag_type, f"unknown({tag_type})")
        counts[name] = counts.get(name, 0) + 1
        sizes[name] = sizes.get(name, 0) + len(body)
        if tag_type == 8 and body and first_audio_header is None:
            b0 = body[0]
            first_audio_header = {
                "soundFormat": SOUND_FORMATS.get(b0 >> 4, f"unknown({b0 >> 4})"),
                "soundRate_raw": (b0 >> 2) & 0x3, "soundSize_bits": 16 if (b0 >> 1) & 1 else 8,
                "stereo": bool(b0 & 1), "tag_time_ms": ts,
            }
        if tag_type == 9 and body and first_video_header is None:
            b0 = body[0]
            first_video_header = {
                "frameType": b0 >> 4, "codecId": b0 & 0x0F,
                "codecName": VIDEO_CODECS.get(b0 & 0x0F, f"unknown({b0 & 0x0F})"),
                "tag_time_ms": ts,
            }
    return {
        "tag_counts": counts, "tag_bytes": sizes,
        "first_audio_tag_header": first_audio_header,
        "first_video_tag_header": first_video_header,
    }


def probe_onmetadata(path):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
    from amf0 import iter_script_messages
    for ts, method, args in iter_script_messages(path, on_error=lambda t, e: None):
        if method == "onMetaData" and args:
            meta0 = args[0]
            if isinstance(meta0, dict):
                return {"duration_sec": meta0.get("duration"),
                        "videocodecid": meta0.get("videocodecid"),
                        "audiocodecid": meta0.get("audiocodecid")}
            if isinstance(meta0, list) and meta0:
                return {"duration_sec": meta0[0],
                        "videocodecid": meta0[1] if len(meta0) > 1 else None,
                        "audiocodecid": meta0[2] if len(meta0) > 2 else None}
    return None


def ffprobe_json(path):
    if not which("ffprobe"):
        return {"available": False, "note": "ffprobe not found on PATH - install ffmpeg to get this"}
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        return {"available": True, "data": json.loads(out.stdout) if out.stdout else None,
                "stderr_tail": out.stderr[-2000:] if out.returncode != 0 else None}
    except Exception as e:  # noqa: BLE001
        return {"available": True, "error": str(e)}


def ffmpeg_decode_smoketest(path, seconds=3):
    """Decode the first N seconds to /dev/null - proves real frames/samples
    come out cleanly, writes nothing to disk, costs almost nothing."""
    if not which("ffmpeg"):
        return {"available": False, "note": "ffmpeg not found on PATH"}
    try:
        out = subprocess.run(
            ["ffmpeg", "-v", "info", "-t", str(seconds), "-i", path, "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        ok = out.returncode == 0
        return {"available": True, "decoded_ok": ok, "ffmpeg_log_tail": out.stderr[-2500:]}
    except Exception as e:  # noqa: BLE001
        return {"available": True, "error": str(e)}


def ffmpeg_thumbnail_b64(path, max_bytes=40000):
    """First-frame JPEG thumbnail, small enough to embed directly in the
    JSON report - so a video frame can be inspected without sending the
    source file at all."""
    if not which("ffmpeg"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        out_path = os.path.join(tmp, "thumb.jpg")
        try:
            subprocess.run(
                ["ffmpeg", "-v", "error", "-i", path, "-vframes", "1", "-vf", "scale=320:-1",
                 "-q:v", "5", out_path],
                capture_output=True, timeout=30)
            if not os.path.exists(out_path):
                return None
            data = open(out_path, "rb").read()
            if len(data) > max_bytes:
                return {"note": f"thumbnail is {len(data)} bytes, skipped embedding (cap {max_bytes})"}
            return {"jpeg_base64": base64.b64encode(data).decode("ascii"), "bytes": len(data)}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}


def probe_one_file(path):
    report = {
        "path": path, "size_bytes": os.path.getsize(path),
        "flv_tags": None, "onMetaData": None, "ffprobe": None,
        "ffmpeg_audio_decode_smoketest": None, "ffmpeg_video_decode_smoketest": None,
        "video_thumbnail": None,
    }
    try:
        report["flv_tags"] = probe_flv_tags(path)
    except Exception as e:  # noqa: BLE001
        report["flv_tags"] = {"error": str(e)}
    try:
        report["onMetaData"] = probe_onmetadata(path)
    except Exception as e:  # noqa: BLE001
        report["onMetaData"] = {"error": str(e)}

    report["ffprobe"] = ffprobe_json(path)

    has_audio = report["flv_tags"].get("tag_counts", {}).get("audio", 0) > 0 if isinstance(report["flv_tags"], dict) else False
    has_video = report["flv_tags"].get("tag_counts", {}).get("video", 0) > 0 if isinstance(report["flv_tags"], dict) else False
    if has_audio or has_video:
        report["ffmpeg_decode_smoketest"] = ffmpeg_decode_smoketest(path)
    if has_video:
        report["video_thumbnail"] = ffmpeg_thumbnail_b64(path)
    return report


def find_flv_files(target):
    if os.path.isdir(target):
        return sorted(glob.glob(os.path.join(target, "*.flv")))
    return [target]


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # see lib/parse_connect_archive.py __main__ note
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", help="a single .flv file, or an extracted-archive directory")
    ap.add_argument("-o", "--output", help="write JSON report here instead of stdout")
    ap.add_argument("--only", help="substring filter, e.g. --only cameraVoip or --only screenshare")
    args = ap.parse_args()

    files = find_flv_files(args.target)
    if args.only:
        files = [f for f in files if args.only in os.path.basename(f)]

    print(f"ffmpeg found: {which('ffmpeg')}, ffprobe found: {which('ffprobe')}", file=sys.stderr)
    print(f"Probing {len(files)} file(s)...", file=sys.stderr)

    report = {"ffmpeg_available": which("ffmpeg"), "ffprobe_available": which("ffprobe"),
              "files": {}}
    for f in files:
        print(f"  {f}", file=sys.stderr)
        report["files"][os.path.basename(f)] = probe_one_file(f)

    out = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        open(args.output, "w", encoding="utf-8").write(out)
        print(f"Wrote {args.output}", file=sys.stderr)
    else:
        print(out)
