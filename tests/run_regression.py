#!/usr/bin/env python3
"""
connect2mp4 regression test suite.

Covers:
  1. Every checked-in real session fixture under `sessions/*/extracted` (when
     present on disk): strict-JSON output, fixture byte-stability, scene invariants,
     asset resolution, headless player smoke test, and short capture+mux render.
  2. Synthetic binary AMF0/FLV full-feature archive (Persian + English attendees,
     Persian RTL chat, multi-pod room geometry, shared PDF + vector strokes,
     screen share video + cursor feed, audible 440Hz presenter mic stream):
       - `--verbose` diagnostics across every position and pipeline stage
       - `connect2mp4.py render` end-to-end + StageCache reuse + audio non-silence
       - `connect2mp4.py play` live HTTP byte-range server (`206 Partial Content`,
         `302` root redirect, `416` range bounds, `403` traversal protection) +
         real Chromium interactive viewer playback, speed control, drawer search,
         and responsive viewport scaling with zero console/page errors
       - `connect2mp4.py` Interactive Studio CLI workflows (verbose toggle,
         archive inspection, doctor, clean exit)
  3. Windows cp1252 subprocess byte-decoding regression check + synthetic
     corrupt-FLV / bad-AMF0 error isolation checks.

Usage:
    python3 tests/run_regression.py
Exit code 0 = all passed, 1 = at least one failure.
"""
import glob
import http.client
import http.server
import json
import os
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import wave
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

import parse_connect_archive as pca  # noqa: E402
from amf0 import iter_script_messages  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "render"))
import scene_model  # noqa: E402
import assets  # noqa: E402
import share_annotations  # noqa: E402
import capture  # noqa: E402
import mux  # noqa: E402

sys.path.insert(0, ROOT)
from cli import doctor as cli_doctor  # noqa: E402
from cli import play as cli_play  # noqa: E402
from cli import ui as cli_ui  # noqa: E402

failures = []


