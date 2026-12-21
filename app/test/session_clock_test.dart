// cascade_invocations: these are step-by-step playback tests that legitimately
// mutate + read the same clock in sequence; cascades would hurt readability.
// ignore_for_file: cascade_invocations

import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/session.dart';
import 'package:kargah/player/session_clock.dart';

/// Unit tests for the session clock + segment resolution (DESIGN.md §7).
///
/// These prove the scrub-safe playback model (DECISIONS D4): active segments
/// are a pure function of session time, the clock advances correctly with
/// speed, and seeking is exact and clamped.
void main() {
  group('activeSegmentsAt', () {
    final session = _testSession();

    test('returns the segment covering t, with the correct local offset', () {
      // cameraVoip_0 segment [300..3980], screenshare_1 [2200..3950].
      // At t=1000 only the camera track is active (screen starts at 2200).
      final hits = activeSegmentsAt(session, 1000);
      expect(hits, hasLength(1));
      final audio = hits.first;
      expect(audio.track.id, 'track_cameraVoip_0');
      expect(audio.segment.streamFile, 'cameraVoip_0_1');
      expect(audio.localMs, 700); // 1000 - 300

      // At t=2500 both are active.
      final both = activeSegmentsAt(session, 2500);
      expect(both, hasLength(2));
      final screen =
          both.firstWhere((h) => h.track.id == 'track_screenshare_1');
      expect(screen.segment.streamFile, 'screenshare_1_2');
      expect(screen.localMs, 300); // 2500 - 2200
    });

    test('a time before a track starts yields no hit for that track', () {
      final hits = activeSegmentsAt(session, 100);
      // Only cameraVoip_0 covers 100? No: its segment starts at 300.
      expect(hits, isEmpty);
    });

    test('a time after a segment ends yields no hit for that track', () {
      final hits = activeSegmentsAt(session, 5000);
      expect(hits, isEmpty); // both segments ended by 3980/3950
    });

    test('open-ended segment (endMs null) covers everything after start', () {
      final s = _testSession(withOpenEnded: true);
      final hits = activeSegmentsAt(s, 999999);
      expect(hits, isNotEmpty);
      expect(hits.first.segment.endMs, isNull);
    });

    test('is a pure function of t (scrub-safe, non-monotonic)', () {
      // The same t always yields the same result, and jumping backwards works.
      final a = activeSegmentsAt(session, 2500);
      final b = activeSegmentsAt(session, 100);
      final c = activeSegmentsAt(session, 2500);
      expect(a.length, c.length);
      for (var i = 0; i < a.length; i++) {
        expect(a[i].segment.streamFile, c[i].segment.streamFile);
        expect(a[i].localMs, c[i].localMs);
      }
      expect(b, isEmpty); // 100 is before everything
    });

    test('local offset is clamped to >= 0 at the segment start', () {
      final hits = activeSegmentsAt(session, 300); // exactly cameraVoip start
      final audio = hits.firstWhere((h) => h.track.id == 'track_cameraVoip_0');
      expect(audio.localMs, 0);
    });
  });

  group('SessionClock', () {
    test('starts paused at 0 with the session duration', () {
      final clock = SessionClock(_testSession());
      expect(clock.playing, isFalse);
      expect(clock.positionMs, 0);
      expect(clock.durationMs, 4000); // 4.0s session
      clock.dispose();
    });

    test('seekTo clamps to [0, duration] and is exact', () {
      final clock = SessionClock(_testSession());
      clock.seekTo(1500);
      final at1500 = clock.positionMs;
      clock.seekTo(-100);
      final atNeg = clock.positionMs;
      clock.seekTo(99999);
      final atHuge = clock.positionMs;
      expect(at1500, 1500);
      expect(atNeg, 0);
      expect(atHuge, 4000);
      clock.dispose();
    });

    test('seekBy moves relatively', () {
      final clock = SessionClock(_testSession());
      clock.seekTo(1000);
      clock.seekBy(-300);
      final afterBack = clock.positionMs;
      clock.seekBy(500);
      final afterFwd = clock.positionMs;
      expect(afterBack, 700);
      expect(afterFwd, 1200);
      clock.dispose();
    });

    test('setSpeed clamps to [0.25, 4.0]', () {
      final clock = SessionClock(_testSession());
      clock.setSpeed(10);
      final high = clock.speed;
      clock.setSpeed(0.01);
      final low = clock.speed;
      clock.setSpeed(1.5);
      final mid = clock.speed;
      expect(high, 4.0);
      expect(low, 0.25);
      expect(mid, 1.5);
      clock.dispose();
    });

    test('play then pause preserves position; play at end restarts', () async {
      final clock = SessionClock(_testSession());
      var notifications = 0;
      clock.addListener(() => notifications++);

      clock.seekTo(1000);
      clock.play();
      final playingAfterPlay = clock.playing;
      await Future<void>.delayed(const Duration(milliseconds: 60));
      clock.pause();
      final playingAfterPause = clock.playing;
      final posAfterPause = clock.positionMs;
      expect(playingAfterPlay, isTrue);
      expect(playingAfterPause, isFalse);
      expect(posAfterPause, greaterThan(1000)); // advanced while playing
      expect(notifications, greaterThan(0));

      // Jump to the end and play -> should restart from 0.
      clock.seekTo(4000);
      final atEnd = clock.state.atEnd;
      clock.play();
      final posAfterRestart = clock.positionMs;
      final playingAfterRestart = clock.playing;
      expect(atEnd, isTrue);
      expect(posAfterRestart, 0); // restarted
      expect(playingAfterRestart, isTrue);
      clock.dispose();
    });

    test('stop resets to 0 and pauses', () {
      final clock = SessionClock(_testSession());
      clock.seekTo(2000);
      clock.stop();
      final pos = clock.positionMs;
      final playing = clock.playing;
      expect(pos, 0);
      expect(playing, isFalse);
      clock.dispose();
    });

    test('addListener returns a working remover', () {
      final clock = SessionClock(_testSession());
      var count = 0;
      final remove = clock.addListener(() => count++);
      clock.seekTo(100); // notify -> count 1
      expect(count, 1);
      remove();
      clock.seekTo(200); // no notify after removal
      expect(count, 1);
      clock.dispose();
    });
  });
}

