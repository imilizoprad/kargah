#!/usr/bin/env python3
"""Build FLV files with arbitrary A/V tag payloads (golden-data tool).
Used to test decoder stacks on codec samples we cannot get from ffmpeg
(no VP6 encoder exists upstream anymore)."""
import struct

def flv_header():
    return b"FLV" + bytes([0x01, 0x05]) + struct.pack(">I", 9)

class FlvWriter:
    def __init__(self, has_audio=False, has_video=False):
        self.data = bytearray(flv_header())
        self.data += struct.pack(">I", 0)  # prev tag size 0
    def tag(self, ttype, ts_ms, body):
        hdr = bytes([ttype]) + len(body).to_bytes(3, "big") + (ts_ms & 0xFFFFFF).to_bytes(3, "big") + bytes([(ts_ms >> 24) & 0xFF])
        self.data += hdr + body
        self.data += struct.pack(">I", 11 + len(body))
    def write(self, path):
        open(path, "wb").write(bytes(self.data))

def amf0_number(v):  return b"\x00" + struct.pack(">d", v)
def amf0_bool(v):    return b"\x01" + bytes([1 if v else 0])
def amf0_str(s):
    b = s.encode("utf-8"); return b"\x02" + struct.pack(">H", len(b)) + b
def amf0_ecma_array(fields):  # fields: list[(key, amf0bytes)]
    out = b"\x08" + struct.pack(">I", len(fields))
    for k, v in fields:
        out += struct.pack(">H", len(k.encode())) + k.encode() + v
    out += b"\x00\x09"
    return out

def script_tag(method, *args):
    body = amf0_str(method)
    for a in args: body += a
    return body
