# Contributing to Kargah

Thanks for your interest in improving Kargah! This project rebuilds the
Adobe Connect offline-recording experience as a fast, faithful, offline
Flutter player. Here is how to contribute.

## Ground rules

- **The archive format spec lives in [docs/FINDINGS.md](docs/FINDINGS.md).**
  Read it before touching the parser. The Adobe Connect archive is an
  FLV/AMF0 container with hard-won quirks (redacted XML vs authoritative
  binary, pod continuity across reconnects, per-file clocks, coordinate
  systems). Do not "fix" parser behavior without checking it against the
  findings and the golden-data tests.
- **Design before code.** Non-trivial changes start with a short note in
  [docs/DECISIONS.md](docs/DECISIONS.md) (or a new decision entry) explaining
  what, why, and the trade-off. See the existing D1–D13 entries for the bar.
- **Verify with golden data, not reasoning.** The parser is checked
  byte-for-byte against a reference Python parser on synthetic golden
  archives (`experiments/`, `app/test/golden_*.zip`). A parser change that
  isn't proven against those won't be merged. Error-injection / fuzz tests
  (`app/test/robustness_test.dart`) are part of the same bar.
- **Never crash on a bad archive.** Degrade gracefully and explain what is
  missing. This is a product requirement, not a nicety — the robustness suite
  enforces it.

## Dev setup (Windows)

```powershell
flutter config --enable-windows-desktop
cd app
flutter pub get
flutter run -d windows
```

See [app/README.md](app/README.md) for the full dev loop, the libmpv playback
integration test setup, and the archive benchmark tool.

## Before you open a PR

```powershell
cd app
dart format .                 # formatting must be clean
flutter analyze --fatal-infos # strict analysis must be clean
flutter test                  # all tests must pass
```

CI (`.github/workflows/ci.yml`) runs exactly these plus a Windows release
build and the libmpv playback integration test on every push. A PR that fails
any of them won't merge.

## Areas that need help

- Real-archive test fixtures: if you have an Adobe Connect recording archive
  (any session, even short or imperfect) and are OK sharing it, it strengthens
  the golden-data + perf suites enormously. Open an issue first.
- Wiring the media backend into the UI surface (Slice 3b's `podBuilder` hook →
  a live `VideoController` inside a Share pod).
- Typed-text / multi-author whiteboard annotations (unverified in real archives,
  FINDINGS §19).
- Mobile (Android/iOS) port — the parser + resolvers are already platform-free.
- Persian/RTL pixel-level polish + golden-image tests.

## Commit style

- Small, focused commits; one logical change each.
- Imperative mood ("Add AMF0 strict-array decoder", not "added").
- Reference the slice/decision when relevant ("Slice 4: chat panel, per
  DESIGN.md §4").

## Code of conduct

Be decent to each other. This is a small elite team's side project; act like
it.
