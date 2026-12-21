#!/usr/bin/env python3
"""
connect2mp4 - scene model builder: timeline.json -> scene.json

This is the layer that makes multiple render modes possible without
re-parsing the archive (see docs/ARCHITECTURE.md). `timeline.json` is full
of Adobe-Connect-internal plumbing a renderer shouldn't need to know about:
numeric ctIDs, pod ids, which of 6 differently-suffixed `ftcontentN.flv`
files is "the same pod", stream names like `screenshare_3_17`, raw AMF0
change-list diffs (`{"code":"change","name":"ctID","newValue":15,...}`).

scene.json is the opposite: a single time-ordered list of plain, discriminated
events (`{"t": 74066, "type": "share_start", ...}`) plus static lookup
tables (`people`, `pods`, `tracks`, `documents`), with every Adobe Connect
ID already resolved to something a render mode can use directly. Every
render mode (faithful/presentation/video-focused/minimal/...) consumes this
same file; none of them touch timeline.json or raw AMF0 ever.

`tracks` declares *logical* audio/video/screenshare tracks and which raw
archive stream files cover them, but not yet actual decoded/seekable file
paths - that's assets.py's job (decode/remux + optional PDF rasterization),
run separately so scene.json stays stable even if you re-resolve assets
with different options (e.g. swap in a real source PDF later).

Usage:
    python3 scene_model.py <timeline.json> <scene.json>
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from parse_connect_archive import sanitize_for_json  # noqa: E402 - defense in depth, see its docstring


def person_key_for(fullname_or_id, people):
    """`people` in timeline.json is already keyed by email/fullName/record_id
    (see lib/parse_connect_archive.py). Re-use those same keys so scene.json
    and timeline.json can be cross-referenced by a human during debugging."""
    return fullname_or_id


def build_people(timeline):
    people = {}
    for key, info in timeline["people"].items():
        people[key] = {"fullName": info.get("fullName"), "key": key}
    return people


def build_pods(timeline):
    """Every pod that ever existed, not just the ones with their own AMF
    content stream (ftcontent*/ftchat*/ftstage*). Pods like the Attendees
    list (FtPeopleList) or a Poll (FtQuestion) have no stream of their own -
    they only show up in `pod_info` (from podManagerSerialized/podCreated)
    and `layout_geometry` (their position/size). Merge all three sources so
    `pods` is the complete pod roster a "faithful" layout needs."""
    pods = {}
    for pod_key, info in timeline["pod_continuity"].items():
        if pod_key == "_unresolved":
            continue
        pods[pod_key] = {
            "podId": info.get("podId"), "podName": info.get("podName"),
            "podType": info.get("podType"), "files": info.get("files_in_order", []),
        }

    known_pod_ids = {p["podId"] for p in pods.values()}
    extra_ids = set(timeline.get("pod_info", {}).keys())
    for layout in timeline.get("layout_geometry", {}).values():
        extra_ids |= set(layout.keys())
    for pod_id in extra_ids - known_pod_ids:
        info = timeline.get("pod_info", {}).get(pod_id, {})
        pods[f"pod_{pod_id}"] = {
            "podId": pod_id, "podName": info.get("name"),
            "podType": info.get("type"), "files": [],
        }

    pods["_unresolved_streams"] = timeline["pod_continuity"].get("_unresolved", {}).get("files_in_order", [])
    return pods


def build_room(timeline, pods):
    """The reference canvas (confirmed identical - 791x560, nominal 800x600 -
    across all 3 sessions seen, but read from data not hardcoded, see
    docs/FINDINGS.md) plus, per pod, a single time-ordered list of geometry
    *patches* merging two sources that each only carry part of the picture:
      - layoutManagerSerialized snapshots: full {x,y,w,h,depth} whenever the
        room state gets (re-)serialized (session start, and any reconnect)
      - podMoved/podSized/podDepthChanged: incremental deltas as a
        presenter actually drags/resizes/restacks a pod
    A renderer applies them in order, patching only the fields each event
    carries - this is the data a "faithful" (pixel-accurate) layout mode
    needs; `modes/default.css`'s fixed grid doesn't consume any of this.

    Only layout "L1" has ever been observed active in any session (every
    `roomLayoutChanged` marker says 'Sharing', which every session's actual
    pod activity is consistent with being L1) - still an open question if a
    session ever actually switches layouts, see docs/FINDINGS.md.
    """
    room_info = timeline.get("room_info", {})
    room_size = room_info.get("roomSize") or {}
    active_layout = "L1"

    geometry = {}  # podKey -> [{t, x?, y?, w?, h?, depth?}, ...] time-ordered
    pod_id_to_key = {info["podId"]: key for key, info in pods.items() if key != "_unresolved_streams"}

    for pod_id, snapshots in timeline.get("layout_geometry", {}).get(active_layout, {}).items():
        pod_key = pod_id_to_key.get(pod_id)
        if not pod_key:
            continue
        for snap in snapshots:
            geometry.setdefault(pod_key, []).append({
                "t": snap["time_ms"], "x": snap.get("x"), "y": snap.get("y"),
                "w": snap.get("w"), "h": snap.get("h"), "depth": snap.get("depth"),
            })

    for ev in timeline["pod_layout_events"]:
        if ev["event"] not in ("podMoved", "podSized", "podDepthChanged") or ev.get("time_ms") is None:
            continue
        pod_key = podid_to_podkey(ev.get("podId"), pods)
        if not pod_key:
            continue
        patch = {"t": ev["time_ms"]}
        for field in ("x", "y", "w", "h", "depth"):
            if field in ev:
                patch[field] = ev[field]
        geometry.setdefault(pod_key, []).append(patch)

    for pod_key in geometry:
        geometry[pod_key].sort(key=lambda p: (p["t"] is None, p["t"]))

    # A pod present from session start never gets an explicit `podAdded` -
    # only pods created *during* the session do. So: fall back to "visible
    # from its earliest known geometry" only for pods that never have an
    # explicit add event, to avoid two redundant/overlapping visibility
    # intervals for the same pod (caught by comparing against real data -
    # pod 23 initially produced two overlapping 'visible' windows this way).
    pods_with_explicit_add = {
        podid_to_podkey(ev.get("podId"), pods)
        for ev in timeline["pod_layout_events"]
        if ev["event"] == "podAdded" and ev.get("time_ms") is not None
    } - {None}

    visibility = {}
    for pod_key, patches in geometry.items():
        if pod_key not in pods_with_explicit_add:
            visibility[pod_key] = [{"start_ms": patches[0]["t"], "end_ms": None}]
    for ev in timeline["pod_layout_events"]:
        if ev.get("time_ms") is None or ev["event"] not in ("podAdded", "podRemoved"):
            continue
        pod_key = podid_to_podkey(ev.get("podId"), pods)
        if not pod_key:
            continue
        if ev["event"] == "podAdded":
            visibility.setdefault(pod_key, []).append({"start_ms": ev["time_ms"], "end_ms": None})
        else:
            intervals = visibility.get(pod_key)
            if intervals and intervals[-1]["end_ms"] is None:
                intervals[-1]["end_ms"] = ev["time_ms"]
    for pod_key in visibility:
        visibility[pod_key].sort(key=lambda v: (v["start_ms"] is None, v["start_ms"]))

    return {
        "size": {"w": room_size.get("w"), "h": room_size.get("h")},
        "activeLayout": active_layout,
        "geometry": geometry,
        "visibility": visibility,
    }


def file_to_pod_key(stream_name, pods):
    for pod_key, info in pods.items():
        if pod_key == "_unresolved_streams":
            continue
        if stream_name in info["files"]:
            return pod_key
    return None


def podid_to_podkey(podid, pods):
    if podid is None:
        return None
    podid_i = int(podid) if isinstance(podid, float) else podid
    key = f"pod_{podid_i}"
    return key if key in pods else None


def build_tracks(timeline, pods):
    """One logical track per streamId (e.g. 'cameraVoip_0'), merging every
    reconnect into that one track's `segments` list instead of emitting a
    separate track per reconnect blip - a presenter dropping/rejoining 11
    times (session 2 has exactly this) is still ONE audio track with 11
    segments, each pointing at its own archive file/time-range, not 11
    different tracks. A/V presence (`has_video`/`has_audio`) is unioned
    across all of a track's segments: a webcam that only had video for part
    of its life still counts as a video track overall, and its own audio
    rides along in `segments[i].has_audio` rather than being duplicated out
    into a second, parallel audio track.
    """
    import collections
    by_stream_id = collections.defaultdict(list)
    open_by_stream_id = {}
    for ev in timeline["streams"]:
        sid = ev["streamId"]
        if ev["event"] == "streamAdded":
            open_by_stream_id[sid] = ev
        elif ev["event"] == "streamRemoved":
            start_ev = open_by_stream_id.pop(sid, None)
            if start_ev:
                by_stream_id[sid].append((start_ev, ev))
    for sid, start_ev in open_by_stream_id.items():
        by_stream_id[sid].append((start_ev, None))  # never explicitly removed

    tracks = {"audio": [], "video": [], "screenshare": []}
    for sid, pairs in by_stream_id.items():
        pairs.sort(key=lambda p: (p[0]["time_ms"] is None, p[0]["time_ms"]))
        first = pairs[0][0]
        kind = "screenshare" if first["streamType"] == "screenshare" else "cameraVoip"
        segments, any_video, any_audio = [], False, False
        for start_ev, end_ev in pairs:
            stream_name = (start_ev["streamName"] or "").lstrip("/")
            av_info = timeline["av_streams"].get(stream_name, {})
            any_video = any_video or av_info.get("has_video", False)
            any_audio = any_audio or av_info.get("has_audio", False)
            segments.append({
                "streamFile": stream_name,
                "start_ms": start_ev["time_ms"], "end_ms": end_ev["time_ms"] if end_ev else None,
                "has_video": av_info.get("has_video", False), "has_audio": av_info.get("has_audio", False),
                "videocodecid": av_info.get("videocodecid"), "audiocodecid": av_info.get("audiocodecid"),
                "source_duration_sec": av_info.get("duration_sec"),
            })
        track = {
            "id": f"track_{sid}", "streamId": sid,
            "publisherPersonId": first.get("publisherRecordId"), "publisherName": first.get("publisherName"),
            "has_video": any_video, "has_audio": any_audio,
            "start_ms": segments[0]["start_ms"], "end_ms": segments[-1]["end_ms"],
            "segments": segments,
        }
        bucket = "screenshare" if kind == "screenshare" else ("video" if any_video else "audio")
        tracks[bucket].append(track)

    for lst in tracks.values():
        lst.sort(key=lambda t: (t["start_ms"] is None, t["start_ms"]))
    return tracks


def build_documents(timeline):
    """One entry per ctID that was ever actually displayed (from
    share_segments, so a registered-but-never-shown ctID doesn't produce a
    phantom document), enriched with its whiteboard pages/shapes and PDF
    viewer state if any."""
    docs = {}
    shown_ctids = {seg["ctID"] for seg in timeline["share_segments"]}
    for ctid, cat in timeline["content_catalog"].items():
        ctid_i = int(ctid) if str(ctid).lstrip("-").isdigit() else ctid
        if ctid_i not in shown_ctids:
            continue
        docs[str(ctid_i)] = {
            "ctID": ctid_i, "shareType": cat.get("shareType"), "label": cat.get("label"),
            "documentDescriptor": cat.get("documentDescriptor"),
            "screenDescriptor": cat.get("screenDescriptor"),
            "nativeWidth": None, "nativeHeight": None,
            "pages": {},  # page_index -> {"shapes": [...]}
            "pdf_state": [],
            # [{t, page}] - which page was on screen when; a player needs
            # this to know which page's shapes to draw at a given time for
            # a multi-page whiteboard/PDF (confirmed real: session 3's
            # textbook PDF alone has pages 0-14 navigated).
            "page_changes": [],
        }

    # Attach whiteboard native canvas size + per-page shapes. We don't have a
    # direct ctID on whiteboard_state/whiteboard_shapes (they're per *pod
    # stream*, e.g. "ftcontent1"), so resolve via which document was active
    # on that pod/stream at that timestamp (share_segments already has that).
    segments_by_stream = {}
    for seg in timeline["share_segments"]:
        segments_by_stream.setdefault(seg["stream"], []).append(seg)
    for lst in segments_by_stream.values():
        lst.sort(key=lambda s: (s["start_ms"] is None, s["start_ms"]))

    def ctid_at(stream_name, t_ms):
        for seg in segments_by_stream.get(stream_name, []):
            if seg["start_ms"] is not None and t_ms is not None and seg["start_ms"] <= t_ms and \
                    (seg["end_ms"] is None or t_ms < seg["end_ms"]):
                return seg["ctID"]
        return None

    for stream_name, changes in timeline["whiteboard_state"].items():
        for ch in changes:
            ctid = ctid_at(stream_name, ch["time_ms"])
            doc = docs.get(str(ctid))
            if not doc:
                continue
            for c in ch["changes"]:
                if c.get("name") == "nativeWidth":
                    doc["nativeWidth"] = c.get("newValue")
                if c.get("name") == "nativeHeight":
                    doc["nativeHeight"] = c.get("newValue")
                if c.get("name") == "currentPage" and c.get("newValue") is not None:
                    doc["page_changes"].append({"t": ch["time_ms"], "page": int(c["newValue"])})

    for shape_ev in timeline["whiteboard_shapes"]:
        ctid = ctid_at(shape_ev["stream"], shape_ev["time_ms"])
        doc = docs.get(str(ctid))
        if not doc:
            continue
        page = doc["pages"].setdefault(str(shape_ev["page"]), {"shapes": []})
        page["shapes"].append({
            "t": shape_ev["time_ms"], "shapeId": shape_ev["shapeId"],
            "action": shape_ev["action"], "shape": shape_ev["shape"],
        })

    for pdf_ev in timeline["pdf_state"]:
        ctid = ctid_at(pdf_ev["stream"], pdf_ev["time_ms"])
        doc = docs.get(str(ctid))
        if doc:
            doc["pdf_state"].append({k: v for k, v in pdf_ev.items() if k != "stream"})

    for doc in docs.values():
        doc["page_changes"].sort(key=lambda p: (p["t"] is None, p["t"]))

    return docs


def build_events(timeline, pods):
    events = []

    for person_key, info in timeline["people"].items():
        for sess in info["sessions"]:
            if sess["join_ms"] is not None:
                events.append({"t": sess["join_ms"], "type": "participant_join", "personKey": person_key})
            if sess["leave_ms"] is not None:
                events.append({"t": sess["leave_ms"], "type": "participant_leave", "personKey": person_key})

    for c in timeline["chat"]:
        if c["time_ms"] is None:
            continue
        events.append({"t": c["time_ms"], "type": "chat_message", "name": c["name"], "text": c["text"]})

    for seg in timeline["share_segments"]:
        pod_key = file_to_pod_key(seg["stream"], pods)
        if seg["start_ms"] is not None:
            events.append({
                "t": seg["start_ms"], "type": "share_start", "podKey": pod_key,
                "ctID": seg["ctID"], "shareType": seg["shareType"], "label": seg["label"],
                "sharerPersonId": seg["sharerUserId"], "sharerName": seg["sharerName"],
            })
        if seg["end_ms"] is not None:
            events.append({"t": seg["end_ms"], "type": "share_stop", "podKey": pod_key, "ctID": seg["ctID"]})

    for ev in timeline["pod_layout_events"]:
        if ev["time_ms"] is None:
            continue
        out_ev = {"t": ev["time_ms"], "type": f"pod_{ev['event']}"}
        # podMoved/podSized/podDepthChanged/podRenamed/podTitleSuffixChanged
        # carry a resolvable podId - everything else (podCreated/podAdded/
        # podRemoved/backgroundChanged) keeps its original raw `data`.
        # Note: x/y/w/h are in Adobe Connect's internal room coordinate
        # space - the exact reference canvas size is unconfirmed (see
        # docs/FINDINGS.md); the default player layout does not use these
        # directly, they're carried through for a future pixel-accurate mode.
        if "podId" in ev:
            out_ev["podKey"] = podid_to_podkey(ev["podId"], pods)
            for field in ("x", "y", "w", "h", "depth", "value"):
                if field in ev:
                    out_ev[field] = ev[field]
        else:
            out_ev["data"] = ev["data"]
        events.append(out_ev)

    for c in timeline["screen_cursor"]:
        pod_key = file_to_pod_key(c["stream"], pods)
        events.append({"t": c["time_ms"], "type": "cursor_move", "podKey": pod_key,
                        "x": c["x"], "y": c["y"], "btn": c["btn"], "cursor": c["cursor"]})

    events.sort(key=lambda e: (e["t"] is None, e["t"]))
    return events


def build_scene(timeline, verbose=False, on_log=None):
    log = on_log if on_log is not None else ((lambda msg: print(f"  [scene] {msg}")) if verbose else None)
    people = build_people(timeline)
    pods = build_pods(timeline)
    room = build_room(timeline, pods)
    tracks = build_tracks(timeline, pods)
    documents = build_documents(timeline)
    events = build_events(timeline, pods)

    if log:
        import collections
        log(f"room size: {room['size'].get('w')}x{room['size'].get('h')}, activeLayout={room['activeLayout']}")
        for pk, pinfo in sorted(pods.items()):
            if pk == "_unresolved_streams":
                continue
            n_geo = len(room["geometry"].get(pk, []))
            vis = room["visibility"].get(pk, [])
            log(f"pod {pk}: type={pinfo.get('podType')} name={pinfo.get('podName')!r} geo_patches={n_geo} visibility_windows={len(vis)}")
        for kind in ("audio", "video", "screenshare"):
            for tr in tracks[kind]:
                log(
                    f"track [{kind}] {tr['id']}: publisher={tr.get('publisherName')!r} "
                    f"segments={len(tr['segments'])} span=[{tr['start_ms']}..{tr['end_ms']}]ms"
                )
        for ctid, doc in sorted(documents.items(), key=lambda kv: str(kv[0])):
            n_shapes = sum(len(p["shapes"]) for p in doc["pages"].values())
            log(
                f"document ctID={ctid}: type={doc['shareType']} label={doc.get('label')!r} "
                f"pages={len(doc['pages'])} shapes={n_shapes} page_changes={len(doc['page_changes'])}"
            )
        counts = dict(collections.Counter(e["type"] for e in events))
        log(f"events total={len(events)} breakdown={counts}")

    return {
        "schema_version": "1.0",
        "meta": timeline["meta"],
        "people": people,
        "pods": pods,
        "room": room,
        "tracks": tracks,
        "documents": documents,
        "events": events,
        "source_parse_errors": timeline.get("parse_errors", []),
    }


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # see lib/parse_connect_archive.py __main__ note
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    args_pos = [a for a in sys.argv[1:] if a not in ("-v", "--verbose")]
    verb = any(a in ("-v", "--verbose") for a in sys.argv[1:])
    inp = args_pos[0] if len(args_pos) > 0 else "timeline.json"
    outp = args_pos[1] if len(args_pos) > 1 else "scene.json"
    timeline = json.load(open(inp, encoding="utf-8"))
    scene = build_scene(timeline, verbose=verb)
    with open(outp, "w", encoding="utf-8") as f:
        json.dump(sanitize_for_json(scene), f, ensure_ascii=False, indent=2, allow_nan=False)

    print(f"People: {len(scene['people'])}")
    print(f"Pods: {len([k for k in scene['pods'] if k != '_unresolved_streams'])}"
          f" (+ {len(scene['pods']['_unresolved_streams'])} unresolved streams)")
    print(f"Tracks: audio={len(scene['tracks']['audio'])} video={len(scene['tracks']['video'])} "
          f"screenshare={len(scene['tracks']['screenshare'])}")
    print(f"Documents: {len(scene['documents'])}")
    for ctid, doc in scene["documents"].items():
        print(f"  ctID={ctid} {doc['shareType']} '{doc['label']}' pages={list(doc['pages'].keys())}")
    print(f"Events: {len(scene['events'])}")
    import collections
    print("  by type:", dict(collections.Counter(e['type'] for e in scene['events'])))
    print(f"\nWrote {outp}")
