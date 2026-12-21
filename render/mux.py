#!/usr/bin/env python3
"""
connect2mp4 - final mux: assemble the real audio (independently, straight
from assets.json's tracks) and the silent video (from render/capture.py)
into one playable MP4.

Audio is deliberately never touched by the player/capture stage (see
docs/ARCHITECTURE.md) - every audio-bearing segment (pure `tracks.audio`
WAV files, or the AAC audio embedded in a `tracks.video` segment's MP4) is
mixed here, independently, each delayed to its own absolute position on the
session clock (`segment.start_ms`). Multiple overlapping segments (two
people talking at once, a presenter's reconnect blips, ...) are summed,
not concatenated - this is a real mix, not a playlist.

Respects a partial-range capture (`capture.py --start-ms/--end-ms`):
reads `capture_manifest.json` to find exactly which [start_ms, end_ms)
window the video actually covers, and only mixes/time-shifts audio for
that same window - a preview render of a 30s slice gets 30s of correctly
time-shifted audio, not 30s of the wrong part of the session.

Usage:
    python3 mux.py <assets.json> <frames_dir_with_capture_manifest> <output.mp4>
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import time


def _fmt_cmd(cmd):
    return subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd)


def collect_audio_segments(assets_manifest, window_start_ms, window_end_ms):
    """One entry per usable audio-bearing segment (pure audio tracks, or the
    embedded audio of a video track) that overlaps [window_start, window_end).
    `delay_ms` is relative to the window, already clamped >= 0; `trim_in_sec`
    accounts for a segment that started before the window (so only the part
    actually inside the window gets played, at the right offset)."""
    segments = []
    for kind in ("audio", "video"):
        for track in assets_manifest["tracks"].get(kind, []):
            for seg in track["segments"]:
                if not seg["ok"] or seg["start_ms"] is None:
                    continue
                seg_end = seg["end_ms"] if seg["end_ms"] is not None else window_end_ms
                if seg_end <= window_start_ms or seg["start_ms"] >= window_end_ms:
                    continue  # doesn't overlap this render's window at all
                trim_in_sec = max(0.0, (window_start_ms - seg["start_ms"]) / 1000.0)
                delay_ms = max(0.0, seg["start_ms"] - window_start_ms)
                segments.append({
                    "file": seg["file"], "has_audio_stream": kind == "video",
                    "delay_ms": delay_ms, "trim_in_sec": trim_in_sec,
                    "publisher": track.get("publisherName"),
                })
    return segments


def build_audio_mix(assets_manifest, assets_dir, window_start_ms, window_end_ms, out_wav, log=None):
    segments = collect_audio_segments(assets_manifest, window_start_ms, window_end_ms)
    duration_sec = (window_end_ms - window_start_ms) / 1000.0

    if log:
        log(f"audio window=[{window_start_ms}..{window_end_ms}]ms ({duration_sec:.2f}s), overlapping segments={len(segments)}")

    if not segments:
        # No audio anywhere in this window - still produce a well-formed
        # silent track so the output always has an audio stream.
        cmd = [
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
            "-i", "anullsrc=r=44100:cl=mono", "-t", str(duration_sec), out_wav,
        ]
        if log:
            log("no active audio segments in window -> generating silent PCM track")
            log(f"$ {_fmt_cmd(cmd)}")
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        return r.returncode == 0, r.stderr, 0

    cmd = ["ffmpeg", "-y", "-v", "error"]
    filter_inputs = []
    for i, seg in enumerate(segments):
        path = os.path.join(assets_dir, seg["file"])
        cmd += ["-ss", str(seg["trim_in_sec"]), "-i", path]
        stream = f"{i}:a"
        label = f"a{i}"
        if log:
            log(
                f"  mix input #{i}: {seg['file']} (publisher={seg.get('publisher')!r}, "
                f"trim_in={seg['trim_in_sec']:.3f}s, adelay={int(seg['delay_ms'])}ms)"
            )
        # adelay needs one value per channel; our audio is mono throughout
        # (assets.py always transcodes to -ac 1 / mono AAC), but use the
        # 'all=1' form so this doesn't silently misbehave if that ever changes.
        filter_inputs.append(f"[{stream}]adelay={int(seg['delay_ms'])}:all=1[{label}]")

    mix_inputs = "".join(f"[a{i}]" for i in range(len(segments)))
    # duration=longest (not ffmpeg's default 'first'!) - 'first' truncates
    # the whole mix to however long the *first* listed segment happens to
    # be, which silently cut a real render down from 15s to 7.4s when the
    # first segment ended early. The explicit -t below is the real/final
    # length cap (matching the capture window), this just avoids amix
    # ending the stream prematurely on its own.
    filter_complex = ";".join(filter_inputs) + \
        f";{mix_inputs}amix=inputs={len(segments)}:duration=longest:dropout_transition=0:normalize=0[mixed]"

    cmd += ["-filter_complex", filter_complex, "-map", "[mixed]",
            "-t", str(duration_sec), out_wav]
    if log:
        log(f"$ {_fmt_cmd(cmd)}")
    t0 = time.monotonic()
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if log:
        sz = os.path.getsize(out_wav) if os.path.exists(out_wav) else 0
        log(f"audio mixdown exit={r.returncode} in {time.monotonic() - t0:.2f}s ({sz:,} B)")
    return r.returncode == 0, r.stderr, len(segments)


def mux_final(assets_json_path, frames_dir, output_path, video_path=None, verbose=False, on_log=None):
    log = on_log if on_log is not None else ((lambda msg: print(f"  [mux] {msg}")) if verbose else None)
    assets_manifest = json.load(open(assets_json_path, encoding="utf-8"))
    assets_dir = os.path.dirname(os.path.abspath(assets_json_path))

    capture_manifest_path = os.path.join(frames_dir, "capture_manifest.json")
    if not os.path.exists(capture_manifest_path):
        raise FileNotFoundError(
            f"no capture_manifest.json in {frames_dir} - run render/capture.py first")
    capture_manifest = json.load(open(capture_manifest_path, encoding="utf-8"))

    video_path = video_path or capture_manifest.get("silent_preview")
    if not video_path or not os.path.exists(video_path):
        raise FileNotFoundError(
            "no silent video found - pass --video explicitly, or re-run capture.py without --no-preview")

    window_start_ms = capture_manifest["start_ms"]
    window_end_ms = capture_manifest["end_ms"]

    out_dir = os.path.dirname(os.path.abspath(output_path)) or "."
    os.makedirs(out_dir, exist_ok=True)
    mixed_wav = os.path.join(out_dir, "_mixed_audio.tmp.wav")

    ok, err, n_segments = build_audio_mix(
        assets_manifest, assets_dir, window_start_ms, window_end_ms, mixed_wav, log=log
    )
    if not ok:
        raise RuntimeError(f"audio mixdown failed:\n{err[-2000:]}")

    mux_cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", video_path, "-i", mixed_wav,
        "-c:v", "copy", "-c:a", "aac", "-shortest", output_path,
    ]
    if log:
        log(f"$ {_fmt_cmd(mux_cmd)}")
    t0 = time.monotonic()
    r = subprocess.run(mux_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if os.path.exists(mixed_wav):
        os.remove(mixed_wav)
    if r.returncode != 0:
        raise RuntimeError(f"final mux failed:\n{r.stderr[-2000:]}")
    if log:
        log(f"muxed final MP4 '{output_path}' ({os.path.getsize(output_path):,} B) in {time.monotonic() - t0:.2f}s")

    return {
        "output": output_path, "audio_segments_mixed": n_segments,
        "window_start_ms": window_start_ms, "window_end_ms": window_end_ms,
    }


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # see lib/parse_connect_archive.py __main__ note
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("assets_json")
    ap.add_argument("frames_dir", help="output dir from render/capture.py (needs capture_manifest.json in it)")
    ap.add_argument("output_mp4")
    ap.add_argument("--video", default=None, help="override which silent video to mux (default: capture_manifest's silent_preview)")
    ap.add_argument("-v", "--verbose", action="store_true", help="log audio filtergraph + final mux diagnostics")
    args = ap.parse_args()

    if not (__import__("shutil").which("ffmpeg")):
        print("ffmpeg not found on PATH", file=sys.stderr)
        sys.exit(1)

    result = mux_final(args.assets_json, args.frames_dir, args.output_mp4,
                       video_path=args.video, verbose=args.verbose)
    print(json.dumps(result, indent=2))
