import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/navigation.dart';
import 'package:kargah/parser/session.dart';
import 'package:kargah/ui/home_screen.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Widget tests for the navigation UI wired in this slice: the searchable
/// index panel (SearchPanel) and the chapter timeline data contract. The
/// full HomeScreen flow (open → resume banner → library) needs file_picker +
/// libmpv and is covered by the manual/CI run; these test the pure UI pieces.
void main() {
  group('SearchPanel', () {
    testWidgets('shows a prompt when empty, results on query, jumps on tap',
        (tester) async {
      final session = _searchSession();
      final index = buildSearchIndex(session);
      double? jumpedTo;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: SizedBox(
              width: 360,
              height: 500,
              child: SearchPanel(
                index: index,
                onJump: (t) => jumpedTo = t,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Empty query -> prompt.
      expect(find.text('Type to search the session.'), findsOneWidget);

      // Type a query that matches Persian chat.
      await tester.enterText(find.byType(TextField), 'خوش آمدید');
      await tester.pumpAndSettle();
      expect(find.text('No matches.'), findsNothing);
      // A result row appears (the chat message).
      expect(find.byType(ListTile), findsWidgets);

      // Tap the first result -> onJump fires with its timestamp.
      await tester.tap(find.byType(ListTile).first);
      await tester.pumpAndSettle();
      expect(jumpedTo, isNotNull);
    });

    testWidgets('no-match query shows the empty state', (tester) async {
      final session = _searchSession();
      final index = buildSearchIndex(session);
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: SizedBox(
              width: 360,
              height: 500,
              child: SearchPanel(index: index, onJump: (_) {}),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), 'zzz-nothing');
      await tester.pumpAndSettle();
      expect(find.text('No matches.'), findsOneWidget);
    });
  });

  group('ResumeStore + library contract (used by the library view)', () {
    setUp(() => SharedPreferences.setMockInitialValues({}));

    test('library lists saved archives with positions', () async {
      await ResumeStore.instance.warmUp();
      await ResumeStore.instance.savePosition('lec1.zip', 61000);
      await ResumeStore.instance.savePosition('lec2.zip', 125000);
      final lib = ResumeStore.instance.library();
      expect(lib, containsAll(['lec1.zip', 'lec2.zip']));
      expect(ResumeStore.instance.positionOf('lec1.zip'), 61000);
      expect(ResumeStore.instance.positionOf('lec2.zip'), 125000);
    });
  });

  test('ChapterTimeline data: chapters map to proportional positions', () {
    // Pure contract check (the widget itself is layout-only): each chapter's
    // fraction = t / duration, monotonic, within [0,1].
    final session = _searchSession();
    final chapters = buildChapters(session);
    final dur = session.durationSec * 1000;
    for (final c in chapters) {
      final frac = c.t / dur;
      expect(frac, inInclusiveRange(0, 1));
    }
    // Monotonic (buildChapters sorts).
    for (var i = 1; i < chapters.length; i++) {
      expect(chapters[i].t >= chapters[i - 1].t, isTrue);
    }
  });
}

Session _searchSession() {
  const doc = Document(
    ctId: 13,
    shareType: 'document',
    label: 'alg_slides.pdf',
    documentDescriptor: null,
    screenDescriptor: null,
    nativeWidth: 800,
    nativeHeight: 600,
    pages: {},
    pdfState: [],
    pageChanges: [],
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
        label: 'alg_slides.pdf',
      ),
      SessionEvent(
        t: 400,
        type: 'chat_message',
        name: 'دکتر احمدی',
        text: 'سلام به همگی، خوش آمدید به جلسه «الگوریتم»!',
      ),
      SessionEvent(t: 2300, type: 'share_stop', podKey: 'pod_20', ctId: 13),
    ],
    sourceParseErrors: [],
  );
}
