# Findings log

Running knowledge base of everything learned about the Adobe Connect
recording format, in the order we learned it. Update this file whenever a
new session reveals something new.

## 1. The live-viewer protocol (from a WebSocket capture)

Adobe Connect's Flash client (`meetingas3app`) tunnels one RTMP
`NetConnection` over a WebSocket proxy to watch a recording. That connection
multiplexes several named `NetStream`s, each a separate event timeline:

| NetStream name      | Contents |
|---|---|
| `indexstream`        | condensed/duplicate master timeline (see #4) |
| `mainstream`         | **the** master room timeline: users, pod layout, content-share state, voip/video stream add/remove |
| `ftcontent{N}`       | one specific Share pod's own state: slide/doc/whiteboard ctID, pointer, controls |
| `ftchat{N}`          | chat pod state + full scrollback history object |
| `ftstage{N}`         | main-stage/video layout pod |
| `transcriptstream`   | flattened chat transcript, with absolute ms timestamps |
| `cameraVoip_X_Y`     | one presenter's actual audio/video (real media, not events) |

Every event's `time` field is milliseconds since the recording started -
directly usable as an EDL. This was reverse-engineered from a 22-second
WebSocket capture (`legacy/parse_ws_timeline.py`), but all 896+ sync events
for the *entire* recording arrive in that short burst (a catch-up dump),
while actual A/V media streams separately and weren't captured (capture only
logged `type: "Text"` frames, no binary).

This approach is fragile: needs a live viewing session, a short-lived
per-session `ticket`, and ideally browser automation to legitimately obtain
it. **Superseded by #2 once we had an actual archive.**

## 2. The official offline-recording archive is the same data, statically

`raw.zip` (the "Make Offline"/archive export) contains, per pod/stream, a
pair of files:

```
<streamName>.flv   the actual FLV container
<streamName>.xml   a full textual dump of every FLV tag
```

Streams seen so far: `mainstream`, `indexstream`, `ftchatN`, `ftcontentN`,
`ftstageN`, `transcriptstream`, `cameraVoip_X_Y`, plus `document-metadata.xml`
/ `sco_metadata.xml` (pre-extracted chat index by seek position) and
`telephony-files.xml` (phone bridge legs, empty if none).

`indexstream` has the same event *types* as `mainstream` but ~50x fewer
messages (149 vs 8620 in session 1) - it's a condensed seek/keyframe index.
**Skip it whenever `mainstream` is present**, or every room-level event gets
double-counted.

## 3. What's actually inside these .flv files

Parsed the raw FLV tag structure directly (`lib/amf0.py`). Every non-AV pod
file is a normal FLV container that's almost entirely FLV tag type 18
(script-data) plus one empty/dummy tag type 8 placeholder:

```
ftchat0.flv            tags=554   script=553
ftcontent1.flv         tags=10    script=9
ftstage2.flv           tags=6     script=5
indexstream.flv        tags=150   script=149
mainstream.flv         tags=8621  script=8620
transcriptstream.flv   tags=123   script=122
```

Each script-data tag is one AMF0-encoded `[methodName, arg0, arg1, ...]` -
literally one `NetStream.send()` call captured during the live meeting. This
is a 1:1 correspondence with the paired `.xml` (`ftchat0.xml` has exactly 553
`<Message>` elements). **The `.xml` is just a re-serialization of this same
binary data to text.**

Only the dedicated presenter A/V stream (`cameraVoip_X_Y.flv`) carries real
tag type 8/9 (audio/video) payloads with actual codec samples - the event
classifier intentionally ignores those tag types. That stream does still
interleave a few type-18 tags too (`onTimeCoordInfo`, `pacingTick`,
`publisherMachineInfo`) if you need fine A/V sync/timing data.

## 4. The redaction discovery: parse the .flv, not the .xml

Session 1's archive had names and much chat text **blanked in the XML**
(`<fullName><![CDATA[ ]]></fullName>`), but the matching `.flv` binaries were
untouched. Decoding the AMF0 binary directly recovered everything:

| | from `.xml` (redacted) | from `.flv` (raw AMF0) |
|---|---|---|
| Names | blank | all 31 attendees' full names |
| Chat text (end of session) | 74/118 blank | 0/118 blank |
| Pre-join scrollback | blank | fully readable |

**Lesson: always parse the `.flv` binary directly when you have it.**
`lib/parse_connect_archive.py` does this; `legacy/parse_xml_archive.py` (XML
path) is kept only for reference/comparison.

## 5. `lib/amf0.py` is fully generic

`iter_flv_tags()` is a plain FLV tag reader (no Adobe-specific assumptions).
`iter_script_messages()` just filters tag type 18 and AMF0-decodes the
payload. Verified zero decode errors across every pod file in session 1's
archive. This should work unmodified on any other AMF0 script-data pod
(poll, Q&A, notes, quiz, attendee list, breakout rooms, etc.) in any future
session, since they're all produced by the same `NetStream.send()`
mechanism.

Two known gaps, not yet hit but worth watching for:
- **AMF3**: the decoder only handles AMF0. If a file throws
  `unsupported AMF0 marker 0x11`, that's the AMF3 switch byte - would need a
  proper AMF3 decoder (reference tables, different type markers) added to
  `amf0.py`.
- **Real A/V codec parsing**: tag type 8/9 payloads (actual audio/video
  samples) aren't decoded by this module at all - that's a separate,
  well-trodden demuxing problem (ffmpeg handles it fine once remuxed to a
  clean FLV/MP4).

## 6. Event schema reference (AMF0 object shapes seen so far)

All of these arrive as `playEvent` messages whose `arg0` is either a plain
sentinel string (`"__start__"` / `"__stop__"`) or an object
`{id, name, time}` where `name` identifies the event type and `time` is the
ms offset into the recording:

- **`userCreated`** - `arg1` = full user record (`id`, `email`, `fullName`,
  `role`, ...). Each (re)join gets a **new** `id`; group by `email` for a
  real person.
- **`userDeleted`** - `arg1` = the user record `id` that left.
- **`userStatusChanged` / `userVoipStatusChanged`** - presence/mic state
  changes, `arg1` = user id.
