import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/session.dart';
import 'package:kargah/player/media_backend.dart';

/// Unit tests for the pure segment-scheduling core of the media layer
/// (DESIGN.md §7, Slice 3b). The media_kit wiring itself is exercised by the
/// Windows CI integration test; everything here is platform-free.
void main() {
  group('SegmentScheduler.plan', () {
    final session = _twoTrackSession();

    test('plans the segments active at a given time', () {
      final scheduler = SegmentScheduler(session);
      final plan = scheduler.plan(1000, playing: true);
      expect(plan.hits, hasLength(1)); // only camera covers 1000
      expect(plan.hits.single.track.id, 'track_cameraVoip_0');
      expect(plan.hits.single.localMs, 700);
      expect(plan.shouldPlay, isTrue);
      expect(plan.sessionTimeMs, 1000);
    });

    test('plan reflects the clock playing state', () {
      final scheduler = SegmentScheduler(session);
      expect(scheduler.plan(1000, playing: false).shouldPlay, isFalse);
      expect(scheduler.plan(1000, playing: true).shouldPlay, isTrue);
    });

    test('plan is pure (same input -> same output)', () {
      final scheduler = SegmentScheduler(session);
      final a = scheduler.plan(2500, playing: true);
      final b = scheduler.plan(2500, playing: true);
      expect(a.hits.length, b.hits.length);
      for (var i = 0; i < a.hits.length; i++) {
        expect(a.hits[i].segment.streamFile, b.hits[i].segment.streamFile);
        expect(a.hits[i].localMs, b.hits[i].localMs);
      }
    });
  });

  group('SegmentScheduler.diff', () {
    test('first plan loads each active track once', () {
      final scheduler = SegmentScheduler(_twoTrackSession());
      final plan = scheduler.plan(2500, playing: true); // both tracks active
      final changes = scheduler.diff(plan);
      expect(changes, hasLength(2));
      expect(changes.every((c) => c.streamFile != null), isTrue);
      final tracks = changes.map((c) => c.trackId).toSet();
      expect(
        tracks,
        containsAll(['track_cameraVoip_0', 'track_screenshare_1']),
      );
    });

    test('re-applying the same plan produces no changes (idempotent)', () {
      final scheduler = SegmentScheduler(_twoTrackSession());
      final plan = scheduler.plan(2500, playing: true);
      scheduler.diff(plan);
      final again = scheduler.diff(scheduler.plan(2500, playing: true));
      expect(again, isEmpty);
    });

    test('losing coverage unloads the track', () {
      final scheduler = SegmentScheduler(_twoTrackSession());
      scheduler.diff(scheduler.plan(2500, playing: true)); // both loaded
      final changes =
          scheduler.diff(scheduler.plan(99999, playing: true)); // none
      expect(changes, hasLength(2));
      expect(changes.every((c) => c.streamFile == null), isTrue);
    });

    test('a segment switch (reconnect hand-off) unloads old + loads new', () {
      // A track with two consecutive segments: [0..1000) then [1000..2000).
      final session = _switchingSession();
      final scheduler = SegmentScheduler(session);
      scheduler.diff(scheduler.plan(500, playing: true)); // seg A loaded
      final changes =
          scheduler.diff(scheduler.plan(1500, playing: true)); // seg B
      expect(changes, hasLength(1));
      expect(changes.single.trackId, 'track_cameraVoip_0');
      expect(changes.single.streamFile, 'cameraVoip_0_2'); // new file
      expect(scheduler.loadedByTrack['track_cameraVoip_0'], 'cameraVoip_0_2');
    });

    test('reset clears loaded state', () {
      final scheduler = SegmentScheduler(_twoTrackSession());
      scheduler.diff(scheduler.plan(2500, playing: true));
      expect(scheduler.loadedByTrack, isNotEmpty);
      scheduler.reset();
      expect(scheduler.loadedByTrack, isEmpty);
    });
  });

  group('resolveSegmentPath', () {
    test('returns null for a missing file (graceful degrade)', () {
      final session = _twoTrackSession();
      final path =
          resolveSegmentPath(session, 'does_not_exist', '/nonexistent/dir');
      expect(path, isNull);
    });
  });

  group('MediaKitBackend (construction + lifecycle, no media opened)', () {
    test('constructs, listens, and disposes cleanly without a player open',
        () async {
      // MediaKitBackend constructs a media_kit Player but does NOT open media
      // or require libmpv until start() is called with a real clock+files.
      // Here we verify construction, listener registration, and dispose do
      // not throw and do not require a native libmpv (headless-safe).
      final backend = MediaKitBackend(
        session: _twoTrackSession(),
        extractedDir: '/nonexistent',
        onSegmentMissing: (_, __) {},
        onLog: (_) {},
      );
      var notified = 0;
      final remove = backend.addListener(() => notified++);
      expect(backend.disposed, isFalse);
      await backend.dispose();
      expect(backend.disposed, isTrue);
      remove(); // safe after dispose
    });
  });
}

// ------------------------------------------------------------------ fixtures

Session _twoTrackSession() {
  const camera = Track(
    id: 'track_cameraVoip_0',
    streamId: 'cameraVoip_0',
    publisherPersonId: 101,
    publisherName: 'Dr. Test',
    hasVideo: false,
    hasAudio: true,
    startMs: 300,
    endMs: 3980,
    segments: [
      TrackSegment(
        streamFile: 'cameraVoip_0_1',
        startMs: 300,
        hasVideo: false,
        hasAudio: true,
        endMs: 3980,
        audioCodecId: 6,
      ),
    ],
  );
  const screen = Track(
    id: 'track_screenshare_1',
    streamId: 'screenshare_1',
    publisherPersonId: 101,
    publisherName: 'Dr. Test',
    hasVideo: true,
    hasAudio: false,
    startMs: 2200,
    endMs: 3950,
    segments: [
      TrackSegment(
        streamFile: 'screenshare_1_2',
        startMs: 2200,
        hasVideo: true,
        hasAudio: false,
        endMs: 3950,
        videoCodecId: 4,
      ),
    ],
  );
  return const Session(
    schemaVersion: '1.0',
    durationSec: 4,
    people: {},
    pods: {},
    room: Room(
      width: 791,
      height: 560,
      activeLayout: 'L1',
      geometry: {},
      visibility: {},
    ),
    tracks: Tracks(audio: [camera], video: [], screenShare: [screen]),
    documents: {},
    events: [],
    sourceParseErrors: [],
  );
}

Session _switchingSession() {
  const camera = Track(
    id: 'track_cameraVoip_0',
    streamId: 'cameraVoip_0',
    publisherPersonId: 101,
    publisherName: 'Dr. Test',
    hasVideo: false,
    hasAudio: true,
    startMs: 0,
    endMs: 2000,
    segments: [
      TrackSegment(
        streamFile: 'cameraVoip_0_1',
        startMs: 0,
        hasVideo: false,
        hasAudio: true,
        endMs: 1000,
      ),
      TrackSegment(
        streamFile: 'cameraVoip_0_2',
        startMs: 1000,
        hasVideo: false,
        hasAudio: true,
        endMs: 2000,
      ),
    ],
  );
  return const Session(
    schemaVersion: '1.0',
    durationSec: 2,
    people: {},
    pods: {},
    room: Room(
      width: 791,
      height: 560,
      activeLayout: 'L1',
      geometry: {},
      visibility: {},
    ),
    tracks: Tracks(audio: [camera], video: [], screenShare: []),
    documents: {},
    events: [],
    sourceParseErrors: [],
  );
}