/// Builds a minimal Session mirroring the golden synthetic archive's tracks:
/// cameraVoip_0 audio [300..3980], screenshare_1 video [2200..3950].
Session _testSession({bool withOpenEnded = false}) {
  final segs = [
    const TrackSegment(
      streamFile: 'cameraVoip_0_1',
      startMs: 300,
      hasVideo: false,
      hasAudio: true,
      endMs: 3980,
      audioCodecId: 6,
      sourceDurationSec: 3.817,
    ),
    TrackSegment(
      streamFile: 'screenshare_1_2',
      startMs: 2200,
      hasVideo: true,
      hasAudio: false,
      endMs: withOpenEnded ? null : 3950,
      videoCodecId: 4,
    ),
  ];
  final cameraTrack = Track(
    id: 'track_cameraVoip_0',
    streamId: 'cameraVoip_0',
    publisherPersonId: 101,
    publisherName: 'Dr. Test',
    hasVideo: false,
    hasAudio: true,
    startMs: 300,
    segments: [segs[0]],
    endMs: 3980,
  );
  final screenTrack = Track(
    id: 'track_screenshare_1',
    streamId: 'screenshare_1',
    publisherPersonId: 101,
    publisherName: 'Dr. Test',
    hasVideo: true,
    hasAudio: false,
    startMs: 2200,
    segments: [segs[1]],
    endMs: withOpenEnded ? null : 3950,
  );
  return Session(
    schemaVersion: '1.0',
    durationSec: 4,
    people: const {},
    pods: const {},
    room: const Room(
      width: 791,
      height: 560,
      activeLayout: 'L1',
      geometry: {},
      visibility: {},
    ),
    tracks: Tracks(
      audio: [cameraTrack],
      video: const [],
      screenShare: [screenTrack],
    ),
    documents: const {},
    events: const [],
    sourceParseErrors: const [],
  );
}
