/// Pure "state at time t" resolvers for the Kargah content panels (DESIGN.md
/// §4 Slice 4): chat transcript up to t, attendee presence at t, and the
/// whiteboard/PDF state (current document, page, shapes) at t.
///
/// Platform-free (no Flutter, no media) so every rule is unit-testable against
/// the golden Session, exactly like the room-stage resolver. The widgets in
/// lib/ui consume these and stay thin.
library;

import 'package:kargah/parser/session.dart';

/// One chat message resolved for display at a given session time.
class ChatLine {
  /// Creates a chat line.
  const ChatLine({
    required this.t,
    required this.name,
    required this.text,
  });

  /// Session-clock ms the message arrived.
  final double t;

  /// Sender display name (may be Persian / RTL).
  final String? name;

  /// Message text (may be Persian / RTL).
  final String? text;
}

/// One attendee's presence resolved at a given session time.
class AttendeeState {
  /// Creates an attendee state.
  const AttendeeState({
    required this.personKey,
    required this.fullName,
    required this.present,
  });

  /// Stable person key.
  final String personKey;

  /// Display name (may be Persian / RTL).
  final String? fullName;

  /// Whether the person is in the room at the resolved time.
  final bool present;
}

/// The whiteboard/PDF state of the room at a given session time.
class BoardState {
  /// Creates a board state.
  const BoardState({
    required this.document,
    required this.currentPage,
    required this.shapes,
    this.cursor,
  });

  /// The document (whiteboard / PDF / screen) currently being shared, or null
  /// when nothing is shared at this time.
  final Document? document;

  /// The page index visible at this time (from page_changes), or 0.
  final int currentPage;

  /// The shapes recorded on [currentPage] for [document], in time order
  /// (add/update; deletes already applied by the resolver's caller if needed —
  /// this list is the raw recorded shapes, the renderer applies last-wins).
  final List<Shape> shapes;

  /// The synthetic cursor position at this time (normalized 0-1), or null when
  /// no cursor sample exists at or before this time.
  final CursorPosition? cursor;
}

/// A synthetic-cursor sample (the presenter's mouse during a screen share; AC
/// records it separately from the video and composites at playback — FINDINGS).
class CursorPosition {
  /// Creates a cursor position.
  const CursorPosition({
    required this.t,
    required this.x,
    required this.y,
    required this.btn,
  });

  /// Session-clock ms of the sample.
  final double t;

  /// Normalized X (0-1) against the shared surface.
  final double x;

  /// Normalized Y (0-1) against the shared surface.
  final double y;

  /// Button state at the sample.
  final double btn;
}

/// Resolves content-panel state from an immutable Session at a given time.
///
/// All methods are pure functions of (session, t): scrubbing backwards and
/// forwards always yields the same state for the same t (the scrub-safe
/// precondition from the legacy player, ported).
class ContentResolver {
  /// Creates a resolver for [session].
  ContentResolver(this.session);

  /// The session being resolved.
  final Session session;

  /// Chat messages with t <= [tMs], in time order.
  List<ChatLine> chatUpTo(double tMs) {
    final lines = <ChatLine>[];
    for (final e in session.events) {
      if (e.type != 'chat_message') continue;
      if (e.t > tMs) break; // events are time-sorted
      lines.add(ChatLine(t: e.t, name: e.name, text: e.text));
    }
    return lines;
  }

  /// All chat messages (for search / export), in time order.
  List<ChatLine> allChat() => chatUpTo(double.infinity);

  /// Attendee presence at [tMs]: every known person, marked present iff a
  /// join event at or before tMs has not been cancelled by a later leave.
  ///
  /// People are grouped by email in the Session; presence is tracked per
  /// personKey via participant_join / participant_leave events.
  List<AttendeeState> attendeesAt(double tMs) {
    final joined = <String, double>{}; // key -> join time (latest <= t)
    final left = <String, double>{}; // key -> leave time (latest <= t)
    for (final e in session.events) {
      if (e.t > tMs) break;
      if (e.type == 'participant_join' && e.personKey != null) {
        joined[e.personKey!] = e.t;
      } else if (e.type == 'participant_leave' && e.personKey != null) {
        left[e.personKey!] = e.t;
      }
    }
    final result = <AttendeeState>[];
    session.people.forEach((key, person) {
      final joinT = joined[key];
      final leaveT = left[key];
      // Present iff joined at/before t AND (never left OR left after t).
      final present =
          joinT != null && joinT <= tMs && (leaveT == null || leaveT > tMs);
      result.add(
        AttendeeState(
          personKey: key,
          fullName: person.fullName,
          present: present,
        ),
      );
    });
    // Stable order: present first (by name), then absent.
    result.sort((a, b) {
      if (a.present != b.present) return a.present ? -1 : 1;
      final an = a.fullName ?? a.personKey;
      final bn = b.fullName ?? b.personKey;
      return an.compareTo(bn);
    });
    return result;
  }

  /// The document being shared at [tMs] (the share_start with the greatest
  /// t <= tMs whose share_stop, if any, is after tMs), or null.
  Document? sharedDocumentAt(double tMs) {
    Document? current;
    for (final e in session.events) {
      if (e.t > tMs) break;
      if (e.type == 'share_start' && e.ctId != null) {
        current = session.documents['${e.ctId}'];
      } else if (e.type == 'share_stop') {
        // A stop ends whatever was current; a later start re-establishes it.
        current = null;
      }
    }
    return current;
  }

  /// The page index of [doc] visible at [tMs] (latest page_change <= t).
  int pageAt(Document doc, double tMs) {
    var page = 0;
    for (final pc in doc.pageChanges) {
      if (pc.t <= tMs) {
        page = pc.page;
      } else {
        break;
      }
    }
    return page;
  }

  /// The shapes on [doc]'s [page], in time order.
  List<Shape> shapesOn(Document doc, int page) =>
      doc.pages['$page']?.shapes ?? const [];

  /// The latest synthetic-cursor sample at or before [tMs], or null.
  CursorPosition? cursorAt(double tMs) {
    CursorPosition? latest;
    for (final e in session.events) {
      if (e.type != 'cursor_move') continue;
      if (e.t > tMs) break;
      if (e.x == null || e.y == null) continue;
      latest = CursorPosition(t: e.t, x: e.x!, y: e.y!, btn: e.btn ?? 0);
    }
    return latest;
  }

  /// The full board state (document + page + shapes + cursor) at [tMs].
  BoardState boardAt(double tMs) {
    final doc = sharedDocumentAt(tMs);
    if (doc == null) {
      return BoardState(
        document: null,
        currentPage: 0,
        shapes: const [],
        cursor: cursorAt(tMs),
      );
    }
    final page = pageAt(doc, tMs);
    return BoardState(
      document: doc,
      currentPage: page,
      shapes: shapesOn(doc, page),
      cursor: cursorAt(tMs),
    );
  }
}
