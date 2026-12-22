# Kargah — run it on Windows

You have the source. Here's the shortest path to a running app.

## 1. Prerequisites (one-time)

- **Flutter SDK** (stable, 3.50+): https://docs.flutter.dev/get-started/install/windows
  - Or if you already have it: `flutter --version`
- **Visual Studio** with "Desktop development with C++" (needed for Windows
  builds): https://visualstudio.microsoft.com/downloads/ — the free Community
  edition is fine.
- Verify: `flutter doctor` should show Flutter ✓ and Windows ✓ (Chrome/Linux
  desktop toolchain warnings are fine — you don't need them).

## 2. Run the app

```powershell
cd app
flutter pub get
flutter run -d windows
```

That's it. A window opens; click the folder icon (top right) and pick an
Adobe Connect recording `.zip`. The room stage, chat, attendees, board,
chapter timeline, and search all work immediately.

**Live video** (screen share / webcam in the Share pod) is **bundled
automatically** — you do NOT need to install libmpv yourself. The build
downloads a pinned official mpv Windows build (with the On2 VP6 + Nellymoser
decoders Adobe Connect recordings need) and places `libmpv-2.dll` next to the
exe. The first `flutter run`/`flutter build` downloads it once (~31 MB) from
the repo's GitHub Release; after that it's cached.

> If that first download is blocked on your network, the app still runs — room,
> chat, attendees, board, chapters, search all work; only live video is
> unavailable, and the app tells you so instead of crashing. (Step 3 is the
> manual fallback.)

## 3. (Optional / fallback) Manual libmpv, if the build-time download fails

Only needed if step 2's automatic libmpv download is blocked. The app's build
already bundles libmpv; this is the manual escape hatch:

```powershell
cd app
pwsh -File tool/ci/fetch_libmpv.ps1   # downloads + verifies libmpv-2.dll
# Then run with the env var pointing at it:
$env:LIBMPV_LIBRARY_PATH = (Get-Content tool/ci/libmpv/libmpv.env -Raw).Split('=')[1]
flutter run -d windows
```

The script SHA-256-verifies the pinned `libmpv-2.dll` (mpv-dev 2026-11-08) and
checks it actually contains the VP6 + Nellymoser decoders.

## 4. (Optional) Run the tests + the playback integration test

```powershell
cd app
flutter test                                  # 154 unit/golden/robustness tests
pwsh -File tool/ci/fetch_libmpv.ps1           # fetch libmpv (step 3)
$env:LIBMPV_LIBRARY_PATH = (Get-Content tool/ci/libmpv/libmpv.env -Raw).Split('=')[1]
flutter test --tags integration               # real VP6+Nellymoser playback test
```

The integration test opens a real VP6+Nellymoser FLV headless and asserts the
decoders run, the clock advances, and seeking is accurate. This is the test
that has never run on a real Windows machine yet — **your run is its first.**
Tell me the result (pass/fail + any error text) and I'll fix whatever it finds.

## 5. (Optional) Benchmark your real recordings

```powershell
cd app
dart run tool/archive_bench.dart C:\path\to\your\recording.zip
```

Reports open time, peak memory, seek latency, and content counts. Send me the
output and I'll tune against your real 2-hour archives.

## Build a release exe

```powershell
cd app
flutter build windows --release
# Output: build\windows\x64\runner\Release\kargah.exe
```

## Where things are

- `app/lib/parser/` — the archive parser (pure Dart, no Flutter deps)
- `app/lib/player/` — session clock, segment scheduler, media backend
- `app/lib/ui/` — room stage, panels, theme
- `app/test/` — 154 tests incl. golden-data parity vs the reference parser
- `docs/` — FINDINGS.md (the archive format spec), DECISIONS.md (why)
- `DESIGN.md` — the full plan

If anything fails on your machine, paste the exact error and I'll fix it.
