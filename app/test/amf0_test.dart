import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/parser/amf0.dart';

/// Unit tests for the AMF0 decoder + FLV tag reader.
///
/// These mirror the semantics of the legacy Python `lib/amf0.py` and the
/// error-injection cases from the legacy regression suite (FINDINGS #9).
void main() {
  group('Amf0Decoder.read', () {
    test('decodes every supported marker', () {
      // number
      final numBuf = Uint8List.fromList([0x00, ..._f64(3.14)]);
      expect(Amf0Decoder(numBuf).read(), 3.14);

      // boolean true/false
      expect(Amf0Decoder(Uint8List.fromList([0x01, 0x01])).read(), true);
      expect(Amf0Decoder(Uint8List.fromList([0x01, 0x00])).read(), false);

      // string
      final strBuf = _amfString('سلام world');
      expect(Amf0Decoder(strBuf).read(), 'سلام world');

      // null / undefined
      expect(Amf0Decoder(Uint8List.fromList([0x05])).read(), isNull);
      expect(Amf0Decoder(Uint8List.fromList([0x06])).read(), isNull);

      // object with one key
      final objBuf = Uint8List.fromList([
        0x03,
        0x00, 0x01, 0x61, // key "a"
        0x00, ..._f64(42), // value 42.0
        0x00, 0x00, 0x09, // end
      ]);
      expect(Amf0Decoder(objBuf).read(), {'a': 42.0});

      // ECMA array (object terminated by 00 09 after a 4-byte count)
      final ecmaBuf = Uint8List.fromList([
        0x08, 0x00, 0x00, 0x00, 0x01,
        0x00, 0x01, 0x6B, // key "k"
        0x01, 0x01, // value true
        0x00, 0x00, 0x09,
      ]);
      expect(Amf0Decoder(ecmaBuf).read(), {'k': true});

      // strict array of 2 numbers
      final arrBuf = Uint8List.fromList([
        0x0A,
        0x00,
        0x00,
        0x00,
        0x02,
        0x00,
        ..._f64(1),
        0x00,
        ..._f64(2),
      ]);
      expect(Amf0Decoder(arrBuf).read(), [1.0, 2.0]);

      // date
      final dateBuf =
          Uint8List.fromList([0x0B, ..._f64(1700000000000), 0x00, 0x00]);
      expect(Amf0Decoder(dateBuf).read(), 1700000000000.0);

      // long string
      final longBuf = _amfLongString('x' * 300);
      expect(Amf0Decoder(longBuf).read(), 'x' * 300);
    });

    test('throws on unsupported AMF3 marker (0x11) — reported, not crashed',
        () {
      expect(
        () => Amf0Decoder(Uint8List.fromList([0x11])).read(),
        throwsA(isA<FormatException>()),
      );
    });

    test('throws on truncated buffer instead of reading past the end', () {
      expect(
        () => Amf0Decoder(Uint8List.fromList([0x00, 0x01, 0x02])).read(),
        throwsA(isA<FormatException>()),
      );
    });

    test('decodes Persian UTF-8 strings with replacement on invalid bytes', () {
      // valid Persian
      final ok = _amfString('کارگاه');
      expect(Amf0Decoder(ok).read(), 'کارگاه');

      // invalid UTF-8 byte inside a string -> U+FFFD, no throw
      final bad = Uint8List.fromList([
        0x02, 0x00, 0x03, // len 3
        0xFF, 0xFE, 0x61, // invalid, invalid, 'a'
      ]);
      final r = Amf0Decoder(bad).read()! as String;
      expect(r.contains('\uFFFD'), isTrue);
      expect(r.endsWith('a'), isTrue);
    });
  });

  group('Amf0Decoder.decodeTag', () {
    test('decodes a [method, arg0, arg1] script payload', () {
      final body = Uint8List.fromList([
        ..._amfString('playEvent'),
        ..._amfObject({'name': 'userCreated', 'time': 123.0}),
        ..._amfNumber(7),
      ]);
      final values = Amf0Decoder.decodeTag(body);
      expect(values, hasLength(3));
      expect(values[0], 'playEvent');
      expect((values[1]! as Map)['name'], 'userCreated');
      expect(values[2], 7.0);
    });

    test('empty body yields empty list (skipped by caller)', () {
      expect(Amf0Decoder.decodeTag(Uint8List(0)), isEmpty);
    });
  });

  group('iterFlvTags', () {
    test('reads tags with correct type/timestamp/body', () {
      final flv = _buildFlv([
        (0, 18, _amfString('onMetaData')),
        (1500, 9, Uint8List.fromList([0x17, 0x00, 0x00, 0x00])), // video tag
        (3000, 8, Uint8List.fromList([0x2E, 0x00])), // audio tag
      ]);
      final tags = iterFlvTags(flv);
      expect(tags, hasLength(3));
      expect(tags[0].type, 18);
      expect(tags[0].timestampMs, 0);
      expect(tags[1].type, 9);
      expect(tags[1].timestampMs, 1500);
      expect(tags[2].type, 8);
      expect(tags[2].timestampMs, 3000);
    });

    test('throws FormatException on non-FLV data', () {
      expect(
        () => iterFlvTags(Uint8List.fromList([1, 2, 3, 4, 5, 6, 7, 8, 9])),
        throwsA(isA<FormatException>()),
      );
    });

    test('handles a truncated tail without throwing (keeps good tags)', () {
      final flv = _buildFlv([
        (0, 18, _amfString('onMetaData')),
      ]);
      // chop off the last few bytes (simulates a partial write)
      final truncated = Uint8List.sublistView(flv, 0, flv.length - 3);
      final tags = iterFlvTags(truncated);
      expect(tags, hasLength(1)); // the good tag survives
    });

    test('handles timestamp extension byte (ts > 0xFFFFFF)', () {
      // ts = 0x0100_0000 -> ext byte 0x01, low 24 bits 0
      final flv = _buildFlvRaw([
        (18, 0x000000, 0x01, _amfString('onMetaData')),
      ]);
      final tags = iterFlvTags(flv);
      expect(tags[0].timestampMs, 0x01000000);
    });
  });

  group('iterScriptMessages — stability (FINDINGS #9)', () {
    test('one bad AMF0 tag is reported and skipped, rest of file decodes', () {
      final good1 = _amfString('playEvent');
      final bad = Uint8List.fromList([0x11]); // AMF3 marker -> FormatException
      final good2 = _amfString('playEvent');
      final flv = _buildFlv([
        (0, 18, good1),
        (100, 18, bad),
        (200, 18, good2),
      ]);
      final errors = <ParseError>[];
      final messages = iterScriptMessages(
        flv,
        stream: 'test.flv',
        onError: errors.add,
      );
      expect(messages, hasLength(2)); // bad tag skipped, both goods kept
      expect(errors, hasLength(1));
      expect(errors.single.stream, 'test.flv');
      expect(errors.single.timeMs, 100);
      expect(errors.single.error, contains('0x11'));
    });

    test('corrupt FLV header drops the stream via onError, never throws', () {
      final errors = <ParseError>[];
      final messages = iterScriptMessages(
        Uint8List.fromList(List.filled(20, 0xAA)),
        stream: 'corrupt.flv',
        onError: errors.add,
      );
      expect(messages, isEmpty);
      expect(errors, hasLength(1));
      expect(errors.single.timeMs, isNull);
    });

    test('without onError, a bad tag throws (tests may want hard failure)', () {
      final flv = _buildFlv([
        (0, 18, Uint8List.fromList([0x11])),
      ]);
      expect(
        () => iterScriptMessages(flv),
        throwsA(isA<FormatException>()),
      );
    });

    test('ignores audio/video tags (type 8/9) — media layer job', () {
      final flv = _buildFlv([
        (0, 18, _amfString('onMetaData')),
        (100, 9, Uint8List.fromList([0x17])),
        (200, 8, Uint8List.fromList([0x2E])),
      ]);
      final messages = iterScriptMessages(flv);
      expect(messages, hasLength(1)); // only the script tag
      expect(messages.single.$2, 'onMetaData');
    });
  });
}

