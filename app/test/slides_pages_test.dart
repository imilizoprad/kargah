import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/content_resolver.dart';
import 'package:kargah/parser/session.dart';
import 'package:kargah/ui/content_panels.dart';
import 'package:material_ui/material_ui.dart';

/// Tests for the slides/PDF page rendering (original scope): the placeholder
/// page background + page navigation in BoardPanel/BoardCanvas. The archive
/// carries no PDF bytes, so this is the honest "source unavailable" placeholder
/// state (legacy policy chain) with annotations at the correct scale.
void main() {
  group('BoardPanel page navigation', () {
    testWidgets('shows the page counter + prev/next for a multi-page doc',
        (tester) async {
      final session = _multiPageSession(); // pages 0 and 1 recorded
      await tester
          .pumpWidget(_wrap(BoardPanel(session: session, positionMs: 1500)));
      await tester.pumpAndSettle();

      // At t=1500 the recorded page is 1 (pageChanges: 0@400, 1@1400).
      expect(find.text('Page 2 / 2'), findsOneWidget);
      // Prev is enabled (page 1 > 0), next is disabled (page 1 == last).
      expect(find.byIcon(Icons.chevron_left), findsOneWidget);
      // Tap prev -> page 1 / 2.
      await tester.tap(find.byIcon(Icons.chevron_left));
      await tester.pumpAndSettle();
      expect(find.text('Page 1 / 2'), findsOneWidget);
    });

    testWidgets('single-page doc shows no page nav', (tester) async {
      final session = _singlePageSession();
      await tester
          .pumpWidget(_wrap(BoardPanel(session: session, positionMs: 500)));
      await tester.pumpAndSettle();
      expect(find.textContaining('Page '), findsNothing);
      expect(find.byIcon(Icons.chevron_left), findsNothing);
    });

    testWidgets('empty share shows the empty state', (tester) async {
      final session = _noShareSession();
      await tester
          .pumpWidget(_wrap(BoardPanel(session: session, positionMs: 0)));
      await tester.pumpAndSettle();
      expect(find.text('Nothing is being shared.'), findsOneWidget);
    });
  });

  group('BoardCanvas placeholder page', () {
    test('showPlaceholderPage flag is part of the canvas contract', () {
      // The canvas accepts the flag; the painter draws a light page rect when
      // set. Verified structurally here (the actual pixels are a golden-image
      // concern, covered by the CI screenshot pass).
      const canvas = BoardCanvas(
        shapes: [],
        currentPage: 0,
        cursor: null,
        showPlaceholderPage: true,
      );
      expect(canvas.showPlaceholderPage, isTrue);
      const canvas2 = BoardCanvas(shapes: [], currentPage: 0, cursor: null);
      expect(canvas2.showPlaceholderPage, isFalse); // default off
    });
  });

  group('ContentResolver page tracking (feeds the panel)', () {
    test('pageAt follows page_changes; shapesOn returns the page shapes', () {
      final session = _multiPageSession();
      final resolver = ContentResolver(session);
      final doc = resolver.sharedDocumentAt(1500)!;
      expect(resolver.pageAt(doc, 500), 0);
      expect(resolver.pageAt(doc, 1500), 1);
      expect(resolver.shapesOn(doc, 1), isNotEmpty);
    });
  });
}

Widget _wrap(Widget child) => MaterialApp(
      home: Scaffold(
        body: SizedBox(width: 360, height: 480, child: child),
      ),
    );

Session _multiPageSession() {
  const doc = Document(
    ctId: 13,
    shareType: 'document',
    label: 'slides.pdf',
    documentDescriptor: null,
    screenDescriptor: null,
    nativeWidth: 960,
    nativeHeight: 540,
    pages: {
      '0': DocPage(
        shapes: [
          Shape(
            t: 500,
            shapeId: '1',
            action: 'change',
            raw: <String, Object?>{},
          ),
        ],
      ),
      '1': DocPage(
        shapes: [
          Shape(
            t: 1500,
            shapeId: '2',
            action: 'change',
            raw: <String, Object?>{},
          ),
        ],
      ),
    },
    pdfState: [],
    pageChanges: [
      PageChange(t: 400, page: 0),
      PageChange(t: 1400, page: 1),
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
    tracks: Tracks(audio: [], video: [], screenShare: []),
    documents: {'13': doc},
    events: [
      SessionEvent(
        t: 350,
        type: 'share_start',
        podKey: 'pod_20',
        ctId: 13,
        shareType: 'document',
        label: 'slides.pdf',
      ),
    ],
    sourceParseErrors: [],
  );
}

Session _singlePageSession() {
  const doc = Document(
    ctId: 13,
    shareType: 'wb',
    label: 'Whiteboard 13',
    documentDescriptor: null,
    screenDescriptor: null,
    nativeWidth: 800,
    nativeHeight: 600,
    pages: {
      '0': DocPage(
        shapes: [
          Shape(
            t: 500,
            shapeId: '1',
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
    people: {},
    pods: {},
    room: Room(
      width: 791,
      height: 560,
      activeLayout: 'L1',
      geometry: {},
      visibility: {},
    ),
    tracks: Tracks(audio: [], video: [], screenShare: []),
    documents: {'13': doc},
    events: [
      SessionEvent(
        t: 350,
        type: 'share_start',
        podKey: 'pod_20',
        ctId: 13,
        shareType: 'wb',
        label: 'Whiteboard 13',
      ),
    ],
    sourceParseErrors: [],
  );
}

Session _noShareSession() => const Session(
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
      tracks: Tracks(audio: [], video: [], screenShare: []),
      documents: {},
      events: [],
      sourceParseErrors: [],
    );
