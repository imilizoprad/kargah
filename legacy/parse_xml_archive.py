#!/usr/bin/env python3
"""
connect2mp4 - parse the OFFICIAL Adobe Connect offline-recording archive
(the zip you get from "Make Offline" / archive export).

Each pod/stream ships as a pair:
    <streamName>.flv   - the actual FLV container (audio/video + data tags)
    <streamName>.xml   - a full textual dump of every FLV tag, where "data"
                         tags (AMF ScriptDataObject / NetStream.send payloads)
                         are expanded into <Method>/<String>/<Number>/<Object>/
                         <Array> nodes.

This is the EXACT same event model we reverse engineered from the
WebSocket capture (indexstream / ftcontent1 / ftchat0 / transcriptstream /
PreferencesManagerId_Mainstream / StreamManagerId_Mainstream / ...), just
serialized as XML instead of JSON, and covering the FULL recording instead
of a short capture window.

Streams typically found in the zip:
    mainstream / indexstream  - master room timeline (near-duplicates)
    ftcontent{N}.xml          - a Share pod's state: ctID/shareType/
                                whiteboard/pointer/controls (slides+annotations)
    ftchat{N}.xml             - chat pod state + full history dump
    ftstage{N}.xml            - main video-stage layout pod
    transcriptstream.xml      - flattened chat transcript with abs. ms time
    cameraVoip_X_Y.xml        - per-presenter audio/video tag index
                                (NOT the samples themselves - those are only
                                 in the paired .flv)
    document-metadata.xml /
    sco_metadata.xml          - pre-extracted chat index (seek positions)
    sco_metadata.xml          - sco (content object) metadata
    telephony-files.xml       - phone bridge call legs, if any

Usage:
    python3 parse_xml_archive.py <extracted_dir> <output_timeline.json>
"""
import glob
import json
import os
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict


_WRAPPER_TAGS = {"String", "Number", "Object", "Array"}


def _leaf_text(el):
    """Coerce a leaf element's CDATA text to bool/int/float/str/None."""
    txt = (el.text or "").strip()
    if txt == "":
        return None
    if txt == "true":
        return True
    if txt == "false":
        return False
    try:
        v = float(txt)
        return int(v) if v.is_integer() else v
    except ValueError:
        return txt


def _parse_value(el):
    """Recursively turn an AMF-as-XML node into a native Python value.

    Adobe's exporter has two conventions:
      - direct type wrappers: <String>, <Number>, <Object>, <Array>
      - Object/Array *members* are instead named by their own field name
        (e.g. <id>, <name>, <time>, <customFields>) with no type wrapper,
        so numeric-vs-string has to be guessed from the text, and whether
        a field is itself a nested object/array is inferred from whether
        its children are, in turn, type-wrapper tags.
    """
    tag = el.tag
    children = list(el)

    if tag == "Array":
        return [_parse_value(c) for c in children]
    if tag == "Object":
        return {c.tag: _parse_value(c) for c in children}
    if tag in ("String", "Number"):
        return _leaf_text(el)

    # custom-named field tag (Object/Array member, or Message arg slot)
    if not children:
        return _leaf_text(el)
    child_tags = {c.tag for c in children}
    if child_tags <= _WRAPPER_TAGS:
        vals = [_parse_value(c) for c in children]
        return vals[0] if len(vals) == 1 else vals
    return {c.tag: _parse_value(c) for c in children}


def parse_stream_xml(path):
    """Yield (tag_time_ms, method, args[]) for every <Message> in one stream xml."""
    tree = ET.parse(path)
    root = tree.getroot()
    for msg in root.findall("Message"):
        tag_time = int(msg.get("time", 0))
        method = None
        args = []
        for child in msg:
            if child.tag == "Method":
                method = (child.text or "").strip()
            else:
                args.append(_parse_value(child))
        yield tag_time, method, args


def ms_to_hms(ms):
    if ms is None:
        return None
    s = ms / 1000.0
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = s % 60
    return f"{h:02d}:{m:02d}:{sec:06.3f}"


def classify_stream(extract_dir, stream_name, state):
    """Apply the same event model used for the live WS capture to one
    extracted <stream_name>.xml, mutating the shared `state` dict."""
    path = os.path.join(extract_dir, f"{stream_name}.xml")
    classify_messages(parse_stream_xml(path), stream_name, state)