// ---------------------------------------------------------------- helpers

Uint8List _f64(double v) {
  final b = ByteData(8)..setFloat64(0, v);
  return b.buffer.asUint8List();
}

Uint8List _amfString(String s) => _amfStringUtf8(s);

Uint8List _amfStringUtf8(String s) {
  final encoded = _utf8Bytes(s);
  final out = BytesBuilder()
    ..addByte(0x02)
    ..add([(encoded.length >> 8) & 0xFF, encoded.length & 0xFF])
    ..add(encoded);
  return out.toBytes();
}

Uint8List _amfLongString(String s) {
  final encoded = _utf8Bytes(s);
  final out = BytesBuilder()
    ..addByte(0x0C)
    ..add([
      (encoded.length >> 24) & 0xFF,
      (encoded.length >> 16) & 0xFF,
      (encoded.length >> 8) & 0xFF,
      encoded.length & 0xFF,
    ])
    ..add(encoded);
  return out.toBytes();
}

Uint8List _amfNumber(double v) => Uint8List.fromList([0x00, ..._f64(v)]);

Uint8List _amfObject(Map<String, Object?> fields) {
  final out = BytesBuilder()..addByte(0x03);
  fields.forEach((k, v) {
    final kb = _utf8Bytes(k);
    out
      ..add([(kb.length >> 8) & 0xFF, kb.length & 0xFF])
      ..add(kb)
      ..add(_encodeAmf(v));
  });
  out.add([0x00, 0x00, 0x09]);
  return out.toBytes();
}

