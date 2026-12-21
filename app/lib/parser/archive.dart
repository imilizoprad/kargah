/// Adobe Connect offline-recording archive reader.
///
/// An Adobe Connect "Make Offline" archive is a **zip** of per-stream files.
/// This module opens the zip, enumerates the streams, and hands each stream's
/// bytes to the FLV/AMF0 layer for event decoding. It is the
/// first boundary of the parser (DESIGN.md §3): zip bytes in, per-stream
/// [ArchiveStream] objects out. Everything above this (the event classifier
/// and the Session builder) is pure logic over these streams.
///
/// Stability rules (legacy FINDINGS.md #9): a zip that cannot be read, or a
/// stream that cannot be decoded, is reported and skipped — never a crash of
/// the whole archive.
library;

import 'dart:typed_data';

import 'package:archive/archive.dart';

import 'package:kargah/parser/amf0.dart';

/// One stream file inside an archive (e.g. `mainstream.flv`, `ftchat0.xml`).
class ArchiveStream {
  /// Creates a stream record.
  const ArchiveStream({
    required this.name,
    required this.bytes,
    required this.isFlv,
  });

  /// Base name without extension, e.g. `mainstream`, `ftcontent1`,
  /// `cameraVoip_0_1`. This is the stream's identity in the event model.
  final String name;

  /// Raw file bytes.
  final Uint8List bytes;

  /// Whether this is a binary FLV stream (`true`) or an XML companion
  /// (`false`). The FLV binary is authoritative; XML is a lossy fallback
  /// (legacy FINDINGS.md #4).
  final bool isFlv;

  /// Size in bytes.
  int get size => bytes.length;

  @override
  String toString() =>
      'ArchiveStream($name, ${isFlv ? 'flv' : 'xml'}, $size B)';
}

/// The result of opening an archive zip: every stream it contains, plus any
/// problems encountered (reported, never fatal).
class OpenedArchive {
  /// Creates an opened-archive record.
  const OpenedArchive({
    required this.streams,
    required this.errors,
    required this.sourceName,
  });

  /// Every readable stream in the archive, keyed by base name.
  final Map<String, ArchiveStream> streams;

  /// Problems encountered while opening (bad zip, unreadable entry, ...).
  final List<ParseError> errors;

  /// The zip's file name (for error messages), e.g. `lecture_session.zip`.
  final String sourceName;

  /// Whether the archive contained at least one usable stream.
  bool get hasUsableStreams => streams.isNotEmpty;

  /// The `mainstream` stream, or null if absent. When present it is the
  /// authoritative room timeline; `indexstream` (a condensed duplicate) is
  /// skipped by the caller when both exist (legacy FINDINGS.md #2).
  ArchiveStream? get mainstream => streams['mainstream'];

  @override
  String toString() => 'OpenedArchive($sourceName: ${streams.length} streams, '
      '${errors.length} errors)';
}

/// Opens an Adobe Connect recording archive from raw zip [bytes].
///
/// [sourceName] is used only for error messages. Never throws on a malformed
/// zip: problems are collected into [OpenedArchive.errors] and the readable
/// streams are still returned, so the app can degrade gracefully and explain
/// what is missing (product requirement).
OpenedArchive openArchive(
  Uint8List bytes, {
  String sourceName = 'archive.zip',
}) {
  final errors = <ParseError>[];
  final streams = <String, ArchiveStream>{};

  final Archive archive;
  try {
    archive = ZipDecoder().decodeBytes(bytes);
  } on Object catch (e) {
    errors.add(
      ParseError(
        stream: sourceName,
        timeMs: null,
        error: 'zip decode failed: $e',
      ),
    );
    return OpenedArchive(
      streams: streams,
      errors: errors,
      sourceName: sourceName,
    );
  }

  for (final file in archive) {
    if (!file.isFile) continue; // skip directory entries
    final name = file.name;
    final lower = name.toLowerCase();
    final isFlv = lower.endsWith('.flv');
    final isXml = lower.endsWith('.xml');
    if (!isFlv && !isXml) continue; // not a stream file we care about

    final base = _baseName(name);
    if (base.isEmpty) continue;

    // Skip the archive-level metadata XMLs (they are not streams).
    if (base == 'document-metadata' ||
        base == 'sco_metadata' ||
        base == 'telephony-files') {
      continue;
    }

    try {
      final data = file.content;
      // A stream that already has an FLV wins over an XML companion
      // (legacy FINDINGS.md #4: the binary is authoritative). Only add the
      // XML if no FLV with the same base name exists.
      if (isFlv || !streams.containsKey(base)) {
        streams[base] = ArchiveStream(
          name: base,
          bytes: data,
          isFlv: isFlv,
        );
      }
    } on Object catch (e) {
      errors.add(
        ParseError(
          stream: name,
          timeMs: null,
          error: 'unreadable entry: $e',
        ),
      );
    }
  }

  if (streams.isEmpty && errors.isEmpty) {
    errors.add(
      ParseError(
        stream: sourceName,
        timeMs: null,
        error: 'no .flv or .xml stream files found - '
            'is this really an extracted Adobe Connect archive?',
      ),
    );
  }

  return OpenedArchive(
    streams: streams,
    errors: errors,
    sourceName: sourceName,
  );
}

/// Decodes every script-data message of an FLV [stream], reporting (never
/// throwing) per-tag decode failures into [errors].
///
/// This is the bridge between the zip layer and the event classifier: it
/// turns one [ArchiveStream] into `(timeMs, method, args)` tuples.
List<ScriptMessage> decodeStreamMessages(
  ArchiveStream stream, {
  required List<ParseError> errors,
}) {
  if (!stream.isFlv) {
    // XML companions are handled by the XML fallback path (a later slice);
    // for now they contribute no messages but are not an error either.
    return const [];
  }
  return iterScriptMessages(
    stream.bytes,
    stream: '${stream.name}.flv',
    onError: errors.add,
  );
}

String _baseName(String path) {
  final slash = path.lastIndexOf(RegExp(r'[/\\]'));
  final file = slash == -1 ? path : path.substring(slash + 1);
  final dot = file.lastIndexOf('.');
  return dot == -1 ? file : file.substring(0, dot);
}