def check(label, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {label}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(label)


# ---------------------------------------------------------------- binary AMF0/FLV synthesizer

def _encode_amf0(val):
    if val is None:
        return b"\x05"
    if isinstance(val, bool):
        return b"\x01" + (b"\x01" if val else b"\x00")
    if isinstance(val, (int, float)):
        return b"\x00" + struct.pack(">d", float(val))
    if isinstance(val, str):
        b = val.encode("utf-8")
        if len(b) < 65536:
            return b"\x02" + struct.pack(">H", len(b)) + b
        return b"\x0c" + struct.pack(">I", len(b)) + b
    if isinstance(val, (list, tuple)):
        body = b"".join(_encode_amf0(x) for x in val)
        return b"\x0a" + struct.pack(">I", len(val)) + body
    if isinstance(val, dict):
        parts = [b"\x03"]
        for k, v in val.items():
            kb = str(k).encode("utf-8")
            parts.append(struct.pack(">H", len(kb)) + kb + _encode_amf0(v))
        parts.append(b"\x00\x00\x09")
        return b"".join(parts)
    raise TypeError(f"unsupported type for AMF0 test encoder: {type(val)}")


def write_script_flv(path, messages):
    """Write a valid FLV binary containing tag-18 script messages `[(ts_ms, method, args...)]`."""
    chunks = [b"FLV\x01\x00" + struct.pack(">I", 9) + b"\x00\x00\x00\x00"]
    for item in messages:
        ts_ms = int(item[0])
        values = list(item[1:])
        body = b"".join(_encode_amf0(v) for v in values)
        ts_low = ts_ms & 0xFFFFFF
        ts_ext = (ts_ms >> 24) & 0xFF
        tag_hdr = (
            bytes([18])
            + len(body).to_bytes(3, "big")
            + ts_low.to_bytes(3, "big")
            + bytes([ts_ext])
            + b"\x00\x00\x00"
        )
        tag = tag_hdr + body
        chunks.append(tag + struct.pack(">I", len(tag)))
    with open(path, "wb") as f:
        f.write(b"".join(chunks))


def build_synthetic_session_bundle(dest_dir):
    """Build a complete, realistic multi-pod Adobe Connect archive (both extracted
    directory AND `.zip` + companion PDF slide deck) including Persian text,
    440Hz audible presenter audio FLV, and animated screenshare video FLV."""
    extract_dir = os.path.join(dest_dir, "extracted")
    os.makedirs(extract_dir, exist_ok=True)

    # 1. mainstream.flv (room 791x560, pods: Share=20, Video=21, Attendees=22, Chat=23)
    write_script_flv(os.path.join(extract_dir, "mainstream.flv"), [
        (0, "onMetaData", {"duration": 4.0, "videocodecid": 0, "audiocodecid": 0}),
        (0, "playEvent", {"name": "roomManagerSerialized", "id": 1, "time": 0}, {
            "roomSize": {"w": 791, "h": 560},
            "isBreakoutSession": False,
            "usePresentersOnlyArea": False,
        }),
        (0, "playEvent", {"name": "podManagerSerialized", "id": 2, "time": 0}, {
            "pods": {
                "20": {"name": "ارائه اسلاید (Slides)", "type": "FtContent"},
                "21": {"name": "وب‌کم استاد", "type": "FtStage"},
                "22": {"name": "حاضران کلاس", "type": "FtPeopleList"},
                "23": {"name": "گفتگوی کلاسی", "type": "FtChat"},
            },
        }),
        (0, "playEvent", {"name": "layoutManagerSerialized", "id": 3, "time": 0}, {
            "layouts": {
                "L1": {
                    "modules": {
                        "20": {"x": 0, "y": 0, "w": 555, "h": 560, "depth": 2, "indexInfo": {"fileName": "ftcontent1", "type": "FtContent"}},
                        "21": {"x": 560, "y": 0, "w": 231, "h": 170, "depth": 3, "indexInfo": {"fileName": "ftstage2", "type": "FtStage"}},
                        "22": {"x": 560, "y": 175, "w": 231, "h": 155, "depth": 4, "indexInfo": {"type": "FtPeopleList"}},
                        "23": {"x": 560, "y": 335, "w": 231, "h": 225, "depth": 5, "indexInfo": {"fileName": "ftchat0", "type": "FtChat"}},
                    },
                },
            },
        }),
        (100, "playEvent", {"name": "userCreated", "id": 4, "time": 100}, {
            "id": 101, "email": "prof@uni.edu", "fullName": "دکتر احمدی (Dr. Ahmadi)", "role": "host",
        }),
        (250, "playEvent", {"name": "userCreated", "id": 5, "time": 250}, {
            "id": 102, "email": "sara@uni.edu", "fullName": "سارا رضایی", "role": "participant",
        }),
        (300, "playEvent", {"name": "ContentManagerId_Mainstream", "id": 6, "time": 300}, "setContentSo", [
            {"code": "change", "name": "13", "newValue": {
                "shareType": "document",
                "documentDescriptor": {"downloadUrl": "/system/download?name=alg_slides.pdf"},
            }},
            {"code": "change", "name": "14", "newValue": {
                "shareType": "screen",
                "screenDescriptor": {"streamID": "screenshare_1", "pubUserID": 101},
            }},
        ]),
        (300, "playEvent", {"name": "StreamManagerId_Mainstream", "id": 7, "time": 300}, "streamAdded", [
            {"streamId": "cameraVoip_0", "streamName": "/cameraVoip_0_1", "streamType": "cameraVoip", "streamPublisherID": 101, "startTime": 300},
        ]),
        (2200, "playEvent", {"name": "StreamManagerId_Mainstream", "id": 8, "time": 2200}, "streamAdded", [
            {"streamId": "screenshare_1", "streamName": "/screenshare_1_2", "streamType": "screenshare", "streamPublisherID": 101, "startTime": 2200},
        ]),
        (3950, "playEvent", {"name": "StreamManagerId_Mainstream", "id": 9, "time": 3950}, "streamRemoved", [
            {"streamId": "screenshare_1", "streamName": "/screenshare_1_2", "streamType": "screenshare", "streamPublisherID": 101},
        ]),
        (3980, "playEvent", {"name": "StreamManagerId_Mainstream", "id": 10, "time": 3980}, "streamRemoved", [
            {"streamId": "cameraVoip_0", "streamName": "/cameraVoip_0_1", "streamType": "cameraVoip", "streamPublisherID": 101},
        ]),
    ])

    # 2. transcriptstream.flv (chat + room layout)
    write_script_flv(os.path.join(extract_dir, "transcriptstream.flv"), [
        (500, "playEvent", {"iconType": "chat", "time": 500, "name": "دکتر احمدی", "label": "سلام به همگی، خوش آمدید به جلسه «الگوریتم»!"}),
        (1600, "playEvent", {"iconType": "chat", "time": 1600, "name": "سارا رضایی", "label": "سلام استاد، صدا و تصویر عالی است 🙏"}),
        (2600, "playEvent", {"iconType": "chat", "time": 2600, "name": "Dr. Ahmadi", "label": "Switching to live code screen share now."}),
    ])

    # 3. ftchat0.flv
    write_script_flv(os.path.join(extract_dir, "ftchat0.flv"), [
        (100, "playEvent", {"name": "podEvent", "id": 1, "time": 100}, "__registerSo__", [{"soName": "public/all/23_chat"}]),
        (500, "playEvent", {"name": "chatEvent", "id": 2, "time": 500}, "setHistory", [
            {"fromName": "دکتر احمدی", "fromPID": 101, "text": "سلام به همگی!", "when": 1700000000000},
        ]),
    ])

    # 4. ftcontent1.flv (PDF share ctID=13 with stroke + page turn -> screen share ctID=14 + cursor)
    #    Shape records use the OLD project's data model: NUMERIC shape ids and
    #    x/y/width/height boxes in content pixels (the 800x600 canvas), with
    #    pts 0..1 box-relative - the same values the paired ftcontent1.xml
    #    (old dump format) carries, so both sources agree.
    write_script_flv(os.path.join(extract_dir, "ftcontent1.flv"), [
        (200, "playEvent", {"name": "podEvent", "id": 1, "time": 200}, "__registerSo__", [{"soName": "presenters/all/20_Content"}]),
        (350, "playEvent", {"name": "shareEv", "id": 2, "time": 350}, "setContentSo", [
            {"code": "change", "name": "sharerID", "newValue": 101},
            {"code": "change", "name": "ctID", "newValue": 13},
        ]),
        (400, "playEvent", {"name": "wbEv", "id": 3, "time": 400}, "setWBSo", [
            {"code": "change", "name": "nativeWidth", "newValue": 800},
            {"code": "change", "name": "nativeHeight", "newValue": 600},
            {"code": "change", "name": "currentPage", "newValue": 0},
        ]),
        (700, "playEvent", {"name": "strokeEv", "id": 4, "time": 700}, "set_WB_So_0", [
            {"code": "change", "name": "101", "newValue": {
                "type": "pencil", "strokeCol": 0xE03131, "strokeWeight": 4, "alpha": 0.95,
                "x": 120, "y": 180, "width": 480, "height": 60,
                "pts": [{"x": 0.0, "y": 0.0}, {"x": 0.5, "y": 0.9}, {"x": 1.0, "y": 0.1}],
            }},
        ]),
        (1400, "playEvent", {"name": "wbPageEv", "id": 5, "time": 1400}, "setWBSo", [
            {"code": "change", "name": "currentPage", "newValue": 1},
        ]),
        # page 1: every shape kind the renderer supports + a deletion
        (1500, "playEvent", {"name": "wbEv2", "id": 9, "time": 1500}, "set_WB_So_1", [
            {"code": "change", "name": "201", "newValue": {
                "type": "pencil", "strokeCol": 0x2E3440, "strokeWeight": 5, "alpha": 1.0,
                "x": 440, "y": 90, "width": 240, "height": 45,
                "pts": [{"x": 0.0, "y": 0.0}, {"x": 0.5, "y": 0.8}, {"x": 1.0, "y": 0.2}],
            }},
        ]),
        (1550, "playEvent", {"name": "wbEv3", "id": 10, "time": 1550}, "set_WB_So_1", [
            {"code": "change", "name": "202", "newValue": {
                "type": "rect", "strokeCol": 0x5E81AC, "strokeWeight": 3, "fillCol": -1,
                "x": 64, "y": 48, "width": 240, "height": 120,
                "pts": [{"x": 0.0, "y": 0.0}, {"x": 1.0, "y": 1.0}],
            }},
        ]),
        (1650, "playEvent", {"name": "wbEv4", "id": 11, "time": 1650}, "set_WB_So_1", [
            {"code": "change", "name": "203", "newValue": {
                "type": "ellipse", "strokeCol": 0xBF616A, "strokeWeight": 3,
                "fillCol": 0xA3BE8C, "alpha": 0.5,
                "x": 80, "y": 360, "width": 200, "height": 150,
                "pts": [{"x": 0.0, "y": 0.0}, {"x": 1.0, "y": 1.0}],
            }},
        ]),
        (1750, "playEvent", {"name": "wbEv5", "id": 12, "time": 1750}, "set_WB_So_1", [
            {"code": "change", "name": "204", "newValue": {
                "type": "text", "strokeCol": 0xD08770, "strokeWeight": 2,
                "htmlText": "Hello <b>beast</b>",
                "x": 300, "y": 250, "width": 200, "height": 100,
                "pts": [{"x": 0.5, "y": 0.5}],
            }},
        ]),
        (1850, "playEvent", {"name": "wbEv6", "id": 13, "time": 1850}, "set_WB_So_1", [
            {"code": "change", "name": "205", "newValue": {
                "type": "pencil", "strokeCol": 0xEBBF6A, "strokeWeight": 6,
                "x": 400, "y": 450, "width": 2, "height": 2,
                "pts": [{"x": 0.5, "y": 0.5}],
            }},
        ]),
        (2000, "playEvent", {"name": "wbEv7", "id": 14, "time": 2000}, "set_WB_So_1", [
            {"code": "delete", "name": "201"},
        ]),
        (2300, "playEvent", {"name": "shareEv2", "id": 6, "time": 2300}, "setContentSo", [
            {"code": "change", "name": "sharerID", "newValue": 101},
            {"code": "change", "name": "ctID", "newValue": 14},
        ]),
        (2600, "playEvent", {"name": "curEv1", "id": 7, "time": 2600}, "handleRecordingCursorDataMessage", {
            "x": 0.42, "y": 0.55, "btn": 0, "cursor": 1,
        }),
        (3100, "playEvent", {"name": "curEv2", "id": 8, "time": 3100}, "handleRecordingCursorDataMessage", {
            "x": 0.62, "y": 0.38, "btn": 1, "cursor": 1,
        }),
    ])

    # 4b. The SAME share-pod events as the OLD project's dump format
    #     (mainstream.xml + ftcontent1.xml). The annotation extractor
    #     (render/share_annotations.py) parses these with the old project's
    #     verbatim regexes - this is the annotation data path, exactly like
    #     the old connect2mp4 consumed recordings.
    mainstream_xml = """<?xml version="1.0" encoding="utf-8"?>
<mainstream>
<Message time="300"><Object><code><![CDATA[change]]></code><name><![CDATA[13]]></name><newValue><![CDATA[<ctID><![CDATA[13]]></ctID><theName><![CDATA[alg_slides.pdf]]></theName><shareType><![CDATA[document]]></shareType><contentW><![CDATA[800]]></contentW><contentH><![CDATA[600]]></contentH><playbackFileName><![CDATA[/p123456/output/alg_slides.pdf?download=alg_slides.pdf]]></playbackFileName>]]></newValue></Object><String><![CDATA[setContentSo]]></String></Message>
<Message time="300"><Object><code><![CDATA[change]]></code><name><![CDATA[14]]></name><newValue><![CDATA[<ctID><![CDATA[14]]></ctID><theName><![CDATA[Screen Share]]></theName><shareType><![CDATA[screen]]></shareType><contentW><![CDATA[0]]></contentW><contentH><![CDATA[0]]></contentH>]]></newValue></Object><String><![CDATA[setContentSo]]></String></Message>
<Message time="300"><Object><streamName><![CDATA[/cameraVoip_0_1]]></streamName><streamType><![CDATA[cameraVoip]]></streamType></Object><String><![CDATA[streamAdded]]></String></Message>
<Message time="2200"><Object><streamName><![CDATA[/screenshare_1_2]]></streamName><streamType><![CDATA[screenshare]]></streamType></Object><String><![CDATA[streamAdded]]></String></Message>
<Message time="3950"><Object><streamName><![CDATA[/screenshare_1_2]]></streamName><streamType><![CDATA[screenshare]]></streamType></Object><String><![CDATA[streamRemoved]]></String></Message>
</mainstream>
"""
    ftcontent_xml = """<?xml version="1.0" encoding="utf-8"?>
<ftcontent1>
<Message time="350"><Object><code><![CDATA[change]]></code><name><![CDATA[sharerID]]></name><newValue><![CDATA[101]]></newValue></Object><Object><code><![CDATA[change]]></code><name><![CDATA[ctID]]></name><newValue><![CDATA[13]]></newValue></Object><String><![CDATA[setContentSo]]></String></Message>
<Message time="400"><Object><code><![CDATA[change]]></code><name><![CDATA[nativeWidth]]></name><newValue><![CDATA[800]]></newValue></Object><Object><code><![CDATA[change]]></code><name><![CDATA[nativeHeight]]></name><newValue><![CDATA[600]]></newValue></Object><Object><code><![CDATA[change]]></code><name><![CDATA[currentPage]]></name><newValue><![CDATA[0]]></newValue></Object><String><![CDATA[setWBSo]]></String></Message>
<Message time="700"><Object><code><![CDATA[change]]></code><name><![CDATA[101]]></name><newValue><pts><x><![CDATA[0.0]]></x><y><![CDATA[0.0]]></y><x><![CDATA[0.5]]></x><y><![CDATA[0.9]]></y><x><![CDATA[1.0]]></x><y><![CDATA[0.1]]></y></pts><type><![CDATA[pencil]]></type><x><![CDATA[120]]></x><y><![CDATA[180]]></y><width><![CDATA[480]]></width><height><![CDATA[60]]></height><strokeCol><![CDATA[14692657]]></strokeCol><strokeWeight><![CDATA[4]]></strokeWeight><alpha><![CDATA[0.95]]></alpha></newValue></Object><String><![CDATA[set_WB_So_0]]></String></Message>
<Message time="1400"><Object><code><![CDATA[change]]></code><name><![CDATA[currentPage]]></name><newValue><![CDATA[1]]></newValue></Object><String><![CDATA[setWBSo]]></String></Message>
<Message time="1500"><Object><code><![CDATA[change]]></code><name><![CDATA[201]]></name><newValue><pts><x><![CDATA[0.0]]></x><y><![CDATA[0.0]]></y><x><![CDATA[0.5]]></x><y><![CDATA[0.8]]></y><x><![CDATA[1.0]]></x><y><![CDATA[0.2]]></y></pts><type><![CDATA[pencil]]></type><x><![CDATA[440]]></x><y><![CDATA[90]]></y><width><![CDATA[240]]></width><height><![CDATA[45]]></height><strokeCol><![CDATA[3029568]]></strokeCol><strokeWeight><![CDATA[5]]></strokeWeight><alpha><![CDATA[1.0]]></alpha></newValue></Object><String><![CDATA[set_WB_So_1]]></String></Message>
<Message time="1550"><Object><code><![CDATA[change]]></code><name><![CDATA[202]]></name><newValue><pts><x><![CDATA[0.0]]></x><y><![CDATA[0.0]]></y><x><![CDATA[1.0]]></x><y><![CDATA[1.0]]></y></pts><type><![CDATA[rect]]></type><x><![CDATA[64]]></x><y><![CDATA[48]]></y><width><![CDATA[240]]></width><height><![CDATA[120]]></height><strokeCol><![CDATA[6194604]]></strokeCol><strokeWeight><![CDATA[3]]></strokeWeight><fillCol><![CDATA[-1]]></fillCol></newValue></Object><String><![CDATA[set_WB_So_1]]></String></Message>
<Message time="1650"><Object><code><![CDATA[change]]></code><name><![CDATA[203]]></name><newValue><pts><x><![CDATA[0.0]]></x><y><![CDATA[0.0]]></y><x><![CDATA[1.0]]></x><y><![CDATA[1.0]]></y></pts><type><![CDATA[ellipse]]></type><x><![CDATA[80]]></x><y><![CDATA[360]]></y><width><![CDATA[200]]></width><height><![CDATA[150]]></height><strokeCol><![CDATA[12445258]]></strokeCol><strokeWeight><![CDATA[3]]></strokeWeight><fillCol><![CDATA[10737548]]></fillCol><alpha><![CDATA[0.5]]></alpha></newValue></Object><String><![CDATA[set_WB_So_1]]></String></Message>
<Message time="1750"><Object><code><![CDATA[change]]></code><name><![CDATA[204]]></name><newValue><pts><x><![CDATA[0.5]]></x><y><![CDATA[0.5]]></y></pts><type><![CDATA[text]]></type><x><![CDATA[300]]></x><y><![CDATA[250]]></y><width><![CDATA[200]]></width><height><![CDATA[100]]></height><strokeCol><![CDATA[13668752]]></strokeCol><strokeWeight><![CDATA[2]]></strokeWeight><htmlText><![CDATA[Hello <b>beast</b>]]></htmlText></newValue></Object><String><![CDATA[set_WB_So_1]]></String></Message>
<Message time="1850"><Object><code><![CDATA[change]]></code><name><![CDATA[205]]></name><newValue><pts><x><![CDATA[0.5]]></x><y><![CDATA[0.5]]></y></pts><type><![CDATA[pencil]]></type><x><![CDATA[400]]></x><y><![CDATA[450]]></y><width><![CDATA[2]]></width><height><![CDATA[2]]></height><strokeCol><![CDATA[15450730]]></strokeCol><strokeWeight><![CDATA[6]]></strokeWeight></newValue></Object><String><![CDATA[set_WB_So_1]]></String></Message>
<Message time="2000"><Object><code><![CDATA[delete]]></code><name><![CDATA[201]]></name><newValue></newValue></Object><String><![CDATA[set_WB_So_1]]></String></Message>
<Message time="2300"><Object><code><![CDATA[change]]></code><name><![CDATA[sharerID]]></name><newValue><![CDATA[101]]></newValue></Object><Object><code><![CDATA[change]]></code><name><![CDATA[ctID]]></name><newValue><![CDATA[14]]></newValue></Object><String><![CDATA[setContentSo]]></String></Message>
</ftcontent1>
"""
    with open(os.path.join(extract_dir, "mainstream.xml"), "w", encoding="utf-8") as f:
        f.write(mainstream_xml)
    with open(os.path.join(extract_dir, "ftcontent1.xml"), "w", encoding="utf-8") as f:
        f.write(ftcontent_xml)

    # 5. Real FLV audio + video streams via ffmpeg (if installed)
    if shutil.which("ffmpeg"):
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=22050:duration=3.8",
            "-c:a", "nellymoser", os.path.join(extract_dir, "cameraVoip_0_1.flv"),
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc=size=640x400:rate=10:duration=2.0",
            "-an", "-c:v", "flv", os.path.join(extract_dir, "screenshare_1_2.flv"),
        ], check=True)

    # 6. Companion 2-page PDF document matching `alg_slides.pdf` so auto-matching works too!
    pdf_path = os.path.join(dest_dir, "alg_slides.pdf")
    _write_minimal_two_page_pdf(pdf_path)

    zip_path = os.path.join(dest_dir, "lecture_session.zip")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fn in sorted(os.listdir(extract_dir)):
            zf.write(os.path.join(extract_dir, fn), arcname=fn)

    return {"extract_dir": extract_dir, "zip_path": zip_path, "pdf_path": pdf_path}


