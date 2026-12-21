/// Scene builder: decoded archive messages -> the immutable [Session] model.
///
/// This is the Dart counterpart of the legacy `render/scene_model.py` +
/// `lib/parse_connect_archive.py` classifier, rewritten from the format spec
/// in `docs/FINDINGS.md` (not copied structurally — DECISIONS D3). It folds
/// every stream's AMF0 script messages into people, pods, room geometry,
/// logical A/V tracks, documents, and one time-ordered event list, with all
/// Adobe-Connect-internal ids resolved.
///
/// Verified byte-for-byte against the reference Python `timeline.json` /
/// `scene.json` on the golden archives (test/scene_golden_test.dart).
library;

import 'package:kargah/parser/amf0.dart';
import 'package:kargah/parser/session.dart';

/// `__registerSo__` shared-object naming: `presenters/all/<podId>_X` or
/// `public/all/<podId>_X` — the pod id is baked into the stream's own data
/// (legacy FINDINGS #8, the primary pod-continuity signal).
final RegExp _soNamePodId = RegExp(r'^(?:presenters|public)/all/(\d+)_');

/// `set_WB_So_<pageIndex>` — one shared object per whiteboard page.
final RegExp _setWbSo = RegExp(r'^set_WB_So_(\d+)$');

/// Builds a [Session] from an opened archive.
///
/// [messages] maps stream base name -> its decoded script messages. Never
/// throws on malformed data: problems are collected and the best-effort
/// session is still returned (product requirement: degrade, don't crash).
Session buildSession(Map<String, List<ScriptMessage>> messages) {
  final ctx = _BuildContext();
  for (final entry in messages.entries) {
    ctx.classifyStream(entry.key, entry.value);
  }
  return ctx.finalize();
}

class _BuildContext {
  final Map<Object?, Map<String, Object?>> usersRaw = {};
  final Map<Object?, _OpenSession> openSessions = {};
  final List<_Attendance> attendance = [];
  final List<_ChatMsg> chat = [];
  final List<_StreamEvent> streams = [];
  final Map<String, List<_ContentShareEvent>> contentShareEvents = {};
  final Map<String, List<_ShareSwitch>> shareSwitches = {};
  final Map<int, Map<String, Object?>> contentCatalog = {};
  final Map<String, List<_WbStateChange>> whiteboardState = {};
  final List<_WbShape> whiteboardShapes = [];
  final List<_PdfState> pdfState = [];
  final List<_CursorSample> screenCursor = [];
  final List<_PodLayoutEvent> podLayoutEvents = [];
  final Map<String, List<String>> moduleFilenames = {};
  final Map<String, Map<String, String?>> podInfo = {};
  final Map<String, String> streamPodId = {};
  final Map<String, _AvStream> avStreams = {};
  final Map<String, Map<String, List<_GeomSnapshot>>> layoutGeometry = {};
  Map<String, Object?> roomInfo = {};
  final Set<String> seenIds = {};
  final Map<String, double?> currentSharer = {};
  final List<String> parseErrors = [];

  double durationSec = 0;

  // ---------------------------------------------------------------- classify

  void classifyStream(String streamName, List<ScriptMessage> messages) {
    for (final (timeMs, method, args) in messages) {
      try {
        _classifyOne(streamName, timeMs, method, args);
      } on Object catch (e) {
        parseErrors.add('$streamName@$timeMs: $e');
      }
    }
  }