def classify_messages(messages, stream_name, state):
    """Source-agnostic classifier: consumes (tag_time, method, args) tuples
    from either the XML dump (parse_stream_xml) or the raw FLV/AMF0 binary
    (amf0.iter_script_messages) and mutates the shared `state` dict."""
    seen_ids = state["_seen_ids"]

    for tag_time, method, args in messages:
        if method == "onMetaData" and args:
            meta0 = args[0]
            if isinstance(meta0, dict):
                dur = meta0.get("duration")
            elif isinstance(meta0, list) and meta0:
                dur = meta0[0]
            else:
                dur = None
            if isinstance(dur, (int, float)) and dur > state["meta"].get("duration_sec", 0):
                state["meta"]["duration_sec"] = dur
                state["meta"]["duration_hms"] = ms_to_hms(dur * 1000)
            continue

        if method != "playEvent" or not args:
            continue

        arg0 = args[0]
        if arg0 in ("__start__", "__stop__"):
            continue

        # transcriptstream: chat bubble {iconType, label, name, time}
        if isinstance(arg0, dict) and arg0.get("iconType") == "chat":
            state["chat"].append({
                "time_ms": arg0.get("time"),
                "time_hms": ms_to_hms(arg0.get("time")),
                "name": arg0.get("name"),
                "text": arg0.get("label"),
            })
            continue

        ev_name = arg0.get("name") if isinstance(arg0, dict) else None
        ev_id = arg0.get("id") if isinstance(arg0, dict) else None
        ev_time = arg0.get("time") if isinstance(arg0, dict) else tag_time

        dedupe_key = (stream_name, ev_name, ev_id)
        if ev_id is not None:
            if dedupe_key in seen_ids:
                continue
            seen_ids.add(dedupe_key)

        arg1 = args[1] if len(args) > 1 else None
        arg2 = args[2] if len(args) > 2 else None

        if ev_name == "userCreated" and isinstance(arg1, dict):
            rec_id = arg1.get("id")
            state["users_raw"][rec_id] = arg1
            state["open_sessions"][rec_id] = {
                "record_id": rec_id, "email": arg1.get("email"),
                "fullName": arg1.get("fullName"), "role": arg1.get("role"),
                "join_ms": ev_time,
            }
            continue

        if ev_name == "userDeleted":
            rec_id = arg1
            sess = state["open_sessions"].pop(rec_id, None)
            rec = state["users_raw"].get(rec_id, {})
            state["attendance"].append({
                "record_id": rec_id, "email": rec.get("email"),
                "fullName": rec.get("fullName"),
                "join_ms": sess["join_ms"] if sess else None,
                "leave_ms": ev_time,
            })
            continue

        if ev_name == "StreamManagerId_Mainstream" and isinstance(arg2, list):
            for s in arg2:
                state["streams"].append({
                    "time_ms": ev_time, "time_hms": ms_to_hms(ev_time),
                    "event": arg1, "streamId": s.get("streamId"),
                    "streamName": s.get("streamName"),
                    "streamType": s.get("streamType"),
                    "publisherRecordId": s.get("streamPublisherID"),
                    "startTime_ms": s.get("startTime"),
                })
            continue

        if (ev_name and "ContentManager" in str(ev_name)) or stream_name.startswith("ftcontent"):
            if arg1 in ("setContentSo", "setPointerSo", "setControlsSo") and isinstance(arg2, list):
                state["content_share_events"][stream_name].append({
                    "time_ms": ev_time, "time_hms": ms_to_hms(ev_time),
                    "so": arg1, "changes": arg2,
                })
            continue

        if stream_name.startswith("ftchat") and isinstance(arg2, list) and arg1 and str(arg1).startswith("setHistory"):
            for m in arg2:
                if isinstance(m, dict) and "text" in m:
                    state["chat_history"].append({
                        "time_ms": ev_time, "time_hms": ms_to_hms(ev_time),
                        "fromName": m.get("fromName"), "fromPID": m.get("fromPID"),
                        "toName": m.get("toName"), "text": m.get("text"),
                        "when_epoch_ms": m.get("when"),
                    })
            continue

        if ev_name in ("podMoved", "podSized", "podDepthChanged", "backgroundChanged"):
            state["pod_layout_events"].append({
                "time_ms": ev_time, "time_hms": ms_to_hms(ev_time),
                "event": ev_name, "data": arg1,
            })
            continue

        if ev_name in ("layoutManagerSerialized", "podManagerSerialized",
                        "userManagerSerialized", "podTypeManagerSerialized",
                        "roomManagerSerialized"):
            state["pod_snapshots"][ev_name] = {
                "time_ms": ev_time, "time_hms": ms_to_hms(ev_time), "data": arg1,
            }
            continue


