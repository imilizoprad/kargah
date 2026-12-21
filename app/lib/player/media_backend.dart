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
import 'dart:io';

import 'package:kargah/parser/session.dart';
import 'package:kargah/player/session_clock.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';

/// A pure description of what should be playing at a given session time:
/// which segments, at what local offset, and whether playback should be
/// running. Computed by [SegmentScheduler.plan] and applied by the backend.
class SegmentPlan {
  /// Creates a plan.
  const SegmentPlan({
    required this.hits,
    required this.shouldPlay,
    required this.sessionTimeMs,
  });

  /// The segments active at [sessionTimeMs], with local offsets.
  final List<SegmentHit> hits;

  /// Whether media should be playing (mirrors the clock's play state).
  final bool shouldPlay;

  /// The session time the plan was computed for.
  final double sessionTimeMs;

  @override
  String toString() => 'SegmentPlan(t=${sessionTimeMs.toStringAsFixed(0)}ms, '
      '${hits.length} segment(s), play=$shouldPlay)';
}

/// Pure segment scheduler: decides which [TrackSegment]s of a [Session] are
/// active at a given session time, and computes their local offsets.
///
/// This is the testable core of the media layer — no media_kit, no platform
/// channels. [MediaKitBackend] consumes its [SegmentPlan]s.
class SegmentScheduler {
  /// Creates a scheduler for [session].
  SegmentScheduler(this.session);

  /// The session whose tracks are scheduled.
  final Session session;

  /// The set of segment stream-files currently expected to be loaded, keyed
  /// by track id. Updated by [plan]; the backend uses it to decide what to
  /// (un)load without re-deriving from scratch.
  final Map<String, String?> _loadedByTrack = {};

  /// Segments loaded per track id (for diagnostics + the backend's diffing).
  Map<String, String?> get loadedByTrack => Map.unmodifiable(_loadedByTrack);

  /// Computes the [SegmentPlan] for session time [tMs] given the clock's
  /// [playing] state. Pure: same inputs always produce the same plan.
  SegmentPlan plan(double tMs, {required bool playing}) {
    final hits = activeSegmentsAt(session, tMs);
    return SegmentPlan(hits: hits, shouldPlay: playing, sessionTimeMs: tMs);
  }

  /// Diffs a [plan] against what is currently loaded and returns the
  /// (trackId, newStreamFileOrNullToUnload) changes the backend must apply.
  ///
  /// A segment is "loaded" when its track has exactly one active hit whose
  /// streamFile matches; switching segments (reconnect hand-off) or losing
  /// coverage produces an unload for the old file and a load for the new one.
  List<SegmentChange> diff(SegmentPlan plan) {
    final changes = <SegmentChange>[];
    final desired = <String, String?>{};
    for (final hit in plan.hits) {
      desired[hit.track.id] = hit.segment.streamFile;
    }
    // Unload tracks that lost coverage entirely (no active segment now).
    for (final entry in _loadedByTrack.entries) {
      if (entry.value != null && !desired.containsKey(entry.key)) {
        changes.add(
          SegmentChange(trackId: entry.key, streamFile: null),
        );
      }
    }
    // Load (or switch to) tracks whose active segment changed or appeared.
    // Opening a new Media on the same player implicitly replaces the old one,
    // so a segment switch is a single load change, not unload+load.
    desired.forEach((trackId, newFile) {
      if (_loadedByTrack[trackId] != newFile) {
        changes.add(SegmentChange(trackId: trackId, streamFile: newFile));
      }
    });
    _loadedByTrack
      ..clear()
      ..addAll(desired);
    return changes;
  }

  /// Resets the scheduler's loaded-state (e.g. on session close).
  void reset() => _loadedByTrack.clear();
}

/// A single load/unload instruction produced by [SegmentScheduler.diff].
class SegmentChange {
  /// Creates a change.
  const SegmentChange({required this.trackId, required this.streamFile});

  /// The logical track id (e.g. `track_cameraVoip_0`).
  final String trackId;

  /// The stream file to load, or null to unload the track.
  final String? streamFile;

  @override
  String toString() => 'SegmentChange($trackId -> ${streamFile ?? 'unload'})';
}

/// Resolves a [Session] track segment's stream file to an absolute file path
/// inside the archive's extracted directory.
///
/// Returns null when the file is not present (the segment degrades to
/// "missing" — the backend reports it, never crashes).
String? resolveSegmentPath(
  Session session,
  String streamFile,
  String extractedDir,
) {
  final candidate = File(
    '$extractedDir${Platform.pathSeparator}$streamFile.flv',
  );
  if (candidate.existsSync()) return candidate.absolute.path;
  // Some archives nest streams one level down; try a shallow scan.
  final dir = Directory(extractedDir);
  if (!dir.existsSync()) return null;
  for (final entity in dir.listSync(recursive: true)) {
    if (entity is File && entity.uri.pathSegments.last == '$streamFile.flv') {
      return entity.absolute.path;
    }
  }
  return null;
}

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
