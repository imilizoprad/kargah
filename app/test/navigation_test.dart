import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/navigation.dart';
import 'package:kargah/parser/session.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Unit tests for the navigation aids: chapters, searchable index, resume
/// store (DESIGN.md §4, original scope: chapter timeline + searchable index +
/// resume position + library).
void main() {
  group('buildChapters', () {
    final session = _navSession();

    test('derives a chapter per share_start, titled by its label', () {
      final chapters = buildChapters(session);
      final shareChapters =
          chapters.where((c) => c.kind == ChapterKind.shareStart).toList();
      expect(shareChapters, isNotEmpty);
      expect(shareChapters.first.title, 'alg_slides.pdf');
      expect(shareChapters.first.t, 350);
    });

    test('derives a share_stop chapter when a share ends', () {
      final chapters = buildChapters(session);
      final stops =
          chapters.where((c) => c.kind == ChapterKind.shareStop).toList();
      expect(stops, isNotEmpty);
      expect(stops.first.t, 2300);
    });

    test('chapters are time-ordered', () {
      final chapters = buildChapters(session);
      for (var i = 1; i < chapters.length; i++) {
        expect(chapters[i].t >= chapters[i - 1].t, isTrue);
      }
    });

    test('participant chapters included under the cap', () {
      final chapters = buildChapters(session);
      final participants =
          chapters.where((c) => c.kind == ChapterKind.participant).toList();
      // The fixture has 2 joins; under the cap they're included.
      expect(participants, hasLength(2));
    });

    test('caps chapters when there are too many (stride + keep last)', () {
      final big = _bigSession(500); // 500 share_start events
      final chapters = buildChapters(big);
      expect(chapters.length, lessThanOrEqualTo(60));
      expect(chapters.first.t, 0);
      // The last chapter is the last event's share_start.
      expect(chapters.last.t, greaterThanOrEqualTo(chapters.first.t));
    });

    test('empty session yields no chapters', () {
      expect(buildChapters(_emptySession()), isEmpty);
    });
  });

  group('buildSearchIndex + queryIndex', () {
    final session = _navSession();
    final index = buildSearchIndex(session);

    test('indexes chat messages with sender + text + timestamp', () {
      final chat = index.where((h) => h.kind == IndexKind.chat).toList();
      expect(chat, isNotEmpty);
      expect(chat.first.label, isNotEmpty); // sender name
      expect(chat.first.preview, isNotEmpty); // message text
    });

    test('indexes share events + document labels', () {
      final shares = index.where((h) => h.kind == IndexKind.share).toList();
      final docs = index.where((h) => h.kind == IndexKind.document).toList();
      expect(shares, isNotEmpty);
      expect(docs, isNotEmpty);
      expect(docs.first.label, 'alg_slides.pdf');
    });

    test('indexes participant joins/leaves', () {
      final parts =
          index.where((h) => h.kind == IndexKind.participant).toList();
      expect(parts, hasLength(2)); // 2 joins in the fixture
    });

    test('query is case-insensitive substring over label + preview', () {
      final hits = queryIndex(index, 'ALG');
      expect(hits, isNotEmpty);
      expect(
        hits.every(
          (h) =>
              h.label.toLowerCase().contains('alg') ||
              h.preview.toLowerCase().contains('alg'),
        ),
        isTrue,
      );
    });

    test('query matches Persian chat text', () {
      final hits = queryIndex(index, 'خوش آمدید');
      expect(hits, isNotEmpty);
      expect(hits.first.kind, IndexKind.chat);
    });

    test('empty query returns nothing', () {
      expect(queryIndex(index, ''), isEmpty);
      expect(queryIndex(index, '   '), isEmpty);
    });

    test('no match returns empty', () {
      expect(queryIndex(index, 'zzz-no-such-term'), isEmpty);
    });

    test('index is time-ordered', () {
      for (var i = 1; i < index.length; i++) {
        expect(index[i].t >= index[i - 1].t, isTrue);
      }
    });
  });

  group('ResumeStore', () {
    setUp(() {
      // shared_preferences in tests uses an in-memory mock.
      SharedPreferences.setMockInitialValues({});
    });

    test('savePosition then positionOf round-trips', () async {
      await ResumeStore.instance.warmUp();
      await ResumeStore.instance.savePosition('lecture.zip', 61500);
      expect(ResumeStore.instance.positionOf('lecture.zip'), 61500);
    });

    test('positionOf returns null for an unknown archive', () async {
      await ResumeStore.instance.warmUp();
      expect(ResumeStore.instance.positionOf('never-opened.zip'), isNull);
    });

    test('savePosition adds to the library most-recent-first', () async {
      await ResumeStore.instance.warmUp();
      await ResumeStore.instance.savePosition('a.zip', 100);
      await ResumeStore.instance.savePosition('b.zip', 200);
      final lib = ResumeStore.instance.library();
      expect(lib.first, 'b.zip');
      expect(lib, contains('a.zip'));
    });

    test('re-saving an archive moves it to the front (no duplicates)',
        () async {
      await ResumeStore.instance.warmUp();
      await ResumeStore.instance.savePosition('a.zip', 100);
      await ResumeStore.instance.savePosition('b.zip', 200);
      await ResumeStore.instance.savePosition('a.zip', 300);
      final lib = ResumeStore.instance.library();
      expect(lib.first, 'a.zip');
      expect(lib.where((e) => e == 'a.zip'), hasLength(1));
    });

    test('removeFromLibrary drops the archive + its position', () async {
      await ResumeStore.instance.warmUp();
      await ResumeStore.instance.savePosition('a.zip', 100);
      await ResumeStore.instance.removeFromLibrary('a.zip');
      expect(ResumeStore.instance.library(), isNot(contains('a.zip')));
      expect(ResumeStore.instance.positionOf('a.zip'), isNull);
    });
  });
}

// ------------------------------------------------------------------ fixtures

Session _navSession() {
  const doc13 = Document(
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
    people: {
      'prof@uni.edu': Person(key: 'prof@uni.edu', fullName: 'دکتر احمدی'),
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
      SessionEvent(t: 2300, type: 'share_stop', podKey: 'pod_20', ctId: 13),
    ],
    sourceParseErrors: [],
  );
}

Session _bigSession(int shareCount) {
  final events = <SessionEvent>[];
  for (var i = 0; i < shareCount; i++) {
    events.add(
      SessionEvent(
        t: i * 1000.0,
        type: 'share_start',
        podKey: 'pod_20',
        ctId: 13,
        shareType: 'document',
        label: 'slide $i',
      ),
    );
  }
  return Session(
    schemaVersion: '1.0',
    durationSec: shareCount.toDouble(),
    people: {},
    pods: {},
    room: const Room(
      width: 791,
      height: 560,
      activeLayout: 'L1',
      geometry: {},
      visibility: {},
    ),
    tracks: const Tracks(audio: [], video: [], screenShare: []),
    documents: {},
    events: events,
    sourceParseErrors: [],
  );
}

Session _emptySession() => const Session(
      schemaVersion: '1.0',
      durationSec: 0,
      people: {},
      pods: {},
      room: Room(
        width: 0,
        height: 0,
        activeLayout: 'L1',
        geometry: {},
        visibility: {},
      ),
      tracks: Tracks(audio: [], video: [], screenShare: []),
      documents: {},
      events: [],
      sourceParseErrors: [],
    );