  void _classifyOne(
    String streamName,
    int timeMs,
    Object? method,
    List<Object?> args,
  ) {
    if (method == 'onMetaData' && args.isNotEmpty) {
      _handleMetaData(streamName, args.first);
      return;
    }
    if (method != 'playEvent' || args.isEmpty) return;

    final arg0 = args[0];
    if (arg0 is String && (arg0 == '__start__' || arg0 == '__stop__')) return;

    // transcriptstream chat bubble: {iconType:'chat', label, name, time}
    if (arg0 is Map<String, Object?> && arg0['iconType'] == 'chat') {
      chat.add(
        _ChatMsg(
          timeMs: _asDouble(arg0['time']) ?? timeMs.toDouble(),
          name: arg0['name'] as String?,
          text: arg0['label'] as String?,
        ),
      );
      return;
    }

    final evName = arg0 is Map<String, Object?> ? arg0['name'] : null;
    final evId = arg0 is Map<String, Object?> ? arg0['id'] : null;
    final evTime =
        (arg0 is Map<String, Object?> ? _asDouble(arg0['time']) : null) ??
            timeMs.toDouble();

    // Dedupe by (stream, name, id) — the archive re-broadcasts on reconnect.
    if (evId != null) {
      final key = '$streamName|$evName|$evId';
      if (seenIds.contains(key)) return;
      seenIds.add(key);
    }

    final arg1 = args.length > 1 ? args[1] : null;
    final arg2 = args.length > 2 ? args[2] : null;

    // __registerSo__ -> pod id baked into the stream's own data.
    if (arg1 == '__registerSo__' &&
        arg2 is List &&
        !streamPodId.containsKey(streamName)) {
      for (final so in arg2) {
        if (so is Map<String, Object?>) {
          final m = _soNamePodId.firstMatch('${so['soName']}');
          if (m != null) {
            streamPodId[streamName] = m.group(1)!;
            break;
          }
        }
      }
    }

    if (evName == 'podCreated' ||
        evName == 'podAdded' ||
        evName == 'podRemoved') {
      _handlePodLifecycle(evName, evTime, arg1, arg2);
      return;
    }
    if (evName == 'userCreated' && arg1 is Map<String, Object?>) {
      _handleUserCreated(evTime, arg1);
      return;
    }
    if (evName == 'userDeleted') {
      _handleUserDeleted(evTime, arg1);
      return;
    }
    if (evName == 'StreamManagerId_Mainstream' && arg2 is List) {
      _handleStreamManager(arg1, evTime, arg2);
      return;
    }
    if (evName == 'ContentManagerId_Mainstream' &&
        arg1 == 'setContentSo' &&
        arg2 is List) {
      _handleContentCatalog(evTime, arg2);
      return;
    }

    final isContentPod = streamName.startsWith('ftcontent');
    if (isContentPod &&
        (arg1 == 'setContentSo' ||
            arg1 == 'setPointerSo' ||
            arg1 == 'setControlsSo') &&
        arg2 is List) {
      _handleContentShare(streamName, evTime, arg1! as String, arg2);
      return;
    }
    if (isContentPod && arg1 == 'setWBSo' && arg2 is List) {
      whiteboardState.putIfAbsent(streamName, () => []).add(
            _WbStateChange(evTime, arg2.cast<Map<String, Object?>>()),
          );
      return;
    }
    final wbMatch = arg1 is String ? _setWbSo.firstMatch(arg1) : null;
    if (isContentPod && wbMatch != null && arg2 is List) {
      final page = int.parse(wbMatch.group(1)!);
      for (final ch in arg2) {
        if (ch is Map<String, Object?>) {
          whiteboardShapes.add(
            _WbShape(
              timeMs: evTime,
              stream: streamName,
              page: page,
              shapeId: '${ch['name']}',
              action: '${ch['code']}',
              shape: ch['newValue'] is Map<String, Object?>
                  ? ch['newValue']! as Map<String, Object?>
                  : null,
            ),
          );
        }
      }
      return;
    }
    if (isContentPod && arg1 == 'setPdfContentSo' && arg2 is List) {
      _handlePdfState(streamName, evTime, arg2);
      return;
    }
    if (isContentPod &&
        arg1 == 'handleRecordingCursorDataMessage' &&
        arg2 is Map<String, Object?>) {
      screenCursor.add(
        _CursorSample(
          timeMs: evTime,
          stream: streamName,
          x: _asDouble(arg2['x']),
          y: _asDouble(arg2['y']),
          btn: _asDouble(arg2['btn']),
          cursor: _asDouble(arg2['cursor']),
        ),
      );
      return;
    }
    if (streamName.startsWith('ftchat') &&
        arg2 is List &&
        arg1 != null &&
        '$arg1'.startsWith('setHistory')) {
      for (final m in arg2) {
        if (m is Map<String, Object?> && m.containsKey('text')) {
          // Scrollback history: timed by the message's own epoch `when` is
          // not on the session clock, so these are surfaced separately and
          // NOT merged into the live chat timeline (legacy keeps them in
          // chat_history_full). For the Session event list we only use the
          // transcriptstream live chat above.
        }
      }
      return;
    }

    if (evName == 'podMoved' ||
        evName == 'podSized' ||
        evName == 'podDepthChanged' ||
        evName == 'backgroundChanged' ||
        evName == 'podRenamed' ||
        evName == 'podTitleSuffixChanged') {
      _handlePodGeometryEvent(evName, evTime, args);
      return;
    }
    if (evName == 'layoutManagerSerialized' && arg1 is Map<String, Object?>) {
      _handleLayoutManager(arg1);
      return;
    }
    if (evName == 'podManagerSerialized' && arg1 is Map<String, Object?>) {
      _handlePodManager(arg1);
      return;
    }
    if (evName == 'userManagerSerialized' && arg1 is Map<String, Object?>) {
      _handleUserManager(arg1);
      return;
    }
    if (evName == 'roomManagerSerialized' && arg1 is Map<String, Object?>) {
      _handleRoomManager(arg1);
      return;
    }
  }

  // ------------------------------------------------------------ individual

  void _handleMetaData(String streamName, Object? meta0) {
    double? dur;
    int? vcodec;
    int? acodec;
    if (meta0 is Map<String, Object?>) {
      dur = _asDouble(meta0['duration']);
      vcodec = _asInt(meta0['videocodecid']);
      acodec = _asInt(meta0['audiocodecid']);
    } else if (meta0 is List && meta0.isNotEmpty) {
      dur = _asDouble(meta0[0]);
      vcodec = meta0.length > 1 ? _asInt(meta0[1]) : null;
      acodec = meta0.length > 2 ? _asInt(meta0[2]) : null;
    }
    if (dur != null && dur > durationSec) durationSec = dur;
    avStreams[streamName] = _AvStream(
      durationSec: dur,
      videocodecid: vcodec,
      audiocodecid: acodec,
    );
  }

  void _handlePodLifecycle(
    Object? evName,
    double evTime,
    Object? arg1,
    Object? arg2,
  ) {
    final podId = evName == 'podCreated' ? arg1 : arg2;
    podLayoutEvents.add(
      _PodLayoutEvent(
        timeMs: evTime,
        event: '$evName',
        podId: podId is num ? '${podId.toInt()}' : null,
        data: arg2,
      ),
    );
    if (evName == 'podCreated' && arg1 is num && arg2 is Map<String, Object?>) {
      final pid = '${arg1.toInt()}';
      podInfo[pid] = {
        'name': arg2['name'] as String?,
        'type': arg2['type'] as String?,
      };
    }
  }

  void _handleUserCreated(double evTime, Map<String, Object?> rec) {
    final recId = rec['id'];
    usersRaw[recId] = rec;
    openSessions[recId] = _OpenSession(
      recordId: recId,
      email: rec['email'] as String?,
      fullName: rec['fullName'] as String?,
      role: rec['role'] as String?,
      joinMs: evTime,
    );
  }

  void _handleUserDeleted(double evTime, Object? arg1) {
    final sess = openSessions.remove(arg1);
    final rec = usersRaw[arg1] ?? const {};
    attendance.add(
      _Attendance(
        recordId: arg1,
        email: rec['email'] as String?,
        fullName: rec['fullName'] as String?,
        joinMs: sess?.joinMs,
        leaveMs: evTime,
      ),
    );
  }

