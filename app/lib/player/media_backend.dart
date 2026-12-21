/// Kargah media layer: turns a [Session] + [SessionClock] into actual audio /
/// video playback through media_kit (libmpv), with direct On2 VP6 + Nellymoser
/// decoding and no transcoding (DESIGN.md §5, DECISIONS D2c/D4).
///
/// Design:
/// - One [MediaKitBackend] per open session. It owns a media_kit [Player]
///   (headless: `vo = 'null'`, no [VideoController] attached) and a
///   [SegmentScheduler] that maps the session clock onto media segments.
/// - Each A/V **segment** (a raw `.flv` + its `[start_ms, end_ms]` window from
///   the Session) is opened as a media_kit [Media] at its file path; the
///   scheduler keeps exactly the segments that cover the current session time
///   loaded, offsets each by `segment.startMs`, and hands off at reconnect
///   boundaries. Gaps are never filled with invented content.
/// - The [SessionClock] (lib/player/session_clock.dart) remains the single
///   source of truth for "where are we"; the backend follows it.
///
/// This file is the *orchestration* layer. It is written so that the
/// scheduling logic ([SegmentScheduler], [SegmentPlan]) is pure and unit
/// testable without any platform channel, while the media_kit wiring lives in
/// [MediaKitBackend] and is exercised by the Windows CI integration test
/// (test/integration/windows_playback_test.dart) against a real VP6/Nellymoser
/// fixture.
library;

import 'dart:async';

import 'package:kargah/parser/session.dart';
import 'package:kargah/player/segment_scheduler.dart';
import 'package:kargah/player/session_clock.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';

export 'package:kargah/player/segment_scheduler.dart'
    show SegmentChange, SegmentPlan, SegmentScheduler, resolveSegmentPath;

/// The media_kit-backed playback backend (Slice 3b).
///
/// Owns one headless media_kit [Player] and drives it from [SessionClock]
/// ticks via [SegmentScheduler]. Video rendering is intentionally **not**
/// attached here (`vo = 'null'`, no VideoController) so the same backend
/// runs headless in CI and on-screen in the UI (Slice 2 attaches a
/// VideoController to the same Player when a surface is available).
class MediaKitBackend {
  /// Creates a backend for [session] played from [extractedDir].
  ///
  /// [onSegmentMissing] is called (once per missing segment) so the UI can
  /// explain what is absent instead of failing silently.
  MediaKitBackend({
    required this.session,
    required this.extractedDir,
    this.onSegmentMissing,
    this.onLog,
  }) : _scheduler = SegmentScheduler(session);

  /// The session being played.
  final Session session;

  /// Directory containing the extracted archive stream files.
  final String extractedDir;

  /// Called when a segment's stream file is missing from the archive.
  final void Function(String streamFile, String trackId)? onSegmentMissing;

  /// Called for diagnostics (decode errors, hand-offs, ...).
  final void Function(String message)? onLog;

  final SegmentScheduler _scheduler;
  Player? _player;
  final List<void Function()> _listeners = [];
  StreamSubscription<Duration>? _positionSub;
  bool _disposed = false;
  bool _openedCurrent = false;
  String? _currentTrackId;
  String? _currentStreamFile;

  /// The underlying media_kit player (for attaching a VideoController in the
  /// UI layer, or for tests to inspect state). Created lazily on first use so
  /// that constructing the backend never requires libmpv to be present.
  Player get player => _player ??= Player();

  /// Whether the backend has been disposed.
  bool get disposed => _disposed;

  /// Registers [listener], called whenever the backend's effective state
  /// changes (segment hand-off, missing segment, error).
  void Function() addListener(void Function() listener) {
    _listeners.add(listener);
    return () => _listeners.remove(listener);
  }

  void _notify() {
    for (final l in List.of(_listeners)) {
      l();
    }
  }

  /// Opens the media for the segment covering the given session time and starts
  /// following [clock]. Call once after construction.
  Future<void> start(SessionClock clock) async {
    final p = player; // lazily create (requires libmpv at this point)
    _positionSub ??= p.stream.position.listen((_) {});
    clock.addListener(_onClockTick);
    await _applyPlan(_scheduler.plan(clock.positionMs, playing: clock.playing));
  }

  void _onClockTick() {
    if (_disposed) return;
    // The clock notifies on every tick; re-plan and apply the diff. This is
    // cheap (a few list scans) and keeps the backend strictly a function of
    // the clock — scrub-safe by construction.
    unawaited(
      _applyPlan(
        _scheduler.plan(_lastKnownPosition, playing: _lastKnownPlaying),
      ),
    );
  }

  double _lastKnownPosition = 0;
  bool _lastKnownPlaying = false;

  /// Applies a [plan]: loads/unloads segments per the diff and syncs play
  /// state. Idempotent for a given (position, playing) pair.
  Future<void> _applyPlan(SegmentPlan plan) async {
    if (_disposed) return;
    _lastKnownPosition = plan.sessionTimeMs;
    _lastKnownPlaying = plan.shouldPlay;

    final changes = _scheduler.diff(plan);
    for (final change in changes) {
      if (change.streamFile == null) {
        // Unload: stop the current media if it belongs to this track.
        if (_currentTrackId == change.trackId) {
          await _safe(player.stop);
          _openedCurrent = false;
          _currentTrackId = null;
          _currentStreamFile = null;
        }
        continue;
      }
      // Load: resolve the file and open it if not already current.
      final path = resolveSegmentPath(
        session,
        change.streamFile!,
        extractedDir,
      );
      if (path == null) {
        onSegmentMissing?.call(change.streamFile!, change.trackId);
        onLog?.call(
          'segment missing: ${change.streamFile} (${change.trackId})',
        );
        continue;
      }
      if (_openedCurrent &&
          _currentTrackId == change.trackId &&
          _currentStreamFile == change.streamFile) {
        continue; // already playing this exact segment
      }
      _currentTrackId = change.trackId;
      _currentStreamFile = change.streamFile;
      await _safe(() => player.open(Media(path), play: plan.shouldPlay));
      _openedCurrent = true;
      onLog?.call('opened ${change.streamFile} on ${change.trackId}');
    }

    // Sync play/pause to the clock (only when the current segment is loaded).
    if (_openedCurrent) {
      final p = player;
      if (plan.shouldPlay && !p.state.playing) {
        await _safe(p.play);
      } else if (!plan.shouldPlay && p.state.playing) {
        await _safe(p.pause);
      }
    }
    _notify();
  }

  /// Seeks the currently-open media to [sessionTimeMs], mapping it to the
  /// segment-local offset. Returns the local offset applied, or null when no
  /// segment is loaded.
  Future<double?> seek(double sessionTimeMs) async {
    if (_disposed || !_openedCurrent) return null;
    final hits = activeSegmentsAt(session, sessionTimeMs);
    if (hits.isEmpty) return null;
    final hit = hits.first;
    final local = hit.localMs;
    await _safe(() => player.seek(Duration(milliseconds: local.round())));
    onLog?.call(
      'seek -> ${hit.segment.streamFile} @ +${local.round()}ms '
      '(session ${sessionTimeMs.round()}ms)',
    );
    return local;
  }

  Future<void> _safe(Future<void> Function() action) async {
    try {
      await action();
    } on Object catch (e) {
      onLog?.call('media error: $e');
    }
  }

  /// Stops and disposes the backend. Safe to call multiple times.
  Future<void> dispose() async {
    if (_disposed) return;
    _disposed = true;
    await _positionSub?.cancel();
    _positionSub = null;
    final p = _player;
    if (p != null) await _safe(p.dispose);
    _scheduler.reset();
    _notify();
  }
}
