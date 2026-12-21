/// AMF0 (Action Message Format 0) decoder + FLV tag reader.
///
/// Pure Dart, no Flutter or native dependencies — this is the correctness
/// spine of Kargah (DESIGN.md §3, boundary 1). It mirrors the semantics of
/// the reference Python parser (`lib/amf0.py` in the legacy project) and is
/// verified byte-for-byte against it on golden archives.
///
/// Adobe Connect recording archives are zips of per-stream FLV files. Most
/// streams are almost entirely FLV tag type 18 (script data), each holding a
/// sequence of AMF0-encoded values: `[method, arg0, arg1, ...]` — one
/// captured `NetStream.send()` call. Only the presenter streams
/// (`cameraVoip_X_Y.flv`, `screenshare_N_M.flv`) carry real A/V samples
/// (tag type 8/9), which the *media layer* decodes — this module deliberately
/// ignores those tags (they are not "script messages").
///
/// Stability rules (legacy FINDINGS.md #9, non-negotiable):
/// - one malformed/unsupported tag must never abort a file: report it via
///   [ParseErrorSink] and skip it;
/// - a corrupt FLV header drops that one stream, reported, never the archive.
library;

import 'dart:typed_data';

/// A single decode failure, reported (never thrown) so one bad tag cannot
/// take down the whole archive. Mirrors the Python parser's `parse_errors`.
class ParseError {
  /// Creates a parse-error record.
  const ParseError({
    required this.stream,
    required this.timeMs,
    required this.error,
  });

  /// Which stream file the error came from (e.g. `mainstream.flv`).
  final String stream;

  /// Tag timestamp in ms, or null if the failure happened before any tag.
  final int? timeMs;

  /// Human-readable description, e.g. `FormatException: unsupported marker`.
  final String error;

  @override
  String toString() => 'ParseError($stream@$timeMs: $error)';
}

/// Collects [ParseError]s instead of throwing. Pass null to rethrow (used by
/// tests that want hard failures).
typedef ParseErrorSink = void Function(ParseError error);

/// One decoded FLV script-data message: `(tag_time_ms, method, args)`.
typedef ScriptMessage = (int timeMs, Object? method, List<Object?> args);

/// Reads AMF0 values from a byte buffer.
///
/// Supported markers (legacy `lib/amf0.py`): number (0x00), boolean (0x01),
/// string (0x02), object (0x03), null (0x05), undefined (0x06), ECMA array
/// (0x08), strict array (0x0A), date (0x0B), long string (0x0C). AMF3
/// (0x11) is explicitly *not* supported — it is reported as an error and the
/// caller skips the tag (legacy FINDINGS.md #5 open risk).
class Amf0Decoder {
  /// Creates a decoder over [buf].
  Amf0Decoder(this.buf);

  /// The buffer being decoded.
  final Uint8List buf;

  /// Current read position.
  int pos = 0;

  /// Whether the whole buffer has been consumed.
  bool get isDone => pos >= buf.length;

  /// Throws [FormatException] unless at least [n] bytes remain.
  void _require(int n) {
    if (pos + n > buf.length) {
      throw const FormatException('unexpected end of AMF0 buffer');
    }
  }