  void _handleStreamManager(Object? arg1, double evTime, List<Object?> arg2) {
    final event = '$arg1';
    for (final s in arg2) {
      if (s is! Map<String, Object?>) continue;
      streams.add(
        _StreamEvent(
          timeMs: evTime,
          event: event,
          streamId: s['streamId'],
          streamName: s['streamName'] is String
              ? (s['streamName']! as String).replaceFirst('/', '')
              : null,
          streamType: s['streamType'] as String?,
          publisherRecordId: _asDouble(s['streamPublisherID']),
          startTimeMs: _asDouble(s['startTime']),
        ),
      );
    }
  }

  void _handleContentCatalog(double evTime, List<Object?> arg2) {
    for (final ch in arg2) {
      if (ch is! Map<String, Object?>) continue;
      final ctid = _asInt(ch['name']);
      if (ctid == null) continue;
      if (ch['code'] == 'delete') {
        contentCatalog.putIfAbsent(ctid, () => {})['removed_ms'] = evTime;
        continue;
      }
      final nv = ch['newValue'];
      if (nv is! Map<String, Object?>) continue;
      final entry = contentCatalog.putIfAbsent(ctid, () => {})
        ..putIfAbsent('registered_ms', () => evTime);
      entry['ctID'] = ctid;
      if (nv['shareType'] != null) entry['shareType'] = nv['shareType'];
      if (nv['whiteboardDescriptor'] is Map<String, Object?>) {
        entry['label'] =
            (nv['whiteboardDescriptor']! as Map<String, Object?>)['theName'];
      }
      if (nv['documentDescriptor'] is Map<String, Object?>) {
        final dd = nv['documentDescriptor']! as Map<String, Object?>;
        final existing = entry['documentDescriptor'] is Map<String, Object?>
            ? entry['documentDescriptor']! as Map<String, Object?>
            : <String, Object?>{};
        entry['documentDescriptor'] = {...existing, ...dd};
        final url = dd['downloadUrl'];
        if (url is String) {
          final m = RegExp('name=([^&]+)').firstMatch(url);
          if (m != null) entry['label'] = m.group(1);
        }
      }
      if (nv['screenDescriptor'] is Map<String, Object?>) {
        final sd = nv['screenDescriptor']! as Map<String, Object?>;
        final existing = entry['screenDescriptor'] is Map<String, Object?>
            ? entry['screenDescriptor']! as Map<String, Object?>
            : <String, Object?>{};
        entry['screenDescriptor'] = {...existing, ...sd};
        entry['label'] = sd['streamID'] ?? entry['label'];
        if (sd['pubUserID'] != null) entry['sharerUserId'] = sd['pubUserID'];
      }
    }
  }

  void _handleContentShare(
    String streamName,
    double evTime,
    String so,
    List<Object?> arg2,
  ) {
    contentShareEvents.putIfAbsent(streamName, () => []).add(
          _ContentShareEvent(evTime, so, arg2.cast<Map<String, Object?>>()),
        );
    if (so != 'setContentSo') return;
    // Two passes so order within arg2 doesn't matter (legacy): sharerID
    // first into a per-stream tracker, then ctID switches.
    for (final ch in arg2) {
      if (ch is Map<String, Object?> && ch['name'] == 'sharerID') {
        currentSharer[streamName] =
            ch['code'] == 'delete' ? null : _asDouble(ch['newValue']);
      }
    }
    for (final ch in arg2) {
      if (ch is Map<String, Object?> && ch['name'] == 'ctID') {
        shareSwitches.putIfAbsent(streamName, () => []).add(
              _ShareSwitch(
                timeMs: evTime,
                ctId: _asInt(ch['newValue']),
                sharerUserId: currentSharer[streamName],
              ),
            );
      }
    }
  }

  void _handlePdfState(String streamName, double evTime, List<Object?> arg2) {
    final memento = <String, Object?>{};
    Object? uId;
    for (final ch in arg2) {
      if (ch is! Map<String, Object?>) continue;
      if (ch['name'] == 'memento') {
        memento.addAll(_parsePdfMemento('${ch['newValue']}'));
      } else if (ch['name'] == 'uID') {
        uId = ch['newValue'];
      }
    }
    pdfState.add(_PdfState(evTime, streamName, memento, uId));
  }

  void _handlePodGeometryEvent(
    Object? evName,
    double evTime,
    List<Object?> args,
  ) {
    final rest = args.skip(1).toList();
    final ev = _PodLayoutEvent(
      timeMs: evTime,
      event: '$evName',
      data: rest.isEmpty ? null : rest[0],
    );
    if (evName == 'podMoved' && rest.length >= 4) {
      ev
        ..layout = '${rest[0]}'
        ..podId = '${rest[1]}'
        ..x = _asDouble(rest[2])
        ..y = _asDouble(rest[3]);
      if (rest.length >= 5) ev.depth = _asDouble(rest[4]);
    } else if (evName == 'podSized' && rest.length >= 4) {
      ev
        ..layout = '${rest[0]}'
        ..podId = '${rest[1]}'
        ..w = _asDouble(rest[2])
        ..h = _asDouble(rest[3]);
      if (rest.length >= 5) ev.depth = _asDouble(rest[4]);
    } else if (evName == 'podDepthChanged' && rest.length >= 3) {
      ev
        ..layout = '${rest[0]}'
        ..podId = '${rest[1]}'
        ..depth = _asDouble(rest[2]);
    } else if ((evName == 'podRenamed' || evName == 'podTitleSuffixChanged') &&
        rest.length >= 2) {
      ev
        ..podId = '${rest[0]}'
        ..value = '${rest[1]}';
    }
    podLayoutEvents.add(ev);
  }

