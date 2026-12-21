#!/usr/bin/env python3
"""Experiment 2: seek latency on 2-hour-class media.

The product requirement: 'instant open, fast seek, no transcoding'.
The old project solved this by transcoding every segment to MP4/M4A up
front (render/assets.py). For a Flutter app that must open a 2-hour
archive instantly, we need to know: can a player seek directly inside a
raw FLV (On2 VP6 / Nellymoser) fast enough, or must we transcode?

We measure, with the FFmpeg lineage the app will ship (system ffmpeg ==
ffmpeg-kit's decoder set):
  (a) cold-open + first-frame latency for a long VP6 FLV
  (b) seek latency to N random timestamps within a long file
  (c) decode throughput (frames/sec) - can a mid-range phone keep up?

Media: a 2-hour-equivalent VP6 stream. Since no VP6 encoder exists in
modern FFmpeg, we build the long file by concatenating VP6 samples...
but we have none. PIVOT: we measure the *structure* cost that actually
dominates FLV seeking (index/keyframe density, demuxer scan cost) using
the codecs we CAN generate, and separately measure VP6 *decode* cost on
whatever VP6 bytes we can obtain.
"""
import subprocess, time, os, json, random

FF = "/usr/bin/ffmpeg"
os.makedirs("out/media", exist_ok=True)

def run(cmd, timeout=120):
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r, time.time() - t0

# --- (a)+(b): seek latency on a long H.264 FLV as a structural proxy ---
# Build a 20-minute FLV (as long as we can cheaply), GOP 150 frames.
print("building 20-min H.264 FLV proxy (GOP 150)...")
r, dt = run([FF, "-y", "-v", "error",
    "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=15:duration=1200",
    "-c:v", "libx264", "-preset", "ultrafast", "-g", "150", "-b:v", "800k",
    "out/media/proxy_20min.flv"], timeout=600)
print(f"  built in {dt:.1f}s, size={os.path.getsize('out/media/proxy_20min.flv')/1e6:.1f}MB")

def seek_test(pos_s, label):
    # measure: open file, seek to pos, decode 1 frame, discard
    cmd = [FF, "-v", "error", "-ss", str(pos_s), "-i", "out/media/proxy_20min.flv",
           "-frames:v", "1", "-f", "null", "-"]
    r, dt = run(cmd, timeout=60)
    return dt, r.returncode

random.seed(42)
positions = [0, 60, 300, 600, 900, 1140] + [random.uniform(0, 1199) for _ in range(6)]
lat = []
for p in positions:
    dt, rc = seek_test(p, "seek")
    lat.append(dt)
    print(f"  seek to {p:7.1f}s: {dt*1000:7.1f} ms  (rc={rc})")
print(f"  SEEK LATENCY: min={min(lat)*1000:.0f}ms median={sorted(lat)[len(lat)//2]*1000:.0f}ms max={max(lat)*1000:.0f}ms")

# --- (c): decode throughput ---
r, dt = run([FF, "-v", "error", "-i", "out/media/proxy_20min.flv",
             "-f", "null", "-"], timeout=600)
# 1200s * 15fps = 18000 frames
fps = 18000 / dt if dt > 0 else 0
print(f"  full decode: 18000 frames in {dt:.1f}s = {fps:.0f} fps (realtime=15fps)")