def parse_archive(extract_dir):
    state = {
        "meta": {}, "users_raw": {}, "open_sessions": {}, "attendance": [],
        "chat": [], "chat_history": [], "streams": [],
        "content_share_events": defaultdict(list),
        "pod_layout_events": [], "pod_snapshots": {},
        "_seen_ids": set(),
    }

    xml_files = sorted(glob.glob(os.path.join(extract_dir, "*.xml")))
    stream_names = []
    for f in xml_files:
        name = os.path.splitext(os.path.basename(f))[0]
        if name in ("document-metadata", "sco_metadata", "telephony-files"):
            continue
        # "indexstream" is a condensed duplicate of "mainstream" (same event
        # types, far fewer messages - looks like a seek/keyframe index).
        # Skip it when mainstream is present to avoid double-counting every
        # room-level event (users, streams, content-share, pod layout...).
        if name == "indexstream" and os.path.exists(os.path.join(extract_dir, "mainstream.xml")):
            continue
        stream_names.append(name)

    for name in stream_names:
        classify_stream(extract_dir, name, state)

    for rec_id, sess in state["open_sessions"].items():
        rec = state["users_raw"].get(rec_id, {})
        state["attendance"].append({
            "record_id": rec_id, "email": rec.get("email"),
            "fullName": rec.get("fullName"),
            "join_ms": sess["join_ms"], "leave_ms": None,
        })

    by_person = defaultdict(lambda: {"fullName": None, "sessions": []})
    for a in state["attendance"]:
        key = a["email"] or a["fullName"] or a["record_id"]
        by_person[key]["fullName"] = a["fullName"]
        by_person[key]["sessions"].append({
            "join_ms": a["join_ms"], "join_hms": ms_to_hms(a["join_ms"]),
            "leave_ms": a["leave_ms"], "leave_hms": ms_to_hms(a["leave_ms"]),
        })

    for s in state["streams"]:
        s["publisherName"] = state["users_raw"].get(s["publisherRecordId"], {}).get("fullName")

    state["chat"].sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))
    state["chat_history"].sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))
    state["streams"].sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))
    state["pod_layout_events"].sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))

    return {
        "meta": state["meta"],
        "streams_found": stream_names,
        "people": by_person,
        "attendance_raw": state["attendance"],
        "chat": state["chat"],
        "chat_history_full": state["chat_history"],
        "streams": state["streams"],
        "content_share_events": state["content_share_events"],
        "pod_layout_events": state["pod_layout_events"],
        "pod_snapshots_present": list(state["pod_snapshots"].keys()),
    }


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # see lib/parse_connect_archive.py __main__ note
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    extract_dir = sys.argv[1] if len(sys.argv) > 1 else "raw_extracted"
    outp = sys.argv[2] if len(sys.argv) > 2 else "full_timeline.json"
    result = parse_archive(extract_dir)
    json.dump(result, open(outp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    print("Streams found:", result["streams_found"])
    print("Meta:", result["meta"])
    print("Distinct people:", len(result["people"]))
    print("Chat (transcriptstream):", len(result["chat"]))
    print("Chat (full history incl. pre-join scrollback):", len(result["chat_history_full"]))
    print("Stream add/remove events:", len(result["streams"]))
    for k, v in result["content_share_events"].items():
        print(f"Content/share events on '{k}':", len(v))
    print("Pod layout events:", len(result["pod_layout_events"]))
    print("Snapshots present:", result["pod_snapshots_present"])
    print("\nWrote", outp)
