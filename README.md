# Kargah (کارگاه)

**Open an Adobe Connect recording and just watch it.**

Kargah opens an Adobe Connect "Make Offline" archive (`.zip`) and plays it
faithfully — video, screen share, audio, chat, whiteboard, slides,
participants — **instantly, offline, with no transcoding and no browser**.
Persian/RTL is a first-class experience, not an afterthought.

> **Status: v0.1 — feature-complete for a first Windows release.** Slices
> 0–7 of the [DESIGN.md](DESIGN.md) roadmap are built and tested (118 tests).
> Windows desktop is the current target; mobile is a later roadmap item.

## Screenshots

<!-- TODO(Slice 7): capture on a real Windows run — empty state, room stage
     with a real archive, chat/attendee/board panels, Persian RTL experience.
     The harness is ready; this needs a machine that can run the Windows GUI. -->
_Coming soon — captured from a real Windows run._ See [DESIGN.md](DESIGN.md) for the plan and
> [docs/DECISIONS.md](docs/DECISIONS.md) for why the architecture is the
> way it is.

## What it does (when v1 lands)

- **Instant open** — pick a recording zip, see the room and start playing in
  about a second. No transcode, no waiting, no server.
- **Faithful playback** — the recorded room: pods at their real positions,
  screen share / webcam video (On2 VP6), presenter audio (Nellymoser), chat
  transcript, whiteboard strokes, shared slides/PDF pages, attendee list, and
  the presenter's cursor — all decoded **directly** from the archive.
- **Instant seek** — drag anywhere in a 2-hour session; the right state in
  under 100 ms.
- **Never crashes** — a corrupt or partial archive degrades gracefully and
  explains what is missing.
- **Persian/RTL first-class** — full RTL layout, Vazirmatn typography,
  Persian digits, BiDi-correct chat and names.

## How it works (one paragraph)

An Adobe Connect archive is a zip of per-stream FLV files. Most streams are
almost entirely AMF0-encoded event scripts (the room's timeline: attendees,
chat, share state, whiteboard shapes, pod geometry); only the presenter
streams carry real audio/video samples (Nellymoser / On2 VP6). Kargah has a
pure-Dart parser that reads the zip and FLV/AMF0 binaries directly (the XML
companions are lossy — the binary is authoritative), builds an immutable
`Session` model (people / pods / room / tracks / documents / events), and a
player that plays each A/V segment **directly** — offset on one session clock
— through [media_kit](https://pub.dev/packages/media_kit) backed by an
libmpv build that decodes VP6 + Nellymoser. No transcoding anywhere on the
playback path. Full detail in [DESIGN.md](DESIGN.md) and
[docs/DECISIONS.md](docs/DECISIONS.md); the archive format itself is
documented in [docs/FINDINGS.md](docs/FINDINGS.md).

## Install & run (Windows)

```powershell
# one-time
flutter config --enable-windows-desktop

# run
cd app
flutter pub get
flutter run -d windows
```

Or grab a prebuilt release from
[GitHub Releases](https://github.com/<owner>/kargah/releases) once they exist.

## Development

```powershell
cd app
flutter pub get
flutter analyze        # strict (very_good_analysis + strict-casts/inference)
dart format .          # formatting
flutter test           # unit + golden-data parser tests
```

The parser is verified **byte-for-byte against a reference Python parser** on
golden synthetic archives (see `experiments/` and `app/test/`), plus
error-injection tests for corrupt/partial archives. CI runs analyze + format +
test + a Windows release build on every push
([.github/workflows/ci.yml](.github/workflows/ci.yml)).

## Repository layout

```
app/                    the Flutter application (Windows-first)
  lib/
    parser/             pure-Dart AMF0/FLV/zip archive parser + Session model
    player/             media_kit-backed playback + session clock
    ui/                 room stage, controls, chat, whiteboard, slides, RTL
  test/                 unit + golden-data parser tests
docs/
  DECISIONS.md          key architecture decisions and why
  FINDINGS.md           the Adobe Connect archive format (the spec)
  ARCHITECTURE.md       (legacy) the old Python project's renderer design
  LIMITATIONS.md        (legacy) honest what's-solid-vs-unverified list
experiments/            risk experiments + results (RESULTS.md) + golden data
README_LEGACY_CONNECT2MP4.md   the prior Python project's README (format history)
```

## Roadmap (v1 → later)

- [x] Slice 0 — scaffold, strict analysis, CI (Windows)
- [x] Slice 1 — pure-Dart parser + Session scene builder + golden-data parity vs the reference (37 tests, 4102-msg archive in ~130 ms)
- [x] Slice 2 — instant open + faithful room stage (real pod positions, visibility, depth order; open-archive -> room + transport)
- [x] Slice 3 — direct VP6/Nellymoser playback + session clock (thin slice + Windows CI integration test; media_kit + pinned official libmpv)
- [x] Slice 4 — chat, whiteboard, slides, cursor, participants (pure ContentResolver + RTL chat/attendee/board panels; vector strokes with legacy draw math)
- [x] Slice 5 — controls, shortcuts, RTL typography, accessibility (Vazirmatn bundled, en/fa dedicated experiences, full keyboard map + help overlay)
- [x] Slice 6 — robustness hardening + performance pass (corruption/fuzz suite: 0 crashes over 300+ malformed inputs; perf budgets on a realistic 2h-scale archive: open ~350 ms, seek sub-2 ms)
- [x] Slice 7 — release engineering (Windows release workflow, packaged zip artifact, app README, benchmark tool; screenshots/GIF pending a real run)
- [ ] Later — mobile (Android/iOS), course library, MP4 export

## License

MIT — see [LICENSE](LICENSE).

## Acknowledgements

The Adobe Connect archive format was reverse-engineered and documented by the
prior `connect2mp4` project (its `docs/FINDINGS.md` is bundled here as the
format spec, and its README is kept as
[README_LEGACY_CONNECT2MP4.md](README_LEGACY_CONNECT2MP4.md)). Kargah is an
independent reimplementation; it is not affiliated with Adobe.