  void _handleLayoutManager(Map<String, Object?> arg1) {
    final layouts = arg1['layouts'];
    if (layouts is! Map) return;
    layouts.forEach((lname, layout) {
      if (layout is! Map<String, Object?>) return;
      final modules = layout['modules'];
      if (modules is! Map) return;
      modules.forEach((modid, mod) {
        if (mod is! Map<String, Object?>) return;
        final indexInfo = mod['indexInfo'];
        if (indexInfo is! Map<String, Object?>) return;
        final fn = indexInfo['fileName'];
        if (fn is String && fn.isNotEmpty) {
          final hist = moduleFilenames.putIfAbsent('$modid', () => []);
          if (hist.isEmpty || hist.last != fn) hist.add(fn);
        }
        final lay = layoutGeometry.putIfAbsent('$lname', () => {});
        lay.putIfAbsent('$modid', () => []).add(
              _GeomSnapshot(
                timeMs: _lastLayoutTime ?? 0,
                x: _asDouble(mod['x']),
                y: _asDouble(mod['y']),
                w: _asDouble(mod['w']),
                h: _asDouble(mod['h']),
                depth: _asDouble(mod['depth']),
                type: indexInfo['type'] as String?,
              ),
            );
      });
    });
  }

  double? _lastLayoutTime;

  void _handlePodManager(Map<String, Object?> arg1) {
    final pods = arg1['pods'];
    if (pods is! Map) return;
    pods.forEach((pid, p) {
      if (p is! Map<String, Object?>) return;
      podInfo['$pid'] = {
        'name': p['name'] as String?,
        'type': p['type'] as String?,
      };
    });
  }

  void _handleUserManager(Map<String, Object?> arg1) {
    final users = arg1['users'];
    if (users is! Map) return;
    users.forEach((uid, rec) {
      if (rec is! Map<String, Object?>) return;
      if (rec['id'] != null) {
        usersRaw.putIfAbsent(rec['id'], () => rec);
      }
    });
  }

  void _handleRoomManager(Map<String, Object?> arg1) {
    final roomSize = arg1['roomSize'];
    if (roomSize is Map<String, Object?> && roomSize.isNotEmpty) {
      roomInfo = {
        'roomSize': roomSize,
        'isBreakoutSession': arg1['isBreakoutSession'],
        'usePresentersOnlyArea': arg1['usePresentersOnlyArea'],
      };
    }
  }

  // --------------------------------------------------------------- finalize

  Session finalize() {
    // Still-open sessions (users who never left) count as attendance with
    // leave_ms = null — the legacy parse_archive does exactly this before
    // grouping by person.
    for (final sess in openSessions.values) {
      final rec = usersRaw[sess.recordId] ?? const <String, Object?>{};
      attendance.add(
        _Attendance(
          recordId: sess.recordId,
          email: (rec['email'] as String?) ?? sess.email,
          fullName: (rec['fullName'] as String?) ?? sess.fullName,
          joinMs: sess.joinMs,
          leaveMs: null,
        ),
      );
    }

    // People: group attendance by email/fullName/recordId.
    final byPerson = <String, _PersonAcc>{};
    for (final a in attendance) {
      final key = a.email ?? a.fullName ?? '${a.recordId}';
      final acc = byPerson.putIfAbsent(key, () => _PersonAcc(key));
      acc.fullName = a.fullName ?? acc.fullName;
      acc.sessions.add(_Interval(a.joinMs, a.leaveMs));
    }
    // Users seen only via userManagerSerialized (e.g. the owner who never
    // gets a userCreated broadcast) still count as people.
    for (final rec in usersRaw.values) {
      final email = rec['email'] as String?;
      final fullName = rec['fullName'] as String?;
      final key = email ?? fullName ?? '${rec['id']}';
      byPerson.putIfAbsent(key, () => _PersonAcc(key, fullName: fullName));
    }

    final people = <String, Person>{};
    for (final e in byPerson.entries) {
      people[e.key] = Person(key: e.key, fullName: e.value.fullName);
    }

    // Pod continuity: resolve each stream file to a pod id.
    final podContinuity = _resolvePodContinuity();
    final pods = <String, Pod>{};
    podContinuity.forEach((podKey, info) {
      if (podKey == '_unresolved') return;
      pods[podKey] = Pod(
        podKey: podKey,
        podId: info.podId,
        podName: info.podName,
        podType: info.podType,
        files: info.files,
      );
    });
    // Pods with no stream of their own (Attendees, Polls) still get a roster
    // entry from pod_info + layout_geometry.
    final knownPodIds = pods.values.map((p) => p.podId).toSet();
    final extraIds = <String>{...podInfo.keys};
    for (final layout in layoutGeometry.values) {
      extraIds.addAll(layout.keys);
    }
    for (final pid in extraIds) {
      if (knownPodIds.contains(pid)) continue;
      final info = podInfo[pid];
      pods['pod_$pid'] = Pod(
        podKey: 'pod_$pid',
        podId: pid,
        podName: info?['name'],
        podType: info?['type'],
        files: const [],
      );
    }
    final unresolved = podContinuity['_unresolved']?.files ?? const <String>[];
    if (unresolved.isNotEmpty) {
      pods['_unresolved_streams'] = Pod(
        podKey: '_unresolved_streams',
        podId: null,
        podName: null,
        podType: null,
        files: unresolved,
      );
    }

    // Room geometry + visibility.
    final room = _buildRoom(pods);

    // Tracks.
    final tracks = _buildTracks();

    // Documents.
    final documents = _buildDocuments();

    // Events.
    final events = _buildEvents(pods);

    return Session(
      schemaVersion: '1.0',
      durationSec: durationSec,
      people: people,
      pods: pods,
      room: room,
      tracks: tracks,
      documents: documents,
      events: events,
      sourceParseErrors: parseErrors,
    );
  }