- **`StreamManagerId_Mainstream`** - `arg1` = `"streamAdded"`/`"streamRemoved"`,
  `arg2` = list of `{streamId, streamName, streamType, streamPublisherID,
  startTime}`. This is how you map a `cameraVoip_X_Y.flv` file to a time
  range and a publisher.
- **`ContentManagerId_Mainstream`** (on `mainstream`) or any `ftcontentN`
  pod's own channel - `arg1` is one of:
  - `setContentSo` → `arg2` = list of `{code, name, newValue, oldValue}`;
    watch `ctID` (which content object is shown, `-1` = nothing),
    `shareType` (`wb` = whiteboard; PDF/PPTX/screen-share values TBD -
    session #2 territory), `originalPodName`.
  - `setPointerSo` → presenter's laser pointer `{visible, x, y}`.
  - `setControlsSo` → `{fullScreen_enable, fullScreen_follow, wbOn, ...}`.
- **`ftchatN` scrollback** - `arg1` = `"setHistoryN"`, `arg2` = list of
  `{fromName, fromPID, toName, toPID, text, type, when}` (`when` = epoch ms).
- **transcriptstream chat bubble** - `arg0` = `{iconType:"chat", label, name,
  time}` directly (no id/name wrapper) - `label` is the message text.
- **`podMoved` / `podSized` / `podDepthChanged` / `backgroundChanged`** - pod
  layout tweaks.
- **`layoutManagerSerialized` / `podManagerSerialized` /
  `userManagerSerialized` / `podTypeManagerSerialized` /
  `roomManagerSerialized`** - full-state snapshots of the room, not just
  deltas.

## 7. Session #2 answers everything from the open-questions list

Session 2 (webcam + whiteboard + PDF + screen share, by two differently-
numbered-but-actually-the-same presenter) answered every open question from
section 6 above, plus revealed an architectural wrinkle we hadn't seen yet
(pod continuity across reconnects). Full write-up: `sessions/session_02_
slides_whiteboard_screenshare/NOTES.md`. Summary of the new schema:

### The global content catalog (`ContentManagerId_Mainstream`, on `mainstream`)

This channel maintains `presenters/all/ContentDb_so`, a dict keyed by `ctID`,
which is the authoritative source for what a ctID *is*:

```jsonc
// a pre-registered (empty) whiteboard
{"ctID": 12, "shareType": "wb", "whiteboardDescriptor": {"theName": "Whiteboard 12"}}

// a shared PDF (converted server-side via pdf2swf)
{"ctID": 13, "shareType": "document",
 "documentDescriptor": {"downloadUrl": ".../name=math_algs.pdf", "fileSize": "281187",
                        "playbackFileName": "/common/players/pdf2swf/2/viewer.swf", ...}}

// a whiteboard OVERLAID on top of that same PDF, for annotations
{"ctID": 14, "shareType": "wb",
 "whiteboardDescriptor": {"isOfTypeOverLayed": true, "theName": "Whiteboard 14"}}

// a screen share
{"ctID": 15, "shareType": "screen",
 "screenDescriptor": {"pubUserID": 1, "streamID": "screenshare_1"}}
```

Each pod's own local channel (below) just references a `ctID` number; you
need this global catalog to know what that number actually means. Deletion
shows up as `{"code": "delete", "name": <ctID>, "newValue": null}`.

### Per-pod Share state (`ftcontentN`, `arg1` values)

- **`setContentSo`** - `ctID`/`sharerID`/`originalPodName` changes - which
  catalog entry is currently displayed, and by whom. `ctID: -1` = nothing
  shown. (Same shape as session 1, just with real values this time.)
- **`setWBSo`** - the whiteboard/PDF-viewer's own state: `currentPage`,
  `lastPageSeen`, `lastShapeOnPage` (array indexed by page = last shape id
  added to that page - lets you count shapes per page), `nativeWidth`/
  `nativeHeight` (canvas size shapes are normalized against), `version`.
- **`set_WB_So_<pageIndex>`** - one shared object **per page**, lazily
  registered the first time that page is visited, keyed by shape id. Each
  value is a full vector shape:
  ```jsonc
  {"type": ..., "x":.., "y":.., "z":.., "width":.., "height":.., "rotation":..,
   "strokeCol":.., "strokeWeight":.., "fillCol":.., "alpha":.., "depth":..,
   "editedBy": <user record id, or -1>, "htmlText": "" (non-empty = text tool),
   "pts": [{"x":.., "y":..}, ...]}  // normalized 0-1 against setWBSo's native W/H
  ```
  Deletion: `{"code": "delete", "name": <shapeId>}`.
- **`setPdfContentSo`** - per-viewer PDF navigation: `individualControl`
  (sync/unsync page-turning across viewers), `uID`, and a `memento` string:
  `|rotn-0|tPgNum-2|bPgNum-2|tPgOff-0|tLOff-0|tRPct-0.94|bPgOff-178|AR-1.33|zmR-1.27|...`
  (`tPgNum`/`bPgNum` = top/bottom visible page, `zmR` = zoom ratio).
- **`setCamSo`** - the shared screen's actual pixel dimensions (`w`/`h`,
  e.g. 3248x2160) and pan/preview rectangles (`bPreview`, `bScroll`).
- **`handleRecordingCursorDataMessage`** - a continuous synthetic-cursor feed
  during screen share: `{x, y, btn, cursor, windowInteractable}` (x/y
  normalized 0-1). **Adobe Connect does not burn the OS cursor into the
  screen-share video** - it's composited at playback time from this separate
  event stream. connect2mp4 needs to render this itself to match the live
  view.
- **`recordingScoReady`** - fires once a newly-shared content object (e.g. a
  PDF) has finished server-side processing; `arg2` = that ctID.

### Pod continuity across reconnects (new architectural discovery)

