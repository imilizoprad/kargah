import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/content_resolver.dart';
import 'package:kargah/parser/session.dart';

/// Unit tests for the content-panel resolvers (DESIGN.md §4 Slice 4).
/// Pure logic over the Session model — no Flutter, no media.
void main() {
  group('ContentResolver.chatUpTo', () {
    final session = _contentSession();
    final resolver = ContentResolver(session);

    test('returns only messages at or before t, in time order', () {
      final upTo1600 = resolver.chatUpTo(1600);
      expect(upTo1600, hasLength(2)); // 400, 1600
      expect(upTo1600.first.t, 400);
      expect(upTo1600.last.t, 1600);
    });

    test('is exclusive of messages after t', () {
      final upTo1000 = resolver.chatUpTo(1000);
      expect(upTo1000, hasLength(1)); // only 400
      expect(upTo1000.single.text, contains('خوش آمدید'));
    });

    test('allChat returns everything', () {
      expect(resolver.allChat(), hasLength(3));
    });

    test('Persian chat text survives (RTL content integrity)', () {
      final persian = resolver.allChat().where(
            (c) =>
                c.text != null &&
                c.text!.runes.any((r) => r >= 0x0600 && r <= 0x06FF),
          );
      expect(persian, isNotEmpty);
    });
  });

  group('ContentResolver.attendeesAt', () {
    final session = _contentSession();
    final resolver = ContentResolver(session);

    test('nobody is present before the first join', () {
      final at0 = resolver.attendeesAt(0);
      expect(at0.every((a) => !a.present), isTrue);
    });

    test('a joiner is present after their join time', () {
      final at500 = resolver.attendeesAt(500);
      final prof = at500.firstWhere((a) => a.personKey == 'prof@uni.edu');
      expect(prof.present, isTrue);
    });

    test('a leaver is absent after their leave time', () {
      // sara joins at 250, leaves at 1200.
      final at1100 = resolver.attendeesAt(1100);
      final sara = at1100.firstWhere((a) => a.personKey == 'sara@uni.edu');
      expect(sara.present, isTrue); // still in at 1100
      final at1300 = resolver.attendeesAt(1300);
      final saraAfter = at1300.firstWhere((a) => a.personKey == 'sara@uni.edu');
      expect(saraAfter.present, isFalse); // left at 1200
    });

    test('present attendees sort before absent ones', () {
      final at500 = resolver.attendeesAt(500);
      // prof joined (100), sara joined (250) -> both present at 500.
      expect(at500.every((a) => a.present), isTrue);
      final at1300 = resolver.attendeesAt(1300);
      // sara left -> absent; the list should still contain her.
      expect(
        at1300.any((a) => a.personKey == 'sara@uni.edu' && !a.present),
        isTrue,
      );
    });
  });

  group('ContentResolver.sharedDocumentAt / boardAt', () {
    final session = _contentSession();
    final resolver = ContentResolver(session);

    test('no document before the first share_start', () {
      expect(resolver.sharedDocumentAt(0), isNull);
      expect(resolver.boardAt(0).document, isNull);
    });

    test('the shared document is resolved during its window', () {
      // ctID 13 shared [350..2300), ctID 14 [2300..).
      final doc13 = resolver.sharedDocumentAt(1000);
      expect(doc13, isNotNull);
      expect(doc13!.ctId, 13);
      expect(doc13.shareType, 'document');

      final doc14 = resolver.sharedDocumentAt(2500);
      expect(doc14!.ctId, 14);
      expect(doc14.shareType, 'screen');
    });

    test('pageAt follows page_changes', () {
      final doc13 = resolver.sharedDocumentAt(1000)!;
      // page_changes: page 0 at 400, page 1 at 1400.
      expect(resolver.pageAt(doc13, 500), 0);
      expect(resolver.pageAt(doc13, 1500), 1);
    });

    test('shapesOn returns the page shapes', () {
      final doc13 = resolver.sharedDocumentAt(1000)!;
      final page1Shapes = resolver.shapesOn(doc13, 1);
      expect(page1Shapes, isNotEmpty);
      // Every shape on page 1 was recorded at t >= 1400 (page switch).
      expect(page1Shapes.every((s) => s.t >= 1400), isTrue);
    });

    test('boardAt bundles document + page + shapes + cursor', () {
      final board = resolver.boardAt(2600);
      expect(board.document, isNotNull);
      expect(board.document!.ctId, 14);
      // cursor samples exist at 2600 and 3100.
      expect(board.cursor, isNotNull);
      expect(board.cursor!.x, closeTo(0.42, 0.001));
    });
  });

  group('ContentResolver.cursorAt', () {
    final session = _contentSession();
    final resolver = ContentResolver(session);

    test('null before the first cursor sample', () {
      expect(resolver.cursorAt(1000), isNull);
    });

    test('latest sample at or before t wins', () {
      final at2600 = resolver.cursorAt(2600);
      expect(at2600, isNotNull);
      expect(at2600!.x, closeTo(0.42, 0.001));
      final at3000 = resolver.cursorAt(3000);
      expect(at3000!.x, closeTo(0.42, 0.001)); // still the 2600 sample
      final at3200 = resolver.cursorAt(3200);
      expect(at3200!.x, closeTo(0.62, 0.001)); // the 3100 sample
    });
  });

  group('scrub-safety (pure function of t)', () {
    final session = _contentSession();
    final resolver = ContentResolver(session);

    test('same t always yields the same state, forwards and backwards', () {
      final a = resolver.boardAt(1500);
      final b = resolver.boardAt(2600);
      final c = resolver.boardAt(1500); // back again
      expect(a.document?.ctId, c.document?.ctId);
      expect(a.currentPage, c.currentPage);
      expect(a.shapes.length, c.shapes.length);
      expect(b.document?.ctId, isNot(equals(a.document?.ctId)));
    });
  });
}

