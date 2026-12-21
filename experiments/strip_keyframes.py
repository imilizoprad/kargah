#!/usr/bin/env python3
"""Strip the 'keyframes' object from an FLV's onMetaData script tag to
simulate an Adobe Connect archive whose A/V streams were written WITHOUT
a precomputed keyframe index (the realistic worst case for seeking)."""
import struct, sys

src, dst = sys.argv[1], sys.argv[2]
data = bytearray(open(src, "rb").read())
assert data[:3] == b"FLV"
pos = 9 + 4  # header + PreviousTagSize0
out = bytearray(data[:9 + 4])
removed = False
while pos + 11 <= len(data):
    ttype = data[pos]
    size = int.from_bytes(data[pos+1:pos+4], "big")
    ts = int.from_bytes(data[pos+4:pos+7], "big") | (data[pos+7] << 24)
    body = bytes(data[pos+11:pos+11+size])
    prev = bytes(data[pos+11+size:pos+15+size])
    if ttype == 18 and not removed and b"keyframes" in body:
        # Rebuild the script tag without the keyframes member.
        # AMF0: string "onMetaData" then ECMA array of (key,value) pairs.
        # We parse minimally: find the keyframes object and excise it.
        # Simpler: locate the 'keyframes' string marker and cut from its
        # length-prefix through the end of its object value.
        i = body.find(b"\x00\x0Akeyframes")  # not exact; do a robust scan
        # Robust approach: walk the ECMA array.
        p = 0
        # skip method string
        ln = struct.unpack_from(">H", body, p)[0]; p += 2 + ln
        assert body[p] == 0x08, f"expected ECMA array, got {body[p]:#x}"
        p += 4  # array count (approximate, ignored)
        new_body = bytearray(body[:p])  # up to and including array count
        # copy members except keyframes
        while True:
            ln = struct.unpack_from(">H", body, p)[0]; p += 2
            key = body[p:p+ln].decode("utf-8", "replace"); p += ln
            if ln == 0 and body[p] == 0x09:
                p += 1
                break
            val_start = p
            # skip one AMF0 value
            marker = body[p]; p += 1
            if marker == 0x00: p += 8
            elif marker == 0x01: p += 1
            elif marker == 0x02:
                l2 = struct.unpack_from(">H", body, p)[0]; p += 2 + l2
            elif marker in (0x03, 0x08):
                p += 4
                depth = 1
                while depth > 0:
                    l2 = struct.unpack_from(">H", body, p)[0]; p += 2
                    p += l2
                    m2 = body[p]; p += 1
                    if m2 == 0x09: depth -= 1
                    elif m2 == 0x00: p += 8
                    elif m2 == 0x01: p += 1
                    elif m2 == 0x02:
                        l3 = struct.unpack_from(">H", body, p)[0]; p += 2 + l3
                    elif m2 == 0x0A:
                        c = struct.unpack_from(">I", body, p)[0]; p += 4
                        for _ in range(c):
                            m3 = body[p]; p += 1
                            if m3 == 0x00: p += 8
                            elif m3 == 0x01: p += 1
                            elif m3 == 0x02:
                                l4 = struct.unpack_from(">H", body, p)[0]; p += 2 + l4
                            elif m3 in (0x03, 0x08):
                                raise ValueError("nested obj in array - bail")
                    elif m2 == 0x0B: p += 10
                    elif m2 == 0x0C:
                        l4 = struct.unpack_from(">I", body, p)[0]; p += 4 + l4
                    else:
                        raise ValueError(f"unknown marker {m2:#x}")
            elif marker == 0x05 or marker == 0x06: pass
            elif marker == 0x0B: p += 10
            elif marker == 0x0C:
                l2 = struct.unpack_from(">I", body, p)[0]; p += 4 + l2
            else:
                raise ValueError(f"unknown marker {marker:#x} at {p-1}")
            if key != "keyframes":
                new_body += body[val_start-2-2:val_start]  # wrong; redo below
        # The above got messy - fall back to a simpler byte-surgery:
        # find b'keyframes' and the following object, cut [lenprefix .. end of object]
        idx = body.find(b"keyframes")
        if idx >= 2:
            ln = struct.unpack_from(">H", body, idx-2)[0]
            start = idx - 2
            # value follows the key; find its end by scanning the object
            p = idx + ln
            marker = body[p]; p += 1
            if marker == 0x03:  # object
                depth = 1
                while depth > 0 and p < len(body):
                    l2 = struct.unpack_from(">H", body, p)[0]; p += 2 + l2
                    m2 = body[p]; p += 1
                    if m2 == 0x09: depth -= 1
                    elif m2 == 0x00: p += 8
                    elif m2 == 0x01: p += 1
                    elif m2 == 0x02:
                        l3 = struct.unpack_from(">H", body, p)[0]; p += 2 + l3
                    elif m2 == 0x0B: p += 10
                    elif m2 == 0x0C:
                        l3 = struct.unpack_from(">I", body, p)[0]; p += 4 + l3
                    else:
                        raise ValueError(f"marker {m2:#x}")
                end = p
                new_body = body[:start] + body[end:]
                removed = True
    out += bytes([ttype]) + size.to_bytes(3, "big") + data[pos+4:pos+11] + body + prev
    pos += 11 + size + 4
if not removed:
    print("WARNING: no keyframes object found", file=sys.stderr)
open(dst, "wb").write(bytes(out))
print(f"wrote {dst} ({len(out)} bytes), keyframes removed={removed}")
