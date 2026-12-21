# DESIGN.md — Kargah Mobile (working name): Adobe Connect recording player

> One sentence: open an Adobe Connect offline-recording `.zip` and watch it
> faithfully — video, screen share, audio, chat, whiteboard, slides,
> participants — instantly, offline, on desktop and mobile, in Persian/RTL
> first-class fashion, from one Flutter codebase.

This document is the build plan. It is written *after* the risk experiments
(`experiments/RESULTS.md`) and the architecture decisions
(`docs/DECISIONS.md`), and it deliberately does **not** copy the old
Python project's structure — it borrows only its *format knowledge*
(`docs/FINDINGS.md`) and uses its synthetic-archive builder as golden data.

---

## 1. Product definition

### 1.1 The job to be done

A user has a folder of Adobe Connect "Make Offline" archives (`.zip`, each
containing `mainstream.flv`, `ftchatN.flv`, `ftcontentN.flv`,
`transcriptstream.flv`, `cameraVoip_X_Y.flv`, `screenshare_N_M.flv`, …). They
want to *watch a session*, not transcode it, not run a server, not open a
browser. Sessions are ~2 h; people have dozens. The app must:

1. **Open instantly** — pick a zip, see the room and start playing in < 1 s
   on a mid-range phone (parse + first frame; no transcode, no waiting).
2. **Play faithfully** — the recorded room: pods at their real positions,
   screen share / webcam video, presenter audio, chat transcript, whiteboard
   strokes, shared slides/PDF pages, attendee list, the synthetic cursor.
3. **Seek instantly** — drag the scrubber anywhere in a 2-hour session and
   get the right state < 100 ms (video keyframe + event-state recompute).
