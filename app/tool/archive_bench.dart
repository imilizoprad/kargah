// archive_bench.dart — Kargah archive benchmark (Master's step 3).
//
// Usage:
//   dart run tool/archive_bench.dart <path/to/recording.zip> [more.zip ...]
//   (from the app/ directory; needs `flutter pub get` first)
//
// For each archive it reports, on THIS machine:
//   - open time      : zip read + FLV/AMF0 decode + Session build (the full
//                      "instant open" path, ms)
//   - peak memory    : process RSS delta attributable to the parse (MB)
//   - seek latency   : for N sampled session timestamps, the time to resolve
//                      the active segment plan + apply the scheduler diff
//                      (the scrub-safe playback core; ms, mean/p95/max)
//   - content counts : people / pods / tracks / documents / events / chat,
//                      so we can sanity-check a real 2-hour archive parses
//                      completely and degrade gracefully if not.
//
// This measures the PURE pipeline (parser + session + clock/scheduler). The
// media-level seek (libmpv landing on a keyframe + decoding forward) is
// covered by the Windows CI integration test, which needs a Windows runner +
// the pinned libmpv-2.dll.
//
// Exit code 0 = all archives parsed without fatal errors.

import 'dart:io';

import 'package:kargah/parser/amf0.dart';
import 'package:kargah/parser/archive.dart';
import 'package:kargah/parser/scene_builder.dart';
import 'package:kargah/parser/session.dart';
import 'package:kargah/player/segment_scheduler.dart';

Future<void> main(List<String> args) async {
  if (args.isEmpty) {
    stderr
        .writeln('usage: dart run tool/archive_bench.dart <archive.zip> [...]');
    exitCode = 2;
    return;
  }
  var anyFatal = false;
  for (final path in args) {
    final result = await _benchOne(path);
    _printResult(result);
    if (result.fatal) anyFatal = true;
  }
  exitCode = anyFatal ? 1 : 0;
}

class _BenchResult {
  _BenchResult({
    required this.path,
    required this.openMs,
    required this.peakRssDeltaMb,
    required this.seekMeanMs,
    required this.seekP95Ms,
    required this.seekMaxMs,
    required this.session,
    required this.fatal,
    required this.errors,
    required this.messagesDecoded,
    required this.seekSamples,
  });

  final String path;
  final double openMs;
  final double peakRssDeltaMb;
  final double seekMeanMs;
  final double seekP95Ms;
  final double seekMaxMs;
  final Session session;
  final bool fatal;
  final List<String> errors;
  final int messagesDecoded;
  final int seekSamples;
}