def _tiny_png_b64(w, h, rgb=(255, 255, 255)):
    """Minimal RGB PNG as base64 (stdlib only) - 16:9 page stand-in for the
    v6 page-anchor live check (probeImageSize only needs naturalWidth/Height)."""
    import base64
    import zlib as _z
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", _z.crc32(tag + data) & 0xFFFFFFFF)
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", _z.compress(raw, 6))
           + chunk(b"IEND", b""))
    return base64.b64encode(png).decode("ascii")


def _write_minimal_two_page_pdf(pdf_path):
    """Write a self-contained, spec-valid 2-page PDF with real vector graphics + text."""
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 800 600] /Resources << /Font << /F1 5 0 R >> >> /Contents 6 0 R >> endobj\n",
        b"4 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 800 600] /Resources << /Font << /F1 5 0 R >> >> /Contents 7 0 R >> endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >> endobj\n",
    ]
    s1 = b"0.94 0.96 0.99 rg 0 0 800 600 re f 0.18 0.25 0.38 rg BT /F1 34 Tf 90 360 Td (Slide 1 - Graph Algorithms) Tj ET"
    s2 = b"0.95 0.98 0.95 rg 0 0 800 600 re f 0.14 0.32 0.24 rg BT /F1 34 Tf 90 360 Td (Slide 2 - Shortest Paths) Tj ET"
    objects.append(f"6 0 obj << /Length {len(s1)} >> stream\n".encode("ascii") + s1 + b"\nendstream endobj\n")
    objects.append(f"7 0 obj << /Length {len(s2)} >> stream\n".encode("ascii") + s2 + b"\nendstream endobj\n")

    buf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    with open(pdf_path, "wb") as f:
        f.write(buf)


# ---------------------------------------------------------------- original fixture checks

def test_known_sessions():
    for extract_dir in sorted(glob.glob(os.path.join(ROOT, "sessions", "*", "extracted"))):
        session = os.path.basename(os.path.dirname(extract_dir))
        fixture = os.path.join(os.path.dirname(extract_dir), "timeline.json")
        print(f"\n--- {session} ---")

        try:
            result = pca.parse_archive(extract_dir)
        except Exception as e:  # noqa: BLE001
            check(f"{session}: parse_archive doesn't raise", False, f"{type(e).__name__}: {e}")
            continue
        check(f"{session}: parse_archive doesn't raise", True)
        check(f"{session}: no parse_errors", not result["parse_errors"], str(result["parse_errors"]))

        try:
            json.dumps(pca.sanitize_for_json(result), allow_nan=False)
            check(f"{session}: output is strict-JSON valid (no NaN/Infinity)", True)
        except ValueError as e:
            check(f"{session}: output is strict-JSON valid (no NaN/Infinity)", False, str(e))

        check(f"{session}: has a positive duration", result["meta"].get("duration_sec", 0) > 0)
        check(f"{session}: found at least one attendee", len(result["people"]) > 0)
        check(f"{session}: found at least one stream file", len(result["streams_found"]) > 0)

        if os.path.exists(fixture):
            with open(fixture, encoding="utf-8") as f:
                expected = json.load(f)
            actual = json.loads(json.dumps(pca.sanitize_for_json(result)))
            check(f"{session}: matches checked-in timeline.json", actual == expected,
                  "re-run lib/parse_connect_archive.py on this session and diff if this is an intended change")
        else:
            check(f"{session}: has a checked-in timeline.json fixture", False)


def test_scene_model():
    for timeline_path in sorted(glob.glob(os.path.join(ROOT, "sessions", "*", "timeline.json"))):
        session = os.path.basename(os.path.dirname(timeline_path))
        fixture = os.path.join(os.path.dirname(timeline_path), "scene.json")
        print(f"\n--- {session} (scene model) ---")

        timeline = json.load(open(timeline_path, encoding="utf-8"))
        try:
            scene = scene_model.build_scene(timeline)
        except Exception as e:  # noqa: BLE001
            check(f"{session}: build_scene doesn't raise", False, f"{type(e).__name__}: {e}")
            continue
        check(f"{session}: build_scene doesn't raise", True)

        try:
            json.dumps(pca.sanitize_for_json(scene), allow_nan=False)
            check(f"{session}: scene output is strict-JSON valid", True)
        except ValueError as e:
            check(f"{session}: scene output is strict-JSON valid", False, str(e))

        check(f"{session}: every event has a non-null type and time",
              all(e.get("type") and e.get("t") is not None for e in scene["events"]))
        check(f"{session}: events are sorted by time",
              all(scene["events"][i]["t"] <= scene["events"][i + 1]["t"]
                  for i in range(len(scene["events"]) - 1)))
        for kind in ("audio", "video", "screenshare"):
            ids = [t["streamId"] for t in scene["tracks"][kind]]
            check(f"{session}: no duplicate {kind} tracks for the same streamId",
                  len(ids) == len(set(ids)), str(ids))

        if os.path.exists(fixture):
            expected = json.load(open(fixture, encoding="utf-8"))
            actual = json.loads(json.dumps(pca.sanitize_for_json(scene)))
            check(f"{session}: matches checked-in scene.json", actual == expected,
                  "re-run render/scene_model.py on this session and diff if this is an intended change")
        else:
            check(f"{session}: has a checked-in scene.json fixture", False)