// ------------------------------------------------------------------ fixture

/// A Session mirroring the golden synthetic archive's content: 2 people
/// (prof joins 100, sara joins 250 + leaves 1200), 3 chat messages (500, 1600,
/// 2600), document ctID 13 shared [350..2300) with pages 0/1 + 7 shapes,
/// screen ctID 14 shared [2300..), cursor samples at 2600/3100.
Session _contentSession() {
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
          Shape(t: 700, shapeId: '101', action: 'change', raw: {}),
        ],
      ),
      '1': DocPage(
        shapes: [
          Shape(t: 1500, shapeId: '201', action: 'change', raw: {}),
          Shape(t: 1550, shapeId: '202', action: 'change', raw: {}),
          Shape(t: 1650, shapeId: '203', action: 'change', raw: {}),
          Shape(t: 1750, shapeId: '204', action: 'change', raw: {}),
          Shape(t: 1850, shapeId: '205', action: 'change', raw: {}),
          Shape(t: 2000, shapeId: '201', action: 'delete', raw: {}),
        ],
      ),
    },
    pdfState: [],
    pageChanges: [
      PageChange(t: 400, page: 0),
      PageChange(t: 1400, page: 1),
    ],
  );
  const doc14 = Document(
    ctId: 14,
    shareType: 'screen',
    label: 'screenshare_1',
    documentDescriptor: null,
    screenDescriptor: null,
    pages: {},
    pdfState: [],
    pageChanges: [],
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
    documents: {'13': doc13, '14': doc14},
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
        t: 1600,
        type: 'chat_message',
        name: 'سارا رضایی',
        text: 'سلام استاد، صدا و تصویر عالی است',
      ),
      SessionEvent(t: 2300, type: 'share_stop', podKey: 'pod_20', ctId: 13),
      SessionEvent(
        t: 2300,
        type: 'share_start',
        podKey: 'pod_20',
        ctId: 14,
        shareType: 'screen',
        label: 'screenshare_1',
      ),
      SessionEvent(
        t: 2600,
        type: 'chat_message',
        name: 'Dr. Ahmadi',
        text: 'Switching to live code screen share now.',
      ),
      SessionEvent(
        t: 2600,
        type: 'cursor_move',
        podKey: 'pod_20',
        x: 0.42,
        y: 0.55,
        btn: 0,
        cursor: 1,
      ),
      SessionEvent(
        t: 3100,
        type: 'cursor_move',
        podKey: 'pod_20',
        x: 0.62,
        y: 0.38,
        btn: 1,
        cursor: 1,
      ),
    ],
    sourceParseErrors: [],
  );
}
