# Known limitations

What's solid vs. what's still unverified or unbuilt, as of session 3 +
the stability audit. Update this file whenever a limitation is resolved or
a new one is found - it's the honest "don't assume this works" list.

## Parsing / data extraction (lib/)

- **AMF3 is not supported.** `amf0.py` only decodes AMF0. If a future
  archive's connection negotiated AMF3 object encoding, any tag using the
  AMF3 switch marker (`0x11`) will now be *skipped and reported* in
  `parse_errors` (see docs/FINDINGS.md section 9) rather than crashing - but
  that data is still lost, not decoded. Never hit this in 3 real sessions.
- **XML fallback can't recover real media.** When a stream's `.flv` is
  missing and only its `.xml` survives, we get duration/codec-id/events but
  never actual audio/video samples - XML can't carry binary codec data at
  all. This is a hard format limit, not a bug.
- **A stream's XML can be a redacted/lossy re-serialization of its FLV**
  (docs/FINDINGS.md section 4). Always prefer the `.flv` when both exist;
  the parser already does this automatically.
- Typed-text whiteboard annotations (`htmlText` populated) and multi-author
  drawing (`editedBy` != -1) have never been seen - the shape schema should
  handle them (nothing special-cased), but it's unconfirmed.
- Polls, Q&A, Notes, Files, and breakout-room pods have never shown up in a
  session yet. They should be ordinary AMF0 script-data streams per finding
  #5, but nothing has been built to specifically interpret their contents
  (they'd currently just contribute generic pod-layout/user events).
- PPTX shares (as opposed to PDF) are unconfirmed *in an actual archive* -
  same `shareType: document` code path presumably, but the
  `documentDescriptor` shape for a real PPTX share hasn't been seen yet.
  (The PPTX *rendering* pipeline itself - local file -> LibreOffice -> PDF
  -> images - is built and tested in `render/assets.py`, see
  docs/FINDINGS.md section 11; what's unconfirmed is only what a PPTX's
  `documentDescriptor` looks like inside `content_catalog`.)

## Content you cannot get from the archive alone

- **The PDF/PPTX source file itself is not in the archive.** You get its
  filename, size, and a server-relative `downloadUrl` - not the file.
  **Only PDF can ever be fetched back from that URL** - Adobe Connect does
  not expose the original PPTX for download the same way (confirmed product
  constraint - see docs/FINDINGS.md section 11). `render/assets.py`
  enforces this: a PPTX document never attempts a fetch, regardless of
  policy/base_url, and falls straight to a placeholder/blank background
  unless a local source file is provided.
- **Screen-share and webcam video samples are real codec payloads** (On2
  VP6 seen so far) living only in a stream's `.flv` - if that file was
  stripped, there is no way to recover the video from the `.xml` alone.

## Rendering / compositing (the full pipeline works end to end)

`render/scene_model.py`, `render/assets.py`, `render/player/`,
`render/capture.py`, and `render/mux.py` are all built, and the complete
archive -> `timeline.json` -> `scene.json` -> `assets.json` -> frames ->
final MP4 pipeline has been run start to finish on real session data,
producing a real, valid, playable MP4 with correctly time-aligned real
audio (verified by decoding it and measuring non-silence, not just
checking the file exists - see docs/FINDINGS.md #15). The "faithful" layout
(pixel-accurate pod positions, multiple simultaneous Share pods each
rendering independently) is done - see docs/FINDINGS.md #14. Every stage
has caught and fixed at least one real bug by actually running it on real
data rather than by reasoning about the code, per this project's running
practice (docs/FINDINGS.md has the full list).

Still unbuilt/incomplete:
- Whiteboard `shape.type` values other than `"pencil"` (a single
  `"rectangle"` seen once across 3 sessions) fall back to an untested
  bounding-box rect rendering path whose coordinate space is unverified
  against the 0-100 viewBox the polyline path uses.
- Only one render mode exists (`modes/faithful.css`) - presentation-focused/
  video-focused/minimal modes from the original requirements aren't built
  yet. Adding one is purely a new stylesheet, player.js doesn't change.
- The active room layout is hardcoded to `"L1"` (the only one any session
  has ever used) - see docs/FINDINGS.md #16's layout-switch open question.
- A pod type with no specific renderer (`FtTitle`, `FtQuestion`,
  `FtFileShare`, `Dashboard`, ...) just shows its name as a placeholder -
  not deeply implemented, matches "don't over-engineer the unseen".
- `render/assets.py`'s video re-encode command (`transcode_segment`) has
  not yet been run against real On2 VP6 bytes end to end - the decode
  itself is confirmed (finding #10), but no real video file has been sent
  through the actual transcode command yet, only real audio.
- ~~No CLI wrapper ties the whole pipeline together~~ **Resolved**:
  `connect2mp4.py render ARCHIVE OUTPUT.mp4` runs all 5 stages, with
  per-stage caching (so changing one option doesn't redo everything) and a
  `doctor` subcommand that checks every external tool up front. See the
  README quickstart.
- **Performance/scale is untested at full-session length.** All real-world
  validation so far has been on short slices (a few seconds) for fast
  iteration. A full ~90-minute render at a given fps could take a very long
  time (every frame needs a real `<video>` seek-and-wait for any active
  webcam/screen-share, which is not free) - no profiling or optimization
  (parallelizing across time ranges, reducing redundant per-pod event scans,
  etc.) has been done yet. `capture.py --start-ms/--end-ms` exists
  specifically so a full render isn't required to validate a change.

## Process / tooling

- ~~No single "zip in, mp4 out" entrypoint yet~~ **Resolved**:
  `connect2mp4.py render` does the whole pipeline, with `doctor` to check
  dependencies and per-stage caching. See the README Quickstart.
- `tests/run_regression.py` only has 3 real session fixtures. It's a solid
  regression net for "did I just break something that used to work", but
  it's not broad synthetic coverage of the whole AMF0/FLV spec.
- **Windows has only been tested by the actual user, not in development** -
  this project was built in a Linux sandbox. The one real Windows run so
  far caught a genuine bug immediately (subprocess output decoding with the
  system codepage instead of UTF-8 - see docs/FINDINGS.md #18, now fixed
  and regression-tested), which is exactly the kind of thing a Linux-only
  dev environment can't surface on its own. Treat Windows as "fixed what's
  been reported, not exhaustively verified" until more of the pipeline has
  actually run there - in particular, nothing capture/render-related
  (headless Chromium driving real frame capture, `--browser-channel`
  actually launching a real system Chrome/Edge) has been confirmed on
  Windows yet, only `doctor`'s dependency checks have.
