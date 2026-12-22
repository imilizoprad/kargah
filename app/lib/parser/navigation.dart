/// Pure "navigation aids" over a [Session]: chapters (segmented timeline
/// markers), a searchable index (chat + shares + documents), and
/// resume-position persistence keys. These power the chapter timeline, the
/// searchable index, and the library/resume features (DESIGN.md §4).
///
/// Platform-free (no Flutter) except [ResumeStore] which uses
/// shared_preferences; the chapter/index logic is pure and unit-tested.
library;

import 'package:kargah/parser/session.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// A chapter marker on the session timeline: a named point in time derived
/// from the recording's structure (share switches, reconnects, major events).
class Chapter {
  /// Creates a chapter.
  const Chapter({
    required this.t,
    required this.title,
    required this.kind,
  });

  /// Session-clock ms where the chapter begins.
  final double t;

  /// Human title (may be Persian / RTL), e.g. the shared document's label.
  final String title;

  /// What kind of event this chapter marks.
  final ChapterKind kind;

  @override
  String toString() => 'Chapter(${t}ms, $kind, $title)';
}

/// The kind of event a [Chapter] marks.
enum ChapterKind {
  /// A content share started (whiteboard / document / screen).
  shareStart,

  /// A content share ended.
  shareStop,

  /// A presenter stream (audio/video) started or ended (reconnect boundary).
  streamBoundary,

  /// A participant joined or left.
  participant,
}

/// Derives the chapter markers for a session's segmented timeline.
///
/// Chapters are the meaningful "jump points" a viewer would scrub between:
/// every share switch (what was on screen changed), every stream boundary
/// (a presenter reconnect / camera on-off), at a capped density so a 2-hour
/// session with hundreds of joins doesn't produce an unreadable timeline.
///
/// Pure function of the session; time-ordered; deterministic.
List<Chapter> buildChapters(Session session, {int maxChapters = 60}) {
  final chapters = <Chapter>[];

  // Share switches: each share_start is a chapter titled by its label.
  for (final e in session.events) {
    if (e.type == 'share_start' && e.ctId != null) {
      chapters.add(
        Chapter(
          t: e.t,
          title: e.label ?? 'Shared content #${e.ctId}',
          kind: ChapterKind.shareStart,
        ),
      );
    }
  }

  // Stream boundaries: each stream add/remove is a reconnect/camera chapter.
  // (The Session doesn't carry raw stream lifecycle events, but share_stop +
  // participant events give structure. We use share_stop as a boundary too.)
  for (final e in session.events) {
    if (e.type == 'share_stop') {
      chapters.add(
        Chapter(
          t: e.t,
          title: 'Share ended',
          kind: ChapterKind.shareStop,
        ),
      );
    }
  }

  // Participant joins/leaves: included only if under the cap (they're noisy).
  final participantEvents = session.events
      .where(
        (e) => e.type == 'participant_join' || e.type == 'participant_leave',
      )
      .toList();
  if (chapters.length + participantEvents.length <= maxChapters) {
    for (final e in participantEvents) {
      chapters.add(
        Chapter(
          t: e.t,
          title: e.type == 'participant_join'
              ? '${e.name ?? e.personKey ?? 'Someone'} joined'
              : '${e.name ?? e.personKey ?? 'Someone'} left',
          kind: ChapterKind.participant,
        ),
      );
    }
  }

  chapters.sort((a, b) => a.t.compareTo(b.t));

  // Cap: if still over maxChapters, keep an even stride (always include the
  // first share_start and the last chapter).
  if (chapters.length > maxChapters) {
    final stride = chapters.length / maxChapters;
    final capped = <Chapter>[];
    for (var i = 0; i < maxChapters; i++) {
      capped.add(chapters[(i * stride).floor().clamp(0, chapters.length - 1)]);
    }
    // Ensure the final chapter is kept.
    if (capped.last != chapters.last) capped[capped.length - 1] = chapters.last;
    return capped;
  }
  return chapters;
}

/// A single hit in the searchable index.
class IndexHit {
  /// Creates an index hit.
  const IndexHit({
    required this.t,
    required this.kind,
    required this.label,
    required this.preview,
  });

  /// Session-clock ms of the hit (for "jump to").
  final double t;

  /// What kind of entry this is.
  final IndexKind kind;

  /// The matched field's heading (sender name, document label, ...).
  final String label;

  /// A short preview of the matched text.
  final String preview;

  @override
  String toString() => 'IndexHit(${t}ms, $kind, $label)';
}

/// The kind of a searchable-index entry.
enum IndexKind {
  /// A chat message.
  chat,

  /// A content share (document / whiteboard / screen).
  share,

  /// A document label (from the content catalog).
  document,

