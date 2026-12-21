/// Session clock + playback orchestration for Kargah (DESIGN.md §3 boundary 3,
/// DECISIONS D4).
///
/// The single source of truth for "where are we in the session (ms)". Each
/// A/V **segment** (a raw `.flv` + its `[start_ms, end_ms]` window from the
/// Session) is a media source positioned at `start_ms` on this clock; the
/// clock maps wall-clock → session-ms and drives both media positions and the
/// event timeline. Reconnect segments hand off at their boundaries; gaps are
/// never filled with invented content.
///
/// This module is the *control* layer: it owns play/pause/seek/speed state and
/// answers "which segment(s) are active at session-time t, and at what local
/// offset within each". The actual decoding/rendering is delegated to the
/// media_kit-backed video/audio layer (Slice 3); this file is pure
/// logic and fully unit-testable without any platform channel.
library;

import 'dart:async';

import 'package:kargah/parser/session.dart';

/// Which segment of a track is active at a given session time, and the local
/// offset within it. Null when the track has no coverage at the given time.
class SegmentHit {
  /// Creates a hit record.
  const SegmentHit({
    required this.track,
    required this.segment,
    required this.localMs,
  });

  /// The logical track this segment belongs to.
  final Track track;

  /// The active segment.
  final TrackSegment segment;

  /// Milliseconds elapsed *within this segment* at the session time
  /// (= time - segment.startMs, clamped to >= 0).
  final double localMs;

  @override
  String toString() =>
      'Hit(${track.id}/${segment.streamFile} @ +${localMs.toStringAsFixed(0)}ms)';
}

/// Pure, immutable playback state of the session clock.
class ClockState {
  /// Creates a clock state.
  const ClockState({
    required this.positionMs,
    required this.playing,
    required this.speed,
    required this.durationMs,
  });

  /// Current position on the session clock (ms).
  final double positionMs;

  /// Whether the session is playing.
  final bool playing;

  /// Playback speed multiplier (1.0 = normal).
  final double speed;

  /// Total session duration (ms), from the Session model.
  final double durationMs;

  /// Whether we've reached the end.
  bool get atEnd => positionMs >= durationMs;

  /// Progress 0..1.
  double get progress =>
      durationMs <= 0 ? 0 : (positionMs / durationMs).clamp(0, 1).toDouble();

  /// Returns a copy with the given fields replaced.
  ClockState copyWith({
    double? positionMs,
    bool? playing,
    double? speed,
  }) =>
      ClockState(
        positionMs: positionMs ?? this.positionMs,
        playing: playing ?? this.playing,
        speed: speed ?? this.speed,
        durationMs: durationMs,
      );

  @override
  String toString() =>
      'ClockState(${positionMs.toStringAsFixed(0)}/${durationMs.toStringAsFixed(0)}ms '
      '${playing ? 'playing' : 'paused'} @${speed}x)';
}

/// Computes which segments of all tracks are active at session time [tMs],
/// with their local offsets. Tracks with no coverage at [tMs] are omitted.
///
/// Pure function of (session, t) — the heart of scrub-safe playback: the same
/// t always yields the same active segments, regardless of history.
List<SegmentHit> activeSegmentsAt(Session session, double tMs) {
  final hits = <SegmentHit>[];
  for (final track in [
    ...session.tracks.audio,
    ...session.tracks.video,
    ...session.tracks.screenShare,
  ]) {
    for (final seg in track.segments) {
      final start = seg.startMs;
      final end = seg.endMs;
      final coversStart = tMs >= start;
      final coversEnd = end == null || tMs < end;
      if (coversStart && coversEnd) {
        hits.add(
          SegmentHit(
            track: track,
            segment: seg,
            localMs: (tMs - start).clamp(0, double.infinity).toDouble(),
          ),
        );
        break; // one segment per track at a time (segments don't overlap)
      }
    }
  }
  return hits;
}

