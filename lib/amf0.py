"""Minimal AMF0 decoder + FLV tag reader.

Adobe Connect's pod/sync "streams" (ftchat0.flv, ftcontent1.flv, mainstream.flv,
transcriptstream.flv, indexstream.flv, ftstage2.flv, ...) are plain FLV
containers whose payload is almost entirely FLV tag type 18 (script-data /
"onData"), each one holding a sequence of AMF0-encoded values: typically
[methodName, arg0, arg1, ...] - exactly the RTMP NetStream.send() calls the
live meeting room made in real time, now stored in the recording.

Only the dedicated per-presenter stream (e.g. cameraVoip_0_3.flv) carries
real tag type 8/9 (audio/video) payloads with actual encoded samples.

IMPORTANT: the matching <stream>.xml files in an export are a *textual*
re-serialization of this same binary data - and in a hand-sanitized archive
the XML can have names/text blanked out while the original FLV binary still
has everything. Decode the FLV directly when you need the authoritative /
unredacted data.
"""
import struct


def read_amf0(buf, pos):
    marker = buf[pos]
    pos += 1
    if marker == 0x00:  # number (double)
        val = struct.unpack_from(">d", buf, pos)[0]
        return val, pos + 8
    if marker == 0x01:  # boolean
        return buf[pos] != 0, pos + 1
    if marker == 0x02:  # string
        ln = struct.unpack_from(">H", buf, pos)[0]
        pos += 2
        return buf[pos:pos + ln].decode("utf-8", errors="replace"), pos + ln
    if marker == 0x03:  # anonymous object
        return _read_kv(buf, pos)
    if marker == 0x05:  # null
        return None, pos
    if marker == 0x06:  # undefined
        return None, pos
    if marker == 0x08:  # ECMA (associative) array
        pos += 4  # approximate count, ignored - terminated by 00 00 09 anyway
        return _read_kv(buf, pos)
    if marker == 0x0A:  # strict array
        count = struct.unpack_from(">I", buf, pos)[0]
        pos += 4
        arr = []
        for _ in range(count):
            v, pos = read_amf0(buf, pos)
            arr.append(v)
        return arr, pos
    if marker == 0x0B:  # date
        ts = struct.unpack_from(">d", buf, pos)[0]
        pos += 8 + 2  # + timezone (unused)
        return ts, pos
    if marker == 0x0C:  # long string
        ln = struct.unpack_from(">I", buf, pos)[0]
        pos += 4
        return buf[pos:pos + ln].decode("utf-8", errors="replace"), pos + ln
    raise ValueError(f"unsupported AMF0 marker 0x{marker:02x} at offset {pos - 1}")


def _read_kv(buf, pos):
    obj = {}
    while True:
        ln = struct.unpack_from(">H", buf, pos)[0]
        pos += 2
        key = buf[pos:pos + ln].decode("utf-8", errors="replace")
        pos += ln
        if ln == 0 and buf[pos] == 0x09:
            return obj, pos + 1
        val, pos = read_amf0(buf, pos)
        obj[key] = val


def iter_flv_tags(path):
    """Yield (timestamp_ms, tag_type, body_bytes) for every tag in an FLV file.
    tag_type: 8=audio, 9=video, 18=script-data(AMF0)."""
    data = open(path, "rb").read()
    if data[:3] != b"FLV":
        raise ValueError(f"{path}: not an FLV file (header={data[:3]!r})")
    header_size = struct.unpack(">I", data[5:9])[0]
    pos = header_size
    n = len(data)
    while pos + 15 <= n:
        pos += 4  # PreviousTagSize
        if pos + 11 > n:
            break
        tag_type = data[pos]
        data_size = int.from_bytes(data[pos + 1:pos + 4], "big")
        ts = int.from_bytes(data[pos + 4:pos + 7], "big")
        ts_ext = data[pos + 7]
        full_ts = (ts_ext << 24) | ts
        body_start = pos + 11
        body = data[body_start:body_start + data_size]
        pos = body_start + data_size
        yield full_ts, tag_type, body


def iter_script_messages(path, on_error=None):
    """Yield (tag_time_ms, method, args[]) for every script-data tag -
    the FLV-binary equivalent of parse_xml_archive's XML message reader.

    A single malformed/unsupported tag (e.g. an AMF3 switch marker - see
    docs/FINDINGS.md's open AMF3 risk) must not take down parsing of the
    rest of the file. If `on_error` is given, decode failures on one tag are
    reported to it (`on_error(tag_time_ms, exception)`) and that tag is
    skipped; otherwise the exception propagates (useful for tests/debugging
    that want a hard failure)."""
    for ts, tag_type, body in iter_flv_tags(path):
        if tag_type != 18:
            continue
        try:
            values = []
            p = 0
            while p < len(body):
                v, p = read_amf0(body, p)
                values.append(v)
        except Exception as e:  # noqa: BLE001 - deliberately broad, see docstring
            if on_error is None:
                raise
            on_error(ts, e)
            continue
        if not values:
            continue
        method, args = values[0], values[1:]
        yield ts, method, args