  /// Reads one AMF0 value.
  ///
  /// Throws [FormatException] on an unsupported/corrupt marker; the caller
  /// ([iterScriptMessages]) catches it, reports it, and skips the tag.
  Object? read() {
    if (pos >= buf.length) {
      throw const FormatException('unexpected end of AMF0 buffer');
    }
    final marker = buf[pos++];
    switch (marker) {
      case 0x00: // number (double, big-endian)
        _require(8);
        final v = ByteData.sublistView(buf, pos, pos + 8).getFloat64(0);
        pos += 8;
        return v;
      case 0x01: // boolean
        return buf[pos++] != 0;
      case 0x02: // string (utf-8, u16 length)
        return _readString16();
      case 0x03: // object
      case 0x08: // ECMA (associative) array
        if (marker == 0x08) {
          _require(4); // approximate count, ignored
          pos += 4;
        }
        return _readKv();
      case 0x05: // null
      case 0x06: // undefined
        return null;
      case 0x0A: // strict array (u32 count)
        _require(4);
        final count = ByteData.sublistView(buf, pos, pos + 4).getUint32(0);
        pos += 4;
        final arr = <Object?>[];
        for (var i = 0; i < count; i++) {
          arr.add(read());
        }
        return arr;
      case 0x0B: // date (f64 ts + i16 tz, tz unused)
        _require(10);
        final v = ByteData.sublistView(buf, pos, pos + 8).getFloat64(0);
        pos += 10;
        return v;
      case 0x0C: // long string (u32 length)
        _require(4);
        final len = ByteData.sublistView(buf, pos, pos + 4).getUint32(0);
        pos += 4;
        _require(len);
        final s = _decodeUtf8(pos, pos + len);
        pos += len;
        return s;
      default:
        throw FormatException(
          'unsupported AMF0 marker '
          '0x${marker.toRadixString(16).padLeft(2, '0')} '
          'at offset ${pos - 1}',
        );
    }
  }

  String _readString16() {
    _require(2);
    final len = ByteData.sublistView(buf, pos, pos + 2).getUint16(0);
    pos += 2;
    _require(len);
    final s = _decodeUtf8(pos, pos + len);
    pos += len;
    return s;
  }

  Map<String, Object?> _readKv() {
    final obj = <String, Object?>{};
    while (true) {
      _require(2);
      final len = ByteData.sublistView(buf, pos, pos + 2).getUint16(0);
      pos += 2;
      _require(len);
      final key = _decodeUtf8(pos, pos + len);
      pos += len;
      if (len == 0 && pos < buf.length && buf[pos] == 0x09) {
        pos++; // end-of-object marker
        return obj;
      }
      obj[key] = read();
    }
  }

  /// UTF-8 decode with replacement semantics (legacy used
  /// `errors="replace"`): a corrupt byte sequence yields U+FFFD instead of
  /// throwing, so one bad string never kills a tag.
  String _decodeUtf8(int start, int end) {
    if (start < 0 || end > buf.length) {
      throw const FormatException('AMF0 string range out of bounds');
    }
    return const Utf8DecoderAllowMalformed()
        .convert(Uint8List.sublistView(buf, start, end));
  }

  /// Decodes all AMF0 values in [body] (one script-data tag payload).
  ///
  /// Returns the value list `[method, arg0, ...]`, or throws [FormatException]
  /// if any value is malformed.
  static List<Object?> decodeTag(Uint8List body) {
    final d = Amf0Decoder(body);
    final values = <Object?>[];
    while (!d.isDone) {
      values.add(d.read());
    }
    return values;
  }
}

/// UTF-8 decoder that replaces invalid sequences instead of throwing.
class Utf8DecoderAllowMalformed {
  /// Creates a malformed-tolerant UTF-8 decoder.
  const Utf8DecoderAllowMalformed();

  /// Converts [bytes], substituting U+FFFD for invalid sequences.
  String convert(Uint8List bytes) {
    final sb = StringBuffer();
    var i = 0;
    while (i < bytes.length) {
      final b = bytes[i];
      if (b < 0x80) {
        sb.writeCharCode(b);
        i++;
      } else if (b >= 0xC2 && b <= 0xDF && i + 1 < bytes.length) {
        final b2 = bytes[i + 1];
        if ((b2 & 0xC0) == 0x80) {
          sb.writeCharCode(((b & 0x1F) << 6) | (b2 & 0x3F));
          i += 2;
        } else {
          sb.writeCharCode(0xFFFD);
          i++;
        }
      } else if (b >= 0xE0 && b <= 0xEF && i + 2 < bytes.length) {
        final b2 = bytes[i + 1];
        final b3 = bytes[i + 2];
        if ((b2 & 0xC0) == 0x80 && (b3 & 0xC0) == 0x80) {
          sb.writeCharCode(
            ((b & 0x0F) << 12) | ((b2 & 0x3F) << 6) | (b3 & 0x3F),
          );
          i += 3;
        } else {
          sb.writeCharCode(0xFFFD);
          i++;
        }
      } else if (b >= 0xF0 && b <= 0xF4 && i + 3 < bytes.length) {
        final b2 = bytes[i + 1];
        final b3 = bytes[i + 2];
        final b4 = bytes[i + 3];
        if ((b2 & 0xC0) == 0x80 && (b3 & 0xC0) == 0x80 && (b4 & 0xC0) == 0x80) {
          final cp = ((b & 0x07) << 18) |
              ((b2 & 0x3F) << 12) |
              ((b3 & 0x3F) << 6) |
              (b4 & 0x3F);
          if (cp > 0x10FFFF) {
            sb.writeCharCode(0xFFFD);
          } else {
            sb.writeCharCode(cp);
          }
          i += 4;
        } else {
          sb.writeCharCode(0xFFFD);
          i++;
        }
      } else {
        sb.writeCharCode(0xFFFD);
        i++;
      }
    }
    return sb.toString();
  }
}

