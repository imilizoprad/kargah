# Kargah — app package

The Flutter application for [Kargah](../README.md) (Windows-first; mobile is a
later roadmap item). See the root [README](../README.md) for the product,
[DESIGN.md](../DESIGN.md) for the plan, and
[docs/DECISIONS.md](../docs/DECISIONS.md) for the architecture rationale.

## Run it (Windows)

```powershell
# one-time
flutter config --enable-windows-desktop

# run
flutter pub get
flutter run -d windows
```

Or build a release exe:

```powershell
flutter build windows --release
# output: build\windows\x64\runner\Release\kargah.exe
```

## Develop

```powershell
flutter pub get
dart format .                 # formatting (CI enforces --set-exit-if-changed)
flutter analyze --fatal-infos # strict analysis (very_good_analysis + strict casts)
flutter test                  # unit + golden-data + robustness + perf tests
```

The Windows libmpv playback integration test needs the pinned official
`libmpv-2.dll` (media_kit's bundled 2023 build lacks the Nellymoser decoder —
see experiments/RESULTS.md E1/E8). Fetch + verify it, then run the tagged test:

```powershell
pwsh -File tool/ci/fetch_libmpv.ps1      # downloads + SHA-256-verifies libmpv
$env:LIBMPV_LIBRARY_PATH = (Get-Content tool/ci/libmpv/libmpv.env -Raw).Split('=')[1]
flutter test --tags integration test/integration/windows_playback_test.dart
```

It skips automatically when libmpv is absent, so plain `flutter test` stays
green everywhere.

## Benchmark a real archive

```powershell
dart run tool/archive_bench.dart path\to\recording.zip
```

Reports open time, peak memory, seek latency (mean/p95/max), and content
counts. See `tool/archive_bench.dart` for details.

## Layout

```
lib/
  parser/    pure-Dart AMF0/FLV/zip archive parser + Session scene model
             + pure content/room/scheduler resolvers (no Flutter, unit-tested)
  player/    SessionClock, SegmentScheduler, MediaKitBackend (media_kit/libmpv),
             keyboard shortcut mapping
  ui/        HomeScreen, RoomStage, content panels (chat/attendees/board),
             theme (Vazirmatn, en/fa)
test/        unit + golden-data parity + robustness/fuzz + perf + widget tests
  fixture/   real VP6+Nellymoser playback fixture (CC-BY-NC) + 2h-scale synthetic
  integration/  Windows libmpv playback test (tagged, skips without libmpv)
tool/
  ci/        fetch_libmpv.ps1 (pinned official libmpv-2.dll)
  archive_bench.dart   open/seek/memory benchmark for real archives
assets/fonts/  Vazirmatn (OFL) — bundled for offline-first Persian/RTL
```
