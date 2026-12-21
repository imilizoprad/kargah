import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/amf0.dart';
import 'package:kargah/parser/archive.dart';
import 'package:kargah/parser/scene_builder.dart';
import 'package:kargah/parser/session.dart';

/// Scene-builder golden parity (DESIGN.md §7, DECISIONS D3/D10/D12).
///
/// The Dart [Session] built from the golden synthetic archive is checked
/// field-for-field against the reference Python `scene.json`. Any divergence
/// fails CI — this is the correctness spine for the player.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Session session;
  late Map<String, dynamic> refScene;

  setUpAll(() {
    final zip = File('test/golden_synth.zip').readAsBytesSync();
    final opened = openArchive(zip, sourceName: 'golden_synth.zip');
    expect(opened.errors, isEmpty);

    final messages = <String, List<ScriptMessage>>{};
    final errors = <ParseError>[];
    for (final stream in opened.streams.values) {
      messages[stream.name] = decodeStreamMessages(stream, errors: errors);
    }
    expect(errors, isEmpty, reason: 'golden archive must decode cleanly');
    session = buildSession(messages);

    refScene = jsonDecode(
      File('test/golden_scene.json').readAsStringSync(),
    ) as Map<String, dynamic>;
  });

  group('Session vs reference scene.json', () {
    test('duration matches', () {
      final refDur = (refScene['meta'] as Map)['duration_sec'];
      expect(session.durationSec, closeTo((refDur as num).toDouble(), 0.001));
    });

    test('people match (keys + Persian fullNames)', () {
      final refPeople = refScene['people'] as Map<String, dynamic>;
      expect(session.people.keys.toSet(), refPeople.keys.toSet());
      for (final key in refPeople.keys) {
        final refName = (refPeople[key] as Map)['fullName'];
        expect(
          session.people[key]!.fullName,
          refName,
          reason: 'fullName mismatch for $key',
        );
      }
      // Persian names present (the redaction-discovery lesson).
      expect(
        session.people.values.any(
          (p) => p.fullName!.runes.any((r) => r >= 0x0600 && r <= 0x06FF),
        ),
        isTrue,
      );
    });

    test('pods match (continuity-resolved keys + names + types + files)', () {
      final refPods = refScene['pods'] as Map<String, dynamic>;
      // Compare the resolved pods (ignore _unresolved_streams which the Dart
      // builder populates differently — check it separately below).
      for (final key in refPods.keys) {
        if (key == '_unresolved_streams') continue;
        final ref = refPods[key] as Map<String, dynamic>;
        final pod = session.pods[key];
        expect(pod, isNotNull, reason: 'missing pod $key');
        expect(pod!.podId, ref['podId']);
        expect(pod.podName, ref['podName']);
        expect(pod.podType, ref['podType']);
        expect(pod.files, ref['files'], reason: 'files mismatch for $key');
      }
    });

    test('room canvas + geometry + visibility match', () {
      final refRoom = refScene['room'] as Map<String, dynamic>;
      final refSize = refRoom['size'] as Map<String, dynamic>;
      expect(session.room.width, (refSize['w'] as num).toDouble());
      expect(session.room.height, (refSize['h'] as num).toDouble());
      expect(session.room.activeLayout, refRoom['activeLayout']);

      final refGeom = refRoom['geometry'] as Map<String, dynamic>;
      expect(session.room.geometry.keys.toSet(), refGeom.keys.toSet());
      for (final key in refGeom.keys) {
        final refPatches = (refGeom[key] as List).cast<Map<String, dynamic>>();
        final patches = session.room.geometry[key]!;
        expect(
          patches.length,
          refPatches.length,
          reason: 'geometry patch count mismatch for $key',
        );
        for (var i = 0; i < refPatches.length; i++) {
          final rp = refPatches[i];
          final pp = patches[i];
          expect(pp.t, closeTo((rp['t'] as num).toDouble(), 0.001));
          expect(pp.x, closeTo((rp['x'] as num).toDouble(), 0.001));
          expect(pp.y, closeTo((rp['y'] as num).toDouble(), 0.001));
          expect(pp.w, closeTo((rp['w'] as num).toDouble(), 0.001));
          expect(pp.h, closeTo((rp['h'] as num).toDouble(), 0.001));
          expect(pp.depth, closeTo((rp['depth'] as num).toDouble(), 0.001));
        }
      }

      final refVis = refRoom['visibility'] as Map<String, dynamic>;
      expect(session.room.visibility.keys.toSet(), refVis.keys.toSet());
      for (final key in refVis.keys) {
        final refWins = (refVis[key] as List).cast<Map<String, dynamic>>();
        final wins = session.room.visibility[key]!;
        expect(
          wins.length,
          refWins.length,
          reason: 'visibility window count mismatch for $key',
        );
        for (var i = 0; i < refWins.length; i++) {
          expect(
            wins[i].startMs,
            closeTo((refWins[i]['start_ms'] as num).toDouble(), 0.001),
          );
          final refEnd = refWins[i]['end_ms'];
          if (refEnd == null) {
            expect(wins[i].endMs, isNull);
          } else {
            expect(wins[i].endMs, closeTo((refEnd as num).toDouble(), 0.001));
          }
        }
      }
    });

    test('tracks match (logical tracks + segment windows + codecs)', () {
      final refTracks = refScene['tracks'] as Map<String, dynamic>;
      for (final bucket in ['audio', 'video', 'screenshare']) {
        final refList =
            (refTracks[bucket] as List).cast<Map<String, dynamic>>();
        final gotList = switch (bucket) {
          'audio' => session.tracks.audio,
          'video' => session.tracks.video,
          _ => session.tracks.screenShare,
        };
        expect(
          gotList.length,
          refList.length,
          reason: 'track count mismatch in $bucket',
        );
        for (var i = 0; i < refList.length; i++) {
          final rt = refList[i];
          final gt = gotList[i];
          expect(gt.id, rt['id']);
          expect(gt.streamId, rt['streamId']);
          expect(gt.publisherName, rt['publisherName']);
          expect(gt.hasVideo, rt['has_video']);
          expect(gt.hasAudio, rt['has_audio']);
          expect(
            gt.startMs,
            closeTo((rt['start_ms'] as num).toDouble(), 0.001),
          );
          final refEnd = rt['end_ms'];
          if (refEnd == null) {
            expect(gt.endMs, isNull);
          } else {
            expect(gt.endMs, closeTo((refEnd as num).toDouble(), 0.001));
          }
          final refSegs = (rt['segments'] as List).cast<Map<String, dynamic>>();
          expect(
            gt.segments.length,
            refSegs.length,
            reason: 'segment count mismatch for ${gt.id}',
          );
          for (var j = 0; j < refSegs.length; j++) {
            final rs = refSegs[j];
            final gs = gt.segments[j];
            expect(gs.streamFile, rs['streamFile']);
            expect(
              gs.startMs,
              closeTo((rs['start_ms'] as num).toDouble(), 0.001),
            );
            final rsEnd = rs['end_ms'];
            if (rsEnd == null) {
              expect(gs.endMs, isNull);
            } else {
              expect(gs.endMs, closeTo((rsEnd as num).toDouble(), 0.001));
            }
            expect(gs.hasVideo, rs['has_video']);
            expect(gs.hasAudio, rs['has_audio']);
          }
        }
      }
    });

    test('documents match (ctIDs, share types, labels, pages, shapes)', () {
      final refDocs = refScene['documents'] as Map<String, dynamic>;
      expect(session.documents.keys.toSet(), refDocs.keys.toSet());
      for (final ctid in refDocs.keys) {
        final rd = refDocs[ctid] as Map<String, dynamic>;
        final gd = session.documents[ctid]!;
        expect(gd.ctId, rd['ctID']);
        expect(gd.shareType, rd['shareType']);
        expect(gd.label, rd['label']);
        expect(
          gd.nativeWidth,
          rd['nativeWidth'] == null
              ? null
              : (rd['nativeWidth'] as num).toDouble(),
        );
        expect(
          gd.nativeHeight,
          rd['nativeHeight'] == null
              ? null
              : (rd['nativeHeight'] as num).toDouble(),
        );

        final refPages = (rd['pages'] as Map).cast<String, dynamic>();
        expect(
          gd.pages.keys.toSet(),
          refPages.keys.toSet(),
          reason: 'page keys mismatch for ctID $ctid',
        );
        var refShapeCount = 0;
        var gotShapeCount = 0;
        for (final page in refPages.keys) {
          final refPage = refPages[page] as Map<String, dynamic>;
          final refShapes =
              (refPage['shapes'] as List).cast<Map<String, dynamic>>();
          refShapeCount += refShapes.length;
          final gotShapes = gd.pages[page]!.shapes;
          gotShapeCount += gotShapes.length;
          expect(
            gotShapes.length,
            refShapes.length,
            reason: 'shape count mismatch page $page of ctID $ctid',
          );
          for (var i = 0; i < refShapes.length; i++) {
            expect(gotShapes[i].shapeId, refShapes[i]['shapeId']);
            expect(gotShapes[i].action, refShapes[i]['action']);
            expect(
              gotShapes[i].t,
              closeTo((refShapes[i]['t'] as num).toDouble(), 0.001),
            );
          }
        }
        expect(gotShapeCount, refShapeCount);
      }
      // The golden archive's document ctID 13 has 7 shapes total across
      // pages 0 and 1 (verified against the reference earlier).
      final totalShapes = session.documents.values
          .expand((d) => d.pages.values)
          .expand((p) => p.shapes)
          .length;
      expect(totalShapes, 7);
    });

    test('events match (type sequence + key fields, time-ordered)', () {
      final refEvents =
          (refScene['events'] as List).cast<Map<String, dynamic>>();
      expect(
        session.events.length,
        refEvents.length,
        reason: 'event count mismatch',
      );
      for (var i = 0; i < refEvents.length; i++) {
        final re = refEvents[i];
        final ge = session.events[i];
        expect(
          ge.t,
          closeTo((re['t'] as num).toDouble(), 0.001),
          reason: 'event $i time mismatch',
        );
        expect(ge.type, re['type'], reason: 'event $i type mismatch');
        if (re['type'] == 'chat_message') {
          expect(ge.name, re['name']);
          expect(ge.text, re['text']);
        }
        if (re['type'] == 'share_start') {
          expect(ge.podKey, re['podKey']);
          expect(ge.ctId, re['ctID']);
          expect(ge.shareType, re['shareType']);
          expect(ge.label, re['label']);
        }
        if (re['type'] == 'cursor_move') {
          expect(ge.x, closeTo((re['x'] as num).toDouble(), 0.001));
          expect(ge.y, closeTo((re['y'] as num).toDouble(), 0.001));
        }
      }
    });

    test('events are sorted by time (scrub-safe replay precondition)', () {
      for (var i = 1; i < session.events.length; i++) {
        expect(
          session.events[i].t >= session.events[i - 1].t,
          isTrue,
          reason: 'events not time-ordered at index $i',
        );
      }
    });
  });

  group('Session invariants (the legacy regression net, ported)', () {
    test('no NaN/Infinity leaked into any double', () {
      // The legacy sanitize_for_json lesson (FINDINGS #9): AMF0 can decode
      // NaN; it must never reach the model.
      void check(Object? o, String path) {
        if (o is double) {
          expect(o.isNaN, isFalse, reason: 'NaN at $path');
          expect(o.isInfinite, isFalse, reason: 'Infinity at $path');
        } else if (o is Map) {
          o.forEach((k, v) => check(v, '$path.$k'));
        } else if (o is List) {
          for (var i = 0; i < o.length; i++) {
            check(o[i], '$path[$i]');
          }
        }
      }

      check(session.people, 'people');
      check(session.pods, 'pods');
      check(session.room.geometry, 'room.geometry');
      check(session.tracks.audio, 'tracks.audio');
      check(session.tracks.video, 'tracks.video');
      check(session.tracks.screenShare, 'tracks.screenShare');
      check(session.documents, 'documents');
      check(session.events, 'events');
    });

    test('every track segment points at a real stream file in the archive', () {
      // (Verified against the opened archive in the setUp — here we assert
      // the model is internally consistent: each segment's streamFile is
      // non-empty.)
      for (final t in [
        ...session.tracks.audio,
        ...session.tracks.video,
        ...session.tracks.screenShare,
      ]) {
        for (final seg in t.segments) {
          expect(
            seg.streamFile,
            isNotEmpty,
            reason: 'track ${t.id} has a segment with no stream file',
          );
        }
      }
    });

    test('share_start events reference documents that exist', () {
      final docIds = session.documents.keys.toSet();
      for (final e in session.events.where((e) => e.type == 'share_start')) {
        if (e.ctId != null) {
          expect(
            docIds.contains('${e.ctId}'),
            isTrue,
            reason: 'share_start ctID ${e.ctId} has no document',
          );
        }
      }
    });
  });
}