A pod's archived file gets a **brand-new numeric filename suffix every time
the room has a reconnect/resync** - `ftcontent1`/`ftcontent15` turned out to
be the *same* Share pod (module/pod id 20), and `ftchat0`/`ftchat14` the same
Chat pod (module/pod id 2), just two archive segments either side of a
mid-session drop. The only reliable way to detect this: watch
`layoutManagerSerialized.layouts.*.modules.<id>.indexInfo.fileName` - it
literally flips from `FtContent1` to `FtContent15` for the same module id at
the moment of reconnect (`podRenamed`/`podTitleSuffixChanged` events fire at
the same instant). `parse_connect_archive.py`'s `resolve_pod_continuity()`
automates this into `timeline.json`'s `pod_continuity` field - always check
it before assuming differently-numbered pod files are unrelated. The
reconnect itself is visible as a ~10-minute run of bare `"@"` heartbeat
pings on `mainstream` with no user/content activity, followed by a full
resync burst (`layoutManagerSerialized`, `podManagerSerialized`,
`userManagerSerialized`, `podTypeManagerSerialized`, `roomManagerSerialized`,
plus `ContentManagerId_Mainstream`/`PreferencesManagerId_Mainstream`
re-registering) all at the same timestamp.

Bonus trap this revealed: **a reconnecting user gets a brand-new participant
record id, even the room owner.** In session 2, user id 1 and user id 84 are
the same physical person (same `pID: "23075"`, same `fullName`) - confirmed
by cross-referencing `userManagerSerialized`'s full snapshot (the only place
an always-present owner's name shows up, since they never get a `userCreated`
broadcast of their own).

### Stream/file naming convention (now fully decoded)

