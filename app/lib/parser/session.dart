/// The canonical event/state model of an Adobe Connect recording (DESIGN.md
/// §3 boundary 2, mirroring the legacy `render/scene_model.py` — a separation
/// that earned its keep: every presentation mode consumes this, none touch
/// raw AMF0/FLV).
///
/// A [Session] is **immutable** once built: people, pods, room geometry /
/// visibility, logical A/V tracks (segments mapped onto the session clock),
/// documents (pages / whiteboard shapes / PDF state), and one time-ordered
/// event list. The player and any future export mode read only this.
///
/// All Adobe-Connect-internal ids (ctID, pod id, stream file names) are
/// resolved here into something a renderer can use directly.
library;

/// One attendee (grouped by email — a re-joining user gets a new record id
/// but the same email, legacy FINDINGS #7).
class Person {
  /// Creates a person.
  const Person({required this.key, required this.fullName});

  /// Stable identity key (email, else fullName, else record id).
  final String key;

  /// Display name (may be Persian / RTL).
  final String? fullName;

  @override
  String toString() => 'Person($key, $fullName)';
}

/// A join/leave interval for one person.
class AttendanceInterval {
  /// Creates an interval.
  const AttendanceInterval({this.joinMs, this.leaveMs});

  /// Session-clock ms when they joined (null = present from start).
  final double? joinMs;

  /// Session-clock ms when they left (null = still present at end).
  final double? leaveMs;
}

/// A logical room pod (Share, Chat, webcam stage, attendee list, ...). Pod
/// continuity across reconnects is already resolved: one pod, many files.
class Pod {
  /// Creates a pod.
  const Pod({
    required this.podKey,
    required this.podId,
    required this.podName,
    required this.podType,
    required this.files,
  });

  /// Stable key, e.g. `pod_20`.
  final String podKey;

  /// Adobe Connect module/pod id as a string, e.g. `20`.
  final String? podId;

  /// Human name (may be Persian), e.g. `ارائه اسلاید (Slides)`.
  final String? podName;

  /// Pod type, e.g. `FtContent`, `FtChat`, `FtStage`, `FtPeopleList`.
  final String? podType;

  /// Archive stream files belonging to this pod, in order (reconnect
  /// segments), e.g. `[ftcontent1, ftcontent15]`.
  final List<String> files;
}

/// One geometry patch for a pod (from a layout snapshot or a podMoved /
/// podSized / podDepthChanged delta). Fields are nullable because each event
/// carries only some of them; a renderer applies patches in time order.
class GeometryPatch {
  /// Creates a geometry patch.
  const GeometryPatch({
    required this.t,
    this.x,
    this.y,
    this.w,
    this.h,
    this.depth,
  });

  /// Session-clock ms of the patch.
  final double t;

  /// X position in room units.
  final double? x;

  /// Y position in room units.
  final double? y;

  /// Width in room units.
  final double? w;

  /// Height in room units.
  final double? h;

  /// Stacking depth (z-order).
  final double? depth;

  @override
  String toString() => 'GeomPatch(t=$t, x=$x, y=$y, w=$w, h=$h, depth=$depth)';
}

/// A visibility window for a pod (when it was on screen).
class VisibilityWindow {
  /// Creates a visibility window.
  const VisibilityWindow({required this.startMs, this.endMs});

  /// Null = visible until the end of the session.
  final double startMs;

  /// Null = visible until the end of the session.
  final double? endMs;
}

/// The room's reference canvas + per-pod geometry/visibility over time.
class Room {
  /// Creates a room.
  const Room({
    required this.width,
    required this.height,
    required this.activeLayout,
    required this.geometry,
    required this.visibility,
  });

  /// Reference canvas width (legacy: 791 across every session seen).
  final double? width;

  /// Reference canvas height (legacy: 560).
  final double? height;

  /// The active layout name (legacy: always `L1` in observed sessions).
  final String activeLayout;

  /// podKey -> time-ordered geometry patches.
  final Map<String, List<GeometryPatch>> geometry;

  /// podKey -> visibility windows.
  final Map<String, List<VisibilityWindow>> visibility;
}

/// One archive file segment of a logical A/V track, mapped onto the session
/// clock. Reconnect blips are separate segments of the SAME track (a
/// presenter dropping/rejoining 11 times is one track with 11 segments —
/// legacy duplicate-track bug, regression-tested).
class TrackSegment {
  /// Creates a track segment.
  const TrackSegment({
    required this.streamFile,
    required this.startMs,
    required this.hasVideo,
    required this.hasAudio,
    this.endMs,
    this.videoCodecId,
    this.audioCodecId,
    this.sourceDurationSec,
  });