Future<_BenchResult> _benchOne(String path) async {
  final file = File(path);
  if (!file.existsSync()) {
    return _BenchResult(
      path: path,
      openMs: 0,
      peakRssDeltaMb: 0,
      seekMeanMs: 0,
      seekP95Ms: 0,
      seekMaxMs: 0,
      session: _emptySession(),
      fatal: true,
      errors: ['file not found'],
      messagesDecoded: 0,
      seekSamples: 0,
    );
  }

  final bytes = file.readAsBytesSync();
  final rssBefore = _rssMb();

  // ---- open: zip + decode + session ----
  final swOpen = Stopwatch()..start();
  final opened = openArchive(bytes, sourceName: file.uri.pathSegments.last);
  final messages = <String, List<ScriptMessage>>{};
  final parseErrors = <ParseError>[];
  var messagesDecoded = 0;
  for (final stream in opened.streams.values) {
    final msgs = decodeStreamMessages(stream, errors: parseErrors);
    messages[stream.name] = msgs;
    messagesDecoded += msgs.length;
  }
  final session = buildSession(messages);
  swOpen.stop();
  final rssAfter = _rssMb();

  // ---- seek latency: sample timestamps across the session ----
  final durationMs = session.durationSec * 1000;
  final samples = <double>[];
  if (durationMs > 0) {
    // 200 samples spread across the session (deterministic stride).
    const n = 200;
    for (var i = 0; i < n; i++) {
      samples.add(durationMs * i / (n - 1));
    }
  }
  final scheduler = SegmentScheduler(session);
  final seekTimes = <double>[];
  for (final t in samples) {
    final sw = Stopwatch()..start();
    final plan = scheduler.plan(t, playing: false);
    scheduler.diff(plan);
    sw.stop();
    seekTimes.add(sw.elapsedMicroseconds / 1000);
  }
  seekTimes.sort();
  double pct(double p) => seekTimes.isEmpty
      ? 0
      : seekTimes[
          (seekTimes.length * p).floor().clamp(0, seekTimes.length - 1)];
  final seekMean = seekTimes.isEmpty
      ? 0.0
      : seekTimes.reduce((a, b) => a + b) / seekTimes.length;

  final errors = <String>[
    ...opened.errors.map((e) => e.error),
    ...parseErrors.map((e) => e.error),
    ...session.sourceParseErrors,
  ];

  return _BenchResult(
    path: path,
    openMs: swOpen.elapsedMicroseconds / 1000,
    peakRssDeltaMb: (rssAfter - rssBefore).clamp(0, double.infinity),
    seekMeanMs: seekMean,
    seekP95Ms: pct(0.95),
    seekMaxMs: seekTimes.isEmpty ? 0 : seekTimes.last,
    session: session,
    fatal: errors.any((e) => e.contains('zip decode failed')),
    errors: errors,
    messagesDecoded: messagesDecoded,
    seekSamples: samples.length,
  );
}

void _printResult(_BenchResult r) {
  final name = r.path.split(Platform.pathSeparator).last;
  stdout.writeln('=== $name ===');
  if (r.fatal) {
    stdout.writeln('  FATAL: ${r.errors.join('; ')}');
    return;
  }
  final s = r.session;
  final trackCount = s.tracks.audio.length +
      s.tracks.video.length +
      s.tracks.screenShare.length;
  final segmentCount = [
    ...s.tracks.audio,
    ...s.tracks.video,
    ...s.tracks.screenShare,
  ].fold<int>(0, (sum, t) => sum + t.segments.length);
  final shapeCount = s.documents.values
      .expand((d) => d.pages.values)
      .expand((p) => p.shapes)
      .length;
  final chatCount = s.events.where((e) => e.type == 'chat_message').length;

  final lines = <String>[
    '  duration        : ${s.durationSec.toStringAsFixed(1)}s',
    '  open time       : ${r.openMs.toStringAsFixed(1)} ms',
    '  peak RSS delta  : ${r.peakRssDeltaMb.toStringAsFixed(1)} MB',
    '  messages decoded: ${r.messagesDecoded}',
    '  people/pods     : ${s.people.length} / ${s.pods.length}',
    '  tracks/segs     : $trackCount / $segmentCount',
    '  documents/shapes: ${s.documents.length} / $shapeCount',
    '  events/chat     : ${s.events.length} / $chatCount',
  ];
  if (r.seekSamples > 0) {
    lines.add(
      '  seek latency    : mean '
      '${r.seekMeanMs.toStringAsFixed(3)} ms, '
      'p95 ${r.seekP95Ms.toStringAsFixed(3)} ms, '
      'max ${r.seekMaxMs.toStringAsFixed(3)} ms '
      '(${r.seekSamples} samples)',
    );
  } else {
    lines.add('  seek latency    : n/a (zero-duration session)');
  }
  if (r.errors.isNotEmpty) {
    lines.add('  warnings/errors : ${r.errors.length}');
    for (final e in r.errors.take(5)) {
      lines.add('    - $e');
    }
    if (r.errors.length > 5) {
      lines.add('    ... and ${r.errors.length - 5} more');
    }
  } else {
    lines.add('  warnings/errors : none');
  }
  stdout.writeln('${lines.join('\n')}\n');
}

double _rssMb() {
  // dart:io ProcessInfo.currentRss is resident set size in bytes.
  return ProcessInfo.currentRss / (1024 * 1024);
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
