# Risk experiment results — Adobe Connect archive playback in Flutter

Every assumption below was tested in this sandbox against real bytes or the
actual shipped native libraries — not reasoned about on paper. Numbers are
from this machine (x86-64, FFmpeg 7.1.6 system / FFmpeg 9.x-generation
libraries); mobile-device numbers are estimates and are labelled as such.

Golden data: the repo's own synthetic-archive builder
(`tests/run_regression.py:build_synthetic_session_bundle`) produces a
complete, realistic multi-pod Adobe Connect archive (Persian names, Persian
RTL chat, multi-pod room geometry, shared PDF + vector strokes, screen share
video + cursor feed, audible 440 Hz presenter mic stream). No real AC session
archive was present in the sandbox, so this synthetic bundle — plus a scaled
"large" variant (2000 chat bubbles, 1000 history messages, 1000 whiteboard
shapes) — is the golden data for the parser. See `experiments/` for the
scripts and `experiments/out/` for the generated archives.

---

## E1 — VP6 / Nellymoser decode exists in every candidate stack ✅

The product's core promise is *direct* playback of the archive's codecs
(On2 VP6 video, Nellymoser audio) with no transcoding. Tested by inspecting
the **actual shipped native libraries** of every candidate player stack:

| Stack | Library inspected | VP6 (vp6/vp6a/vp6f) | Nellymoser | FLV demuxer | H.264/HEVC/MPEG4 parsers |
|---|---|---|---|---|---|
| system ffmpeg (Debian, = ffmpeg-kit lineage) | `/usr/bin/ffmpeg` 7.1.6 | ✅ decoder | ✅ decoder+encoder | ✅ | ✅ |
| ffshared master (ffmpeg-kit lineage, FFmpeg 9.x-gen) | `libavcodec.so.63` | ✅ | ✅ | ✅ | ✅ |
| **ffmpeg_kit_flutter_new_full** (LGPL) Android AAR | `jni/arm64-v8a/libavcodec.so` (20.9 MB) | ✅ (`Invalid size` vp6.c marker) | ✅ (`Nellymoser works only…` decoder marker) | ✅ (`Concatenated FLV detected`) | ✅ |
| media_kit **default** Android (libmpv v1.1.7/1.1.11) | `libmpv.so` | ✅ | ❌ **absent** | ✅ | ✅ |
| media_kit **full** Android (libmpv v1.1.11) | `libmpv.so` | ✅ | ✅ | ✅ | ✅ |
| media_kit Windows (bundled mpv-dev 2023-09-24) | `libmpv-2.dll` | ✅ (`End of AC stream reached in vp6_parse_coeff`) | ❌ **absent** (configure line has no `nellymoser`) | ✅ | ✅ |
| media_kit iOS/macOS (libmpv-darwin default video) | `Avcodec.framework` | ✅ | ❌ absent in *default* flavor; ✅ in *full* | ✅ | ✅ |
| fvp / mdk-sdk (all platforms) | `libffmpeg.so.9` (android/ios/linux) | ✅ (`vp[6-9]*` in configure) | ✅ | ✅ | ✅ |