  Map<String, _PodContinuity> _resolvePodContinuity() {
    final filenameToModule = <String, String>{};
    moduleFilenames.forEach((modid, hist) {
      for (final fn in hist) {
        filenameToModule[fn.toLowerCase()] = modid;
      }
    });
    final groups = <String, List<String>>{};
    final unresolved = <String>[];
    final allNames = <String>{
      ...streamPodId.keys,
      ...avStreams.keys,
      ...contentShareEvents.keys,
    };
    for (final name in allNames) {
      final modid = streamPodId[name] ?? filenameToModule[name.toLowerCase()];
      if (modid != null) {
        groups.putIfAbsent(modid, () => []).add(name);
      } else {
        unresolved.add(name);
      }
    }
    // Also include any stream that appeared in streams (streamName).
    final result = <String, _PodContinuity>{};
    groups.forEach((modid, files) {
      final info = podInfo[modid];
      files.sort((a, b) => _trailingNum(a).compareTo(_trailingNum(b)));
      result['pod_$modid'] = _PodContinuity(
        podId: modid,
        podName: info?['name'],
        podType: info?['type'],
        files: files,
      );
    });
    if (unresolved.isNotEmpty) {
      result['_unresolved'] = _PodContinuity(
        podId: null,
        podName: null,
        podType: null,
        files: unresolved,
      );
    }
    return result;
  }

  Room _buildRoom(Map<String, Pod> pods) {
    const activeLayout = 'L1';
    final roomSize = roomInfo['roomSize'];
    final w =
        roomSize is Map<String, Object?> ? _asDouble(roomSize['w']) : null;
    final h =
        roomSize is Map<String, Object?> ? _asDouble(roomSize['h']) : null;

    final podIdToKey = <String, String>{};
    pods.forEach((key, p) {
      if (p.podId != null) podIdToKey[p.podId!] = key;
    });

    final geometry = <String, List<GeometryPatch>>{};
    // Layout snapshots (initial geometry).
    layoutGeometry[activeLayout]?.forEach((modId, snaps) {
      final podKey = podIdToKey[modId];
      if (podKey == null) return;
      for (final s in snaps) {
        geometry.putIfAbsent(podKey, () => []).add(
              GeometryPatch(
                t: s.timeMs,
                x: s.x,
                y: s.y,
                w: s.w,
                h: s.h,
                depth: s.depth,
              ),
            );
      }
    });
    // Deltas (podMoved / podSized / podDepthChanged).
    for (final ev in podLayoutEvents) {
      if (ev.event != 'podMoved' &&
          ev.event != 'podSized' &&
          ev.event != 'podDepthChanged') {
        continue;
      }
      final podKey = ev.podId == null ? null : podIdToKey[ev.podId];
      if (podKey == null) continue;
      geometry.putIfAbsent(podKey, () => []).add(
            GeometryPatch(
              t: ev.timeMs,
              x: ev.x,
              y: ev.y,
              w: ev.w,
              h: ev.h,
              depth: ev.depth,
            ),
          );
    }
    for (final list in geometry.values) {
      list.sort((a, b) => a.t.compareTo(b.t));
    }

    // Visibility windows.
    final podsWithExplicitAdd = <String>{};
    for (final ev in podLayoutEvents) {
      if (ev.event == 'podAdded' && ev.podId != null) {
        final k = podIdToKey[ev.podId];
        if (k != null) podsWithExplicitAdd.add(k);
      }
    }
    final visibility = <String, List<VisibilityWindow>>{};
    geometry.forEach((podKey, patches) {
      if (!podsWithExplicitAdd.contains(podKey) && patches.isNotEmpty) {
        visibility[podKey] = [VisibilityWindow(startMs: patches.first.t)];
      }
    });
    for (final ev in podLayoutEvents) {
      if (ev.event != 'podAdded' && ev.event != 'podRemoved') continue;
      final podKey = ev.podId == null ? null : podIdToKey[ev.podId];
      if (podKey == null) continue;
      if (ev.event == 'podAdded') {
        visibility.putIfAbsent(podKey, () => []).add(
              VisibilityWindow(startMs: ev.timeMs),
            );
      } else {
        final intervals = visibility[podKey];
        if (intervals != null &&
            intervals.isNotEmpty &&
            intervals.last.endMs == null) {
          intervals.last = VisibilityWindow(
            startMs: intervals.last.startMs,
            endMs: ev.timeMs,
          );
        }
      }
    }
    for (final list in visibility.values) {
      list.sort((a, b) => a.startMs.compareTo(b.startMs));
    }

    return Room(
      width: w,
      height: h,
      activeLayout: activeLayout,
      geometry: geometry,
      visibility: visibility,
    );
  }

  Tracks _buildTracks() {
    // Group events by logical streamId, in time order.
    final byStreamId = <Object?, List<_StreamEvent>>{};
    for (final ev in streams) {
      byStreamId.putIfAbsent(ev.streamId, () => []).add(ev);
    }

    final audio = <Track>[];
    final video = <Track>[];
    final screen = <Track>[];
    byStreamId.forEach((sid, events) {
      events.sort((a, b) => a.timeMs.compareTo(b.timeMs));
      final first = events.first;
      final isScreen = first.streamType == 'screenshare';
      // Pair each streamAdded with the next streamRemoved of the same
      // streamId (legacy build_tracks): one segment per (start, end) pair; an
      // unmatched start is open-ended. Reconnect blips become separate
      // segments of the SAME logical track.
      final segments = <TrackSegment>[];
      var anyVideo = false;
      var anyAudio = false;
      _StreamEvent? openStart;
      void addSegment(_StreamEvent start, _StreamEvent? end) {
        final streamName = start.streamName;
        final av = streamName == null ? null : avStreams[streamName];
        anyVideo = anyVideo || (av?.hasVideo ?? false);
        anyAudio = anyAudio || (av?.hasAudio ?? false);
        segments.add(
          TrackSegment(
            streamFile: streamName ?? '',
            startMs: start.timeMs,
            endMs: end?.timeMs,
            hasVideo: av?.hasVideo ?? false,
            hasAudio: av?.hasAudio ?? false,
            videoCodecId: av?.videocodecid,
            audioCodecId: av?.audiocodecid,
            sourceDurationSec: av?.durationSec,
          ),
        );
      }

      for (final ev in events) {
        if (ev.event == 'streamAdded') {
          openStart = ev;
        } else if (ev.event == 'streamRemoved') {
          if (openStart != null) {
            addSegment(openStart, ev);
            openStart = null;
          }
        }
      }
      if (openStart != null) addSegment(openStart, null);
      final track = Track(
        id: 'track_$sid',
        streamId: '$sid',
        publisherPersonId: first.publisherRecordId,
        publisherName: _publisherName(first.publisherRecordId),
        hasVideo: anyVideo,
        hasAudio: anyAudio,
        startMs: segments.isEmpty ? first.timeMs : segments.first.startMs,
        endMs: segments.isEmpty ? null : segments.last.endMs,
        segments: segments,
      );
      if (isScreen) {
        screen.add(track);
      } else if (anyVideo) {
        video.add(track);
      } else {
        audio.add(track);
      }
    });

    int cmpTrack(Track a, Track b) => a.startMs.compareTo(b.startMs);
    audio.sort(cmpTrack);
    video.sort(cmpTrack);
    screen.sort(cmpTrack);
    return Tracks(audio: audio, video: video, screenShare: screen);
  }