  /// Archive stream file base name, e.g. `cameraVoip_0_1`.
  final String streamFile;

  /// Session-clock ms when this segment starts.
  final double startMs;

  /// Session-clock ms when it ends (null = open-ended).
  final double? endMs;

  /// Video codec id (FLV), if any.
  final bool hasVideo;

  /// Audio codec id (FLV), if any.
  final bool hasAudio;

  /// FLV codec ids (4 = On2 VP6 video, 6 = Nellymoser audio, ...).
  final int? videoCodecId;

  /// Source FLV duration in seconds (from onMetaData), if known.
  final int? audioCodecId;

  /// The source FLV's own duration in seconds (from onMetaData), if known.
  final double? sourceDurationSec;

  @override
  String toString() =>
      'Seg($streamFile, [$startMs..$endMs], v=$hasVideo/$videoCodecId '
      'a=$hasAudio/$audioCodecId)';
}

/// A logical A/V track (one presenter camera, or one screen share), with
/// every reconnect merged into its [segments].
class Track {
  /// Creates a track.
  const Track({
    required this.id,
    required this.streamId,
    required this.publisherPersonId,
    required this.publisherName,
    required this.hasVideo,
    required this.hasAudio,
    required this.startMs,
    required this.segments,
    this.endMs,
  });

  /// Stable id, e.g. `track_cameraVoip_0`.
  final String id;

  /// The logical stream id, e.g. `cameraVoip_0` (no reconnect suffix).
  final String streamId;

  /// Publisher's user record id (if known).
  final double? publisherPersonId;

  /// Publisher display name (if known).
  final String? publisherName;

  /// Union of A/V presence across all segments.
  final bool hasVideo;

  /// Session-clock ms when this segment ends (null = open-ended).
  final bool hasAudio;

  /// Whether this segment carries video.
  final double startMs;

  /// Whether this segment carries audio.
  final double? endMs;

  /// Time-ordered segments, each pointing at one archive file + window.
  final List<TrackSegment> segments;
}

/// The three track buckets a player cares about.
class Tracks {
  /// Creates the track buckets.
  const Tracks({
    required this.audio,
    required this.video,
    required this.screenShare,
  });

  /// Presenter mic/camera tracks (audio, sometimes + video).
  final List<Track> audio;

  /// Tracks that carry video but are not screen shares.
  final List<Track> video;

  /// Screen-share tracks (VP6 video).
  final List<Track> screenShare;
}

/// One whiteboard / annotation vector shape on a document page.
class Shape {
  /// Creates a shape.
  const Shape({
    required this.t,
    required this.shapeId,
    required this.action,
    required this.raw,
  });

  /// Session-clock ms the shape was added/changed/deleted.
  final double t;

  /// Board shape id (normalized to an integer key by the annotation layer).
  final String shapeId;

  /// `change` (add/update) or `delete`.
  final String action;

  /// The raw AMF0 shape object (type, x, y, width, height, strokeCol,
  /// strokeWeight, fillCol, alpha, pts, htmlText, ...). Kept raw here; the
  /// annotation renderer interprets it with the legacy draw math.
  final Map<String, Object?> raw;
}

/// A page of a document (whiteboard page or PDF page) with its shapes.
class DocPage {
  /// Creates a page.
  const DocPage({required this.shapes});

  /// Shapes recorded on this page, in time order.
  final List<Shape> shapes;
}

/// One PDF viewer navigation state change (page/zoom/pan memento).
class PdfStateChange {
  /// Creates a PDF state change.
  const PdfStateChange({required this.t, required this.memento});

  /// Whiteboard/PDF canvas native width.
  final double t;

  /// Parsed memento (tPgNum/bPgNum/zmR/... -> values).
  final Map<String, Object?> memento;
}

/// A page-change marker (which page was on screen when).
class PageChange {
  /// Creates a page change.
  const PageChange({required this.t, required this.page});

  /// PDF viewer navigation changes (empty for non-PDF documents).
  final double t;

  /// Time-ordered page changes (which page was visible when).
  final int page;
}

/// One document that was actually shown (whiteboard, shared PDF, or screen
/// share), with its pages/shapes/PDF-state attached.
class Document {
  /// Creates a document.
  const Document({
    required this.ctId,
    required this.shareType,
    required this.label,
    required this.documentDescriptor,
    required this.screenDescriptor,
    required this.pages,
    required this.pdfState,
    required this.pageChanges,
    this.nativeWidth,
    this.nativeHeight,
  });