/// One FLV tag: timestamp (ms), type (8=audio, 9=video, 18=script), body.
class FlvTag {
  /// Creates a tag record.
  const FlvTag(this.timestampMs, this.type, this.body);

  /// Tag timestamp in milliseconds.
  final int timestampMs;

  /// FLV tag type: 8 audio, 9 video, 18 script-data.
  final int type;

  /// Raw tag body bytes.
  final Uint8List body;
}

/// Reads every tag from an FLV byte buffer.
///
/// Throws [FormatException] if the data is not a well-formed FLV (bad magic
/// or header) — the caller reports that and drops the
/// stream, never the archive.
List<FlvTag> iterFlvTags(Uint8List data) {
  if (data.length < 9 ||
      data[0] != 0x46 || // 'F'
      data[1] != 0x4C || // 'L'
      data[2] != 0x56) {
    // 'V'
    throw const FormatException('not an FLV file (bad magic)');
  }
  final headerSize = ByteData.sublistView(data, 5, 9).getUint32(0);
  if (headerSize < 9 || headerSize > data.length) {
    throw FormatException('invalid FLV header size $headerSize');
  }
  var pos = headerSize;
  final tags = <FlvTag>[];
  final n = data.length;
  while (pos + 15 <= n) {
    pos += 4; // PreviousTagSize
    if (pos + 11 > n) break;
    final type = data[pos];
    final dataSize =
        (data[pos + 1] << 16) | (data[pos + 2] << 8) | data[pos + 3];
    final ts = (data[pos + 4] << 16) | (data[pos + 5] << 8) | data[pos + 6];
    final tsExt = data[pos + 7];
    final fullTs = (tsExt << 24) | ts;
    final bodyStart = pos + 11;
    final bodyEnd = bodyStart + dataSize;
    // truncated tail: stop, keep what we have
    if (bodyEnd > n) break;
    tags.add(
      FlvTag(fullTs, type, Uint8List.sublistView(data, bodyStart, bodyEnd)),
    );
    pos = bodyEnd;
  }
  return tags;
}

/// Decodes every script-data (type 18) tag in [data] into
/// `(timeMs, method, args)` messages.
///
/// A malformed tag is reported to [onError] (if given) and skipped; without
/// [onError] it throws (tests may want that). Corrupt/unsupported AMF0 never
/// aborts the rest of the file.
List<ScriptMessage> iterScriptMessages(
  Uint8List data, {
  String stream = '?',
  ParseErrorSink? onError,
}) {
  final messages = <ScriptMessage>[];
  final List<FlvTag> tags;
  try {
    tags = iterFlvTags(data);
  } on FormatException catch (e) {
    if (onError == null) rethrow;
    onError(ParseError(stream: stream, timeMs: null, error: e.message));
    return messages;
  }
  for (final tag in tags) {
    if (tag.type != 18) continue; // audio/video tags are the media layer's job
    try {
      final values = Amf0Decoder.decodeTag(tag.body);
      if (values.isEmpty) continue;
      messages.add((tag.timestampMs, values.first, values.sublist(1)));
    } on FormatException catch (e) {
      if (onError == null) rethrow;
      onError(
        ParseError(stream: stream, timeMs: tag.timestampMs, error: e.message),
      );
    }
  }
  return messages;
}
