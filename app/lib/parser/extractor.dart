/// Extracts an opened archive's stream files to a directory on disk, so the
/// media layer (media_kit/libmpv) can open each A/V segment by file path.
///
/// The parser keeps stream bytes in memory (OpenedArchive.streams); playback
/// needs real files (mpv opens by path/URI). This writes every stream (FLV and
/// XML companions) into a destination directory under their original file
/// name, and is the
/// bridge between the pure parser and the MediaKitBackend's
/// resolveSegmentPath.
///
/// Pure-ish I/O (dart:io only, no Flutter/media), so it is unit-testable and
/// never touches the archive's parsed model.
library;

import 'dart:io';

import 'package:kargah/parser/archive.dart';

/// The result of extracting an archive to disk.
class ExtractionResult {
  /// Creates an extraction result.
  const ExtractionResult({
    required this.directory,
    required this.written,
    required this.errors,
  });

  /// The directory the streams were written to.
  final String directory;

  /// File names (with extension) successfully written.
  final List<String> written;

  /// Per-file write errors (reported, never fatal — a missing stream degrades
  /// playback for that segment only).
  final List<String> errors;
}

/// Writes every stream of [opened] into [destDir] as `<name>.<ext>`.
///
/// [opened] must come from openArchive (it carries the original extension via
/// ArchiveStream.isFlv; XML companions are written as `.xml`). Returns an
/// ExtractionResult; individual write failures are collected in errors and
/// do not abort the rest (graceful degradation, product requirement).
Future<ExtractionResult> extractArchiveToDisk(
  OpenedArchive opened,
  String destDir,
) async {
  final dir = Directory(destDir);
  if (!dir.existsSync()) {
    dir.createSync(recursive: true);
  }
  final written = <String>[];
  final errors = <String>[];

  opened.streams.forEach((base, stream) {
    final ext = stream.isFlv ? 'flv' : 'xml';
    final fileName = '$base.$ext';
    final file = File('${dir.path}${Platform.pathSeparator}$fileName');
    try {
      file.writeAsBytesSync(stream.bytes);
      written.add(fileName);
    } on Object catch (e) {
      errors.add('$fileName: $e');
    }
  });

  return ExtractionResult(
    directory: dir.path,
    written: written,
    errors: errors,
  );
}