  /// The content-object id (ctID).
  final int ctId;

  /// `wb` (whiteboard), `document` (PDF/PPTX), or `screen`.
  final String? shareType;

  /// Human label (file name for documents, `Whiteboard N`, stream id ...).
  final String? label;

  /// Raw documentDescriptor from the content catalog (downloadUrl etc.).
  final Map<String, Object?>? documentDescriptor;

  /// Raw screenDescriptor (streamID, pubUserID) for screen shares.
  final Map<String, Object?>? screenDescriptor;

  /// Whiteboard/PDF canvas native width shapes are normalized against.
  final double? nativeWidth;

  /// Session-clock ms when this event occurs.
  final double? nativeHeight;

  /// page index (as string) -> shapes.
  final Map<String, DocPage> pages;

  /// PDF viewer navigation changes (empty for non-PDF documents).
  final List<PdfStateChange> pdfState;

  /// Time-ordered page changes (which page was visible when).
  final List<PageChange> pageChanges;
}

/// One time-ordered event on the session clock. The player advances through
/// these to rebuild room state at any timestamp (scrub-safe, non-monotonic).
class SessionEvent {
  /// Creates an event.
  const SessionEvent({
    required this.t,
    required this.type,
    this.personKey,
    this.name,
    this.text,
    this.podKey,
    this.ctId,
    this.shareType,
    this.label,
    this.sharerPersonId,
    this.sharerName,
    this.x,
    this.y,
    this.btn,
    this.cursor,
    this.depth,
    this.value,
    this.data,
  });

  /// Session-clock ms.
  final double t;

  /// Event kind: `participant_join`, `participant_leave`, `chat_message`,
  /// `share_start`, `share_stop`, `cursor_move`, `pod_*`.
  final String type;

  // participant_join / leave
  /// Attendee key (participant_join / participant_leave).
  final String? personKey;

  // chat_message
  /// Sender display name (chat_message).
  final String? name;

  /// Message text (chat_message).
  final String? text;

  // share_start / share_stop / cursor_move / pod_*
  /// Pod key (share / cursor / pod events).
  final String? podKey;

  /// Content-object id (share_start / share_stop).
  final int? ctId;

  /// Share type: wb / document / screen (share_start).
  final String? shareType;

  /// Human label (share_start).
  final String? label;

  /// Sharer's user record id (share_start).
  final double? sharerPersonId;

  /// Sharer display name (share_start).
  final String? sharerName;

  // cursor_move (normalized 0-1 against the shared screen)
  /// Cursor X, normalized 0-1 (cursor_move).
  final double? x;

  /// Cursor Y, normalized 0-1 (cursor_move).
  final double? y;

  /// Cursor button state (cursor_move).
  final double? btn;

  /// Cursor kind (cursor_move).
  final double? cursor;

  // pod geometry / rename events
  /// Stacking depth (pod depth events).
  final double? depth;

  /// New name/value (pod rename events).
  final String? value;

  /// Raw payload for events that don't fit the typed fields above.
  final Object? data;

  @override
  String toString() =>
      'Event(t=$t, $type${podKey == null ? '' : ' pod=$podKey'})';
}

/// The complete, immutable session model (built by the scene builder).
class Session {
  /// Creates a session.
  const Session({
    required this.schemaVersion,
    required this.durationSec,
    required this.people,
    required this.pods,
    required this.room,
    required this.tracks,
    required this.documents,
    required this.events,
    required this.sourceParseErrors,
  });

  /// Model schema version (bump on breaking changes).
  final String schemaVersion;

  /// Total session duration in seconds (from onMetaData, max over streams).
  final double durationSec;

  /// key -> person.
  final Map<String, Person> people;

  /// podKey -> pod (plus the special `_unresolved_streams` key).
  final Map<String, Pod> pods;

  /// The room (canvas + geometry + visibility).
  final Room room;

  /// The A/V track buckets.
  final Tracks tracks;

  /// ctID (as string) -> document.
  final Map<String, Document> documents;

  /// All events, sorted by time.
  final List<SessionEvent> events;

  /// Parse errors carried over from the archive layer (degrade, don't crash).
  final List<String> sourceParseErrors;

  @override
  String toString() =>
      'Session(${durationSec}s, ${people.length} people, ${pods.length} pods, '
      '${events.length} events, ${documents.length} documents)';
}
