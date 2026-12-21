import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/session.dart';
import 'package:kargah/ui/room_stage.dart';

/// Unit tests for the faithful room-stage layout resolver (DESIGN.md §4
/// Slice 2). Pure logic over the Session model — no Flutter, no media.
void main() {
  group('RoomLayoutResolver', () {
    final session = _roomSession();
    final resolver = RoomLayoutResolver(session);

    test('resolves a pod geometry by folding incremental patches', () {
      // pod_20: snapshot at t=0 gives x/y/w/h/depth; a podMoved at t=1000
      // updates x/y only; a podSized at t=2000 updates w/h only.
      final geo0 = resolver.geometryAt('pod_20', 0);
      expect(geo0, isNotNull);
      expect(geo0!.x, 0);
      expect(geo0.y, 0);
      expect(geo0.w, 555);
      expect(geo0.h, 560);
      expect(geo0.depth, 2);

      // After the move (t=1000): x/y updated, w/h/depth retained.
      final geo1 = resolver.geometryAt('pod_20', 1000);
      expect(geo1!.x, 10);
      expect(geo1.y, 20);
      expect(geo1.w, 555); // retained from snapshot
      expect(geo1.h, 560);
      expect(geo1.depth, 2);

      // After the resize (t=2000): w/h updated, x/y/depth retained.
      final geo2 = resolver.geometryAt('pod_20', 2000);
      expect(geo2!.x, 10);
      expect(geo2.y, 20);
      expect(geo2.w, 600);
      expect(geo2.h, 500);
      expect(geo2.depth, 2);
    });

    test('geometryAt returns null before any patch exists', () {
      // pod_21 has its first patch at t=500.
      expect(resolver.geometryAt('pod_21', 0), isNull);
      expect(resolver.geometryAt('pod_21', 500), isNotNull);
    });

    test('visibility windows gate pod visibility', () {
      // pod_22 visible [0..1000), then hidden, then visible again [1500..).
      expect(resolver.isVisible('pod_22', 500), isTrue);
      expect(resolver.isVisible('pod_22', 1200), isFalse);
      expect(resolver.isVisible('pod_22', 2000), isTrue);
      // Open-ended window (endMs null) stays visible.
      expect(resolver.isVisible('pod_20', 99999), isTrue);
    });

    test('visiblePodsAt returns visible pods sorted by depth (painter order)',
        () {
      final pods = resolver.visiblePodsAt(2500);
      // All four pods visible at 2500.
      expect(pods, hasLength(4));
      // Sorted ascending by depth.
      for (var i = 1; i < pods.length; i++) {
        expect(pods[i].geometry.depth >= pods[i - 1].geometry.depth, isTrue);
      }
      // pod_23 (chat) has the highest depth in the fixture -> drawn last (top).
      expect(pods.last.pod.podKey, 'pod_23');
    });

    test('visiblePodsAt excludes pods not yet visible / without geometry', () {
      // At t=0, pod_21 (first patch t=500) has no geometry -> excluded.
      final pods = resolver.visiblePodsAt(0);
      expect(pods.any((p) => p.pod.podKey == 'pod_21'), isFalse);
      // pod_22 hidden at 1200 -> excluded.
      final pods2 = resolver.visiblePodsAt(1200);
      expect(pods2.any((p) => p.pod.podKey == 'pod_22'), isFalse);
    });

    test('_unresolved_streams is never rendered as a pod', () {
      final pods = resolver.visiblePodsAt(2500);
      expect(pods.any((p) => p.pod.podKey == '_unresolved_streams'), isFalse);
    });

    test('room canvas size is read from the session', () {
      expect(session.room.width, 791);
      expect(session.room.height, 560);
      expect(session.room.activeLayout, 'L1');
    });
  });
}

// ------------------------------------------------------------------ fixture

/// A session with four pods exercising snapshots + deltas + visibility windows.
Session _roomSession() {
  Pod pod(
    String key,
    String id,
    String? name,
    String? type,
    List<String> files,
  ) =>
      Pod(podKey: key, podId: id, podName: name, podType: type, files: files);

  return Session(
    schemaVersion: '1.0',
    durationSec: 4,
    people: const {},
    pods: {
      'pod_20': pod('pod_20', '20', 'Slides', 'FtContent', ['ftcontent1']),
      'pod_21': pod('pod_21', '21', 'Webcam', 'FtStage', ['ftstage2']),
      'pod_22': pod('pod_22', '22', 'Attendees', 'FtPeopleList', []),
      'pod_23': pod('pod_23', '23', 'Chat', 'FtChat', ['ftchat0']),
    },
    room: const Room(
      width: 791,
      height: 560,
      activeLayout: 'L1',
      geometry: {
        'pod_20': [
          GeometryPatch(t: 0, x: 0, y: 0, w: 555, h: 560, depth: 2),
          GeometryPatch(t: 1000, x: 10, y: 20),
          GeometryPatch(t: 2000, w: 600, h: 500),
        ],
        'pod_21': [
          GeometryPatch(t: 500, x: 560, y: 0, w: 231, h: 170, depth: 3),
        ],
        'pod_22': [
          GeometryPatch(t: 0, x: 560, y: 175, w: 231, h: 155, depth: 4),
        ],
        'pod_23': [
          GeometryPatch(t: 0, x: 560, y: 335, w: 231, h: 225, depth: 5),
        ],
      },
      visibility: {
        'pod_20': [VisibilityWindow(startMs: 0)],
        'pod_21': [VisibilityWindow(startMs: 0)],
        'pod_22': [
          VisibilityWindow(startMs: 0, endMs: 1000),
          VisibilityWindow(startMs: 1500),
        ],
        'pod_23': [VisibilityWindow(startMs: 0)],
      },
    ),
    tracks: const Tracks(audio: [], video: [], screenShare: []),
    documents: const {},
    events: const [],
    sourceParseErrors: const [],
  );
}