  String? _publisherName(double? recordId) {
    if (recordId == null) return null;
    final rec = usersRaw[recordId];
    final name = rec?['fullName'];
    return name is String ? name : null;
  }

  Map<String, Document> _buildDocuments() {
    final shownCtIds = <int>{};
    final segments = _buildShareSegments();
    for (final seg in segments) {
      if (seg.ctId != null) shownCtIds.add(seg.ctId!);
    }
    final docs = <String, Document>{};
    contentCatalog.forEach((ctid, cat) {
      if (!shownCtIds.contains(ctid)) return;
      docs['$ctid'] = Document(
        ctId: ctid,
        shareType: cat['shareType'] as String?,
        label: cat['label'] as String?,
        documentDescriptor: cat['documentDescriptor'] is Map<String, Object?>
            ? cat['documentDescriptor']! as Map<String, Object?>
            : null,
        screenDescriptor: cat['screenDescriptor'] is Map<String, Object?>
            ? cat['screenDescriptor']! as Map<String, Object?>
            : null,
        pages: {},
        pdfState: const [],
        pageChanges: const [],
      );
    });

    // Attach whiteboard native size + page shapes via the pod's active ctID.
    final segmentsByStream = <String, List<_ShareSegment>>{};
    for (final seg in segments) {
      segmentsByStream.putIfAbsent(seg.stream, () => []).add(seg);
    }
    for (final list in segmentsByStream.values) {
      list.sort((a, b) => (a.startMs ?? 0).compareTo(b.startMs ?? 0));
    }

    int? ctIdAt(String stream, double t) {
      for (final seg in segmentsByStream[stream] ?? const <_ShareSegment>[]) {
        if (seg.startMs != null &&
            seg.startMs! <= t &&
            (seg.endMs == null || t < seg.endMs!)) {
          return seg.ctId;
        }
      }
      return null;
    }

    whiteboardState.forEach((streamName, changes) {
      for (final ch in changes) {
        final ctid = ctIdAt(streamName, ch.timeMs);
        final doc = ctid == null ? null : docs['$ctid'];
        if (doc == null) continue;
        for (final c in ch.changes) {
          final current = docs['$ctid']!;
          if (c['name'] == 'nativeWidth') {
            docs['$ctid'] = _withNative(current, w: _asDouble(c['newValue']));
          } else if (c['name'] == 'nativeHeight') {
            docs['$ctid'] = _withNative(current, h: _asDouble(c['newValue']));
          } else if (c['name'] == 'currentPage' && c['newValue'] != null) {
            final page = _asInt(c['newValue']);
            if (page != null) {
              docs['$ctid'] = _withPageChange(
                current,
                PageChange(t: ch.timeMs, page: page),
              );
            }
          }
        }
      }
    });

    for (final shapeEv in whiteboardShapes) {
      final ctid = ctIdAt(shapeEv.stream, shapeEv.timeMs);
      final doc = ctid == null ? null : docs['$ctid'];
      if (doc == null) continue;
      final pageKey = '${shapeEv.page}';
      final pages = Map<String, DocPage>.from(doc.pages);
      final page = pages.putIfAbsent(pageKey, () => const DocPage(shapes: []));
      final shapes = List<Shape>.from(page.shapes)
        ..add(
          Shape(
            t: shapeEv.timeMs,
            shapeId: shapeEv.shapeId,
            action: shapeEv.action,
            raw: shapeEv.shape ?? const {},
          ),
        );
      pages[pageKey] = DocPage(shapes: shapes);
      docs['$ctid'] = Document(
        ctId: doc.ctId,
        shareType: doc.shareType,
        label: doc.label,
        documentDescriptor: doc.documentDescriptor,
        screenDescriptor: doc.screenDescriptor,
        nativeWidth: doc.nativeWidth,
        nativeHeight: doc.nativeHeight,
        pages: pages,
        pdfState: doc.pdfState,
        pageChanges: doc.pageChanges,
      );
    }

    for (final pdf in pdfState) {
      final ctid = ctIdAt(pdf.stream, pdf.timeMs);
      final doc = ctid == null ? null : docs['$ctid'];
      if (doc == null) continue;
      docs['$ctid'] = _withPdfState(
        doc,
        PdfStateChange(t: pdf.timeMs, memento: pdf.memento),
      );
    }

    for (final doc in docs.values) {
      final changes = List<PageChange>.from(doc.pageChanges)
        ..sort((a, b) => a.t.compareTo(b.t));
      docs['${doc.ctId}'] = Document(
        ctId: doc.ctId,
        shareType: doc.shareType,
        label: doc.label,
        documentDescriptor: doc.documentDescriptor,
        screenDescriptor: doc.screenDescriptor,
        nativeWidth: doc.nativeWidth,
        nativeHeight: doc.nativeHeight,
        pages: doc.pages,
        pdfState: doc.pdfState,
        pageChanges: changes,
      );
    }
    return docs;
  }

