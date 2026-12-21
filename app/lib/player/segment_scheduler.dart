/// Pure segment scheduling for the Kargah media layer (DESIGN.md §3/§5,
/// DECISIONS D4): decides which [TrackSegment]s of a Session are active at a
/// given session time and computes their local offsets, plus the
/// load/unload/switch diff the playback backend applies.
///
/// This file is intentionally **platform-free** (no media_kit, no Flutter, no
/// dart:ui) so it can be unit-tested headlessly and used by pure-Dart tools
/// (e.g. tool/archive_bench.dart). MediaKitBackend in media_backend.dart
/// consumes its [SegmentPlan]s.
library;

import 'dart:io';

import 'package:kargah/parser/session.dart';
import 'package:kargah/player/session_clock.dart';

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
/// channels. MediaKitBackend consumes its SegmentPlans.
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