`StreamManagerId_Mainstream` assigns a **globally incrementing numeric id per
new logical stream in the room** (not per user): `cameraVoip_0` (first
presenter's cam), `screenshare_1` (first screen share), `cameraVoip_2`
(second presenter's cam), `screenshare_3` (second screen share) - in creation
order. The archived filename's *second* number
(`cameraVoip_0_<N>.flv`, `screenshare_1_<N>.flv`) is a **per-reconnect
archive-segment counter**: every time that logical stream drops and
reconnects, a new output file is produced with the next number, which is why
session 2 has eleven near-empty `cameraVoip_0_4.flv` .. `cameraVoip_0_13.flv`
files for one presenter's handful of camera blips.

### Audio codec (confirmed from raw FLV tag bytes)

Adobe Connect's voip audio is **Nellymoser, 22 kHz, mono** (FLV
SoundFormat 6) - decodable directly by ffmpeg/libavcodec, no exotic codec
work needed for the MP4 muxing step.

## 8. Session #3: confirmed webcam video + multiple simultaneous Share pods

Full write-up: `sessions/session_03_webcam_pods/NOTES.md`. Three new things:

### A/V codec ids finally let us tell audio-only vs audio+video apart

`onMetaData`'s payload is positional: `[duration, videocodecid, audiocodecid,
canSeekToEnd, createdby, creationdate]` (confirmed by cross-checking against
raw FLV tag bytes - see finding #3). `videocodecid`/`audiocodecid` of `0`
means that track doesn't exist at all, not just "unknown". Values seen:
`videocodecid 4` = On2 VP6 (webcam/screen video), `audiocodecid 6` =
Nellymoser. This is now captured per-stream into `timeline.json`'s
`av_streams` field, and it works from the `.xml` fallback too (see below) -
so you can tell whether a stripped-down `cameraVoip_X_Y.xml`-only stream
ever had real video, without needing its `.flv` at all.

**Correction to earlier sessions:** re-running this check against sessions 1
and 2 revealed neither ever actually had webcam video (`has_video: False` on
every single `cameraVoip_*` stream in both) - they were voip audio only the
whole time, despite me describing session 1 loosely as "webcam
talking-head" before this check existed. Session 3 is the first confirmed
real webcam video: `cameraVoip_1_3` (first ~63 minutes) has it, then after a
reconnect `cameraVoip_2_7` reverts to audio-only (camera not turned back on).

### Multiple simultaneous Share pods (not just sequential re-shares)

Sessions 1-2 only ever had one active Share pod at a time (re-shown via
reconnect continuations, see finding #7). Session 3 has **three independent
Share pods** open at overlapping times - proven via `podCreated` / `podAdded`
/ `podMoved` / `podRemoved` events on `mainstream` (now captured into
`pod_layout_events`): pod 23 ("Share 4") is explicitly created and added to
layout `L1` *while pod 20 is still open and visible*, and both coexist until
pod 20 is later removed. `share_segments` already produces correct
independent per-pod timelines for this (each keyed by its own `ftcontentN`
stream) - just don't assume only one Share pod can be on screen at once when
building the compositor.

### Pod-id resolution: a second, more robust signal

The layout-snapshot method from finding #7 broke here: pod 23 was created
*between* the session's two full `layoutManagerSerialized` snapshots, so its
first archive file (`ftcontent4`) never appears in either and came back
unresolved. Fixed with a much better signal that doesn't depend on snapshot
timing at all: **every `__registerSo__` names its shared object
`presenters/all/<podId>_X` or `public/all/<podId>_X`** - e.g.
`presenters/all/23_Content` on `ftcontent4`'s very first messages. The pod id
is baked directly into the stream's own data; `resolve_pod_continuity()` now
tries this first and only falls back to the layout-snapshot method for
streams that don't register a pod-scoped shared object (correctly leaves
`mainstream`/`transcriptstream` unresolved - they're singleton room streams,
not pods).

### XML-only streams are now readable (`lib/xml_amf.py`)

`lib/parse_connect_archive.py` previously only globbed `*.flv`, so any
stream stripped down to just its `.xml` (to shrink an upload) was invisible
to the whole pipeline - including, it turns out, `cameraVoip_0_3` in session
1, which was `.xml`-only from the very first upload and we just hadn't
noticed. Added `lib/xml_amf.py`, a small self-contained AMF0-as-XML decoder
(same `(tag_time, method, args)` shape as `amf0.py`'s binary reader), used as
a best-effort fallback for any `.xml` lacking a matching `.flv`. It can't
recover actual audio/video samples (XML can't carry binary codec data at
all - that's a hard limit of the format, not a redaction issue), but
duration, codec ids, and every script-data event (chat, content state,
whiteboard shapes, pod lifecycle, ...) all come through fine.

Caught a real parser bug doing this: the AMF0-as-XML dump serializes an
*empty* object/ECMA-array indistinguishably from an empty Array (both
degenerate to a bare `<Array/>`), so `layoutManagerSerialized`/
`podManagerSerialized`/`userManagerSerialized` parsing crashed the first
time an empty `modules`/`pods`/`users` dict came through this path. Fixed by
guarding every such field with an `_as_dict()` helper. This only affects the
XML fallback path - the binary AMF0 reader (`amf0.py`) doesn't have this
ambiguity since the type marker is unambiguous on the wire.

## 9. Stability/reliability audit (no new session, just hardening)

Triggered by explicitly auditing the project rather than adding a new
session. Found and fixed four real bugs by actually testing failure modes
instead of assuming the happy path was the only path:

1. **One malformed AMF0 tag crashed the entire archive.** Confirmed by
   constructing a synthetic FLV with a single tag carrying an invalid AMF0
   type marker (e.g. what an AMF3 switch-marker tag - our still-open risk
   from finding #5 - would look like to this decoder): the whole
   `parse_archive()` call raised and produced *zero* output, even though
   every other stream in the archive was perfectly fine. Fixed: both
   `amf0.iter_script_messages` and `xml_amf.iter_script_messages` now take
   an `on_error` callback - a bad tag is reported and skipped instead of
   killing the file. A second, outer layer in `parse_connect_archive.py`
   also isolates failures that happen *before* any tag (corrupt header,
   missing file) to a single stream, so one bad file degrades to "this
   stream is missing" instead of "the whole archive fails". Every skipped
   tag/stream is now reported in `timeline.json`'s new `parse_errors` list.
2. **NaN/Infinity were leaking into the output JSON.** AMF0 `Number` can
   decode to `NaN` (seen for real: `'linkedPodId': NaN` in a `podCreated`
   record in session 3). Python's `json.dump` silently emits the literal
   tokens `NaN`/`Infinity`, which is **invalid per strict JSON (RFC 8259)**
   - confirmed this would break any non-Python consumer (e.g.
   `JSON.parse` in a browser rejects it outright). Both session 2 and
   session 3's already-checked-in `timeline.json` had this. Fixed with a
   recursive `sanitize_for_json()` pass before every write, plus
   `allow_nan=False` on the actual `json.dump` call as a belt-and-braces
   check that fails loudly if anything is ever missed.
3. **A missing/empty extracted directory failed silently** with exit code 0
   and an empty-but-"successful"-looking `timeline.json` - the kind of thing
   that wastes an hour before you notice the typo in a path. Fixed: a
   missing directory now raises immediately with a clear message; an empty
   one (no `.flv`/`.xml` at all) produces an explicit `parse_errors` entry.
4. **A crash risk in `build_share_segments`**: a ctID value that failed
   `int()`/`float()` conversion fell through to a raw (possibly
   non-numeric) value, which was then compared with `< 0` - `TypeError` on
   anything that isn't directly comparable to an int. Fixed with an
   `isinstance` guard.

Also added `tests/run_regression.py`: runs the parser against every real
session fixture (crash-free, no `parse_errors`, strict-JSON-valid, matches
the checked-in `timeline.json` byte-for-byte, basic sanity invariants) plus
four synthetic error-injection cases reproducing the bugs above, so none of
them can silently come back. Run it after any change to `lib/`:
```bash
python3 tests/run_regression.py
```
Performance, while auditing: the full ~24MB session 3 archive (6 pods, 2
reconnects) parses in well under a second - not a concern at this scale.

## 10. Real media decode confirmed (session 2's actual, un-stripped files)

The renderer architecture decision (`docs/ARCHITECTURE.md`) depends on ffmpeg
being able to decode everything Adobe Connect produces. Ran
`tools/probe_media.py` locally against two files from session 2 that still
had their original `.flv` (not the stripped-to-`.xml` copies in the uploaded
archive) and got back:

| File | Size | Duration | Codec | Result |
|---|---|---|---|---|
| `screenshare_3_17.flv` | 55.5MB | 00:32:52.99 | `vp6f` (On2 VP6), **1920x1088** | decodes cleanly - 9427 video tags, real frames out in the smoke-test |
| `cameraVoip_0_2.flv` | 16.3MB | 00:48:34.03 | Nellymoser, 22050Hz mono, **no video** | decodes cleanly - consistent with every other `cameraVoip` stream checked so far (sessions 1-2 never had real webcam video, see finding #8) |

This confirms every codec seen across all 3 sessions (Nellymoser audio, On2
VP6 video) has a working, confirmed ffmpeg decode path - nothing is
blocking `render/assets.py`'s audio/video handling anymore.

One resolution detail worth remembering for the renderer: VP6 requires
frame dimensions to be multiples of 16, so a real 1920x1080 capture is
padded to the reported **1920x1088** - the bottom 8 rows are likely padding,
not real screen content, and should probably be cropped when compositing.

Practical note on the probe tool itself: the embedded first-frame thumbnail
(a single-line base64 JPEG) lost a character somewhere in copy/paste through
chat and didn't decode cleanly - harmless here since everything that
mattered (codec, resolution, decode success) is plain JSON text that came
through fine, but a sign that `probe_media.py`'s thumbnail feature is best
verified by writing straight to a file rather than round-tripping through a
chat paste if it's ever needed for real.

## 11. `render/assets.py` built - and a real product constraint learned

The decode-feasibility work in section 10 unblocked building the asset
resolution stage (see `docs/ARCHITECTURE.md`): audio/video transcode to
clean, seekable files, and the PDF/PPTX background-image policy chain
(provided/fetch/placeholder/blank).

**Product constraint, explicit and important: PPTX can never be fetched
from the server, only PDF can.** Adobe Connect's recorded `downloadUrl`
serves the original PDF back (confirmed in `content_catalog`'s
`documentDescriptor`), but does not expose the original PPTX the same way -
only PDF conversions of a presentation are ever retrievable this way. So
`assets.py`'s fetch step is hard-gated on file extension: for a `.pptx`/
`.ppt` document it logs that fetch is being skipped and goes straight to
placeholder/blank, **never attempting a network call at all**, regardless
of whether a fetch policy/base_url was supplied. This is covered by a
regression test, not just a comment - the PPTX code path is unreachable to
the fetch logic by construction, not by a `try/except` that happens to fail
gracefully.

Both real document pipelines were validated with real tools, not just
assumed:
- **PDF -> PNG**: `pdftoppm` (poppler-utils) directly, fast and reliable.
- **PPTX -> PDF -> PNG**: `soffice --headless` (LibreOffice) converts PPTX
  to PDF first (confirmed with a real multi-slide `.pptx` built via
  `python-pptx` for testing), then the same `pdftoppm` step. Needed
  `SAL_USE_VCLPLUGIN=svp` and an isolated `-env:UserInstallation` profile
  dir per run to behave reliably in a minimal/sandboxed environment -
  without these it can hang or fail to find a display even in headless mode.
- **Placeholder generation**: plain `ffmpeg` (`lavfi` color source +
  `drawtext`), no new dependency - produces a clean "Page N of X - source
  not provided" image at the document's correct native aspect ratio.

Also validated against real session data: session 3's `ctID=7` (the
textbook PDF) has zero drawn shapes but **3433** recorded `pdf_state`
navigation events from active scrolling/reading - `assets.py` correctly
resolves this into 15 distinct referenced pages (via `tPgNum`/`bPgNum` in
the `memento`, not just pages with shapes) and generates a placeholder for
each, proving the "which pages actually got looked at" logic handles a
large, real, shape-free case correctly.

Architectural note confirmed while building this: a PDF's own annotation
overlay (the separate `isOfTypeOverLayed: true` whiteboard ctID from
finding #8) never appears as its own document in `scene.json` - its shapes
get attributed directly to the PDF's own ctID/pages by
`scene_model.py`'s `ctid_at()` resolution, which turns out to be exactly
the right grouping for rendering (one page entry with both a background
image and overlay shapes), not a bug to fix.

## 12. The player built - and a bug only real screenshots caught

`render/player/` (`index.html`/`player.css`/`player.js` + `modes/default.css`)
is a working HTML/CSS/SVG app that reads `scene.json` + `assets.json` and
implements `async seek(tMs)`, exposed as `window.player.seek()`. Validated
the way this whole architecture was chosen to be validated
(docs/ARCHITECTURE.md): by actually rendering real sessions in headless
Chromium and looking at the screenshots, not just reading the code.

### A real bug `grep`-ing the code would never have caught

Session 3's long PDF filename (`Database-System-Concepts-7th-Edition-
www.EBooksWorld.ir.pdf`) overflowed `assets.py`'s placeholder image and got
clipped at both edges - `ffmpeg drawtext` doesn't wrap or auto-shrink text
to fit. Only visible by actually looking at a rendered frame. Fixed by
estimating text width against the canvas and shrinking the font (or
wrapping to two lines for very long names) before drawing - this is
exactly the payoff of the "debuggable in a real browser, not just in code"
architecture decision.

### Confirmed working end-to-end, visually, on real session data

- Whiteboard vector shapes (freehand "pencil" strokes, scaled from their
  normalized 0-1 `pts` into an SVG viewBox) render correctly, including a
  dense multi-hundred-shape drawing session 3 produced during a rapid
  drawing burst (confirmed matches the known timing of that burst).
- PDF placeholder backgrounds render letterboxed inside the Share pod via a
  nested-viewBox SVG `<image>` approach, independent of the real document's
  aspect ratio (per `docs/ARCHITECTURE.md`'s asset/player separation of
  concerns).
- Chat renders as a real scrolling panel (not burned-in captions, per
  product requirement) with correct Arabic/Persian RTL shaping and
  bold sender names, auto-scrolling and updating correctly as `t` advances.
- The attendee count and names update correctly for the exact timestamp
  queried, cross-checked against known join/leave counts.
- Screen-share pods correctly show their title and attempt video playback
  (session 2's screenshare file is stripped from the archive, so it
  correctly falls back to showing nothing rather than erroring).
- **Seeking is correctly non-monotonic-safe**: a scrub sequence
  `[100, 2_000_000, 500, 1_940_000, 0, 3_004_000]` produced zero console
  errors and the exact right state at the final timestamp - important
  since a human scrubbing a timeline (or re-rendering a specific range)
  will jump backwards, not just play forward.

### Known, deliberate simplification: pod *positions* are not pixel-accurate yet

Fixed a real data-loss bug while building this: `podMoved`/`podSized`/
`podDepthChanged` carry several *positional* AMF0 arguments
(`[layoutName, podId, x, y, depth]` for `podMoved`), not a single value -
`lib/parse_connect_archive.py` was only capturing the layout name and
silently dropping the actual numeric geometry. Fixed; `scene.json`'s
`pod_podMoved`/`pod_podSized` events now carry real `x`/`y`/`w`/`h` resolved
to a `podKey`. **However**, `modes/default.css`'s layout does not use these
yet - the reference coordinate system they're measured in is unconfirmed
(values like `w: 564, h: 525` don't obviously map to a known canvas size;
see the open question below), so the default mode uses a fixed, sensible
grid instead (Share pod large left, webcam/chat/attendees stacked right).
The real numbers are preserved in `scene.json` for a future pixel-accurate
"faithful" mode once the coordinate system is pinned down - this is
exactly the "state model is independent of render mode" design paying off:
no re-parsing needed when that mode gets built.

### Deliberate v1 scope limits (see docs/LIMITATIONS.md for the full list)

- Only one Share pod is shown at a time (the most recently started one) -
  session 3's genuinely-simultaneous multi-pod case is not composited.
- The player never plays real audio - audio is entirely mux.py's job later,
  working directly from `assets.json`'s tracks. Video elements are always
  muted; they exist only so webcam/screen-share visuals show up in a frame.
- `shape.type` values other than `"pencil"` (a single `"rectangle"` was
  seen once across 3 sessions) fall back to a bounding-box rect, untested
  against real data - not over-engineered for a shape type seen exactly
  once.

## 14. The faithful (pixel-accurate) layout - the open question from #12 resolved

Built before touching `capture.py`/`mux.py`, per explicit priority: the
player now positions every pod at its *real recorded* position/size instead
of `modes/default.css`'s old fixed grid, and - as a direct consequence -
genuinely simultaneous Share pods (confirmed real in session 3) each render
independently and correctly, with no more "pick one" heuristic.

### The coordinate system, definitively confirmed

`roomManagerSerialized` carries a literal `roomSize: {w: 791, h: 560,
w_typed: 800, h_typed: 600}` field - **identical across all 3 sessions**.
This is the reference canvas every pod's geometry is measured against:
`layoutManagerSerialized`'s per-module `x/y/w/h` and `podMoved`/`podSized`'s
deltas are all in this same absolute unit system (confirmed by
cross-referencing: a pod resized to fill the whole Share area reports
exactly the same `w`/`h` via both paths; a pod's own `podMoved` x matched
its own `layoutManagerSerialized` snapshot x from moments earlier almost
exactly). `w_typed`/`h_typed` (800x600) is presumably the "nominal"
authoring size before some fixed UI-chrome deduction produces the real
791x560 usable canvas.

**One false start worth recording** (caught by actually looking at a
rendered frame, not by reasoning about the numbers): small `podMoved` x/y
values for one pod (6.84, 17.4, 28.6) were first (wrongly) read as
percentages, since they looked plausible as 0-100 values on their own.
Cross-checking a *different* pod's `podMoved` x (575.74) directly against
its own `layoutManagerSerialized` snapshot x (597.6, moments earlier)
disproved this immediately - 575.74 is nowhere near a 0-100 percentage, and
is obviously the same absolute-unit scale as the snapshot. The "small"
values were just a pod that happened to be dragged near the room's left
edge, nothing more. No unit conversion is needed anywhere - every
x/y/w/h value in `podMoved`/`podSized`/`layoutManagerSerialized` is already
in the same absolute room-unit system. Lesson: verify a numeric-range
hypothesis against a second, independent data point before building on it.

### What else got fixed/added to make this work

- **`podMoved`/`podSized` also carry a `depth`** as their 5th positional
  argument (`[layoutName, podId, x, y, depth]` / `[layoutName, podId, w, h,
  depth]`) - previously dropped entirely, meaning a pod created mid-session
  (no initial `layoutManagerSerialized` depth) rendered with a wrong/default
  z-index and got incorrectly hidden behind/in-front-of other pods. Fixed;
  caught because the fix for the unit confusion above didn't fully explain
  a multi-pod screenshot until this was fixed too.
- **Every pod now gets a roster entry**, not just ones with their own AMF
  content stream. Pods like Attendees (`FtPeopleList`) or a Poll
  (`FtQuestion`) never register a stream-scoped shared object, so they were
  completely invisible to `scene_model.py` before - merged in from
  `pod_info` (podManagerSerialized/podCreated) and `layout_geometry`.
- **`podCreated`'s argument shape was mis-parsed**: `arg1` is the plain
  podId number, `arg2` is the `{name, type, ...}` descriptor - the code had
  this backwards (checking `isinstance(arg1, dict)`, which is never true),
  so newly-created pods silently never got a name/type recorded. Fixed.
- **`roomLayoutChanged`** (a `transcriptstream` marker, label always
  `"Sharing"` in every session so far - the only layout (`L1`) ever actually
  used) is now captured, though not yet used to detect an actual layout
  *switch* - no session has ever shown one. The active layout is hardcoded
  to `"L1"` with this documented as an explicit, data-backed assumption,
  not a guess.
- **Pod visibility windows** (`scene.room.visibility`) are computed from
  `podAdded`/`podRemoved`, falling back to "visible from its earliest known
  geometry" only for pods that never get an explicit add event (i.e. were
  present from session start) - computing both unconditionally produced
  redundant overlapping intervals for the same pod, caught by inspecting
  the actual output before it shipped.

### Validated the way this project validates things: real screenshots

Rendered session 3's actual multi-pod overlap window (pod 20's PDF and pod
23's whiteboard both visible, overlapping, 17:52-33:19) and confirmed the
correct pod renders on top at each moment, matching the real recorded
`depth` values - including a messy, genuinely overlapping arrangement that
turned out to be exactly what the presenter really did live (dragged the
whiteboard pod to a large size on top of the still-open PDF pod). That's
the point of "faithful" - reproducing it exactly, chaos included, not
cleaning it up.

## 15. `capture.py` + `mux.py` built - a real end-to-end MP4 now exists

The last two planned pieces (see docs/ARCHITECTURE.md). The full pipeline
(archive -> `timeline.json` -> `scene.json` -> `assets.json` -> `capture.py`
-> `mux.py`) was run start to finish on real session data and produced a
real, valid, playable MP4 with correctly time-aligned audio - verified by
decoding its audio track and confirming non-silence in a window known to
have real recorded speech, not just "ffmpeg exited 0".

### `capture.py`: deterministic stepping, exactly as validated earlier

A small Node driver (`capture_driver.js`) does the actual per-frame
`seek(t)` + screenshot loop inside one long-lived browser (not spawned per
frame); `capture.py` is a thin Python orchestrator that starts a small
multi-root HTTP server (serving the player, `scene.json`'s directory, and
`assets.json`'s directory as three independent roots, since they don't need
to live under one shared directory), invokes the driver once, and parses
its progress/summary. Supports `--start-ms`/`--end-ms` for rendering a
slice (used for fast iteration/testing, and a genuinely useful preview
feature - no need to wait out a full 90-minute render to check a mode
looks right).

Caught immediately on first real run: **H.264 requires even width/height**,
and the faithful mode's computed stage height (791:560 aspect at 1280 wide
= 905.94, rounded up to 907) was odd. Fixed by rounding to 906 instead, plus
a defensive `pad=ceil(iw/2)*2:ceil(ih/2)*2` filter in the encode step so a
future mode with an odd dimension degrades to "slightly padded" rather than
"capture silently fails at the very last step".

### `mux.py`: independent audio mixdown, exactly as designed

Per `docs/ARCHITECTURE.md`'s original design, audio is mixed completely
independently of the visual player/capture - straight from `assets.json`'s
`tracks`, never touching anything the player rendered. Every audio-bearing
segment (pure `tracks.audio` WAV files, or the AAC embedded in a
`tracks.video` segment's MP4) gets its own ffmpeg input, delayed via
`adelay` to its real `start_ms` position on the session clock, then summed
(`amix`, not concatenated - overlapping segments, e.g. two people talking
at once or a reconnect blip, really do overlap in the output) into one
master track, finally combined with `capture.py`'s silent video via
`-c:v copy -c:a aac`.

Respects a partial-range capture: reads `capture_manifest.json` to learn
exactly which `[start_ms, end_ms)` window the video covers, and only mixes/
time-shifts audio for that same window (trimming a segment that starts
before the window, skipping one that doesn't overlap it at all) - so a 2
second preview render gets 2 seconds of correctly-positioned real audio,
not 2 seconds of whatever happened to be first in the full session.

**A real bug caught by actually decoding and measuring the output audio,
not just checking the file existed**: ffmpeg's `amix` filter defaults to
`duration=first` - the mixed output's length silently follows whichever
input segment was listed *first* in the filter graph, not the requested
window. A 15-second test render came out as 7.4 seconds of audio (silently
truncated, video still correctly 15.2s) because the first segment in that
particular mix happened to end early. Fixed with `duration=longest` plus an
explicit `-t` cap at the real window length - caught by comparing the
muxed output's reported duration against the request, not by assuming
"ffmpeg returned 0, so it's fine".

### Validated for real

- A 2-second render of session 2's `2934000-2936000ms` (known from manual
  testing to be squarely inside a real recorded audio segment) produces a
  valid MP4 with both a video and an audio stream, the right duration, and
  - checked by actually decoding the audio to PCM and measuring it - real,
  non-silent sound, not a silence fallback.
- A render of a window with **no** audio coverage at all correctly falls
  back to a well-formed silent audio track (`anullsrc`) rather than failing
  or producing a file with a missing/malformed audio stream.
- This is now a `tests/run_regression.py` check (`test_capture_and_mux`),
  not just a one-off manual run - it re-runs this exact short, real,
  audio-verified render after any future change to `capture.py`/`mux.py`.

## 16. `connect2mp4.py` - one CLI, with caching and a doctor check

The last piece before calling this "ready to use": a single command
(`connect2mp4.py render ARCHIVE OUTPUT.mp4`) wrapping all 5 stages, plus
`connect2mp4.py doctor` to check every external dependency up front.

Dependency-light on purpose, matching the rest of the project: the
terminal UI (`cli/ui.py` - colored step headers, a progress bar, a final
summary table) is hand-rolled against the standard library, not `pip
install rich` - the whole point of this tool is to be runnable on someone
else's machine without a fiddly setup, so the CLI itself doesn't get to
add friction either.

**Per-stage caching, fingerprinted by real inputs, not fragile mtime
checks**: each stage's result is reused as long as its fingerprint (a hash
of the actual things that affect that stage - source file contents for
parsing, the resolved scene for the scene model, `--source`/
`--document-policy` for assets, `--fps`/`--mode`/range for capture) hasn't
changed. Changing `--fps` alone re-renders frames but doesn't re-parse a
90-minute archive or re-transcode every audio segment from scratch -
verified by actually re-running an identical command twice and confirming
every expensive stage reports "cached" the second time
(`tests/run_regression.py`'s `test_cli`).

**`doctor` was itself validated by a genuine environment reset mid-project**:
the sandbox this was built in lost ffmpeg/poppler/the Playwright install
between sessions, and `connect2mp4.py doctor` correctly reported exactly
which tools were missing with accurate fix commands - this wasn't staged,
it's what actually happened, and it's exactly the scenario `doctor` exists
for (a different machine, in whatever state it's actually in).

Also fixed while building this: multi-line ffmpeg error strings (e.g. a
failed transcode's full stderr tail) were dumping raw newlines into the
CLI's warning output, breaking the clean one-line-per-warning format -
collapsed to single lines for display (the full detail is still in
`assets.json`'s `warnings` list for anyone who needs it).

## 17. `--browser-channel`: skip the Chromium download if you already have Chrome/Edge

Real user need, not speculative: on Windows (or anywhere) with Chrome or
Edge already installed, downloading Playwright's own bundled Chromium
(~120MB) just to drive headless rendering is wasteful. Playwright supports
launching via a named "channel" (`chrome`, `msedge`, `chrome-beta`,
`msedge-beta`, ...) that drives an already-installed browser instead of its
bundled one - `cli/doctor.py`, `render/capture.py`
(`--browser-channel NAME`), and `connect2mp4.py render` (same flag) all
support this now.

Still requires `npm install` in `render/` (that's the Playwright *library*,
used for automation regardless of which browser executable it drives) -
only `npx playwright install chromium` (the actual browser binary download)
is skippable this way.

`doctor` was made genuinely useful here rather than binary pass/fail: if
the bundled Chromium isn't installed, it automatically tries
`chrome`/`msedge`/etc. channels and, if one works, tells you the exact
`--browser-channel` value to use - so "missing Chromium" doesn't always
mean "go download 120MB", sometimes it means "you already have what you
need, just add one flag". Verified the plumbing (not the actual Chrome
launch, since this sandbox has no system Chrome/Edge installed separately
from Playwright's own Chromium) by confirming an invalid channel name
correctly propagates an error end to end through `capture_driver.js` ->
`capture.py`, and that a valid empty channel (the default, bundled
Chromium) is completely unaffected by the change.

## 18. A real Windows bug, on the very first command: subprocess + console codepage

The first thing run on an actual Windows machine (`connect2mp4.py doctor`)
crashed mid-check, with two stacked errors:
```
UnicodeDecodeError: 'charmap' codec can't decode byte 0x90 in position 179: character maps to <undefined>
...
TypeError: can only concatenate str (not "NoneType") to str
```

**Root cause**: Python's `subprocess.run(..., text=True)` decodes a
subprocess's output using the system's default encoding - on Windows
that's typically a legacy console codepage (cp1252 here), not UTF-8. Any
tool (node, in this case, checking whether Chromium launches) that prints a
byte sequence not valid in that codepage crashes `subprocess`'s internal
reader thread with an uncaught `UnicodeDecodeError` - which does **not**
propagate as a normal exception to the caller, it just leaves `.stdout`/
`.stderr` as `None`. Our own code then crashed a second time trying to
concatenate `None + None`.

This is exactly the kind of thing that can't be caught on a Linux dev
machine where UTF-8 is the default everywhere - it took an actual Windows
run to surface. **Fixed everywhere** (every `subprocess.run`/`Popen` call
across `cli/`, `render/`, `tools/`, `tests/` - 16 call sites) by always
passing `encoding="utf-8", errors="replace"` explicitly rather than relying
on the platform default, plus hardening `cli/doctor.py`'s `_run()` helper
with `(r.stdout or "")` guards and a broad `except Exception` (a
dependency-check helper must never itself crash the CLI, no matter what a
subprocess does). Also reconfigured `sys.stdout`/`sys.stderr` to UTF-8 at
CLI startup (`connect2mp4.py`), defensively, in case a less modern Windows
console can't print this CLI's Unicode symbols (checkmarks, progress bar)
either - not confirmed broken, but the same family of issue, so fixed
preemptively while already in this code.

**Added a regression test that reproduces the actual failure shape**, not
just "doesn't crash": a subprocess writing a large payload of the exact
byte (`0x90`) that triggered the real bug to both stdout and stderr
simultaneously (large enough to force Python's subprocess module down the
same threaded-reader code path as the real crash - a 3-byte payload didn't
reliably trigger it in testing, worth noting for anyone writing a similar
regression test). Verified the test actually has teeth by temporarily
reverting the fix and confirming it fails, then restoring it and confirming
it passes - the same discipline applied to every other bug found in this
project.

## 19. Open questions for session #4

- We still haven't seen a *typed text* whiteboard annotation (`htmlText`
  populated) or a multi-author annotation (`editedBy` != -1) - would help
  confirm per-author attribution for annotations.
- Haven't seen polls, Q&A, notes, or breakout-room pods decoded yet - should
  be ordinary AMF0 script-data streams per finding #5, but unconfirmed.
- Haven't seen a PPTX (as opposed to PDF) share - same `shareType: document`
  path presumably, worth confirming the `documentDescriptor` shape matches.
- Haven't needed AMF3 yet (see finding #5's caveat) - still an open risk for
  some future pod type.
- Haven't seen simultaneous Share pods *both* actively being drawn/annotated
  on at once (session 3's overlap was whiteboard-continuation + a static
  PDF) - worth checking if `set_WB_So_N` naming can collide across pods that
  happen to reference the same page index.
- ~~The reference coordinate system for `podMoved`/`podSized` x/y/w/h is
  still unconfirmed~~ **Resolved, see finding #14**: `roomManagerSerialized`'s
  `roomSize` (791x560) is the reference canvas; every geometry field is in
  that same absolute unit system, no conversion needed.
- **No session has ever switched room layouts** (every `roomLayoutChanged`
  marker says `"Sharing"`, i.e. `L1`) - `scene_model.py` hardcodes `L1` as
  the active layout. If a future session does switch (to `L4`/`L5`/
  `PRESENTERSONLY`), there's no confirmed way yet to map the
  `roomLayoutChanged` label to the right `layoutManagerSerialized` key, and
  the player would need to react to the switch over time instead of reading
  one fixed layout for the whole session.

## 20. Second real Windows bug: the *file-write* side of the same codec wall

#18's preemptive stdout/stderr reconfigure turned out to be genuinely needed
- just not where we expected. First `render` run on the same Windows machine
(extract succeeded, then):
```
[2/5] Parsing archive (AMF0/FLV -> timeline.json)
  ✗ Parsed archive failed after 0.6s: 'charmap' codec can't encode characters in position 1-5: character maps to <undefined>
