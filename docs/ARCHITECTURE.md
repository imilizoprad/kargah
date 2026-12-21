# Renderer architecture

Decision record for turning `scene.json` into an actual MP4. Written after
investigating and empirically validating the options in this exact sandbox
(not just reasoning about them on paper) - see "Validation" below.

## Decision

**Headless Chromium (via Playwright) rendering real HTML/CSS/SVG, driven by
a deterministic virtual clock, composited with ffmpeg.**

```
timeline.json              (per-session, done - lib/parse_connect_archive.py)
      |
      v
  scene.json                one time-ordered event list + static lookup
(render/scene_model.py)     tables (people/pods/tracks/documents), with every
      |                     Adobe-Connect-internal id already resolved.
      |                     MODE-INDEPENDENT: every render mode reads only
      |                     this file, never timeline.json or raw AMF0.
      v
  assets.json                decode/remux audio+video (ffmpeg), rasterize or
(render/assets.py, TODO)     placeholder PDF pages, produced from scene.json
      |                      + the raw archive + optional source documents +
      |                      a declared missing-document policy.
      v
  scene player (web app)     one HTML/CSS/JS app per render MODE (faithful /
(render/player/, TODO)       presentation / video-focused / minimal / ...).
      |                      Given scene.json + assets.json, exposes
      |                      seek(t) -> sets DOM/canvas state for time t.
      |                      Open it in a real browser during development -
      |                      no need to render a frame to see it working.
      v
  frame capture              Playwright steps a virtual clock through the
(render/capture.py, TODO)    whole duration at the target fps; for each tick,
      |                      calls seek(t), screenshots, saves a frame. Fully
      |                      deterministic - not real-time screen capture.
      v
  mux                        ffmpeg: decode/mix/align every audio track
(render/mux.py, TODO)        independently (not captured from the browser),
                              encode the frame sequence, mux video+audio.
      v
   output.mp4
```

`scene_model.py` is built and validated (3 real sessions, `tests/run_regression.py`).
Everything below "assets.json" is the planned next work, not yet built.

## Why this, and not the alternatives

| Approach | Verdict | Why |
|---|---|---|
| **Headless browser (HTML/CSS/SVG + Chromium)** | **chosen** | CSS flexbox/grid solves pod layout, chat bubbles, participant lists out of the box. SVG/Canvas draws our vector whiteboard shapes (we already have normalized point paths) with zero extra work. Chromium's text shaping handles the RTL Persian/Arabic text present in *every single archive seen so far* correctly and automatically (verified below) - genuinely hard to get right by hand. Visually debuggable in a real browser before ever rendering a frame. |
| Pure ffmpeg filtergraph (drawtext/overlay/drawbox) | rejected as primary compositor, kept for final mux | Can composite two videos (webcam PiP over screen share) and burn in simple text, but has no answer for wrapped multi-line chat bubbles, a live-updating participant list, vector shape rendering with rotation/color, or BiDi text layout. Would mean hand-building a UI toolkit inside filter expressions. |
| Custom frame-by-frame renderer (Pillow/Cairo in Python) | rejected | Full control, but reimplements flexbox-style layout and Unicode BiDi text shaping by hand, in a tool not built for either. Neither PIL nor pycairo is even installed in this environment. No live-preview workflow during development. |
| Canvas-only renderer (node-canvas/skia, no DOM) | rejected | Faster than a full browser, but still no CSS layout engine (chat/participant lists need to be hand-positioned), and RTL/BiDi shaping support is historically weaker than real Chromium - a real problem given our actual data. |
| Real-time capture (CDP screencast / `page.video()`) instead of deterministic stepping | rejected | Ties render wall-clock time to output duration (a 90-minute session takes >=90 minutes to render) and risks dropped/jittered frames on a complex page. Deterministic stepping renders at whatever speed the machine allows and guarantees frame-accurate sync every time - much better fit for an offline batch tool where correctness matters more than render speed. |

## Validation performed in this sandbox (not just assumed)