def test_assets():
    has_ffmpeg = shutil.which("ffmpeg") is not None
    has_pdftoppm = shutil.which("pdftoppm") is not None
    if not (has_ffmpeg and has_pdftoppm):
        print("\n--- assets (SKIPPED: ffmpeg/pdftoppm not installed) ---")
        return

    for scene_path in sorted(glob.glob(os.path.join(ROOT, "sessions", "*", "scene.json"))):
        session_dir = os.path.dirname(scene_path)
        session = os.path.basename(session_dir)
        extracted = os.path.join(session_dir, "extracted")
        print(f"\n--- {session} (assets) ---")
        scene = json.load(open(scene_path, encoding="utf-8"))

        with tempfile.TemporaryDirectory() as out_dir:
            try:
                manifest = assets.resolve_assets(scene, extracted, out_dir)
            except Exception as e:  # noqa: BLE001
                check(f"{session}: resolve_assets doesn't raise", False, f"{type(e).__name__}: {e}")
                continue
            check(f"{session}: resolve_assets doesn't raise", True)

            try:
                json.dumps(pca.sanitize_for_json(manifest), allow_nan=False)
                check(f"{session}: assets manifest is strict-JSON valid", True)
            except ValueError as e:
                check(f"{session}: assets manifest is strict-JSON valid", False, str(e))

            missing = []
            for kind in ("audio", "video", "screenshare"):
                for track in manifest["tracks"][kind]:
                    for seg in track["segments"]:
                        if seg["ok"]:
                            p = os.path.join(out_dir, seg["file"])
                            if not (os.path.exists(p) and os.path.getsize(p) > 0):
                                missing.append(p)
            for ctid, doc in manifest["documents"].items():
                for page_idx, page in doc["pages"].items():
                    if page["background"]:
                        p = os.path.join(out_dir, page["background"])
                        if not (os.path.exists(p) and os.path.getsize(p) > 0):
                            missing.append(p)
            check(f"{session}: every file the manifest reports ok actually exists on disk",
                  not missing, str(missing))

    print("\n--- assets (PPTX fetch guard) ---")
    fake_doc = {"shareType": "document", "label": "deck.pptx", "nativeWidth": 800, "nativeHeight": 600,
                "documentDescriptor": {"downloadUrl": "/system/download?name=deck.pptx"},
                "screenDescriptor": None, "pages": {}, "pdf_state": []}
    with tempfile.TemporaryDirectory() as out_dir:
        warnings = []
        entry = assets.resolve_document("999", fake_doc, out_dir, {}, "fetch",
                                         "https://127.0.0.1:1", warnings)
        check("PPTX fetch is skipped (not attempted) and explained in warnings",
              any("skipping fetch" in w for w in warnings) and entry["resolution"] == "placeholder",
              f"warnings={warnings} resolution={entry.get('resolution')}")


def test_player():
    node_modules = os.path.join(ROOT, "render", "node_modules", "playwright")
    has_ffmpeg = shutil.which("ffmpeg") is not None and shutil.which("pdftoppm") is not None
    session_scenes = sorted(glob.glob(os.path.join(ROOT, "sessions", "*", "scene.json")))
    if not (shutil.which("node") and os.path.isdir(node_modules) and has_ffmpeg and session_scenes):
        return

    print("\n--- player (headless render smoke test on checked-in sessions) ---")
    handler = lambda *a, **kw: http.server.SimpleHTTPRequestHandler(*a, directory=ROOT, **kw)  # noqa: E731
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    tmp_asset_dirs = []
    try:
        for scene_path in session_scenes:
            session_dir = os.path.dirname(scene_path)
            session = os.path.basename(session_dir)
            scene = json.load(open(scene_path, encoding="utf-8"))

            tmp_dir = tempfile.mkdtemp(dir=session_dir, prefix="._test_assets_")
            tmp_asset_dirs.append(tmp_dir)
            manifest = assets.resolve_assets(scene, os.path.join(session_dir, "extracted"), tmp_dir)
            with open(os.path.join(tmp_dir, "assets.json"), "w", encoding="utf-8") as f:
                json.dump(pca.sanitize_for_json(manifest), f)
            rel_scene = os.path.relpath(scene_path, ROOT)
            rel_assets = os.path.relpath(os.path.join(tmp_dir, "assets.json"), ROOT)

            duration_ms = (scene["meta"].get("duration_sec") or 60) * 1000
            sample_times = [1000, duration_ms * 0.25, duration_ms * 0.5, duration_ms * 0.75,
                            max(0, duration_ms - 1000)]

            script = f"""
const {{ chromium }} = require({json.dumps(node_modules)});
(async () => {{
  const browser = await chromium.launch();
  const page = await browser.newPage({{ viewport: {{ width: 1280, height: 720 }} }});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => {{ if (m.type() === 'error') errors.push(m.text()); }});
  await page.goto('http://127.0.0.1:{port}/render/player/index.html?scene=/{rel_scene}&assets=/{rel_assets}&chrome=0');
  await page.waitForFunction(() => window.player && document.querySelector('#stage').dataset.state, {{ timeout: 20000 }});
  for (const t of {json.dumps(sample_times)}) {{
    await page.evaluate(async (ms) => {{ await window.player.seek(ms); }}, t);
  }}
  await browser.close();
  console.log('RESULT:' + JSON.stringify(errors));
}})().catch(e => {{ console.log('RESULT:' + JSON.stringify(['FATAL: ' + e.message])); process.exit(1); }});
"""
            script_path = os.path.join(tmp_dir, "test.js")
            with open(script_path, "w", encoding="utf-8") as f:
                f.write(script)
            proc = subprocess.run(["node", script_path], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            result_line = next((l for l in proc.stdout.splitlines() if l.startswith("RESULT:")), None)
            errors = json.loads(result_line[len("RESULT:"):]) if result_line else ["no RESULT line - stderr: " + proc.stderr[-1000:]]
            check(f"{session}: player renders {len(sample_times)} sample timestamps with zero console/page errors",
                  not errors, str(errors))
    finally:
        httpd.shutdown()
        for d in tmp_asset_dirs:
            shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- new feature & synthetic e2e checks

def test_player_i18n():
    """v16: the player ships DEDICATED fa(RTL)/en(LTR) experiences. A REAL
    course pack is built through the CLI, then its actual student page
    (sessions/NN/index.html) is driven in a real Chromium: viewer boot defaults
    to Persian/RTL, the header toggle flips everything (persisted under
    c2mp4.lang), and ?chrome=0 capture stays pinned to en/ltr so MP4 renders
    remain deterministic no matter what the user's language choice is."""
    node_modules = os.path.join(ROOT, "render", "node_modules", "playwright")
    if not (shutil.which("node") and os.path.isdir(node_modules)):
        print("\n--- player i18n (SKIPPED: playwright not installed) ---")
        return

    print("\n--- player i18n: dedicated fa(RTL) / en(LTR) viewer over a REAL course pack ---")
    tmp_dir = tempfile.mkdtemp(prefix="._i18n_e2e_")
    bundle = build_synthetic_session_bundle(os.path.join(tmp_dir, "builder"))
    parent = os.path.join(tmp_dir, "parent")
    os.makedirs(parent)
    shutil.copy(bundle["zip_path"], os.path.join(parent, os.path.basename(bundle["zip_path"])))

    cli_path = os.path.join(ROOT, "connect2mp4.py")
    r = subprocess.run([sys.executable, cli_path, "course", parent], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=300)
    if r.returncode != 0:
        check("player i18n: course CLI builds the pack", False, r.stdout[-600:] + r.stderr[-600:])
        return

    packs = [d for d in sorted(os.listdir(parent))
             if os.path.isfile(os.path.join(parent, d, "manifest.json"))
             and os.path.isfile(os.path.join(parent, d, "library.html"))]
    if not packs:
        check("player i18n: pack discovered after course build", False, str(os.listdir(parent)))
        return
    pack = packs[0]

    handler = lambda *a, **kw: http.server.SimpleHTTPRequestHandler(*a, directory=parent, **kw)  # noqa: E731
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}/{urllib.parse.quote(pack)}/sessions/01/index.html"

    script = f"""
const {{ chromium }} = require({json.dumps(node_modules)});
(async () => {{
  const browser = await chromium.launch();
  const ctx = await browser.newContext({{ viewport: {{ width: 1280, height: 800 }} }});
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => {{ if (m.type() === 'error') errors.push(m.text()); }});
  const out = {{}};
  await page.goto({json.dumps(base)});
  await page.waitForFunction(() => window.player && document.querySelector('#stage').dataset.state === 'ready', {{ timeout: 30000 }});
  out.bootDir = await page.evaluate(() => document.documentElement.dir + '/' + document.documentElement.lang);
  out.faTab = await page.evaluate(() => document.querySelector('#tab-btn-chapters span').textContent);
  out.faLangBtn = await page.evaluate(() => document.getElementById('lang-btn').textContent);
  await page.click('#lang-btn');
  await page.waitForTimeout(150);
  out.afterToggleDir = await page.evaluate(() => document.documentElement.dir + '/' + document.documentElement.lang);
  out.enTab = await page.evaluate(() => document.querySelector('#tab-btn-chapters span').textContent);
  out.enLangBtn = await page.evaluate(() => document.getElementById('lang-btn').textContent);
  out.storedLang = await page.evaluate(() => localStorage.getItem('c2mp4.lang'));
  await page.reload();
  await page.waitForFunction(() => window.player && document.querySelector('#stage').dataset.state === 'ready', {{ timeout: 30000 }});
  out.afterReloadDir = await page.evaluate(() => document.documentElement.dir + '/' + document.documentElement.lang);
  await page.click('#lang-btn');          // back to fa for a clean storage state
  await page.waitForTimeout(150);
  // capture mode is ALWAYS en/ltr regardless of the stored fa preference.
  // Capture boots only from explicit scene/assets params (never the viewer
  // boot payload), so this mirrors what capture_driver.js really drives.
  const page2 = await ctx.newPage();
  page2.on('pageerror', e => errors.push('capture: ' + e.message));
  await page2.goto({json.dumps(base)} + '?scene=scene.json&assets=assets/assets.json&chrome=0');
  await page2.waitForFunction(() => window.player && document.querySelector('#stage').dataset.state === 'ready', {{ timeout: 30000 }});
  out.captureDir = await page2.evaluate(() => document.documentElement.dir + '/' + document.documentElement.lang);
  await browser.close();
  console.log('RESULT:' + JSON.stringify({{ out, errors }}));
}})().catch(e => {{ console.log('RESULT:' + JSON.stringify({{ out: {{}}, errors: ['FATAL: ' + e.message] }})); process.exit(1); }});
"""
    script_path = os.path.join(tmp_dir, "i18n_test.js")
    with open(script_path, "w", encoding="utf-8") as f:
        f.write(script)
    try:
        proc = subprocess.run(["node", script_path], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180)
        result_line = next((l for l in proc.stdout.splitlines() if l.startswith("RESULT:")), None)
        if not result_line:
            check("player i18n e2e script produced a RESULT line", False, proc.stderr[-800:])
            return
        payload = json.loads(result_line[len("RESULT:"):])
        out, errors = payload["out"], payload["errors"]
        check("player i18n: zero console/page errors across boot + toggles + capture",
              not errors, str(errors))
        check("viewer boots in Persian RTL by default (dedicated fa experience)",
              out.get("bootDir") == "rtl/fa", str(out.get("bootDir")))
        check("fa chrome is Persian (drawer tab + toggle label)",
              "پخش‌ها" in str(out.get("faTab", "")) and out.get("faLangBtn") == "EN", f"{out.get('faTab')} / {out.get('faLangBtn')}")
        check("one click flips the whole experience to English LTR",
              out.get("afterToggleDir") == "ltr/en", str(out.get("afterToggleDir")))
        check("en chrome is English + persisted under c2mp4.lang",
              "Shares" in str(out.get("enTab", "")) and out.get("enLangBtn") == "فا" and out.get("storedLang") == "en",
              f"{out.get('enTab')} / {out.get('enLangBtn')} / {out.get('storedLang')}")
        check("language choice survives a reload (dedicated en experience)",
              out.get("afterReloadDir") == "ltr/en", str(out.get("afterReloadDir")))
        check("capture mode (?chrome=0) stays pinned to en/ltr for deterministic MP4 renders",
              out.get("captureDir") == "ltr/en", str(out.get("captureDir")))
    finally:
        httpd.shutdown()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_ui_helpers():
    print("\n--- cli.ui helpers (time parsing, quote-stripping, verbose toggle) ---")
    check("parse_time_to_ms('2500ms') == 2500", cli_ui.parse_time_to_ms("2500ms") == 2500.0)
    check("parse_time_to_ms('45s') == 45000", cli_ui.parse_time_to_ms("45s") == 45000.0)
    check("parse_time_to_ms('02:30') == 150000", cli_ui.parse_time_to_ms("02:30") == 150000.0)
    check("parse_time_to_ms('01:02:03.5') == 3723500", cli_ui.parse_time_to_ms("01:02:03.5") == 3723500.0)
    check("clean_user_path strips drag-and-drop double quotes",
          cli_ui.clean_user_path('  "/tmp/my class (1).zip"  ') == "/tmp/my class (1).zip")
    check("clean_user_path strips single quotes",
          cli_ui.clean_user_path("'/tmp/my class.zip'") == "/tmp/my class.zip")