```

**Root cause**: `write_timeline_json` (and every other JSON artifact writer)
used `open(path, "w")` with no `encoding=` - on Windows that defaults to the
legacy ANSI codepage (cp1252 here), and with `ensure_ascii=False` the first
real archive content (this account's sessions are Persian: attendee names,
chat text, document labels) died at `json.dump`. The error's "position 1-5"
is literally a «...»-wrapped 5-letter Persian title: `«` is in cp1252 (0xAB),
the 5 Persian letters after it are not. The console ✓ printed fine because of
#18's stream reconfigure - the crash was purely the *file* side, the exact
mirror image of #18's decode side. Note the read-backs (`json.load(open(...))`
in `cli/render.py`'s cache path, `mux.py`) would have hit the same wall in
reverse on the *next* run, decoding the UTF-8 we should have written.

**Fixed everywhere** (every text-mode `open()` across `cli/`, `lib/`,
`render/`, `tools/`, `legacy/`, `tests/` - 24 call sites) by passing
`encoding="utf-8"` explicitly, writes and reads alike; same discipline as
#18. Also: every standalone `__main__` entry point (`lib/parse_connect_archive.py`,
`render/*.py`, `tools/probe_media.py`, `legacy/*.py`, `tests/run_regression.py`)
now does the same stdout/stderr UTF-8 reconfigure the CLI does, since piping
any of them to a file on Windows would otherwise crash on their own output
(progress-bar block chars, archive-derived labels); and the CLI sets
`PYTHONUTF8=1` in the environment so child Python processes inherit UTF-8 mode.

**Verified with a synthetic Persian archive** (FLVs carrying Persian
attendee names, chat incl. emoji, a «ریاضی» room title and Persian document
label): the old write path under cp1252 reproduces the user's error
byte-for-byte, and the fixed pipeline round-trips every artifact
(timeline.json -> scene.json -> assets.json) with Persian intact.