- Installed `ffmpeg` 5.1.9 and confirmed it **decodes our own real archived
  Nellymoser audio bytes** (session 2's `cameraVoip_0_8.flv`) into real,
  non-silent PCM - not just stream-identification, an actual full decode.
- Installed Playwright + Chromium and confirmed **deterministic multi-frame
  capture** works: set DOM/SVG state, screenshot, repeat - each frame
  distinct and correct.
- Confirmed **real Persian/Arabic chat text from our actual archives**
  renders correctly shaped and right-to-left with zero extra configuration -
  the exact kind of thing a hand-rolled renderer would get wrong by default.
- Confirmed **ffmpeg muxes a PNG frame sequence + an audio track into a
  valid, playable MP4** end to end.
- **On2 VP6 video decode: confirmed**, via `tools/probe_media.py` run
  locally against two real, un-stripped files (results in
  `docs/FINDINGS.md` section 10): `screenshare_3_17.flv` (55.5MB,
  00:32:52.99, 1920x1088 `vp6f`, 9427 video tags) decoded cleanly -
  `ffmpeg` pulled real frames out in the smoke-test. Its companion
  `cameraVoip_0_2.flv` (16.3MB, 00:48:34.03, Nellymoser audio) decoded
  cleanly too, consistent with every other `cameraVoip` stream checked so
  far: audio only, no webcam video. Every codec this project has
  encountered in 3 full sessions now has a confirmed-working ffmpeg decode
  path. Nothing is blocking `capture.py`'s video-track handling on the
  decode side anymore.

## The scene model (`render/scene_model.py`) - why it exists, concretely

`timeline.json` is a faithful decode of Adobe Connect's internals: numeric
`ctID`s, pod ids, six differently-suffixed `ftcontentN.flv` files that all
turn out to be one pod, stream names like `screenshare_3_17`, raw AMF0
change-list diffs. A render mode shouldn't need to know any of that.

`scene.json` is the opposite: one time-ordered list of plain events
(`{"t": 74066, "type": "share_start", "podKey": "pod_20", "ctID": 12,
"shareType": "wb", "label": "Whiteboard 12", ...}`) plus static lookup
tables:

- `people` - every attendee, keyed the same way as `timeline.json`
- `pods` - pod continuity already resolved (`ftcontent1`+`ftcontent15` -> one
  `pod_20` entry with both files, in order)
- `tracks.audio` / `tracks.video` / `tracks.screenshare` - **one logical
  track per streamId**, with every reconnect merged into that track's
  `segments` list (a presenter dropping/rejoining 11 times - session 2's
  real data - is one track with 11 segments, not 11 tracks; this was a real
  bug caught by `tests/run_regression.py`'s new duplicate-track check, fixed
  before being shipped as a fixture)
- `documents` - one entry per ctID actually shown on screen, with its
  whiteboard pages/shapes and PDF viewer state already attached, resolved
  from the right pod/stream at the right time

This is the layer that makes **"preserve the state model independently of
output mode"** real: every render mode is a consumer of this one file and
nothing else. Adding a new mode never means re-parsing or touching AMF0.

This is also where **"general-purpose, don't over-engineer the unseen"**
gets applied concretely: the event types in `scene.json` are exactly the
ones we've actually observed (`participant_join/leave`, `chat_message`,
`share_start/stop`, `pod_*`, `cursor_move` - whiteboard shapes and PDF state
live under `documents` rather than as loose events, since they're inherently
page/document-scoped). Polls/Q&A/Notes/breakout pods aren't modeled yet
because we haven't seen one - when one shows up, it gets a new event type
added here, and every render mode downstream picks it up for free without
needing to change.

## Missing source document policy (PDF/PPTX)

The archive never contains the actual PDF/PPTX - only its filename, size,
and a server-relative `downloadUrl` (see `docs/LIMITATIONS.md`). `assets.py`
(not yet built) will resolve each `document`-type entry in `scene.json`
through a declared, explicit policy rather than a single hardcoded behavior:

1. **Provided** - a local source file matching the filename/ctID is given ->
   rasterize its pages (via `pdftoppm`/poppler) to the resolution implied by
   the document's `nativeWidth`/`nativeHeight`, so whiteboard-annotation
   coordinates line up exactly.
2. **Fetch** (opt-in, best-effort) - try the archived `downloadUrl` against
   the original server. Will usually fail (server gone/auth required), but
   there's no architectural reason to rule it out, so it's a pluggable
   resolver, not a hardcoded dead end.
3. **Placeholder** - a clean "Slide N - source unavailable" background at
   the correct aspect ratio, so annotations still sit at the right scale and
   position relative to a page, just without real page content.
4. **Blank** - no background at all, strokes only.

Which policy applies is a parameter into asset resolution, not a hardcoded
choice - and it's decided **per document**, so a session with one PDF
available and one not can mix outcomes. The resulting asset manifest records
which policy was actually used for each document, so it can be surfaced to
whoever requested the render (e.g. "slide 3 reconstructed from the original
PDF; slide 7 is a placeholder - source not provided").

## Render modes: one state model, many presentations

A render mode is a self-contained HTML/CSS/JS template under
`render/player/modes/` that consumes the exact same `scene.json` +
`assets.json` and implements `seek(t)`. Planned modes (from the
requirements): **faithful** (recreates the real Adobe Connect pod grid using
actual `podMoved`/`podSized` positions), **presentation-focused** (share pod
maximized, webcam small/PiP), **video-focused** (webcam maximized), and
**minimal** (share pod + essential content only). Chat in every mode that
shows it is rendered as an actual chat panel (scrolling bubbles, sender
names, RTL-aware) - never burned-in subtitles, per the requirement that it
should look like what a participant actually saw.

Because capture/mux only ever talk to "a web page with a `seek(t)` function"
and never to Adobe-Connect-specific data, adding a new mode is purely a
front-end change - the capture and mux stages don't change at all.

## Status: media decode fully validated, ready for `assets.py`

You ran `tools/probe_media.py` locally against session 2's real
`screenshare_3_17.flv` and `cameraVoip_0_2.flv` and sent back the JSON
report - no file upload needed, exactly as designed. Both decoded cleanly.
See `docs/FINDINGS.md` section 10 for the full results. One minor note: the
embedded first-frame thumbnail got a character dropped somewhere in the
chat copy/paste of its ~5KB base64 blob - not load-bearing (everything that
matters, codec/resolution/decode success, came through the surrounding JSON
fine), but a reason to treat the thumbnail feature as a nice-to-have to
verify separately if it ever matters, rather than relying on copy/paste for
it again - writing it straight to a file next time would be more robust.

Nothing is blocking `render/assets.py` anymore on the decode-feasibility
side. That's the natural next piece: audio/video decode+remux and PDF
rasterization/placeholder resolution, consuming `scene.json` and producing
an asset manifest the player can use.
