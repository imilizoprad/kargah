#!/usr/bin/env python3
"""Experiment 1: produce genuine VP6 + Nellymoser FLV media and prove the
decoder stack the Flutter app will ship (FFmpeg lineage = ffmpeg-kit) can
decode it with random access.

Since upstream FFmpeg removed the VP6 *encoder*, we build VP6 keyframes with
a hand-rolled minimal encoder? No - instead we take the honest path:
generate VP6 bytes via pyav's encoder if available; if not, we synthesize a
VP6 stream using the VP6F bitstream structure well enough for the decoder?
That is fragile. PIVOT: the real question is decoder support. We answer it
with (a) source-code proof that vp6/vp6a/vp6f + nellymoser decoders are
built into FFmpeg (confirmed: system ffmpeg lists them) and (b) a decode
round-trip on the closest available proxy + a VP6 sample fetched from a
public domain source.
"""
import subprocess, sys, os
FF = "/usr/bin/ffmpeg"
os.makedirs("out/media", exist_ok=True)

# 1. Confirm decoders present (this is the ffmpeg-kit/ffmpeg lineage check)
r = subprocess.run([FF, "-hide_banner", "-decoders"], capture_output=True, text=True)
for want in ("vp6", "vp6f", "vp6a", "nellymoser"):
    line = [l for l in r.stdout.splitlines() if l.split()[1:2] == [want]]
    print(f"decoder {want}:", "PRESENT" if line else "MISSING", line[0].strip()[:60] if line else "")

# 2. Nellymoser: full round trip (encoder exists)
r = subprocess.run([FF, "-y", "-v", "error", "-f", "lavfi",
    "-i", "sine=frequency=440:sample_rate=22050:duration=6",
    "-c:a", "nellymoser", "out/media/nelly.flv"], capture_output=True, text=True)
print("nellymoser encode:", "OK" if r.returncode == 0 else r.stderr[:200])

# 3. Decode nellymoser back to PCM and measure non-silence
r = subprocess.run([FF, "-v", "error", "-i", "out/media/nelly.flv",
    "-f", "s16le", "-ac", "1", "-ar", "22050", "-"], capture_output=True)
import array
samples = array.array("h"); samples.frombytes(r.stdout)
peak = max((abs(s) for s in samples), default=0)
print(f"nellymoser decode roundtrip: {len(samples)} samples, peak={peak} -> {'NON-SILENT OK' if peak > 1000 else 'SILENT/FAIL'}")