  Document _withNative(Document d, {double? w, double? h}) => Document(
        ctId: d.ctId,
        shareType: d.shareType,
        label: d.label,
        documentDescriptor: d.documentDescriptor,
        screenDescriptor: d.screenDescriptor,
        nativeWidth: w ?? d.nativeWidth,
        nativeHeight: h ?? d.nativeHeight,
        pages: d.pages,
        pdfState: d.pdfState,
        pageChanges: d.pageChanges,
      );

  Document _withPageChange(Document d, PageChange pc) => Document(
        ctId: d.ctId,
        shareType: d.shareType,
        label: d.label,
        documentDescriptor: d.documentDescriptor,
        screenDescriptor: d.screenDescriptor,
        nativeWidth: d.nativeWidth,
        nativeHeight: d.nativeHeight,
        pages: d.pages,
        pdfState: d.pdfState,
        pageChanges: [...d.pageChanges, pc],
      );

  Document _withPdfState(Document d, PdfStateChange p) => Document(
        ctId: d.ctId,
        shareType: d.shareType,
        label: d.label,
        documentDescriptor: d.documentDescriptor,
        screenDescriptor: d.screenDescriptor,
        nativeWidth: d.nativeWidth,
        nativeHeight: d.nativeHeight,
        pages: d.pages,
        pdfState: [...d.pdfState, p],
        pageChanges: d.pageChanges,
      );

  List<_ShareSegment> _buildShareSegments() {
    final segments = <_ShareSegment>[];
    shareSwitches.forEach((streamName, switches) {
      final ordered = [...switches]
        ..sort((a, b) => a.timeMs.compareTo(b.timeMs));
      for (var i = 0; i < ordered.length; i++) {
        final sw = ordered[i];
        final ctid = sw.ctId;
        if (ctid == null || ctid < 0) continue;
        final end = i + 1 < ordered.length ? ordered[i + 1].timeMs : null;
        final cat = contentCatalog[ctid] ?? const {};
        final sharerId = sw.sharerUserId ?? _asDouble(cat['sharerUserId']);
        segments.add(
          _ShareSegment(
            startMs: sw.timeMs,
            endMs: end,
            stream: streamName,
            ctId: ctid,
            shareType: cat['shareType'] as String?,
            label: cat['label'] as String?,
            sharerUserId: sharerId,
            sharerName: () {
              if (sharerId == null) return null;
              final n = usersRaw[sharerId]?['fullName'];
              return n is String ? n : null;
            }(),
          ),
        );
      }
    });
    segments.sort((a, b) => (a.startMs ?? 0).compareTo(b.startMs ?? 0));
    return segments;
  }

  List<SessionEvent> _buildEvents(Map<String, Pod> pods) {
    final events = <SessionEvent>[];
    final podIdToKey = <String, String>{};
    pods.forEach((key, p) {
      if (p.podId != null) podIdToKey[p.podId!] = key;
    });
    String? fileToPodKey(String? streamName) {
      if (streamName == null) return null;
      for (final p in pods.values) {
        if (p.podKey == '_unresolved_streams') continue;
        if (p.files.contains(streamName)) return p.podKey;
      }
      return null;
    }

    // People join/leave.
    _byPersonIntervals().forEach((key, intervals) {
      for (final iv in intervals) {
        if (iv.joinMs != null) {
          events.add(
            SessionEvent(
              t: iv.joinMs!,
              type: 'participant_join',
              personKey: key,
            ),
          );
        }
        if (iv.leaveMs != null) {
          events.add(
            SessionEvent(
              t: iv.leaveMs!,
              type: 'participant_leave',
              personKey: key,
            ),
          );
        }
      }
    });

    // Chat.
    for (final c in chat) {
      events.add(
        SessionEvent(
          t: c.timeMs,
          type: 'chat_message',
          name: c.name,
          text: c.text,
        ),
      );
    }

    // Share segments -> share_start / share_stop.
    for (final seg in _buildShareSegments()) {
      final podKey = fileToPodKey(seg.stream);
      if (seg.startMs != null) {
        events.add(
          SessionEvent(
            t: seg.startMs!,
            type: 'share_start',
            podKey: podKey,
            ctId: seg.ctId,
            shareType: seg.shareType,
            label: seg.label,
            sharerPersonId: seg.sharerUserId,
            sharerName: seg.sharerName,
          ),
        );
      }
      if (seg.endMs != null) {
        events.add(
          SessionEvent(
            t: seg.endMs!,
            type: 'share_stop',
            podKey: podKey,
            ctId: seg.ctId,
          ),
        );
      }
    }

    // Pod geometry / lifecycle events.
    for (final ev in podLayoutEvents) {
      final podKey = ev.podId == null ? null : podIdToKey[ev.podId];
      events.add(
        SessionEvent(
          t: ev.timeMs,
          type: 'pod_${ev.event}',
          podKey: podKey,
          depth: ev.depth,
          value: ev.value,
          data: ev.event == 'podCreated' ||
                  ev.event == 'podAdded' ||
                  ev.event == 'podRemoved' ||
                  ev.event == 'backgroundChanged'
              ? ev.data
              : null,
        ),
      );
    }

    // Cursor.
    for (final c in screenCursor) {
      events.add(
        SessionEvent(
          t: c.timeMs,
          type: 'cursor_move',
          podKey: fileToPodKey(c.stream),
          x: c.x,
          y: c.y,
          btn: c.btn,
          cursor: c.cursor,
        ),
      );
    }

    events.sort((a, b) => a.t.compareTo(b.t));
    return events;
  }