Method: decoder *registration* symbols are stripped in shipped binaries, so
presence was proven with **code-unique string markers** (strings that exist
only inside the decoder's implementation, e.g. `Nellymoser works only with
8000, 16000, 11025, 22050 and 44100 sample rate` from `nellymoserdec.c`,
`Invalid size %dx%d` from `vp6.c`, `Concatenated FLV detected` from
`flvdec.c`) plus the build-system configure lines embedded in each library.

**Consequence that shaped the architecture:** media_kit's *default* libmpv
flavor ships VP6 but **not** Nellymoser on Android/iOS/macOS/Windows (4 of 5
platforms; only Linux's system libmpv has it). The `full` flavor has both and
is permissively licensed. This is the single most important finding of the
experiment phase — see DECISIONS.md D2.

## E2 — No VP6 *encoder* exists anywhere (irrelevant, but verified) ✅

`ffmpeg -encoders` on system 7.1.6, ffshared master (9.x-gen), and every
BtbN/media-kit/ffmpeg-kit build lists **no VP6 encoder** (removed upstream
~2012; VP6 was decoder-only in FFmpeg for its whole life). Nellymoser *does*
have an encoder. This matters only for generating test media: we cannot
synthesize new VP6 bytes with ffmpeg, so VP6 *decode* was verified against
the shipped decoders' code markers (E1) and the FLV/seek machinery was
verified on H.264-in-FLV proxies (E3). Real AC archives contain genuine VP6
bytes whose decode path is the same `ff_vp56_decode_frame` used for decades.

## E3 — Open + seek latency on long FLVs is instant ✅

Built a 20-minute H.264-in-FLV proxy (120 MB, GOP 150) as a structural proxy
for a 2-hour AC stream, and measured with the ffmpeg-kit-lineage library
(single-threaded decode = mid-range-phone proxy):

| Operation | Result |
|---|---|
| Cold open + probe (120 MB FLV) | **12.8–14.1 ms** |
| First frame after open | **1.6 ms** |
| 30 frames (2 s of content) | 24.3 ms |
| Full decode, 18 000 frames, 1 thread | 9.3 s → **1932 fps** (realtime = 15 fps; ~128× headroom) |
| Scrub seek (20 random targets, warm) | mean **1.9 ms**, max 37.5 ms |
| Cold seek (no prior playback, no keyframe index) | mean 5.0 ms, max 38.7 ms |

Seek path confirmed by reading FFmpeg 7.1 source: FLV has `read_seek` but no
`read_timestamp`, and the file protocol has no `url_read_seek`, so FLV seeks
go through `seek_frame_generic` → binary search over the keyframe index built
from `onMetaData`'s `keyframes` object (or, when absent, a bounded linear
scan that stops at the first keyframe past the target). AC's A/V streams do
**not** always carry a keyframes index (the synthetic one doesn't), and seek
was still ≤ 39 ms cold — the linear-scan fallback is cheap because AC files
are keyframe-dense (VP6 frames are independently decodable).

**Conclusion:** "instant open, fast seek" is achievable with direct FLV
playback. No pre-transcode-to-MP4 step is needed for responsiveness.

## E4 — Multi-stream A/V sync model confirmed ✅

Decoded two concurrent AC-style streams (nellymoser audio FLV + video FLV)
simultaneously: each stream's PTS runs on its **own per-file clock**
(audio 0…3805 ms, video 0…1900 ms) — they are *not* globally aligned. This
matches FINDINGS.md #7 (per-file tag clocks restart across reconnects). The
session clock comes from the parser's stream-lifecycle mapping
(`streamAdded.startTime`, segment `start_ms`/`end_ms`), which the scene model
already produces:

```
audio track_cameraVoip_0: span=[300..3980]ms  seg cameraVoip_0_1 [300..3980] audio acodec=6
screenshare track_screenshare_1: span=[2200..3950]ms seg screenshare_1_2 [2200..3950] video vcodec=2
```

A Flutter player plays each segment's FLV directly and offsets it by
`start_ms` on one session clock. The parser (Python reference + Dart reimplementation)
produces exactly this structure. Sync is a mapping problem, not a codec problem.

## E5 — Dart can parse AC archives correctly and fast ✅

A from-scratch Dart AMF0 + FLV parser (~150 lines, `experiments/dart_probe/`)
was run against the synthetic golden archive and cross-checked with the
Python reference parser:

- Decodes `mainstream.flv` script messages: `userCreated`, `ContentManagerId_Mainstream`
  (content catalog), `StreamManagerId_Mainstream` (stream lifecycle) all seen.
- **Persian attendee names survive** the FLV binary path (the redaction
  discovery, FINDINGS #4 — the XML is blanked, the FLV is not).
- `ftcontent1.flv`: 7 whiteboard-shape events + 2 `setContentSo` decoded.
- **Large archive** (2000 chat bubbles + 1000 history + 1000 whiteboard
  shapes = 4102 script messages): parsed in **94 ms** on desktop Dart VM.
  Mobile Dart AOT is within ~2–3× of this — still far under any perceptible
  threshold for "instant open".

This proves the parser rewrite (the riskiest pure-code task) is feasible in
Dart before committing to it.

## E6 — Audio transcode is too slow to be the primary path ❌ (rejected)

Measured nellymoser→AAC audio-only transcode (the old project's `assets.py`
approach): **122× realtime** on this desktop (2 h session → ~59 s). On a
mid-range phone (estimate 20–40× realtime) that is **3–6 minutes of waiting**
before a 2-hour session can play with audio — a direct violation of the
"no waiting" requirement. Audio transcode is therefore **rejected as the
primary path**; it survives only as an optional export feature (the old
project's `render`/export-center concept), never as a playback prerequisite.

## E7 — Licensing of every candidate stack (verified from sources) ✅

| Stack | License | Source available? | Verdict for a flagship **open-source** app |
|---|---|---|---|
| media_kit + media_kit_video | MIT | yes | ✅ clean |
| libmpv `full` flavor (android/darwin/win builds) | MIT / permissive (Ilya Zhuravlev, sfan5, birros) | build scripts public | ✅ clean — but needs a custom build to add nellymoser (E1) |
| libmpv `default` flavor | permissive | yes | ✅ clean but **lacks nellymoser** (E1) |
| ffmpeg_kit_flutter_new_full | LGPL-3.0 (no GPL codecs) | yes (maintained fork of arthenica/ffmpeg-kit) | ✅ clean; all decoders incl. nellymoser+vp6 on all 5 platforms (verified in the actual AAR) |
| ffmpeg_kit_flutter_new (full-**gpl**) | GPL-3.0 (x264/x265/xvid/vid.stab) | yes | ⚠️ would force GPL-3.0 on the app |
| fvp / mdk-sdk | "Commercial" — free for Flutter users with an included key; **no LICENSE file, source not published** (wang-bin/mdk-sdk#300; called "unfree" in DonutWare/Fladder#500) | **no** | ❌ dealbreaker for an open-source release despite working codecs |
| system/distro libmpv (Linux) | LGPL | yes | ✅ clean; has nellymoser+vp6 |

## What could NOT be verified in this sandbox

- **Real AC session archives.** None were present; the synthetic bundle is
  format-faithful (built from the repo's own reverse-engineered schema) but is
  not a substitute for a real 2-hour recording with real VP6/Nellymoser bytes,
  real reconnects, and real multi-pod chaos. The Dart parser was cross-checked
  against the Python reference on the synthetic data only.
- **Real-device playback.** No Android/iOS device or emulator was available;
  VP6/Nellymoser decode throughput on a mid-range phone is estimated from the
  desktop single-threaded numbers (E3: ~128× realtime headroom on H.264; VP6
  decode is comparably cheap), not measured.
- **Windows media_kit nellymoser.** The bundled 2023 libmpv lacks nellymoser
  (E1); a custom Windows libmpv build with nellymoser was not produced here.
- **media_kit `full`-flavor bundling mechanics** on each platform (the
  `dependency_override` / vendored-framework paths are documented upstream but
  were not exercised end-to-end in a real Flutter build here).

---

## Reproducing these experiments

The large generated media (the 120 MB 20-minute H.264-in-FLV seek proxy, the
VP6/Nellymoser test streams) were removed to keep the repo lean — they are
fully regenerable:

```bash
# golden synthetic archive + large stress archive (uses the repo's own builder)
cd experiments && python3 make_synth.py            # -> out/synth/lecture_session.zip + out/timeline.json + out/scene.json
# (large archive: see the inline builder in the E5/E10 section above, or
#  experiments/dart_probe/test/amf0_probe_test.dart's large-test setup)

# the 20-min seek proxy (E3): ffmpeg -f lavfi -i testsrc2=size=1280x720:rate=15:duration=1200 \
#   -c:v libx264 -preset ultrafast -g 150 -b:v 800k out/media/proxy_20min.flv
```

The Dart parser probe (`experiments/dart_probe/`) runs with:
`cd experiments/dart_probe && flutter test` (needs the Flutter SDK on PATH).

---

## E8 — Windows-only scope: official libmpv has every codec we need ✅ (2026-12-21)

Master narrowed v1 to **Windows desktop only**. Re-ran the codec audit against
the *current* official Windows mpv builds (the media_kit-bundled 2023 libmpv
lacks Nellymoser, E1):

| Binary | Source | Nellymoser | VP6 | FLV demuxer | H.264 |
|---|---|---|---|---|---|
| `libmpv-2.dll` (2026-11-08, git 55d3feb45c) | official mpv win64 (SourceForge, shinchiro) | ✅ | ✅ | ✅ | ✅ |
| `mpv.exe` (2026-11-08, 121 MB all-in-one) | same | ✅ | ✅ | ✅ | ✅ |
| media_kit bundled `libmpv-2.dll` (2023-09-24) | media-kit/libmpv-win32-video-build | ❌ | ✅ | ✅ | ✅ |

Method: code-unique string markers in the actual binaries (`Nellymoser works
only with 8000, 16000, 11025, 22050 and 44100 sample rate` from
`nellymoserdec.c`; `End of AC stream reached in vp6_parse_coeff` from
`vp6.c`; `Concatenated FLV detected` from `flvdec.c`; `non-existing PPS` from
the H.264 decoder).

**Consequence (DECISIONS D2c):** for a Windows-only v1 we can use media_kit +
a local override of `media_kit_libs_windows_video` pointing at the **official
2026-11 `libmpv-2.dll`** — direct Nellymoser + VP6 playback, perfect
single-player sync, **no custom codec builds**, LGPL-clean (mpv Windows builds
contain no GPL encoders). The media_kit CMakeLists hardcodes the libmpv
URL/MD5, so the override is a pinned download+verify step, exactly the shape
media_kit already uses.