  /// A participant join/leave.
  participant,
}

/// Builds a searchable index over a session: chat messages, share events, and
/// document labels, each with its session timestamp for "jump to".
///
/// Pure function of the session. The index is a flat list; querying is a
/// simple case-insensitive substring match (good enough for a session's worth
/// of entries; a real inverted index is over-engineering for this scale.)
List<IndexHit> buildSearchIndex(Session session) {
  final hits = <IndexHit>[];
  for (final e in session.events) {
    switch (e.type) {
      case 'chat_message':
        hits.add(
          IndexHit(
            t: e.t,
            kind: IndexKind.chat,
            label: e.name ?? 'Message',
            preview: e.text ?? '',
          ),
        );
      case 'share_start':
        hits.add(
          IndexHit(
            t: e.t,
            kind: IndexKind.share,
            label: e.label ?? e.shareType ?? 'Shared content',
            preview: '${e.shareType ?? ''} by ${e.sharerName ?? 'presenter'}',
          ),
        );
      case 'participant_join':
      case 'participant_leave':
        hits.add(
          IndexHit(
            t: e.t,
            kind: IndexKind.participant,
            label: e.personKey ?? 'Participant',
            preview: e.type == 'participant_join' ? 'joined' : 'left',
          ),
        );
      default:
        break;
    }
  }
  // Document labels (from the documents table) as additional hits at t=0
  // (they don't have a single timestamp; anchor at session start).
  session.documents.forEach((ctId, doc) {
    final label = doc.label;
    if (label != null && label.isNotEmpty) {
      hits.add(
        IndexHit(
          t: 0,
          kind: IndexKind.document,
          label: label,
          preview: doc.shareType ?? 'document',
        ),
      );
    }
  });
  hits.sort((a, b) => a.t.compareTo(b.t));
  return hits;
}

/// Queries a [buildSearchIndex] result: case-insensitive substring match over
/// label + preview. Returns hits in time order. Pure.
List<IndexHit> queryIndex(List<IndexHit> index, String query) {
  final q = query.toLowerCase().trim();
  if (q.isEmpty) return const [];
  return index
      .where(
        (h) =>
            h.label.toLowerCase().contains(q) ||
            h.preview.toLowerCase().contains(q),
      )
      .toList();
}

/// Persists + restores the last watched position per archive, keyed by a stable
/// archive id (the file name). Backs the resume + library features.
///
/// Uses shared_preferences (the platform key-value store). The key scheme is
/// `kargah.resume.<archiveId>` -> position ms, plus a
/// `kargah.library` list of recently-opened archive ids (most recent first).
class ResumeStore {
  ResumeStore._();

  /// The singleton instance.
  static final ResumeStore instance = ResumeStore._();

  static const _resumePrefix = 'kargah.resume.';
  static const _libraryKey = 'kargah.library';
  static const _libraryMax = 50;

  /// The position (ms) last watched for [archiveId], or null.
  ///
  /// Synchronous best-effort read from the in-memory cache; returns null if
  /// preferences haven't been loaded yet (call [warmUp] at startup first).
  double? positionOf(String archiveId) {
    final v = _cached?.getInt('$_resumePrefix$archiveId');
    return v?.toDouble();
  }

  /// Warms the in-memory SharedPreferences cache (call once at startup so
  /// [positionOf] works synchronously for the resume banner).
  Future<void> warmUp() async {
    _cached = await SharedPreferences.getInstance();
  }

  static SharedPreferences? _cached;

  /// Records [positionMs] as the resume position for [archiveId] and adds the
  /// archive to the recent library (most-recent-first, capped).
  Future<void> savePosition(String archiveId, double positionMs) async {
    final p = await SharedPreferences.getInstance();
    _cached = p;
    await p.setInt('$_resumePrefix$archiveId', positionMs.round());
    final lib = List<String>.from(p.getStringList(_libraryKey) ?? const [])
      ..remove(archiveId)
      ..insert(0, archiveId);
    if (lib.length > _libraryMax) {
      lib.removeRange(_libraryMax, lib.length);
    }
    await p.setStringList(_libraryKey, lib);
  }

  /// The recently-opened archive ids (most recent first).
  List<String> library() =>
      List<String>.from(_cached?.getStringList(_libraryKey) ?? const []);

  /// Removes an archive from the library + its resume position.
  Future<void> removeFromLibrary(String archiveId) async {
    final p = await SharedPreferences.getInstance();
    _cached = p;
    final lib = List<String>.from(p.getStringList(_libraryKey) ?? const [])
      ..remove(archiveId);
    await p.setStringList(_libraryKey, lib);
    await p.remove('$_resumePrefix$archiveId');
  }
}