  Map<String, List<_Interval>> _byPersonIntervals() {
    final m = <String, List<_Interval>>{};
    for (final a in attendance) {
      final key = a.email ?? a.fullName ?? '${a.recordId}';
      m.putIfAbsent(key, () => []).add(_Interval(a.joinMs, a.leaveMs));
    }
    // The legacy scene only emits join/leave for attendance records, so we
    // match that: no synthetic events for snapshot-only users.
    return m;
  }
}

// ------------------------------------------------------------------ helpers

double? _asDouble(Object? v) {
  if (v is num) return v.toDouble();
  if (v is String) return double.tryParse(v);
  return null;
}

int? _asInt(Object? v) {
  if (v is num) return v.toInt();
  if (v is String) return int.tryParse(v) ?? double.tryParse(v)?.toInt();
  return null;
}

int _trailingNum(String s) {
  final m = RegExp(r'(\d+)$').firstMatch(s);
  return m == null ? 0 : int.parse(m.group(1)!);
}

Map<String, Object?> _parsePdfMemento(String memento) {
  final out = <String, Object?>{};
  for (final part in memento.split('|')) {
    if (part.isEmpty || !part.contains('-')) continue;
    final idx = part.indexOf('-');
    final key = part.substring(0, idx);
    final val = part.substring(idx + 1);
    final d = double.tryParse(val);
    out[key] = d ?? val;
  }
  return out;
}

// ------------------------------------------------------------- internal recs

class _OpenSession {
  const _OpenSession({
    required this.recordId,
    required this.email,
    required this.fullName,
    required this.role,
    required this.joinMs,
  });
  final Object? recordId;
  final String? email;
  final String? fullName;
  final String? role;
  final double joinMs;
}

class _Attendance {
  const _Attendance({
    required this.recordId,
    required this.email,
    required this.fullName,
    required this.joinMs,
    required this.leaveMs,
  });
  final Object? recordId;
  final String? email;
  final String? fullName;
  final double? joinMs;
  final double? leaveMs;
}

class _ChatMsg {
  const _ChatMsg({
    required this.timeMs,
    required this.name,
    required this.text,
  });
  final double timeMs;
  final String? name;
  final String? text;
}

class _StreamEvent {
  const _StreamEvent({
    required this.timeMs,
    required this.event,
    required this.streamId,
    required this.streamName,
    required this.streamType,
    required this.publisherRecordId,
    required this.startTimeMs,
  });
  final double timeMs;
  final String event;
  final Object? streamId;
  final String? streamName;
  final String? streamType;
  final double? publisherRecordId;
  final double? startTimeMs;
}

class _ContentShareEvent {
  const _ContentShareEvent(this.timeMs, this.so, this.changes);
  final double timeMs;
  final String so;
  final List<Map<String, Object?>> changes;
}

class _ShareSwitch {
  const _ShareSwitch({
    required this.timeMs,
    required this.ctId,
    required this.sharerUserId,
  });
  final double timeMs;
  final int? ctId;
  final double? sharerUserId;
}

class _WbStateChange {
  const _WbStateChange(this.timeMs, this.changes);
  final double timeMs;
  final List<Map<String, Object?>> changes;
}

class _WbShape {
  const _WbShape({
    required this.timeMs,
    required this.stream,
    required this.page,
    required this.shapeId,
    required this.action,
    required this.shape,
  });
  final double timeMs;
  final String stream;
  final int page;
  final String shapeId;
  final String action;
  final Map<String, Object?>? shape;
}

class _PdfState {
  const _PdfState(this.timeMs, this.stream, this.memento, this.uId);
  final double timeMs;
  final String stream;
  final Map<String, Object?> memento;
  final Object? uId;
}

class _CursorSample {
  const _CursorSample({
    required this.timeMs,
    required this.stream,
    required this.x,
    required this.y,
    required this.btn,
    required this.cursor,
  });
  final double timeMs;
  final String stream;
  final double? x;
  final double? y;
  final double? btn;
  final double? cursor;
}

class _PodLayoutEvent {
  _PodLayoutEvent({
    required this.timeMs,
    required this.event,
    this.podId,
    this.data,
  });
  final double timeMs;
  final String event;
  String? podId;
  Object? data;
  String? layout;
  double? x;
  double? y;
  double? w;
  double? h;
  double? depth;
  String? value;
}

class _GeomSnapshot {
  const _GeomSnapshot({
    required this.timeMs,
    required this.x,
    required this.y,
    required this.w,
    required this.h,
    required this.depth,
    required this.type,
  });
  final double timeMs;
  final double? x;
  final double? y;
  final double? w;
  final double? h;
  final double? depth;
  final String? type;
}

class _AvStream {
  const _AvStream({
    required this.durationSec,
    required this.videocodecid,
    required this.audiocodecid,
  });
  final double? durationSec;
  final int? videocodecid;
  final int? audiocodecid;
  bool get hasVideo => (videocodecid ?? 0) != 0;
  bool get hasAudio => (audiocodecid ?? 0) != 0;
}

class _PersonAcc {
  _PersonAcc(this.key, {this.fullName});
  final String key;
  String? fullName;
  final List<_Interval> sessions = [];
}

class _Interval {
  const _Interval(this.joinMs, this.leaveMs);
  final double? joinMs;
  final double? leaveMs;
}

class _PodContinuity {
  const _PodContinuity({
    required this.podId,
    required this.podName,
    required this.podType,
    required this.files,
  });
  final String? podId;
  final String? podName;
  final String? podType;
  final List<String> files;
}

class _ShareSegment {
  const _ShareSegment({
    required this.startMs,
    required this.endMs,
    required this.stream,
    required this.ctId,
    required this.shareType,
    required this.label,
    required this.sharerUserId,
    required this.sharerName,
  });
  final double? startMs;
  final double? endMs;
  final String stream;
  final int? ctId;
  final String? shareType;
  final String? label;
  final double? sharerUserId;
  final String? sharerName;
}