/// Drives the session clock and notifies listeners of state changes.
///
/// Usage:
/// ```dart
/// final clock = SessionClock(session);
/// clock.addListener(() => setState(() {}));
/// clock.play();
/// clock.seekTo(60000); // jump to 1:00
/// ```
///
/// The clock is time-based (not frame-based): while playing, position advances
/// by `elapsed * speed` on each tick. Ticks are driven by a [Timer] at a
/// configurable resolution; the default (60 Hz) is smooth for UI and cheap.
class SessionClock {
  /// Creates a clock for [session], starting paused at 0.
  SessionClock(
    this.session, {
    this.tickResolution = const Duration(milliseconds: 16),
  }) : _state = ClockState(
          positionMs: 0,
          playing: false,
          speed: 1,
          durationMs: session.durationSec * 1000,
        );

  /// The session this clock plays.
  final Session session;

  /// How often the position advances while playing.
  final Duration tickResolution;

  final List<void Function()> _listeners = [];
  Timer? _timer;
  DateTime? _lastTick;
  ClockState _state;

  /// Current immutable state.
  ClockState get state => _state;

  /// Current position (ms).
  double get positionMs => _state.positionMs;

  /// Whether playing.
  bool get playing => _state.playing;

  /// Current speed.
  double get speed => _state.speed;

  /// Total duration (ms).
  double get durationMs => _state.durationMs;

  /// Registers [listener], called on every state change. Returns a removal fn.
  void Function() addListener(void Function() listener) {
    _listeners.add(listener);
    return () => _listeners.remove(listener);
  }

  void _notify() {
    for (final l in List.of(_listeners)) {
      l();
    }
  }

  /// Starts (or resumes) playback.
  void play() {
    if (_state.playing) return;
    if (_state.atEnd) {
      // Restart from the beginning if at the end.
      _state = _state.copyWith(positionMs: 0);
    }
    _state = _state.copyWith(playing: true);
    _lastTick = DateTime.now();
    _timer ??= Timer.periodic(tickResolution, _onTick);
    _notify();
  }

  /// Pauses playback (position is preserved).
  void pause() {
    if (!_state.playing) return;
    _state = _state.copyWith(playing: false);
    _timer?.cancel();
    _timer = null;
    _lastTick = null;
    _notify();
  }

  /// Toggles play/pause.
  void togglePlay() => _state.playing ? pause() : play();

  /// Seeks to [positionMs] (clamped to [0, durationMs]). Keeps play state.
  void seekTo(double positionMs) {
    final clamped = positionMs.clamp(0, _state.durationMs).toDouble();
    _state = _state.copyWith(positionMs: clamped);
    if (_state.playing) _lastTick = DateTime.now();
    _notify();
  }

  /// Seeks by a relative delta (ms); negative = backward.
  void seekBy(double deltaMs) => seekTo(_state.positionMs + deltaMs);

  /// Sets playback speed (clamped to a sane range).
  void setSpeed(double speed) {
    final clamped = speed < 0.25 ? 0.25 : (speed > 4.0 ? 4.0 : speed);
    _state = _state.copyWith(speed: clamped);
    _notify();
  }

  /// Stops and resets to the beginning (paused).
  void stop() {
    pause();
    _state = _state.copyWith(positionMs: 0);
    _notify();
  }

  void _onTick(Timer _) {
    final now = DateTime.now();
    final last = _lastTick ?? now;
    final elapsedMs = now.difference(last).inMicroseconds / 1000;
    _lastTick = now;
    var next = _state.positionMs + elapsedMs * _state.speed;
    if (next >= _state.durationMs) {
      next = _state.durationMs;
      _state = _state.copyWith(positionMs: next, playing: false);
      _timer?.cancel();
      _timer = null;
      _notify();
      return;
    }
    _state = _state.copyWith(positionMs: next);
    _notify();
  }

  /// Releases the timer. Call when the clock is no longer needed.
  void dispose() {
    _timer?.cancel();
    _timer = null;
  }
}