4. **Never crash** — a corrupt, partial, or unusual archive degrades
   gracefully and *explains* what is missing (the old project's hard-won
   stability lessons, FINDINGS #9, are non-negotiable requirements here).
5. **Be beautiful and intuitive** — modern Material 3 UI, full keyboard
   shortcuts on desktop, excellent RTL/Persian typography, accessible.
6. **Run on desktop + mobile from one codebase** — Windows, macOS, Linux,
   Android, iOS.

### 1.2 Explicit non-goals (v1)

- **No MP4/MKV export/rendering.** The old project's `render`/capture/mux
  pipeline (headless Chromium → PNG sequence → ffmpeg) is a *different*
  product (file conversion). This app is a *player*. Export can be a later
  add-on; it is out of v1 scope and out of the critical path.
- **No course-pack/shelf/library builder** (the old `course`/`shelf` CLI).
  A simple "recent archives" list is enough for v1; a library is v2.
- **No live-session viewing** (the old `legacy/parse_ws_timeline.py` path).
  Archives only.
- **No PPTX→image rendering pipeline** in v1 (see §6 documents).

### 1.3 Core audience note

Persian/RTL users are a **core** audience, not an afterthought: the synthetic
golden archive and every real session seen so far carry Persian names and
chat. RTL layout, Persian digit formatting, and Vazirmatn-class typography
are first-class requirements (§8), verified against the golden data.

---

## 2. What the archive actually is (format spec, from FINDINGS.md)

The app is only as correct as its understanding of the archive. The essential
model, condensed from `docs/FINDINGS.md` (the authoritative source):

- An archive is a **zip** of per-stream files, each stream being a pair
  `<name>.flv` (authoritative binary) + optional `<name>.xml` (lossy/redacted
  re-serialization — **always prefer the .flv**, FINDINGS #4).
- Every non-AV stream (`mainstream`, `ftchatN`, `ftcontentN`, `ftstageN`,
  `transcriptstream`, `indexstream`) is an FLV whose payload is almost
  entirely **tag type 18 (script data)**: one AMF0-encoded
  `[method, arg0, arg1, …]` per tag = one captured `NetStream.send()`.
- The **only** streams with real A/V samples (tag type 8/9) are the presenter
  streams `cameraVoip_X_Y.flv` (Nellymoser 22 kHz mono audio, sometimes + VP6
  video) and `screenshare_N_M.flv` (VP6 video, usually no audio).
- `indexstream` is a condensed duplicate of `mainstream` — **skip it when
  mainstream is present** (FINDINGS #2) or every room event double-counts.
- Events of interest (all `playEvent` with `{id,name,time}` arg0, `time` = ms
  into the recording): `userCreated`/`userDeleted` (attendees; re-joins get
  new ids — group by email), `StreamManagerId_Mainstream` (stream
  add/remove → maps a `cameraVoip_X_Y.flv` file to a time range + publisher),
  `ContentManagerId_Mainstream` (the global **content catalog**: ctID →
  shareType wb/document/screen + descriptors), per-pod `setContentSo`/
  `setWBSo`/`set_WB_So_<page>`/`setPdfContentSo`/`setCamSo`/
  `handleRecordingCursorDataMessage` (share state, whiteboard vector shapes,
  PDF viewer state, screen viewport, synthetic cursor), `setHistoryN` (chat
  scrollback), `podMoved`/`podSized`/`podDepthChanged` + `layoutManagerSerialized`
  (room geometry in the 791×560 reference canvas, FINDINGS #14).
- **Pod continuity**: a pod's file gets a new numeric suffix every reconnect
  (`ftcontent1`→`ftcontent15` = same pod). Resolve via `__registerSo__`
  naming `presenters/all/<podId>_X` (primary) or layout-snapshot
  `indexInfo.fileName` (fallback). FINDINGS #7/#8.
- **Multi-stream sync**: each FLV has its own per-file clock; the session
  clock comes from stream lifecycle events (E4). A reconnecting user gets a
  new record id even for the owner.
- **Stability rules** (FINDINGS #9): one bad AMF0 tag must never kill the
  archive (skip + report); NaN/Infinity must be sanitized out of JSON; a
  missing/empty dir must fail loudly; a bad ctID must not crash segment
  building.

The full event schema is in `docs/FINDINGS.md` §6–8; the Dart parser will be
written against that schema and **verified byte-for-byte against the Python
reference parser** on the golden archives (§7).

---

## 3. Architecture overview

```
┌─────────────────────────────────────────────────────────────────────┐
│                          Flutter app (one codebase)                  │
│                                                                      │
│  ┌──────────────┐   ┌──────────────┐   ┌──────────────────────────┐  │
│  │  Archive UI  │   │  Player UI   │   │  Library / Recent list   │  │
│  │ (open zip,   │──▶│ (room stage, │◀──│  (persisted, resume)     │  │
│  │  folder,     │   │  controls,   │   └──────────────────────────┘  │
│  │  drag-drop)  │   │  pods/chat/  │              ▲                  │
│  └──────────────┘   │  slides/     │              │                  │
│                     │  participants)│      ┌──────┴───────┐          │
│                     └──────┬───────┘      │  Settings    │          │
│                            │              │  (theme, lang,│          │
│                            ▼              │   audio, docs)│          │
│  ┌─────────────────────────────────────┐  └──────────────┘          │
│  │           Session model (in memory) │                            │
│  │  people / pods / room / tracks /    │                            │
│  │  documents / events  (scene.json)   │                            │
│  └──────────────┬──────────────────────┘                            │
│                 │                                                    │
│  ┌──────────────▼──────────────┐   ┌──────────────────────────────┐  │
│  │  Parser (Dart, pure)        │   │  Media layer                 │  │
│  │  zip → FLV/AMF0 → scene     │   │  media_kit player (VP6/H264  │  │
│  │  (amf0.dart, flv.dart,      │   │  video + nellymoser audio via│  │
│  │   archive_parser.dart,      │   │  custom full-flavor libmpv)  │  │
│  │   scene_builder.dart)       │   │  + PDF/page raster (pdfx)    │  │
│  └─────────────────────────────┘   └──────────────────────────────┘  │
│                                                                      │
│  ┌────────────────────────────────────────────────────────────────┐  │
│  │  Platform: file pickers, secure storage, window management     │  │
│  └────────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
```

Three hard boundaries, each independently testable:

1. **Parser** (pure Dart, no Flutter deps): zip bytes → `Session` object.
   Verified against the Python reference on golden archives. This is the
   "correctness" boundary.
2. **Session model** (pure Dart): the `scene.json`-equivalent — people, pods,
   room geometry/visibility, tracks (logical, segment-mapped), documents
   (pages/shapes/pdf-state), and one time-ordered event list. Mode-independent,
   exactly like the old project's `scene_model.py` (a decision we *keep*
   because it earned its keep — see DECISIONS.md D5).
3. **Player/UI** (Flutter): consumes only the `Session` object; never touches
   AMF0/FLV/zip. Renders the room, drives media_kit, handles input.

Why this split: the old project proved that separating "decode the archive's
internals" (timeline.json) from "present it" (scene.json → player) is what
made multiple render modes and robust testing possible. We keep that lesson
and drop everything else (the Chromium capture pipeline, the CLI/TUI, the
course-pack builder).

---

## 4. Vertical slices (each working + tested before the next)

The build proceeds in slices that each deliver something demonstrable. Order
is chosen to de-risk early (parser + playback first, polish last).

### Slice 0 — Project scaffold + CI + analysis (day 1)
- `flutter create` with android/ios/macos/windows/linux; strict
  `analysis_options.yaml` (very_good_analysis or flutter_lints + custom),
  `flutter analyze` + `dart format` clean from commit one.
- CI (GitHub Actions): matrix build for all 5 platforms + `flutter test` +
  analyzer + formatter check on every push/PR.
- Repo polish scaffolding: README skeleton, LICENSE, CONTRIBUTING, issue
  templates, roadmap.
- **Done when:** CI green on all 5 platforms with a hello-world.

### Slice 1 — Parser core + golden-data verification (the correctness spine)
- Dart `amf0.dart` (AMF0 decoder, mirrors `lib/amf0.py`), `flv.dart` (tag
  reader), `archive_parser.dart` (zip → per-stream messages), with the
  on_error/skip-and-report semantics of FINDINGS #9.
- `scene_builder.dart` → `Session` (people/pods/room/tracks/documents/events),
  mirroring `render/scene_model.py`'s output shape.
- **Golden-data test harness**: a Dart test that runs the parser on the
  synthetic golden archives (`experiments/out/synth`, `experiments/out/large`)
  and asserts the `Session` matches the Python reference `timeline.json` /
  `scene.json` field-for-field (people, chat, share segments, whiteboard
  shapes, pod continuity, tracks). Plus error-injection tests (bad AMF0 tag,
  corrupt FLV, missing stream, NaN) proving no-crash + graceful degrade.
- **Done when:** parser passes golden-data parity + all error-injection tests;
  4102-message large archive parses < 200 ms (E5 measured 94 ms desktop).

### Slice 2 — Instant open + room stage (first watchable thing)
- File open (file_picker + drag-drop on desktop), zip read, parse, build
  `Session`, show duration/pods/people.
- Render the **room stage**: pods at real recorded positions (791×560 canvas
  scaled to viewport), pod titles, z-order from depth, visibility windows.
  Faithful layout mode only (the old project's proven "faithful" concept).
- **Done when:** opening the golden archive shows the real room layout in
  < 1 s, no crashes, on desktop + Android emulator.

### Slice 3 — Media playback (the risky core, proven by E1/E3/E4)
- media_kit integration: one `VideoController`/`Player` per active A/V
  segment, offset by `start_ms` on the session clock; VP6 video + Nellymoser
  audio played **directly** (custom full-flavor libmpv — DECISIONS D2).
- Session clock: a single `SessionClock` (play/pause/seek/speed) that maps
  wall-clock → session-ms and drives both media positions and the event
  timeline. Segment hand-off at reconnect boundaries (no invented content).
- **Done when:** the golden archive's presenter audio + screen-share video
  play in sync, seek works, on desktop + Android.

### Slice 4 — Content: chat, whiteboard, slides, cursor, participants
- Chat panel (RTL-aware bubbles, auto-scroll, sender colors, search) fed by
  `transcriptstream` + `setHistoryN` scrollback.
- Whiteboard/annotation vector rendering (the old project's exact draw math:
  `px = (bx + x*bw) * sx`, stroke `weight * s`, outline-only rect/ellipse,
  filled dots for lone points, per-shape alpha, page-anchored PDF overlay
  strokes, integer-normalized shape ids for re-broadcast dedup — README
  v3–v6 lessons ported as pure Dart/CustomPaint or SVG).
- Slides/PDF pages: page resolution via the policy chain (provided local
  file → placeholder → blank; **fetch is PDF-only and never PPTX**, the old
  project's hard product constraint). Page changes from `setWBSo currentPage`
  + `setPdfContentSo` memento (`tPgNum`/`bPgNum`/`zmR`).
- Synthetic cursor rendering from `handleRecordingCursorDataMessage`.
- Attendee list (live join/leave, grouped by email).
- **Done when:** all golden-archive content renders correctly; RTL Persian
  chat shapes properly; annotations land on the right page/position.

### Slice 5 — Polish: controls, shortcuts, RTL typography, accessibility
- Full transport controls (play/pause, scrubber with chapter/segment markers,
  speed 0.5–3×, volume, fullscreen/cinema, frame-step on desktop).
- Keyboard shortcuts (desktop): space, ←/→ seek, J/L, K, F, M, C (chat),
  ? (help), digits (chapter jump).
- RTL/Persian typography: Vazirmatn (the old project already ships
  `render/player/fonts/Vazirmatn-*.woff2`), Persian digit option, proper
  BiDi in all text (names, chat, labels), `Directionality` everywhere.
- Accessibility: semantic labels, focus order, screen-reader announcements
  for chat/participants, high-contrast theme option, reduced-motion.
- Theme: studio-dark (default) + faithful-light (the old project's two modes,
  which were "purely a new stylesheet" — we keep that as two themes).
- **Done when:** a Persian user can watch a session end-to-end with keyboard
  + mouse/touch, everything readable and accessible.

### Slice 6 — Robustness hardening + performance pass
- Fuzz/corruption suite: truncated zips, bad AMF0, missing streams, split
  parts, Persian-filename zips, empty dirs — all must degrade + explain.
- Memory: stream segments are opened lazily and closed when off-window; a
  2-hour session with 11 reconnect blips must not hold 11 open decoders.
- Battery/CPU: pause decoding when backgrounded; cap concurrent players.
- **Done when:** the corruption suite passes, memory stays flat over a
  simulated 2-hour playback, no UI jank in a frame-timing test.

### Slice 7 — Release engineering
- One-command install/run (`flutter run -d <device>`, plus a `tool/` script).
- Downloadable release builds per platform (CI artifacts + GitHub Releases).
- README with screenshots/GIF, architecture doc, CONTRIBUTING, issue
  templates, roadmap, LICENSE.
- **Done when:** a stranger can clone, run one command, and watch a session;
  release builds exist for all 5 platforms.

---

## 5. Media layer (the decisive technical choice — see DECISIONS.md D2)

**Primary: media_kit + media_kit_video (MIT), with a custom `full`-flavor
libmpv that includes the Nellymoser decoder.**

- media_kit gives a complete, synced, seekable player (decode + render + A/V
  sync + speed control) on all 5 platforms, MIT-licensed, and its default
  libmpv already decodes **VP6** (the screen-share/webcam video codec) and
  demuxes **FLV** (E1).
- The one gap: default libmpv lacks **Nellymoser** audio on 4/5 platforms
  (E1). The fix is the *documented* media_kit path: bundle a custom
  `full`-flavor libmpv (permissive license, all decoders incl. nellymoser)
  per platform via `dependency_override` / vendored frameworks. Linux uses
  the system libmpv (already has nellymoser).
- Result: **direct VP6 + Nellymoser playback, no transcoding, perfect
  single-player sync**, permissive licensing throughout.

**Fallback (if custom libmpv proves too heavy for v1): media_kit for video +
ffmpeg_kit_flutter_new_full (LGPL) for Nellymoser audio decode→PCM, synced to
media_kit's position.** More moving parts, fiddlier sync, but zero custom
native builds. Documented in DECISIONS.md D2 as the contingency.

**Rejected:** fvp/mdk (proprietary, unfree — E7); full-gpl ffmpeg-kit (would
force GPL-3.0 on the app); audio-transcode-first (E6: 3–6 min wait on mobile
violates "no waiting").

Media playback details:
- Each A/V **segment** is one media_kit source (the raw `.flv` path/bytes),
  positioned at `segment.start_ms` on the session clock. Reconnect segments
  hand off cleanly; gaps are never papered over (old project's rule).
- VP6 frames are independently decodable and keyframe-dense (E3), so seek
  lands on a keyframe and decodes forward — sub-100 ms even cold.
- Screen-share VP6 is reported at padded 16-multiple dimensions (e.g.
  1920×1088 for a 1920×1080 capture, FINDINGS #10) — crop the padding rows
  when compositing.

---

## 6. Documents (slides / PDF / whiteboard)

The archive never contains the PDF/PPTX source — only filename, size, and a
server-relative `downloadUrl`. Policy chain (per document, from the old
project's `assets.py`, kept as a product constraint):

1. **Provided** — user supplies a local source file matching the label →
   rasterize pages (PDF via `pdfx`/`pdftoppm-equivalent`; PPTX **never
   fetched or rendered from server** — hard-gated, regression-tested).
2. **Fetch** (opt-in, best-effort, **PDF only**) — try `downloadUrl` against
   the original server; usually fails (gone/auth), so it's a pluggable
   resolver, never a hardcoded dead end. PPTX fetch is unreachable by
   construction.
3. **Placeholder** — clean "Slide N — source unavailable" at the document's
   correct aspect ratio, so annotations still sit at the right scale.
4. **Blank** — no background, strokes only.

Whiteboard/annotation rendering ports the old project's **exact** draw math
and coordinate-space rules (README v3–v6): content-space normalization
against `setWBSo nativeWidth/Height`, PDF-overlay strokes mapped through the
page rect using the page's real point size, viewer-AR validation, integer
shape-id normalization for re-broadcast dedup, one-page-board rescue. These
are pure-math rules with no dependency on the old project's code structure —
they belong in a well-tested Dart `annotation.dart` module.

v1 scope limit (honest): typed-text annotations (`htmlText`) and multi-author
drawing have never been seen in a real archive (FINDINGS §19); the schema
handles them generically but they are unverified. Shown as a known limitation,
not silently broken.

---

## 7. Testing strategy (verified by me, not by the user)

- **Unit**: AMF0 decoder (every type marker + error markers), FLV tag reader,
  archive parser, scene builder, annotation math, segment/clock mapping,
  Persian-digit formatting, RTL text helpers.
- **Golden-data parity** (the spine): Dart parser output vs Python reference
  `timeline.json`/`scene.json` on every golden archive, field-for-field. Any
  divergence fails CI. This is how we "use the old Python code and the sample
  archives as golden data to verify the new parser" — the Python parser *is*
  the spec, the synthetic archives are the samples.
- **Error injection** (FINDINGS #9 regressions, ported): one bad AMF0 tag →
  skip+report not crash; NaN/Infinity → sanitized; missing/empty dir → loud
  fail; bad ctID → no TypeError; corrupt FLV header → stream dropped not
  archive dropped.
- **Integration**: open golden zip → Session → render stage → assert pods/
  chat/shapes present; seek sequence (non-monotonic, backwards) → exact state
  at final t (the old project's scrub-safety test, ported).
- **Performance**: parse-time budget (large archive < 200 ms), open-to-first-
  frame budget, seek latency budget, memory-flat-over-playback, frame-timing
  (no jank) — run in CI where possible, documented where device-bound.
- **Widget/golden tests**: room stage, chat panel, controls — layout + RTL
  golden images.
- **What CI cannot verify** (listed honestly in the final report): real
  Android/iOS device playback, real 2-hour archive at full length, Windows
  custom-libmpv nellymoser, real-device battery/thermal.

---

## 8. UX / UI design

- **Layout**: a room *stage* (the faithful recorded layout) as the hero, with
  collapsible side panels: Chat, Participants, Slides/Shares index. On
  mobile, panels become bottom sheets / tabs; on desktop, dockable sidebars.
- **Controls**: a scrubber with segment/chapter markers (reconnects, share
  switches), play/pause, speed, volume, fullscreen/cinema, frame-step
  (desktop), and a command palette (Ctrl+K, like the old project's).
- **Persian/RTL first-class**: full RTL layout mirroring, Vazirmatn typography,
  Persian-digit option, BiDi-correct chat/names/labels, a dedicated complete
  Persian experience and a complete English experience (the old project's
  "v16 bilingual by design — never a blend" rule, kept because it's right).
- **Accessibility**: semantic labels, focus management, screen-reader
  announcements (chat arrives, participant joins), high-contrast + reduced-
  motion options, keyboard-only operability on desktop.
- **Graceful degradation UI**: when a stream/document is missing, the pod/
  panel shows a clear, honest "this part is missing from the archive" state —
  never a black hole or a crash (the product's "degrade gracefully and
  explain what is missing" requirement).
- **Instant-open feel**: splash → parse (show progress for large archives) →
  room + first frame. Target < 1 s on desktop, < 2 s on mid-range mobile
  (E3/E5 budgets).

---

## 9. Data / persistence

- **Recent archives + resume position + per-player settings** (speed, panel
  states, theme, language) persisted locally (`shared_preferences` / `drift`
  for a small relational store of sessions + progress). Content-hash ids so
  moving/rebuilding a pack never loses progress (old project's rule).
- **No cloud, no telemetry, no network required** for playback (privacy +
  the "offline" promise). The only optional network use is the opt-in PDF
  fetch (§6), clearly user-initiated.
- Files stay on device; the app reads zips in place (no forced extraction to
  a private dir — though a cache for parsed Sessions is fine).

---

## 10. Risks & mitigations (top of mind)

| Risk | Mitigation |
|---|---|
| Custom full-flavor libmpv build is heavy/fragile across 5 platforms | DECISIONS D2 fallback: media_kit video + ffmpeg_kit_full audio; or ship v1 with Linux+Windows(system/full) first and mobile via fallback |
| Dart parser diverges from Python reference on a real archive | Golden-data parity test in CI + error-injection suite; Python parser remains the spec |
| Real-archive edge cases unseen (AMF3, PPTX descriptor, polls/Q&A pods) | Parser is generic AMF0 (FINDINGS #5) + skip-and-report; unseen pod types degrade to generic layout; AMF3 explicitly reported not crashed |
| VP6/Nellymoser device performance | E3: ~128× realtime headroom on H.264 single-thread; VP6 comparable; lazy segment open/close caps memory |
| RTL/Persian typography regressions | Golden-widget tests with Persian strings; Vazirmatn bundled; BiDi verified on golden chat |
| 2-hour session memory | Lazy open/close of segment decoders; flat-memory perf test in Slice 6 |

---

## 11. What "done" looks like (v1 exit criteria)

- Open any well-formed AC archive zip and watch it faithfully, instantly, on
  desktop + mobile, with audio, video, screen share, chat, whiteboard, slides,
  participants, and cursor — no transcoding, no browser, no server.
- Persian/RTL users get a complete, beautiful, first-class experience.
- Corrupt/partial archives degrade gracefully and explain themselves.
- All tests (unit + golden-parity + error-injection + integration + perf) run
  in CI on all 5 platforms; the honest "could not verify" list is published.
- A stranger can clone, run one command, and star the repo.
