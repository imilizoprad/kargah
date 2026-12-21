import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/session.dart';
import 'package:kargah/ui/room_stage.dart';
import 'package:material_ui/material_ui.dart';

/// Widget test: the RoomStage paints the fixture's pods at scaled positions
/// and reacts to positionMs (Slice 2 UI verification, headless).
void main() {
  testWidgets('RoomStage renders visible pods and respects positionMs',
      (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SizedBox(
            width: 800,
            height: 600,
            child: RoomStage(session: _stageSession(), positionMs: 0),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // At t=0: pod_20 (Slides), pod_22 (Attendees), pod_23 (Chat) visible;
    // pod_21 (Webcam) first patch is t=500 -> not yet placeable.
    expect(find.text('Slides'), findsOneWidget);
    expect(find.text('Attendees'), findsOneWidget);
    expect(find.text('Chat'), findsOneWidget);
    expect(find.text('Webcam'), findsNothing);

    // Advance past pod_21's first geometry patch + pod_22's hidden window.
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SizedBox(
            width: 800,
            height: 600,
            child: RoomStage(session: _stageSession(), positionMs: 2500),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // At t=2500: all four visible (pod_22 visible again after 1500).
    expect(find.text('Slides'), findsOneWidget);
    expect(find.text('Webcam'), findsOneWidget);
    expect(find.text('Attendees'), findsOneWidget);
    expect(find.text('Chat'), findsOneWidget);
  });

  testWidgets('RoomStage calls onPodTap when a pod is tapped', (tester) async {
    Pod? tapped;
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SizedBox(
            width: 800,
            height: 600,
            child: RoomStage(
              session: _stageSession(),
              positionMs: 0,
              onPodTap: (pod) => tapped = pod,
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('Chat'));
    await tester.pumpAndSettle();
    expect(tapped, isNotNull);
    expect(tapped!.podKey, 'pod_23');
  });
}

Session _stageSession() {
  Pod pod(String key, String? name, String? type) => Pod(
        podKey: key,
        podId: key.replaceFirst('pod_', ''),
        podName: name,
        podType: type,
        files: const [],
      );
  return Session(
    schemaVersion: '1.0',
    durationSec: 4,
    people: const {},
    pods: {
      'pod_20': pod('pod_20', 'Slides', 'FtContent'),
      'pod_21': pod('pod_21', 'Webcam', 'FtStage'),
      'pod_22': pod('pod_22', 'Attendees', 'FtPeopleList'),
      'pod_23': pod('pod_23', 'Chat', 'FtChat'),
    },
    room: const Room(
      width: 791,
      height: 560,
      activeLayout: 'L1',
      geometry: {
        'pod_20': [GeometryPatch(t: 0, x: 0, y: 0, w: 555, h: 560, depth: 2)],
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
