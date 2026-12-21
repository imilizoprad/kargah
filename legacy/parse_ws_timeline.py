#!/usr/bin/env python3
"""
connect2mp4 - WebSocket/RTMP sync-channel parser

Adobe Connect's (Flash) recording playback tunnels one RTMP NetConnection
over a WebSocket proxy. That connection multiplexes several named
NetStreams, each one a separate timeline of room events:

    indexstream   -> master room timeline: users, pods layout, content
                     share state, voip/video stream add/remove
    ftcontent{N}  -> a specific Share pod's own state (slide/doc/whiteboard,
                     pointer, controls)
    ftchat{N}     -> chat pod state
    ftstage{N}    -> main-stage/video layout pod
    transcriptstream -> full chat log replayed with absolute ms timestamps

Every event's "time" field is milliseconds since the recording started,
so this is a ready-made EDL (edit decision list) for reconstructing the
whole session: who was present when, what was shared when, what was said
when, and when each audio/video stream started/stopped.

This script normalizes a captured log (array of {payload: <json-string>, ...})
into one timeline.json with:
  meta        - duration, room name, created date
  users       - distinct people (grouped by email) with every join/leave
  attendance  - raw join/leave intervals (participant-record level)
  chat        - transcript: {time_ms, name, text}
  streams     - audio/video (cameraVoip, etc.) add/remove with publisher id
  shares      - content-pod state changes (ctID, shareType, whiteboard, wbOn...)
  pods        - layout/pod manager snapshots + incremental move/resize events

Usage:
    python3 parse_ws_timeline.py <input_log.json> <output_timeline.json>
"""
import json
import sys
from collections import defaultdict


def load_messages(path):
    raw = json.load(open(path, encoding="utf-8"))
    out = []
    for d in raw:
        try:
            j = json.loads(d["payload"])
        except (KeyError, json.JSONDecodeError):
            continue
        j["_wallclock"] = d.get("time")
        j["_direction"] = d.get("direction")
        out.append(j)
    return out


def ms_to_hms(ms):
    if ms is None:
        return None
    s = ms / 1000.0
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = s % 60
    return f"{h:02d}:{m:02d}:{sec:06.3f}"