Uint8List _encodeAmf(Object? v) {
  if (v is double) return _amfNumber(v);
  if (v is String) return _amfStringUtf8(v);
  if (v is bool) return Uint8List.fromList([0x01, if (v) 1 else 0]);
  if (v is Map) return _amfObject(v.cast<String, Object?>());
  throw UnimplementedError('test helper: encode $v');
}

Uint8List _utf8Bytes(String s) {
  final out = <int>[];
  for (final r in s.runes) {
    if (r < 0x80) {
      out.add(r);
    } else if (r < 0x800) {
      out
        ..add(0xC0 | (r >> 6))
        ..add(0x80 | (r & 0x3F));
    } else if (r < 0x10000) {
      out
        ..add(0xE0 | (r >> 12))
        ..add(0x80 | ((r >> 6) & 0x3F))
        ..add(0x80 | (r & 0x3F));
    } else {
      out
        ..add(0xF0 | (r >> 18))
        ..add(0x80 | ((r >> 12) & 0x3F))
        ..add(0x80 | ((r >> 6) & 0x3F))
        ..add(0x80 | (r & 0x3F));
    }
  }
  return Uint8List.fromList(out);
}

/// Builds a minimal valid FLV from (ts, type, body) tags.
Uint8List _buildFlv(List<(int, int, Uint8List)> tags) {
  final raw = <(int, int, int, Uint8List)>[
    for (final (ts, type, body) in tags)
      (type, ts & 0xFFFFFF, (ts >> 24) & 0xFF, body),
  ];
  return _buildFlvRaw(raw);
}

Uint8List _buildFlvRaw(List<(int, int, int, Uint8List)> tags) {
  final out = BytesBuilder()
    // header: 'FLV' version flags dataOffset(9)
    ..add([0x46, 0x4C, 0x56, 0x01, 0x05])
    ..add([0x00, 0x00, 0x00, 0x09])
    ..add([0x00, 0x00, 0x00, 0x00]); // PreviousTagSize0 = 0
  for (final (type, ts24, tsExt, body) in tags) {
    out
      ..add([type])
      ..add([
        (body.length >> 16) & 0xFF,
        (body.length >> 8) & 0xFF,
        body.length & 0xFF,
      ])
      ..add([
        (ts24 >> 16) & 0xFF,
        (ts24 >> 8) & 0xFF,
        ts24 & 0xFF,
        tsExt,
        0x00, 0x00, 0x00, // streamID, always 0
      ])
      ..add(body);
    final tagSize = 11 + body.length;
    out.add([
      (tagSize >> 24) & 0xFF,
      (tagSize >> 16) & 0xFF,
      (tagSize >> 8) & 0xFF,
      tagSize & 0xFF,
    ]);
  }
  return out.toBytes();
}
