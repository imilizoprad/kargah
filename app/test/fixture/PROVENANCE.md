# Test fixture provenance

## ac_like_vp6_nelly.flv

A real Adobe-Connect-shaped media fixture: **On2 VP6 (vp6f) video + Nellymoser
audio in an FLV container** — the exact codec pair inside real AC recordings.

- **Source video:** `[Miga_v15] "10x10x2 Cubes in blue"` by *Texas Sci-Fi*,
  from the Internet Archive item `miga_v15`.
- **License:** Creative Commons **BY-NC 3.0** (https://creativecommons.org/licenses/by-nc/3.0/).
  Redistributed here, trimmed and re-muxed, for **testing only** (non-commercial).
- **Transformation:** `ffmpeg -i miga_v15...flv -t 20 -c:v copy -c:a nellymoser
  -ar 22050 -ac 1 ac_like_vp6_nelly.flv` — video stream **copied** (genuine VP6,
  not re-encoded), audio re-coded to Nellymoser 22 kHz mono (AC's voip codec).
- **SHA-256:** `d2b9ade439a7e5197db7c943820cf9d7de9082cd40e4bec9dd142c3f0b461a87`
- **Properties:** VP6F 480x360 video, Nellymoser 22050 Hz mono audio, ~20.04 s,
  ~0.84 MB, sparse keyframes (4 I-frames / ~500 frames).

Used by the Windows CI integration test
(`test/integration/windows_playback_test.dart`) to prove direct VP6 +
Nellymoser playback through media_kit/libmpv with no transcoding.