def test_full_pipeline_verbose_and_play():
    """End-to-end test across `doctor`, `render --verbose`, StageCache reuse,
    `play --verbose` HTTP Range streaming (`206 Partial Content`), live browser
    viewer mode (`viewer-mode`), and `connect2mp4.py` Interactive CLI."""
    node_modules = os.path.join(ROOT, "render", "node_modules", "playwright")
    has_tools = (
        shutil.which("node") and os.path.isdir(node_modules)
        and shutil.which("ffmpeg") and shutil.which("pdftoppm")
    )
    if not has_tools:
        print("\n--- full pipeline + verbose + play + interactive (SKIPPED: external tools not installed) ---")
        return

    cli_path = os.path.join(ROOT, "connect2mp4.py")

    print("\n--- doctor + --verbose flag positions ---")
    r_doc1 = subprocess.run([sys.executable, cli_path, "doctor", "--verbose"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    check("connect2mp4.py doctor --verbose exits 0 and emits [doctor] diagnostics",
          r_doc1.returncode == 0 and "[doctor]" in r_doc1.stdout and "[env]" in r_doc1.stdout,
          r_doc1.stdout[-1500:])

    r_doc2 = subprocess.run([sys.executable, cli_path, "--verbose", "doctor"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    check("connect2mp4.py --verbose doctor (prefix flag) also exits 0 and emits diagnostics",
          r_doc2.returncode == 0 and "[doctor]" in r_doc2.stdout)

    print("\n--- synthetic Persian + multi-pod archive: render --verbose + cache + audio verify ---")
    with tempfile.TemporaryDirectory(prefix="connect2mp4_e2e_") as tmp_dir:
        bundle = build_synthetic_session_bundle(tmp_dir)
        zip_path = bundle["zip_path"]
        pdf_path = bundle["pdf_path"]
        work_dir = os.path.join(tmp_dir, "work")
        out_mp4 = os.path.join(tmp_dir, "rendered.mp4")

        cmd_render = [
            sys.executable, cli_path, "render", zip_path, out_mp4,
            "--work-dir", work_dir,
            "--source", f"13={pdf_path}",
            "--fps", "5", "--start-ms", "500", "--end-ms", "2800",
            "--verbose",
        ]
        r1 = subprocess.run(cmd_render, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        check("render --verbose exits 0 on multi-pod Persian archive", r1.returncode == 0,
              r1.stdout[-2000:] + r1.stderr[-1000:])
        for stage_tag in ("[env]", "[cache]", "[extract]", "[parse]", "[scene]", "[assets]", "[capture]", "[mux]"):
            check(f"render --verbose logs {stage_tag} stage telemetry", stage_tag in r1.stdout)

        check("render produces valid non-empty MP4", os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 2000)

        # Old-project ANNOTATION extraction: assets.json must carry the
        # `annotations` manifest from render/share_annotations.py (verbatim old
        # regex parsing + per-(document, page) attribution). The slide/page
        # TIMELINE stays the new project's (scene documents[].page_changes).
        assets_manifest_early = json.load(open(os.path.join(work_dir, "assets", "assets.json"), encoding="utf-8"))
        ann = assets_manifest_early.get("annotations")
        ann_pods = [k for k in ((ann or {}).get("byPod") or {}) if k != "_default"]
        # NOTE: byPod may carry a '_default' alias of the single real pod -
        # aggregate over REAL pods only, never the alias
        ann_events = [e for k, p in ((ann or {}).get("byPod") or {}).items() if k != "_default" for e in p["events"]]
        n_add = sum(1 for e in ann_events if e["action"] == "add")
        n_del = sum(1 for e in ann_events if e["action"] == "delete")
        check("annotation extraction produced the old project's shape events (old project logic)",
              bool(ann) and len(ann_pods) == 1 and n_add >= 6 and n_del == 1
              and ann.get("version") == share_annotations.ANNOTATIONS_VERSION,
              f"pods={ann_pods} adds={n_add} deletes={n_del} version={ann and ann.get('version')}")
        check("annotation coordinate space resolved from mainstream contentW/H (the old draw_shapes space)",
              ((ann or {}).get("content") or {}).get("13") == {"contentW": 800.0, "contentH": 600.0, "anchor": "page"},
              str((ann or {}).get("content")))
        # Old data-model ground truth: the red pencil (shape 101, ctID 13, page 0)
        # keeps the exact old Shape fields (box in content px, 0..1 box-relative pts)
        pencil = next((e for e in ann_events if e["action"] == "add" and str(e["shapeId"]) == "101"), None)
        check("red pencil keeps the exact old Shape data model (box + box-relative pts + color/weight/alpha)",
              bool(pencil) and str(pencil["ctid"]) == "13" and pencil["page"] == 0
              and pencil["shape"]["box"] == [120.0, 180.0, 480.0, 60.0]
              and pencil["shape"]["color"] == 14692657
              and abs(pencil["shape"]["alpha"] - 0.95) < 1e-9
              and len(pencil["shape"]["pts"]) == 3,
              str(pencil)[:220])

        # Verify audio stream + real 440Hz sine energy (non-silence)
        wav_check = os.path.join(tmp_dir, "verify.wav")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", out_mp4, "-vn", "-ar", "44100", "-ac", "1", wav_check],
                       capture_output=True, check=True)
        w = wave.open(wav_check, "rb")
        samples = w.readframes(w.getnframes())
        stdev = statistics.pstdev(samples) if samples else 0
        check("rendered MP4 contains real non-silent audio waveform", stdev > 5.0, f"stdev={stdev}")

        # Second identical run must reuse all 4 cached stages
        r2 = subprocess.run(cmd_render, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        cached_markers = ["parse (cached", "scene model (cached", "assets (cached", "frame capture (cached"]
        check("2nd identical render reuses every cached stage",
              r2.returncode == 0 and all(m in r2.stdout for m in cached_markers), r2.stdout[-1500:])

        # ---- Test `play` HTTP server + Range streaming + Live Chromium Viewer ----
        print("\n--- connect2mp4.py play (HTTP 206 Range + live browser viewer mode) ---")
        ready_event = threading.Event()
        server_info = {}

        def _on_ready(info):
            server_info.update(info)
            ready_event.set()

        server_err = []
        def _bg_play():
            try:
                cli_play.run_play(
                    zip_path,
                    work_dir=work_dir,
                    sources={"13": pdf_path},
                    open_browser=False,
                    autoplay=False,
                    speed=1.5,
                    start_ms=600,
                    verbose=True,
                    serve_seconds=12.0,
                    on_server_ready=_on_ready,
                )
            except Exception as exc:  # noqa: BLE001
                server_err.append(exc)
                ready_event.set()

        srv_thread = threading.Thread(target=_bg_play, daemon=True)
        srv_thread.start()
        ready_event.wait(timeout=15)
        check("play server started cleanly and reused cached work_dir",
              bool(server_info.get("base_url")) and not server_err, str(server_err))

        parsed = urllib.parse.urlparse(server_info["base_url"])
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)

        # 1) Root `/` redirects straight into `/player/index.html?...`
        conn.request("GET", "/")
        resp_root = conn.getresponse()
        resp_root.read()
        loc = resp_root.getheader("Location") or ""
        check("GET / redirects (302) directly to configured session player URL",
              resp_root.status == 302 and "/player/index.html?" in loc, f"status={resp_root.status} loc={loc}")

        # 2) Byte-range request (`206 Partial Content`) against real WAV media segment
        assets_manifest = json.load(open(os.path.join(work_dir, "assets", "assets.json"), encoding="utf-8"))
        wav_rel = assets_manifest["tracks"]["audio"][0]["segments"][0]["file"]
        conn.request("GET", f"/assets/{wav_rel}", headers={"Range": "bytes=0-511"})
        resp_range = conn.getresponse()
        chunk_bytes = resp_range.read()
        check("HTTP Range request returns 206 Partial Content with exact 512 bytes + Content-Range header",
              resp_range.status == 206
              and len(chunk_bytes) == 512
              and (resp_range.getheader("Content-Range") or "").startswith("bytes 0-511/")
              and resp_range.getheader("Accept-Ranges") == "bytes",
              f"status={resp_range.status} len={len(chunk_bytes)}")

        # 3) Out-of-bounds Range returns 416
        conn.request("GET", f"/assets/{wav_rel}", headers={"Range": "bytes=999999999-"})
        resp_416 = conn.getresponse()
        resp_416.read()
        check("Out-of-bounds HTTP Range returns 416", resp_416.status == 416, f"status={resp_416.status}")

        # 4) Directory traversal guard returns 403
        conn.request("GET", "/player/../../connect2mp4.py")
        resp_403 = conn.getresponse()
        resp_403.read()
        check("Path escape outside served root is blocked with 403", resp_403.status == 403, f"status={resp_403.status}")
        conn.close()

        # 5) Real headless Chromium exercising full interactive browser viewer UI!
        shot_laptop = os.path.join(tmp_dir, "viewer_laptop.png")
        shot_drawer = os.path.join(tmp_dir, "viewer_drawer.png")
        shot_shapes = os.path.join(tmp_dir, "viewer_shapes.png")
        browser_test_js = f"""
const {{ chromium }} = require({json.dumps(node_modules)});
(async () => {{
  const browser = await chromium.launch();
  const page = await browser.newPage({{ viewport: {{ width: 1280, height: 760 }} }});
  const errors = [];
  page.on('pageerror', e => errors.push('PAGEERROR: ' + e.message));
  page.on('console', m => {{ if (m.type() === 'error') errors.push('CONSOLE: ' + m.text()); }});

  await page.goto({json.dumps(server_info['short_url'])});
  await page.waitForFunction(() => window.player && document.querySelector('#stage').dataset.state === 'ready', {{ timeout: 15000 }});

  const st0 = await page.evaluate(() => window.player.getState());
  // Verify stage fits viewport cleanly (no clipping overflow)
  const stageBox = await page.locator('#stage').boundingBox();
  await page.screenshot({{ path: {json.dumps(shot_laptop)} }});

  // Start playback, advance slightly, test 2x speed & Index drawer + jump
  await page.click('#play-btn');
  await page.waitForTimeout(250);
  const stPlaying = await page.evaluate(() => window.player.getState());
  await page.selectOption('#speed-select', '2');
  await page.click('#drawer-toggle-btn');
  await page.click('#tab-btn-chat');
  await page.screenshot({{ path: {json.dumps(shot_drawer)} }});
  await page.click('#play-btn');

  // Old-project annotations in the ORIGINAL player display: the share pod is
  // the new project's SVG page view (viewBox 0 0 100 100 + page <image>),
  // with strokes drawn by the old project's exact draw math. Seek before and
  // after the deletion event (t=2000 deletes shape 201 on page 1) and count
  // the annotation elements the old engine produced.
  const shareAtOn = async (pg, t) => await pg.evaluate(async (ms) => {{
    await window.player.seek(ms);
    const body = document.querySelector('.pod-share-body');
    if (!body) return null;
    const svg = body.querySelector('svg');
    const count = (sel) => svg ? svg.querySelectorAll(sel).length : 0;
    // annotation rects carry fill="none" (outline-only, old renderer); the
    // white background rect is fill="#ffffff" and must not be counted
    const annRects = svg ? [...svg.querySelectorAll('rect')].filter(r => r.getAttribute('fill') === 'none').length : 0;
    const imgEl = svg ? svg.querySelector('image') : null;
    return {{
      hasSvg: !!svg,
      hasImg: !!body.querySelector('img.legacy-frame'),
      bgImage: count('image'),
      total: count('polyline,ellipse,circle,text') + annRects,
      polylines: count('polyline'),
      texts: count('text'),
      viewBox: svg ? svg.getAttribute('viewBox') : null,
      imgBox: imgEl ? ['x', 'y', 'width', 'height'].map(a => imgEl.getAttribute(a)).join(',') : null,
      pattern: svg ? !!svg.querySelector('defs pattern') : false,
    }};
  }}, t);
  const shareAt = async (t) => shareAtOn(page, t);
  const wb1 = await shareAt(1900);
  await page.screenshot({{ path: {json.dumps(shot_shapes)} }});
  const wb2 = await shareAt(2100);

  // FALLBACK PATH: with the annotations manifest stripped from assets.json
  // (client-side route interception), the scene-document shapes must STILL be
  // drawn by the SAME old draw math via the scene-shape adapter - identical
  // element counts, never the old junk 0..100 mapping.
  const page2 = await browser.newPage({{ viewport: {{ width: 1280, height: 760 }} }});
  await page2.route('**/assets.json*', async (route) => {{
    const resp = await route.fetch();
    const j = await resp.json();
    delete j.annotations;
    await route.fulfill({{ response: resp, body: JSON.stringify(j), contentType: 'application/json' }});
  }});
  page2.on('pageerror', e => errors.push('PAGEERROR(fb): ' + e.message));
  page2.on('console', m => {{ if (m.type() === 'error') errors.push('CONSOLE(fb): ' + m.text()); }});
  await page2.goto({json.dumps(server_info['short_url'])});
  await page2.waitForFunction(() => window.player && document.querySelector('#stage').dataset.state === 'ready', {{ timeout: 15000 }});
  const fb1 = await shareAtOn(page2, 1900);
  const fb2 = await shareAtOn(page2, 2100);
  await page2.close();

  // CLIP-GUARD PATH: a manifest content space far SMALLER than the strokes'
  // own boxes (the real-archive PDF-overlay bug: strokes normalized against
  // the pod's 1920x1080 native canvas drawn through the PDF's own page-size
  // space) would map every stroke outside the viewBox where SVG silently
  // clips it. The player must detect that and re-derive the space from the
  // boxes' own extent - identical element counts, nothing invisible.
  const page3 = await browser.newPage({{ viewport: {{ width: 1280, height: 760 }} }});
  await page3.route('**/assets.json*', async (route) => {{
    const resp = await route.fetch();
    const j = await resp.json();
    if (j.annotations && j.annotations.content) {{
      for (const k of Object.keys(j.annotations.content)) {{
        j.annotations.content[k] = {{ contentW: 100, contentH: 75 }};
      }}
    }}
    await route.fulfill({{ response: resp, body: JSON.stringify(j), contentType: 'application/json' }});
  }});
  page3.on('pageerror', e => errors.push('PAGEERROR(clip): ' + e.message));
  page3.on('console', m => {{ if (m.type() === 'error') errors.push('CONSOLE(clip): ' + m.text()); }});
  await page3.goto({json.dumps(server_info['short_url'])});
  await page3.waitForFunction(() => window.player && document.querySelector('#stage').dataset.state === 'ready', {{ timeout: 15000 }});
  const cg1 = await shareAtOn(page3, 1900);
  const cg2 = await shareAtOn(page3, 2100);
  await page3.close();

  // UNIFIED-CANVAS PATH (document display): the SVG viewBox must BE the
  // annotation content space with the page contain-fit CENTERED inside it
  // (the old SlideImages rule), so strokes and the page share one coordinate
  // system and can never drift apart. With the fixture's native 800x600
  // space and an 800x600 page raster the page fills the canvas exactly; an
  // intercepted 16:9 space (1920x1080) over the same 4:3 page must instead
  // letterbox the page to 1440x1080 centered - and STILL draw every stroke
  // (5 -> 4) with the AC hatch + viewer column present.
  const uni1 = await shareAtOn(page, 1900);
  const page4 = await browser.newPage({{ viewport: {{ width: 1280, height: 760 }} }});
  await page4.route('**/assets.json*', async (route) => {{
    const resp = await route.fetch();
    const j = await resp.json();
    if (j.annotations && j.annotations.content) {{
      for (const k of Object.keys(j.annotations.content)) {{
        j.annotations.content[k] = {{ contentW: 1920, contentH: 1080 }};
      }}
    }}
    await route.fulfill({{ response: resp, body: JSON.stringify(j), contentType: 'application/json' }});
  }});
  page4.on('pageerror', e => errors.push('PAGEERROR(uni): ' + e.message));
  page4.on('console', m => {{ if (m.type() === 'error') errors.push('CONSOLE(uni): ' + m.text()); }});
  await page4.goto({json.dumps(server_info['short_url'])});
  await page4.waitForFunction(() => window.player && document.querySelector('#stage').dataset.state === 'ready', {{ timeout: 15000 }});
  const uni169a = await shareAtOn(page4, 1900);
  const uni169b = await shareAtOn(page4, 2100);
  await page4.close();

  // VIEWPORT-ASPECT NET (v5): a STALE v4-style manifest carrying a 16:9
  // natives space (1920x1080) over the fixture's 4:3 strokes, PLUS a scene
  // that carries the PDF viewer's memento AR (1.33) - the net must
  // re-derive the space AR-anchored from the strokes' boxes:
  // extent (680x510) -> w = max(680, 510*1.33) = 680, h = ceil(680/1.33) = 512;
  // the 4:3 page raster width-fits it -> pageRect (0, 1, 680, 510).
  const page5 = await browser.newPage({{ viewport: {{ width: 1280, height: 760 }} }});
  await page5.route('**/assets.json*', async (route) => {{
    const resp = await route.fetch();
    const j = await resp.json();
    if (j.annotations && j.annotations.content) {{
      for (const k of Object.keys(j.annotations.content)) {{
        j.annotations.content[k] = {{ contentW: 1920, contentH: 1080 }};
      }}
    }}
    await route.fulfill({{ response: resp, body: JSON.stringify(j), contentType: 'application/json' }});
  }});
  await page5.route('**/scene.json*', async (route) => {{
    const resp = await route.fetch();
    const j = await resp.json();
    for (const doc of Object.values(j.documents || {{}})) {{
      if ((doc.pages && Object.keys(doc.pages).length) || doc.shareType === 'document') {{
        doc.pdf_state = [{{ t: 0, memento: {{ AR: 1.33, tPgNum: 0, bPgNum: 0 }} }}];
      }}
    }}
    await route.fulfill({{ response: resp, body: JSON.stringify(j), contentType: 'application/json' }});
  }});
  page5.on('pageerror', e => errors.push('PAGEERROR(ar): ' + e.message));
  page5.on('console', m => {{ if (m.type() === 'error') errors.push('CONSOLE(ar): ' + m.text()); }});
  await page5.goto({json.dumps(server_info['short_url'])});
  await page5.waitForFunction(() => window.player && document.querySelector('#stage').dataset.state === 'ready', {{ timeout: 15000 }});
  const ar1 = await shareAtOn(page5, 1900);
  const ar2 = await shareAtOn(page5, 2100);
  await page5.close();

  // PAGE-ANCHORED STROKES (v6): the real-archive geometry - a 16:9 PDF deck
  // (page point size 960x540, like every PowerPoint PDF export) whose overlay
  // strokes are recorded in the PAGE's own coordinate space. The player must
  // map them through the page rect: x' = pageRect.x + x * pageRect.w / 960.
  // With the 800x600 canvas the page width-fits to (0, 74.85, 800, 450.3),
  // so the fixture's page-1 pencil (box 440,90,240,45) must land at
  // x 366.7..566.7, y 149.9..187.4 in viewBox coords - NOT at its raw box.
  const png169 = {json.dumps(_tiny_png_b64(160, 90))};
  const page6 = await browser.newPage({{ viewport: {{ width: 1280, height: 760 }} }});
  await page6.route('**/assets.json*', async (route) => {{
    const resp = await route.fetch();
    const j = await resp.json();
    if (j.documents && j.documents['13'] && j.documents['13'].pages) {{
      for (const k of Object.keys(j.documents['13'].pages)) {{
        j.documents['13'].pages[k].nativeW = 960;
        j.documents['13'].pages[k].nativeH = 540;
        if (k === '1') j.documents['13'].pages[k].background = 'sixteen-nine.png';
      }}
    }}
    await route.fulfill({{ response: resp, body: JSON.stringify(j), contentType: 'application/json' }});
  }});
  await page6.route('**/sixteen-nine.png', async (route) => {{
    await route.fulfill({{ status: 200, contentType: 'image/png',
      body: Buffer.from(png169, 'base64') }});
  }});
  page6.on('pageerror', e => errors.push('PAGEERROR(pa): ' + e.message));
  page6.on('console', m => {{ if (m.type() === 'error') errors.push('CONSOLE(pa): ' + m.text()); }});
  await page6.goto({json.dumps(server_info['short_url'])});
  await page6.waitForFunction(() => window.player && document.querySelector('#stage').dataset.state === 'ready', {{ timeout: 15000 }});
  const paProbe = async (t) => await pg6eval(page6, t);
  async function pg6eval(pg, t) {{
    await pg.evaluate(async (ms) => {{ await window.player.seek(ms); }}, t);
    const svg = await pg.evaluate(() => {{
      const s = document.querySelector('.pod-share-body svg');
      return s ? {{
        viewBox: s.getAttribute('viewBox'),
        polys: [...s.querySelectorAll('polyline')].map(p => p.getAttribute('points')),
        total: s.querySelectorAll('polyline,ellipse,circle,text').length
          + [...s.querySelectorAll('rect')].filter(r => r.getAttribute('fill') === 'none').length,
      }} : null;
    }});
    return svg;
  }}
  const pa1 = await paProbe(1900);
  const pa2 = await paProbe(2100);
  await page6.close();


  await browser.close();
  console.log('VIEWER_RESULT:' + JSON.stringify({{
    errors,
    st0,
    stPlaying,
    stageFitsHeight: stageBox.y >= 40 && (stageBox.y + stageBox.height) <= 710,
    wb1,
    wb2,
    fb1,
    fb2,
    cg1,
    cg2,
    uni1,
    uni169a,
    uni169b,
    ar1,
    ar2,
    pa1,
    pa2,
  }}));
}})().catch(e => {{
  console.log('VIEWER_RESULT:' + JSON.stringify({{ errors: ['FATAL: ' + e.stack] }}));
  process.exit(1);
}});
"""
        js_path = os.path.join(tmp_dir, "viewer_check.js")
        with open(js_path, "w", encoding="utf-8") as f:
            f.write(browser_test_js)
        r_view = subprocess.run(["node", js_path], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)
        vline = next((l for l in r_view.stdout.splitlines() if l.startswith("VIEWER_RESULT:")), None)
        vdata = json.loads(vline[len("VIEWER_RESULT:"):]) if vline else {"errors": [r_view.stdout + r_view.stderr]}

        check("live browser viewer loads & plays with zero page/console errors",
              not vdata.get("errors"), str(vdata.get("errors")))
        check("live browser viewer respects initial --start-ms (600ms) and --speed (1.5x) & discovers audio tracks",
              vdata.get("st0", {}).get("currentMs") == 600
              and vdata.get("st0", {}).get("playbackRate") == 1.5
              and vdata.get("st0", {}).get("audioSegments", 0) >= 1,
              str(vdata.get("st0")))
        check("live browser viewer advances clock during Play",
              vdata.get("stPlaying", {}).get("playing") is True
              and vdata.get("stPlaying", {}).get("currentMs", 0) > 600,
              str(vdata.get("stPlaying")))
        check("live browser viewer scales 1280x906 room cleanly inside 1280x760 laptop viewport",
              vdata.get("stageFitsHeight") is True, str(vdata))
        wb1, wb2 = vdata.get("wb1"), vdata.get("wb2")
        check("viewer share pod renders the ORIGINAL SVG page display carrying old-project annotation elements",
              bool(wb1) and wb1.get("hasSvg") is True and wb1.get("hasImg") is False
              and wb1.get("bgImage") == 1 and wb1.get("total") == 5
              and wb1.get("polylines") == 1 and wb1.get("texts") == 1,
              str(wb1))
        check("viewer applies whiteboard deletion through the old board semantics (5 -> 4 annotations after t=2000)",
              bool(wb1) and bool(wb2) and wb2.get("total") == 4 and wb2.get("polylines") == 0,
              f"before={wb1} after={wb2}")
        fb1, fb2 = vdata.get("fb1"), vdata.get("fb2")
        check("no-manifest fallback: scene shapes drawn through the SAME old draw math (5 annotations at t=1900)",
              bool(fb1) and fb1.get("hasSvg") is True and fb1.get("hasImg") is False
              and fb1.get("bgImage") == 1 and fb1.get("total") == 5 and fb1.get("texts") == 1,
              str(fb1))
        check("no-manifest fallback: deletion semantics identical (5 -> 4 after t=2000)",
              bool(fb1) and bool(fb2) and fb2.get("total") == 4 and fb2.get("polylines") == 0,
              f"before={fb1} after={fb2}")
        cg1, cg2 = vdata.get("cg1"), vdata.get("cg2")
        uni1 = vdata.get("uni1")
        uni169a, uni169b = vdata.get("uni169a"), vdata.get("uni169b")
        check("clip guard: a too-small manifest content space still draws every stroke (5 at t=1900)",
              bool(cg1) and cg1.get("hasSvg") is True and cg1.get("total") == 5
              and cg1.get("texts") == 1 and cg1.get("bgImage") == 1,
              str(cg1))
        check("clip guard: deletion semantics identical under the re-derived space (5 -> 4)",
              bool(cg1) and bool(cg2) and cg2.get("total") == 4 and cg2.get("polylines") == 0,
              f"before={cg1} after={cg2}")
        check("unified canvas: document viewBox IS the content space, page fills it, AC hatch present",
              bool(uni1) and uni1.get("viewBox") == "0 0 800 600"
              and uni1.get("imgBox") == "0,0,800,600" and uni1.get("pattern") is True
              and uni1.get("total") == 5,
              str(uni1))
        check("unified canvas: 16:9 space over a 4:3 page letterboxes the page (1440x1080 centered), strokes unaffected",
              bool(uni169a) and uni169a.get("viewBox") == "0 0 1920 1080"
              and uni169a.get("imgBox") == "240,0,1440,1080" and uni169a.get("total") == 5,
              str(uni169a))
        check("unified canvas: deletion semantics under the 16:9 space (5 -> 4)",
              bool(uni169a) and bool(uni169b) and uni169b.get("total") == 4 and uni169b.get("polylines") == 0,
              f"before={uni169a} after={uni169b}")
        ar1, ar2 = vdata.get("ar1"), vdata.get("ar2")
        check("viewport-aspect net: a stale 16:9 manifest space is re-derived to the viewer's AR canvas (680x512)",
              bool(ar1) and ar1.get("viewBox") == "0 0 680 512"
              and ar1.get("imgBox") == "0,1,680,510" and ar1.get("total") == 5,
              str(ar1))
        check("viewport-aspect net: deletion semantics identical under the AR-anchored space (5 -> 4)",
              bool(ar1) and bool(ar2) and ar2.get("total") == 4 and ar2.get("polylines") == 0,
              f"before={ar1} after={ar2}")
        pa1, pa2 = vdata.get("pa1"), vdata.get("pa2")

        def _poly_bbox(pts_str):
            xs, ys = [], []
            for pair in (pts_str or "").split():
                x, y = pair.split(",")
                xs.append(float(x)); ys.append(float(y))
            return (min(xs), min(ys), max(xs), max(ys)) if xs else None

        # page-1 board: the mapped pencil (box 440,90,240,45 through 960x540 ->
        # pageRect 0,74.85,800,450.3) renders its ink at x 366.7..566.7,
        # y 149.9..179.9 in viewBox coords; deletion semantics unchanged.
        mapped = None
        for pts in (pa1 or {}).get("polys") or []:
            bb = _poly_bbox(pts)
            if bb and abs(bb[0] - 366.7) < 3 and abs(bb[1] - 149.9) < 3:
                mapped = bb
                break
        check("page-anchored strokes: a 960x540-pt page's overlay pencil maps through the page rect "
              "(ink at x 366.7..566.7, y 149.9..179.9, NOT the raw 440..680/90..135 box)",
              mapped is not None, f"polys={(pa1 or {}).get('polys')}")
        check("page-anchored strokes: deletion semantics identical (5 -> 4 after t=2000)",
              bool(pa1) and bool(pa2) and pa2.get("total") == 4,
              f"before={pa1 and pa1.get('total')} after={pa2 and pa2.get('total')}")

        srv_thread.join(timeout=15)

        # ---- Test Interactive CLI session end-to-end ----
        print("\n--- Interactive CLI (`connect2mp4.py` menu workflow) ---")
        # Menu actions (v14: gui slot sits first, 9 options):
        #   8 = Toggle Verbose ON
        #   6 = Inspect Session Archive -> select 1 (`lecture_session.zip` inside cwd=tmp_dir)
        #   7 = Doctor
        #   9 = Exit
        piped_input = "8\n6\n1\n7\n9\n"
        r_int = subprocess.run(
            [sys.executable, cli_path],
            input=piped_input,
            cwd=tmp_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        check("Interactive CLI runs Verbose toggle -> Inspect -> Doctor -> Exit cleanly (exit 0)",
              r_int.returncode == 0
              and "Session Overview" in r_int.stdout
              and "ctID=" in r_int.stdout
              and "alg_slides.pdf" in r_int.stdout
              and "connect2mp4 doctor" in r_int.stdout,
              r_int.stdout[-2000:] + r_int.stderr[-1000:])

        # Real POSIX pseudo-TTY raw arrow-key burst test (`\x1b[B\x1b[B\r`)
        if os.name != "nt":
            import pty
            import select
            import time
            master_fd, slave_fd = pty.openpty()
            pty_proc = subprocess.Popen(
                [sys.executable, cli_path],
                stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
                cwd=tmp_dir, start_new_session=True, close_fds=True,
            )
            os.close(slave_fd)
            pty_buf = bytearray()
            def _drain(wait=0.35):
                end = time.monotonic() + wait
                while time.monotonic() < end:
                    rl, _, _ = select.select([master_fd], [], [], 0.04)
                    if rl:
                        try:
                            chunk = os.read(master_fd, 4096)
                            if not chunk:
                                break
                            pty_buf.extend(chunk)
                        except OSError:
                            break
            _drain(0.5)
            # Burst 5x DOWN arrow + ENTER into kernel PTY buffer at once -> item 6 (Inspect)
            os.write(master_fd, b"\x1b[B\x1b[B\x1b[B\x1b[B\x1b[B\r")
            _drain(0.5)
            # Press ENTER -> item 1 (`lecture_session.zip`)
            os.write(master_fd, b"\r")
            _drain(0.8)
            # Press '9' hotkey -> Exit
            os.write(master_fd, b"9")
            _drain(0.4)
            rc = pty_proc.wait(timeout=10)
            os.close(master_fd)
            pty_text = pty_buf.decode("utf-8", errors="replace")
            check("Interactive CLI handles rapid multi-key ANSI arrow bursts over a real PTY",
                  rc == 0 and "Session Overview" in pty_text,
                  pty_text[-1500:])


def test_subprocess_encoding():
    print("\n--- subprocess encoding (Windows cp1252 regression) ---")
    script = ("import sys; "
              "sys.stdout.buffer.write(bytes([0x90]) * 70000); "
              "sys.stderr.buffer.write(bytes([0x90]) * 70000)")
    try:
        ok, detail = cli_doctor._run([sys.executable, "-c", script])
        check("cli.doctor._run() doesn't crash on a byte invalid in cp1252", True)
        check("cli.doctor._run() returns a usable string, not None", isinstance(detail, str), str(type(detail)))
    except Exception as e:  # noqa: BLE001
        check("cli.doctor._run() doesn't crash on a byte invalid in cp1252", False, f"{type(e).__name__}: {e}")


def test_error_injection():
    print("\n--- error injection (synthetic) ---")
    with tempfile.TemporaryDirectory() as tmp:
        # 1. Missing directory -> should raise clearly, not silently succeed.
        missing = os.path.join(tmp, "does_not_exist")
        try:
            pca.parse_archive(missing)
            check("missing extract_dir raises FileNotFoundError", False, "did not raise")
        except FileNotFoundError:
            check("missing extract_dir raises FileNotFoundError", True)

        # 2. Empty directory -> should report a clear parse_error, not fail silently.
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        result = pca.parse_archive(empty)
        check("empty extract_dir reports a parse_error",
              any("No .flv or .xml" in e["error"] for e in result["parse_errors"]))

        # 3. Corrupt FLV header -> isolated to that one stream, rest of archive still parses fine.
        mixed = os.path.join(tmp, "mixed")
        os.makedirs(mixed)
        with open(os.path.join(mixed, "mainstream.flv"), "wb") as f:
            f.write(b"not an flv at all")
        existing_ftchats = glob.glob(os.path.join(ROOT, "sessions", "*", "extracted", "ftchat0.flv"))
        if existing_ftchats:
            with open(existing_ftchats[0], "rb") as src, open(os.path.join(mixed, "ftchat0.flv"), "wb") as dst:
                dst.write(src.read())
        else:
            write_script_flv(os.path.join(mixed, "ftchat0.flv"), [
                (100, "playEvent", {"name": "chatEvent", "id": 1, "time": 100}, "setHistory", [
                    {"fromName": "Alice", "fromPID": 1, "text": "Hello", "when": 1700000000000},
                ]),
            ])
        result = pca.parse_archive(mixed)
        check("corrupt FLV header is isolated to its own stream",
              "mainstream" in {e["stream"] for e in result["parse_errors"]}
              and len(result["chat"]) + len(result["chat_history_full"]) > 0,
              f"parse_errors={result['parse_errors']}")

        # 4. A single malformed AMF0 tag mid-stream -> skipped, not fatal.
        header = b"FLV\x01\x01" + struct.pack(">I", 9)
        bad_tag_body = b"\xff\xff\xff\xff"
        tag = bytes([18]) + len(bad_tag_body).to_bytes(3, "big") + b"\x00\x00\x00\x00" + bad_tag_body
        bad_flv = os.path.join(tmp, "bad_tag.flv")
        with open(bad_flv, "wb") as f:
            f.write(header + b"\x00\x00\x00\x00" + tag)
        errors = []
        messages = list(iter_script_messages(bad_flv, on_error=lambda t, e: errors.append((t, str(e)))))
        check("malformed AMF0 tag is skipped via on_error, not raised",
              len(errors) == 1 and messages == [], str(errors))


if __name__ == "__main__":
    test_known_sessions()
    test_scene_model()
    test_assets()
    test_player()
    test_player_i18n()
    test_ui_helpers()
    test_subprocess_encoding()
    test_full_pipeline_verbose_and_play()
    test_error_injection()
    print(f"\n{'='*60}\n{len(failures)} failure(s)" if failures else f"\n{'='*60}\nAll checks passed")
    sys.exit(1 if failures else 0)