def parse(path):
    msgs = load_messages(path)

    meta = {}
    stream_name_by_nsid = {}   # nsID_3 -> "ftstage2" etc, from NSFunc play calls
    seen_event_ids = set()     # dedupe (nsId, name, id) resync replays

    streams = []
    chat = []
    content_events = defaultdict(list)   # nsId -> list of content/pointer/control changes
    users_raw = {}             # participant-record id -> record (last known)
    attendance = []            # {id, email, fullName, join_ms, leave_ms}
    open_sessions = {}         # id -> record waiting for leave
    pod_layout_events = []
    pod_snapshots = {}

    for j in msgs:
        t = j.get("type")

        if t == "NSFunc" and j.get("method") == "play":
            stream_name_by_nsid[j.get("nsId")] = j.get("streamName")
            continue

        if t != "NsSync":
            continue

        nsid = j.get("nsId")
        method = j.get("method")

        if method == "onData" and j.get("cmdString") == "onMetaData":
            dur = j.get("params", {}).get("arg_0", {}).get("duration")
            if dur and dur > meta.get("duration_sec", 0):
                meta["duration_sec"] = dur
                meta["duration_hms"] = ms_to_hms(dur * 1000)
            continue

        if method != "onData":
            continue

        params = j.get("params", {})
        arg0 = params.get("arg_0")

        # ---- transcriptstream: chat replay with absolute ms time ----
        if isinstance(arg0, dict) and arg0.get("iconType") == "chat":
            chat.append({
                "time_ms": arg0.get("time"),
                "time_hms": ms_to_hms(arg0.get("time")),
                "name": arg0.get("name"),
                "text": arg0.get("label"),
            })
            continue

        # Named/managed events carry a wrapper {id, name, time}
        ev_name = arg0.get("name") if isinstance(arg0, dict) else None
        ev_id = arg0.get("id") if isinstance(arg0, dict) else None
        ev_time = arg0.get("time") if isinstance(arg0, dict) else None

        dedupe_key = (nsid, ev_name, ev_id)
        if ev_id is not None:
            if dedupe_key in seen_event_ids:
                continue
            seen_event_ids.add(dedupe_key)

        arg1 = params.get("arg_1")
        arg2 = params.get("arg_2")

        # ---- indexstream: user lifecycle ----
        if ev_name == "userCreated" and isinstance(arg1, dict):
            rec_id = arg1.get("id")
            users_raw[rec_id] = arg1
            open_sessions[rec_id] = {
                "record_id": rec_id,
                "email": arg1.get("customFields", {}).get(
                    "first-name", "") and arg1.get("email"),
                "fullName": arg1.get("fullName"),
                "role": arg1.get("role"),
                "join_ms": ev_time,
            }
            continue

        if ev_name == "userDeleted":
            rec_id = arg1
            sess = open_sessions.pop(rec_id, None)
            rec = users_raw.get(rec_id, {})
            attendance.append({
                "record_id": rec_id,
                "email": rec.get("email"),
                "fullName": rec.get("fullName"),
                "join_ms": sess["join_ms"] if sess else None,
                "leave_ms": ev_time,
            })
            continue

        # ---- indexstream: voip/video stream add/remove ----
        if ev_name == "StreamManagerId_Mainstream" and isinstance(arg2, list):
            for s in arg2:
                streams.append({
                    "time_ms": ev_time,
                    "time_hms": ms_to_hms(ev_time),
                    "event": arg1,                     # streamAdded / streamRemoved
                    "streamId": s.get("streamId"),
                    "streamName": s.get("streamName"),
                    "streamType": s.get("streamType"),
                    "publisherRecordId": s.get("streamPublisherID"),
                    "startTime_ms": s.get("startTime"),
                })
            continue

        # ---- any ContentManager (indexstream or a specific ftcontentN pod) ----
        if ev_name and "ContentManager" in str(ev_name) or (
                stream_name_by_nsid.get(nsid, "").startswith("ftcontent")):
            if arg1 in ("setContentSo", "setPointerSo", "setControlsSo") and isinstance(arg2, list):
                content_events[stream_name_by_nsid.get(nsid, nsid)].append({
                    "time_ms": ev_time,
                    "time_hms": ms_to_hms(ev_time),
                    "so": arg1,
                    "changes": arg2,
                })
            continue

        # ---- pod layout ----
        if ev_name in ("podMoved", "podSized", "podDepthChanged", "backgroundChanged"):
            pod_layout_events.append({
                "time_ms": ev_time, "time_hms": ms_to_hms(ev_time),
                "event": ev_name, "data": arg1,
            })
            continue

        if ev_name in ("layoutManagerSerialized", "podManagerSerialized",
                        "userManagerSerialized", "podTypeManagerSerialized",
                        "roomManagerSerialized"):
            pod_snapshots[ev_name] = {
                "time_ms": ev_time, "time_hms": ms_to_hms(ev_time), "data": arg1,
            }
            continue

    # close out anyone never explicitly removed (still present at capture end)
    for rec_id, sess in open_sessions.items():
        rec = users_raw.get(rec_id, {})
        attendance.append({
            "record_id": rec_id,
            "email": rec.get("email"),
            "fullName": rec.get("fullName"),
            "join_ms": sess["join_ms"],
            "leave_ms": None,
        })

    # group attendance by email -> one real person, many join/leave intervals
    by_person = defaultdict(lambda: {"fullName": None, "sessions": []})
    for a in attendance:
        key = a["email"] or a["fullName"] or a["record_id"]
        by_person[key]["fullName"] = a["fullName"]
        by_person[key]["sessions"].append(
            {"join_ms": a["join_ms"], "join_hms": ms_to_hms(a["join_ms"]),
             "leave_ms": a["leave_ms"], "leave_hms": ms_to_hms(a["leave_ms"])})

    for s in streams:
        s["publisherName"] = users_raw.get(s["publisherRecordId"], {}).get("fullName")

    chat.sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))
    streams.sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))
    pod_layout_events.sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))

    return {
        "meta": meta,
        "people": by_person,
        "attendance_raw": attendance,
        "chat": chat,
        "streams": streams,
        "content_share_events": content_events,
        "pod_layout_events": pod_layout_events,
        "pod_snapshots_present": list(pod_snapshots.keys()),
    }


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # see lib/parse_connect_archive.py __main__ note
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    inp = sys.argv[1] if len(sys.argv) > 1 else "websocket_logs_20261019_132941.json"
    outp = sys.argv[2] if len(sys.argv) > 2 else "timeline.json"
    result = parse(inp)
    json.dump(result, open(outp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    print(f"Duration: {result['meta']}")
    print(f"Distinct people seen: {len(result['people'])}")
    print(f"Chat messages: {len(result['chat'])}")
    print(f"Stream add/remove events: {len(result['streams'])}")
    for name, evs in result["content_share_events"].items():
        print(f"Content/share events on '{name}': {len(evs)}")
    print(f"Pod layout events: {len(result['pod_layout_events'])}")
    print(f"Snapshot types captured: {result['pod_snapshots_present']}")
    print(f"\nWrote {outp}")
