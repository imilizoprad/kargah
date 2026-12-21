import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/session.dart';
import 'package:kargah/ui/content_panels.dart';
import 'package:material_ui/material_ui.dart';

/// Widget tests for the Slice-4 content panels (chat / attendees / board),
/// driven by positionMs over a golden-shaped Session. Headless.
void main() {
  testWidgets('ChatPanel shows messages up to positionMs and filters search',
      (tester) async {
    await tester.pumpWidget(_wrap(ChatPanel(session: _s(), positionMs: 1000)));
    await tester.pumpAndSettle();
    // Only the t=400 message is <= 1000.
    expect(find.textContaining('خوش آمدید'), findsOneWidget);
    expect(find.textContaining('Switching'), findsNothing);

    // Advance past all messages.
    await tester.pumpWidget(_wrap(ChatPanel(session: _s(), positionMs: 5000)));
    await tester.pumpAndSettle();
    expect(find.textContaining('Switching'), findsOneWidget);

    // Search filter narrows to matching senders/text. (The search field itself
    // now contains 'Switching', so count bubbles by excluding the text field.)
    await tester.enterText(find.byType(TextField), 'Switching');
    await tester.pumpAndSettle();
    expect(find.textContaining('خوش آمدید'), findsNothing);
    final bubbles = find.descendant(
      of: find.byType(ListView),
      matching: find.textContaining('Switching'),
    );
    expect(bubbles, findsOneWidget);
  });

  testWidgets('AttendeePanel reflects presence at positionMs', (tester) async {
    await tester.pumpWidget(_wrap(AttendeePanel(session: _s(), positionMs: 0)));
    await tester.pumpAndSettle();
    expect(find.text('0 present'), findsOneWidget);

    // At 500 both prof (joined 100) and sara (joined 250) are present.
    await tester
        .pumpWidget(_wrap(AttendeePanel(session: _s(), positionMs: 500)));
    await tester.pumpAndSettle();
    expect(find.text('2 present'), findsOneWidget);

    // At 1300 sara has left (1200) -> 1 present.
    await tester
        .pumpWidget(_wrap(AttendeePanel(session: _s(), positionMs: 1300)));
    await tester.pumpAndSettle();
    expect(find.text('1 present'), findsOneWidget);
  });

  testWidgets('BoardPanel shows the shared doc + canvas, or empty state',
      (tester) async {
    // Before any share: empty state.
    await tester.pumpWidget(_wrap(BoardPanel(session: _s(), positionMs: 0)));
    await tester.pumpAndSettle();
    expect(find.text('Nothing is being shared.'), findsOneWidget);

    // During ctID 13 share: the doc label + a BoardCanvas appear.
    await tester.pumpWidget(_wrap(BoardPanel(session: _s(), positionMs: 1000)));
    await tester.pumpAndSettle();
    expect(find.text('alg_slides.pdf'), findsOneWidget);
    expect(find.byType(BoardCanvas), findsOneWidget);
  });

  test('BoardCanvas.effectiveShapes applies last-wins deletion', () {
    const shapes = [
      Shape(t: 100, shapeId: '1', action: 'change', raw: <String, Object?>{}),
      Shape(t: 200, shapeId: '2', action: 'change', raw: <String, Object?>{}),
      Shape(t: 300, shapeId: '1', action: 'delete', raw: <String, Object?>{}),
    ];
    final effective = BoardCanvas.effectiveShapes(shapes);
    expect(effective, hasLength(1));
    expect(effective.single.shapeId, '2');
  });

  test('BoardCanvas.effectiveShapes keeps add order, last-write wins value',
      () {
    const shapes = [
      Shape(
        t: 100,
        shapeId: '1',
        action: 'change',
        raw: <String, Object?>{'v': 1},
      ),
      Shape(
        t: 200,
        shapeId: '1',
        action: 'change',
        raw: <String, Object?>{'v': 2},
      ),
      Shape(t: 300, shapeId: '2', action: 'change', raw: <String, Object?>{}),
    ];
    final effective = BoardCanvas.effectiveShapes(shapes);
    expect(effective, hasLength(2));
    expect(effective.first.shapeId, '1');
    expect(effective.first.raw['v'], 2); // last write wins
    expect(effective.first.t, 200);
  });
}

Widget _wrap(Widget child) => MaterialApp(
      home: Scaffold(
        body: SizedBox(width: 400, height: 600, child: child),
      ),
    );

/// A Session mirroring the golden synthetic content (same shape as the
/// content_resolver_test fixture) for panel widget tests.
Session _s() {
  const doc13 = Document(
    ctId: 13,
    shareType: 'document',
    label: 'alg_slides.pdf',
    documentDescriptor: null,
    screenDescriptor: null,
    nativeWidth: 800,
    nativeHeight: 600,
    pages: {
      '0': DocPage(
        shapes: [
          Shape(
            t: 700,
            shapeId: '101',
            action: 'change',
            raw: <String, Object?>{},
          ),
        ],
      ),
    },
    pdfState: [],
    pageChanges: [PageChange(t: 400, page: 0)],
  );
  return const Session(
    schemaVersion: '1.0',
    durationSec: 4,
    people: {
      'prof@uni.edu': Person(key: 'prof@uni.edu', fullName: 'دکتر احمدی'),
      'sara@uni.edu': Person(key: 'sara@uni.edu', fullName: 'سارا رضایی'),
    },
    pods: {},
    room: Room(
      width: 791,
      height: 560,
      activeLayout: 'L1',
      geometry: {},
      visibility: {},
    ),
    tracks: Tracks(audio: [], video: [], screenShare: []),
    documents: {'13': doc13},
    events: [
      SessionEvent(t: 100, type: 'participant_join', personKey: 'prof@uni.edu'),
      SessionEvent(t: 250, type: 'participant_join', personKey: 'sara@uni.edu'),
      SessionEvent(
        t: 350,
        type: 'share_start',
        podKey: 'pod_20',
        ctId: 13,
        shareType: 'document',
        label: 'alg_slides.pdf',
      ),
      SessionEvent(
        t: 400,
        type: 'chat_message',
        name: 'دکتر احمدی',
        text: 'سلام به همگی، خوش آمدید به جلسه «الگوریتم»!',
      ),
      SessionEvent(
        t: 1200,
        type: 'participant_leave',
        personKey: 'sara@uni.edu',
      ),
      SessionEvent(
        t: 2600,
        type: 'chat_message',
        name: 'Dr. Ahmadi',
        text: 'Switching to live code screen share now.',
      ),
    ],
    sourceParseErrors: [],
  );
}
