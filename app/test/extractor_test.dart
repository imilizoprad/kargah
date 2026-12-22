import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/archive.dart';
import 'package:kargah/parser/extractor.dart';

/// Unit tests for the archive-to-disk extractor (the parser→media bridge).
void main() {
  late Directory tempDir;

  setUp(() {
    tempDir = Directory.systemTemp.createTempSync('kargah_extract_test');
  });

  tearDown(() {
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  test('extracts FLV + XML streams to disk with correct names + bytes',
      () async {
    final flvBytes =
        Uint8List.fromList([0x46, 0x4C, 0x56, 0x01, 0x05, 9, 0, 0, 0]);
    final xmlBytes = Uint8List.fromList('<mainstream/>'.codeUnits);
    final opened = OpenedArchive(
      streams: {
        'mainstream': ArchiveStream(
          name: 'mainstream',
          bytes: flvBytes,
          isFlv: true,
        ),
        'mainstream_xml': ArchiveStream(
          name: 'mainstream_xml',
          bytes: xmlBytes,
          isFlv: false,
        ),
      },
      errors: const [],
      sourceName: 'test.zip',
    );

    final result = await extractArchiveToDisk(opened, tempDir.path);
    expect(result.directory, tempDir.path);
    expect(
      result.written,
      containsAll(['mainstream.flv', 'mainstream_xml.xml']),
    );
    expect(result.errors, isEmpty);

    final sep = Platform.pathSeparator;
    final flvFile = File('${tempDir.path}${sep}mainstream.flv');
    final xmlFile = File('${tempDir.path}${sep}mainstream_xml.xml');
    expect(flvFile.existsSync(), isTrue);
    expect(xmlFile.existsSync(), isTrue);
    expect(flvFile.readAsBytesSync(), flvBytes);
    expect(xmlFile.readAsBytesSync(), xmlBytes);
  });

  test('creates the destination directory if missing', () async {
    final sep = Platform.pathSeparator;
    final nested = '${tempDir.path}${sep}deep${sep}nest';
    final opened = OpenedArchive(
      streams: {
        'mainstream': ArchiveStream(
          name: 'mainstream',
          bytes: Uint8List.fromList([1, 2, 3]),
          isFlv: true,
        ),
      },
      errors: const [],
      sourceName: 'test.zip',
    );
    final result = await extractArchiveToDisk(opened, nested);
    expect(Directory(nested).existsSync(), isTrue);
    expect(result.written, ['mainstream.flv']);
  });

  test('handles an empty archive gracefully', () async {
    const opened = OpenedArchive(
      streams: {},
      errors: [],
      sourceName: 'empty.zip',
    );
    final result = await extractArchiveToDisk(opened, tempDir.path);
    expect(result.written, isEmpty);
    expect(result.errors, isEmpty);
  });

  test('round-trips the golden synthetic archive to disk', () async {
    final zip = File('test/golden_synth.zip').readAsBytesSync();
    final opened = openArchive(zip, sourceName: 'golden_synth.zip');
    expect(opened.errors, isEmpty);
    final result = await extractArchiveToDisk(opened, tempDir.path);
    expect(result.errors, isEmpty);
    expect(result.written, isNotEmpty);
    // The golden archive's streams are all on disk now.
    for (final name in result.written) {
      expect(
        File('${tempDir.path}${Platform.pathSeparator}$name').existsSync(),
        isTrue,
        reason: '$name should be on disk',
      );
    }
    // Spot-check a known stream.
    expect(result.written, contains('mainstream.flv'));
  });
}
