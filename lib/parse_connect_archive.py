#!/usr/bin/env python3
"""
connect2mp4 - canonical archive parser (reads the RAW FLV/AMF0 binaries).

This is the PRIMARY tool for turning an Adobe Connect offline-recording
archive into one normalized `timeline.json` describing the entire session:
attendees (join/leave), chat, audio/video stream lifecycle, every Share-pod
content change (whiteboard/PDF/screen-share), whiteboard pen-stroke shapes,
PDF viewer state, screen-share cursor/viewport, and pod layout.

Why FLV/AMF0 and not the paired .xml dumps some exports also include: see
docs/FINDINGS.md section 4 ("the redaction discovery") - the .xml can be a
lossy/redacted re-serialization, the .flv binary is authoritative.

v2 additions (session 2: whiteboard annotations + PDF + screen share):
  - POD CONTINUITY: a pod's archived stream file gets a new numeric suffix
    every time the room has a reconnect/resync (e.g. ftcontent1 -> ftcontent15
    are the SAME Share pod, module id 20, just two archive segments either
    side of a mid-session reconnect). Resolved via `layoutManagerSerialized`'s
    module.indexInfo.fileName, which is the only place that links a stream
    file name back to a stable pod/module id.
  - SHARE CATALOG: the *global* `ContentManagerId_Mainstream` channel (on
    mainstream/indexstream) maintains a `presenters/all/ContentDb_so` object
    keyed by ctID, which is the authoritative source for what each ctID
    actually *is* - shareType ("wb"/"document"/"screen"), a shared PDF's
    filename, or a screen-share's streamID/publisher. This is cross-referenced
    with each Share pod's own local ctID-switch timeline (`setContentSo` on
    e.g. `presenters/all/20_Content`) to build `share_segments`: concrete
    [start,end) windows of what was on screen.
  - WHITEBOARD SHAPES: `set_WB_So_<pageIndex>` carries one shared object per
    whiteboard/PDF-overlay PAGE, keyed by shape id, each shape a full vector
    object: {type, x, y, z, width, height, rotation, strokeCol, strokeWeight,
    fillCol, alpha, depth, editedBy, htmlText, pts:[{x,y}...]} (pts are
    normalized 0-1 against setWBSo's nativeWidth/nativeHeight).
  - PDF STATE: `setPdfContentSo` carries per-viewer PDF navigation: `uID`,
    and a `memento` string encoding page/zoom/pan
    (`|rotn-0|tPgNum-2|...|zmR-1.27|...`).
  - SCREEN SHARE: `setCamSo` gives the shared screen's pixel dimensions
    (`w`/`h`) and pan/preview rectangles; `handleRecordingCursorDataMessage`
    gives a continuous synthetic-cursor feed {x, y, btn, cursor} (Adobe
    Connect records the cursor position separately from the video and
    composites it at playback time - there's no OS cursor burned into the
    screen-share video itself).

See docs/FINDINGS.md for the full schema reference and discovery log.

Usage:
    python3 parse_connect_archive.py <extracted_dir> <output_timeline.json>
"""
import glob
import json
import os
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from amf0 import iter_script_messages  # noqa: E402
import xml_amf  # noqa: E402

SET_WB_SO_RE = re.compile(r"^set_WB_So_(\d+)$")
# __registerSo__ soName pattern: 'presenters/all/<podId>_Content', 'public/all/<podId>_typing', etc.
SONAME_PODID_RE = re.compile(r"^(?:presenters|public)/all/(\d+)_")


def ms_to_hms(ms):
    if ms is None:
        return None
    s = ms / 1000.0
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = s % 60
    return f"{h:02d}:{m:02d}:{sec:06.3f}"


def parse_pdf_memento(memento):
    """`setPdfContentSo`'s memento is a '|'-separated 'key-value' string
    encoding the PDF viewer's page/zoom/pan state, e.g.
    '|rotn-0|tPgNum-2|bPgNum-2|tPgOff-0|tLOff-0|tRPct-0.94|zmR-1.27|...'."""
    if not isinstance(memento, str):
        return {}
    out = {}
    for part in memento.split("|"):
        if not part or "-" not in part:
            continue
        key, _, val = part.partition("-")
        try:
            out[key] = float(val)
        except ValueError:
            out[key] = val
    return out


def _as_dict(x):
    """The AMF0-as-XML dump serializes an *empty* object/ECMA-array
    indistinguishably from an empty Array (both become a bare `<Array/>`),
    so an empty dict can come back as `[]` through the XML fallback path.
    Guard every `.items()` call on an AMF dict field with this."""
    return x if isinstance(x, dict) else {}


def classify_messages(messages, stream_name, state):
    """Source-agnostic classifier: consumes (tag_time, method, args) tuples
    from one pod/stream's AMF0 messages and folds them into the shared
    `state` dict. See docs/FINDINGS.md for the full event schema."""
    seen_ids = state["_seen_ids"]

    for tag_time, method, args in messages:
        if method == "onMetaData" and args:
            meta0 = args[0]
            # Two shapes depending on source: a dict when it comes straight
            # off AMF0 (ECMA array) {duration, videocodecid, audiocodecid,
            # canSeekToEnd, createdby, creationdate}; a plain positional list
            # [duration, videocodecid, audiocodecid, canSeekToEnd, createdby,
            # creationdate] when it comes from the AMF0-as-XML dump's
            # untyped <Array> (no field names survive that serialization).
            if isinstance(meta0, dict):
                dur = meta0.get("duration")
                vcodec, acodec = meta0.get("videocodecid"), meta0.get("audiocodecid")
            elif isinstance(meta0, list) and meta0:
                dur = meta0[0]
                vcodec = meta0[1] if len(meta0) > 1 else None
                acodec = meta0[2] if len(meta0) > 2 else None
            else:
                dur = vcodec = acodec = None
            if isinstance(dur, (int, float)) and dur > state["meta"].get("duration_sec", 0):
                state["meta"]["duration_sec"] = dur
                state["meta"]["duration_hms"] = ms_to_hms(dur * 1000)
            state["av_streams"][stream_name] = {
                "duration_sec": dur, "duration_hms": ms_to_hms(dur * 1000) if dur else None,
                "videocodecid": vcodec, "audiocodecid": acodec,
                "has_video": bool(vcodec), "has_audio": bool(acodec),
            }
            continue

        if method == "recordingScoReady":
            state["misc_events"].append({
                "time_ms": tag_time, "time_hms": ms_to_hms(tag_time),
                "stream": stream_name, "event": "recordingScoReady", "data": args[0] if args else None,
            })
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

        # transcriptstream: room-layout-switch marker, e.g. {iconType:
        # 'roomLayoutChanged', label: 'Sharing'}. 'label' is the layout's
        # human display name - in every session seen so far this is always
        # 'Sharing' (the only layout ever actually used is 'L1', see
        # docs/FINDINGS.md), so there's no confirmed label->layout-key
        # mapping yet for any of the other defined layouts (L4/L5/
        # PRESENTERSONLY). Recorded as-is for whenever that changes.
        if isinstance(arg0, dict) and arg0.get("iconType") == "roomLayoutChanged":
            state["room_layout_changes"].append({
                "time_ms": arg0.get("time"), "time_hms": ms_to_hms(arg0.get("time")),
                "label": arg0.get("label"),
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

        # Every __registerSo__ names its shared object 'presenters/all/<podId>_X'
        # or 'public/all/<podId>_X' - the pod id a stream file belongs to is
        # baked directly into this, no need to wait for a rare full
        # layoutManagerSerialized snapshot to resolve pod continuity.
        if arg1 == "__registerSo__" and isinstance(arg2, list) and stream_name not in state["stream_podid"]:
            for so in arg2:
                m = SONAME_PODID_RE.match(so.get("soName", ""))
                if m:
                    state["stream_podid"][stream_name] = m.group(1)
                    break

        if ev_name in ("podCreated", "podAdded", "podRemoved"):
            # podCreated: arg1 = podId (plain number), arg2 = descriptor
            # dict ({name, type, ...} - no "id" field of its own). podAdded/
            # podRemoved: arg1 = layout name, arg2 = podId.
            state["pod_layout_events"].append({
                "time_ms": ev_time, "time_hms": ms_to_hms(ev_time),
                "event": ev_name, "podId": arg1 if ev_name == "podCreated" else arg2, "data": arg2,
            })
            if ev_name == "podCreated" and isinstance(arg1, (int, float)) and isinstance(arg2, dict):
                pid = str(int(arg1))
                state["pod_info"][pid] = {"name": arg2.get("name"), "type": arg2.get("type")}
            continue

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

        # --- global content catalog (mainstream/indexstream only) ---
        if ev_name == "ContentManagerId_Mainstream" and arg1 == "setContentSo" and isinstance(arg2, list):
            for ch in arg2:
                ctid = ch.get("name")
                try:
                    ctid = int(float(ctid))
                except (TypeError, ValueError):
                    pass
                if ctid in ("maxCTID",) or not isinstance(ctid, int):
                    continue
                if ch.get("code") == "delete":
                    state["content_catalog"].setdefault(ctid, {})["removed_ms"] = ev_time
                    continue
                nv = ch.get("newValue")
                if isinstance(nv, dict):
                    entry = state["content_catalog"].setdefault(ctid, {})
                    entry.setdefault("registered_ms", ev_time)
                    entry.update({
                        "ctID": ctid,
                        "shareType": nv.get("shareType", entry.get("shareType")),
                    })
                    if "whiteboardDescriptor" in nv:
                        entry["label"] = nv["whiteboardDescriptor"].get("theName")
                    if "documentDescriptor" in nv:
                        dd = nv["documentDescriptor"]
                        entry["documentDescriptor"] = {**entry.get("documentDescriptor", {}), **dd}
                        if dd.get("downloadUrl"):
                            m = re.search(r"name=([^&]+)", dd["downloadUrl"])
                            if m:
                                entry["label"] = m.group(1)
                    if "screenDescriptor" in nv:
                        sd = nv["screenDescriptor"]
                        entry["screenDescriptor"] = {**entry.get("screenDescriptor", {}), **sd}
                        entry["label"] = sd.get("streamID", entry.get("label"))
                        entry["sharerUserId"] = sd.get("pubUserID", entry.get("sharerUserId"))
            continue

        # --- per-pod Share state: ftcontentN (or the same thing on mainstream) ---
        is_content_pod = stream_name.startswith("ftcontent")
        if is_content_pod and arg1 in ("setContentSo", "setPointerSo", "setControlsSo") and isinstance(arg2, list):
            state["content_share_events"][stream_name].append({
                "time_ms": ev_time, "time_hms": ms_to_hms(ev_time),
                "so": arg1, "changes": arg2,
            })
            if arg1 == "setContentSo":
                # Two passes so this is order-independent within arg2: some
                # transitions carry a 'delete sharerID' change *before* the
                # 'change ctID' entry in the same message - processing
                # sharerID first (into a per-stream tracker, not mutating
                # already-pushed switches) avoids corrupting the prior
                # segment's sharer attribution.
                current_sharer = state["_current_sharer"]
                for ch in arg2:
                    if ch.get("name") == "sharerID":
                        current_sharer[stream_name] = ch.get("newValue") if ch.get("code") != "delete" else None
                for ch in arg2:
                    if ch.get("name") == "ctID":
                        state["share_switches"][stream_name].append({
                            "time_ms": ev_time, "time_hms": ms_to_hms(ev_time),
                            "ctID": ch.get("newValue"),
                            "sharerUserId": current_sharer.get(stream_name),
                        })
            continue

        if is_content_pod and arg1 == "setWBSo" and isinstance(arg2, list):
            state["whiteboard_state"][stream_name].append({
                "time_ms": ev_time, "time_hms": ms_to_hms(ev_time), "changes": arg2,
            })
            continue

        wb_page_match = SET_WB_SO_RE.match(arg1) if isinstance(arg1, str) else None
        if is_content_pod and wb_page_match and isinstance(arg2, list):
            page = int(wb_page_match.group(1))
            for ch in arg2:
                state["whiteboard_shapes"].append({
                    "time_ms": ev_time, "time_hms": ms_to_hms(ev_time),
                    "stream": stream_name, "page": page,
                    "shapeId": ch.get("name"), "action": ch.get("code"),
                    "shape": ch.get("newValue"),
                })
            continue

        if is_content_pod and arg1 == "setPdfContentSo" and isinstance(arg2, list):
            entry = {"time_ms": ev_time, "time_hms": ms_to_hms(ev_time), "stream": stream_name}
            for ch in arg2:
                if ch.get("name") == "memento":
                    entry["memento"] = parse_pdf_memento(ch.get("newValue"))
                else:
                    entry[ch.get("name")] = ch.get("newValue")
            state["pdf_state"].append(entry)
            continue

        if is_content_pod and arg1 == "setCamSo" and isinstance(arg2, list):
            entry = {"time_ms": ev_time, "time_hms": ms_to_hms(ev_time), "stream": stream_name}
            for ch in arg2:
                entry[ch.get("name")] = ch.get("newValue")
            state["screen_viewport"].append(entry)
            continue

        if is_content_pod and arg1 == "handleRecordingCursorDataMessage" and isinstance(arg2, dict):
            state["screen_cursor"].append({
                "time_ms": ev_time, "time_hms": ms_to_hms(ev_time), "stream": stream_name,
                "x": arg2.get("x"), "y": arg2.get("y"), "btn": arg2.get("btn"),
                "cursor": arg2.get("cursor"), "windowInteractable": arg2.get("windowInteractable"),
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

        if ev_name in ("podMoved", "podSized", "podDepthChanged", "backgroundChanged",
                        "podRenamed", "podTitleSuffixChanged"):
            # These carry several *positional* args beyond arg1/arg2 (e.g.
            # podMoved: [layoutName, podId, x, y, depth]), not a single
            # arg1/arg2 pair - capture everything so pod geometry isn't lost.
            rest = args[1:]
            entry = {
                "time_ms": ev_time, "time_hms": ms_to_hms(ev_time),
                "event": ev_name, "data": arg1, "args": rest,
            }
            if ev_name == "podMoved" and len(rest) >= 4:
                # x/y are in the SAME absolute room-unit system as
                # layoutManagerSerialized's snapshot x/y and podSized's w/h
                # (confirmed: cross-checked a pod's own raw podMoved x
                # (575.74) directly against its own layout-snapshot x
                # (597.6) moments earlier - same scale, not a 0-100 percent
                # as first (wrongly) assumed from a different pod's
                # coincidentally-small values. See docs/FINDINGS.md #14.
                entry.update({"layout": rest[0], "podId": rest[1], "x": rest[2], "y": rest[3]})
                if len(rest) >= 5:
                    entry["depth"] = rest[4]
            elif ev_name == "podSized" and len(rest) >= 4:
                entry.update({"layout": rest[0], "podId": rest[1], "w": rest[2], "h": rest[3]})
                if len(rest) >= 5:
                    entry["depth"] = rest[4]
            elif ev_name == "podDepthChanged" and len(rest) >= 3:
                entry.update({"layout": rest[0], "podId": rest[1], "depth": rest[2]})
            elif ev_name in ("podRenamed", "podTitleSuffixChanged") and len(rest) >= 2:
                entry.update({"podId": rest[0], "value": rest[1]})
            state["pod_layout_events"].append(entry)
            continue

        if ev_name == "layoutManagerSerialized" and isinstance(arg1, dict):
            for lname, layout in _as_dict(arg1.get("layouts")).items():
                if not isinstance(layout, dict):
                    continue
                for modid, mod in _as_dict(layout.get("modules")).items():
                    if not isinstance(mod, dict):
                        continue
                    fn = _as_dict(mod.get("indexInfo")).get("fileName")
                    if fn:
                        state["module_filenames"].setdefault(modid, [])
                        hist = state["module_filenames"][modid]
                        if not hist or hist[-1][1] != fn:
                            hist.append((ev_time, fn))
                    # Full pod geometry for the "faithful" layout: x/y/w/h are
                    # all in the SAME absolute unit system as
                    # roomManagerSerialized's roomSize (confirmed: a pod
                    # resized to fill the Share-pod area reports the exact
                    # same w/h as the layout snapshot's FtContent module -
                    # see docs/FINDINGS.md). This is the *initial* position
                    # for that layout; podMoved/podSized/podDepthChanged
                    # (captured above) update it from here as the session
                    # proceeds - a renderer must apply both, in time order.
                    info = _as_dict(mod.get("indexInfo"))
                    state["layout_geometry"].setdefault(lname, {})
                    state["layout_geometry"][lname].setdefault(modid, []).append({
                        "time_ms": ev_time,
                        "x": mod.get("x"), "y": mod.get("y"),
                        "w": mod.get("w"), "h": mod.get("h"),
                        "depth": mod.get("depth"), "type": info.get("type"),
                    })

        if ev_name == "podManagerSerialized" and isinstance(arg1, dict):
            for pid, p in _as_dict(arg1.get("pods")).items():
                if isinstance(p, dict):
                    state["pod_info"][pid] = {"name": p.get("name"), "type": p.get("type")}

        if ev_name == "roomManagerSerialized" and isinstance(arg1, dict):
            # roomSize is the reference canvas every pod's x/y/w/h (both in
            # layoutManagerSerialized snapshots and podMoved/podSized deltas)
            # is measured against - confirmed identical (791x560, nominal
            # 800x600) across all 3 sessions seen so far, but read from data
            # rather than hardcoded in case some other account/template uses
            # a different room size.
            room_size = _as_dict(arg1.get("roomSize"))
            if room_size:
                state["room_info"]["roomSize"] = room_size
                state["room_info"]["isBreakoutSession"] = arg1.get("isBreakoutSession")
                state["room_info"]["usePresentersOnlyArea"] = arg1.get("usePresentersOnlyArea")

        if ev_name == "userManagerSerialized" and isinstance(arg1, dict):
            # Full point-in-time snapshot of everyone currently in the room -
            # the only place to learn about whoever was already present
            # before this stream started recording (e.g. the owner/host
            # never gets their own userCreated event broadcast).
            for uid, rec in _as_dict(arg1.get("users")).items():
                if isinstance(rec, dict) and rec.get("id") is not None:
                    state["users_raw"].setdefault(rec["id"], rec)

        if ev_name in ("layoutManagerSerialized", "podManagerSerialized",
                        "userManagerSerialized", "podTypeManagerSerialized",
                        "roomManagerSerialized"):
            state["pod_snapshots"][ev_name] = {
                "time_ms": ev_time, "time_hms": ms_to_hms(ev_time), "data": arg1,
            }
            continue


def resolve_pod_continuity(state, stream_names):
    """A pod's archived file gets a brand-new numeric suffix every time the
    room has a reconnect/resync. Two independent signals link a stream file
    back to a stable pod/module id - prefer whichever resolves it:
      1. (primary, robust) every `__registerSo__` on a ftcontent/ftchat/
         ftstage stream names its shared object 'presenters/all/<podId>_X'
         or 'public/all/<podId>_X' - the pod id is baked directly into the
         stream's own messages, independent of how many pods exist or when
         they were created/removed.
      2. (fallback) `layoutManagerSerialized.modules[id].indexInfo.fileName`
         - only present in the rare full-layout snapshots (2 per session
         typically), so it can miss a pod that was created/removed entirely
         between two snapshots.
    """
    filename_to_module = {}
    for modid, hist in state["module_filenames"].items():
        for _, fn in hist:
            filename_to_module[fn.lower()] = modid

    groups = defaultdict(list)
    unresolved = []
    for name in stream_names:
        modid = state["stream_podid"].get(name) or filename_to_module.get(name.lower())
        if modid is not None:
            groups[modid].append(name)
        else:
            unresolved.append(name)

    pod_continuity = {}
    for modid, files in groups.items():
        info = state["pod_info"].get(modid, {})
        pod_continuity[f"pod_{modid}"] = {
            "podId": modid, "podName": info.get("name"), "podType": info.get("type"),
            "files_in_order": sorted(files, key=lambda f: int(re.search(r"(\d+)$", f).group(1)) if re.search(r"(\d+)$", f) else 0),
        }
    if unresolved:
        pod_continuity["_unresolved"] = {"files_in_order": unresolved}
    return pod_continuity


def build_share_segments(state):
    """Merge each pod's local ctID-switch timeline with the global content
    catalog to produce concrete [start,end) 'what was on screen when'
    segments, with human-readable labels and the presenter's name."""
    segments = []
    for stream_name, switches in state["share_switches"].items():
        ordered = sorted(switches, key=lambda s: (s["time_ms"] is None, s["time_ms"]))
        for i, sw in enumerate(ordered):
            ctid = sw["ctID"]
            try:
                ctid_i = int(ctid)
            except (TypeError, ValueError):
                ctid_i = ctid
            if not isinstance(ctid_i, (int, float)) or ctid_i < 0:
                continue
            start = sw["time_ms"]
            end = ordered[i + 1]["time_ms"] if i + 1 < len(ordered) else None
            cat = state["content_catalog"].get(ctid_i, {})
            sharer_id = sw.get("sharerUserId") if sw.get("sharerUserId") is not None else cat.get("sharerUserId")
            sharer_name = state["users_raw"].get(sharer_id, {}).get("fullName")
            segments.append({
                "start_ms": start, "start_hms": ms_to_hms(start),
                "end_ms": end, "end_hms": ms_to_hms(end),
                "stream": stream_name, "ctID": ctid_i,
                "shareType": cat.get("shareType"), "label": cat.get("label"),
                "sharerUserId": sharer_id, "sharerName": sharer_name,
                "documentDescriptor": cat.get("documentDescriptor"),
                "screenDescriptor": cat.get("screenDescriptor"),
            })
    segments.sort(key=lambda s: (s["start_ms"] is None, s["start_ms"]))
    return segments


def parse_archive(extract_dir, verbose=False, on_log=None):
    log = on_log if on_log is not None else ((lambda msg: print(f"  [parse] {msg}")) if verbose else None)
    state = {
        "meta": {}, "users_raw": {}, "open_sessions": {}, "attendance": [],
        "chat": [], "chat_history": [], "streams": [],
        "content_share_events": defaultdict(list),
        "share_switches": defaultdict(list),
        "content_catalog": {},
        "whiteboard_state": defaultdict(list),
        "whiteboard_shapes": [],
        "pdf_state": [],
        "screen_viewport": [],
        "screen_cursor": [],
        "misc_events": [],
        "pod_layout_events": [], "pod_snapshots": {},
        "module_filenames": {}, "pod_info": {}, "stream_podid": {}, "av_streams": {},
        "layout_geometry": {}, "room_info": {}, "room_layout_changes": [],
        "parse_errors": [],
        "_seen_ids": set(), "_current_sharer": {},
    }

    if not os.path.isdir(extract_dir):
        raise FileNotFoundError(
            f"'{extract_dir}' is not a directory - unzip the archive first "
            f"(see README.md usage), then point this at the extracted folder.")

    def record_tag_error(stream_name, tag_time_ms, exc):
        # One malformed/unsupported tag (e.g. an AMF3 switch marker, or
        # plain corruption) must not take down the whole archive - skip it
        # and keep going, but don't swallow it silently either.
        state["parse_errors"].append({
            "stream": stream_name, "time_ms": tag_time_ms, "time_hms": ms_to_hms(tag_time_ms),
            "error": f"{type(exc).__name__}: {exc}",
        })

    def classify_stream_safely(message_iter, name):
        # A second, outer layer of defense: failures that happen *before*
        # any tag (file missing/unreadable, corrupt FLV/XML header) raise
        # immediately rather than lazily per-tag, so they can't be caught by
        # record_tag_error above. Isolate those per-stream too, so one bad
        # file degrades to "this stream is missing from the output" instead
        # of "the whole archive fails to parse".
        try:
            classify_messages(message_iter, name, state)
        except Exception as e:  # noqa: BLE001 - deliberately broad, see docstring
            state["parse_errors"].append({
                "stream": name, "time_ms": None, "time_hms": None,
                "error": f"{type(e).__name__}: {e} (stream dropped entirely)",
            })

    flv_files = sorted(glob.glob(os.path.join(extract_dir, "*.flv")))
    all_flv_names = {os.path.splitext(os.path.basename(f))[0] for f in flv_files}
    stream_names = sorted(all_flv_names)
    if log:
        total_flv_bytes = sum(os.path.getsize(f) for f in flv_files)
        log(f"scanning '{extract_dir}': {len(flv_files)} .flv file(s) ({total_flv_bytes:,} bytes)")
    if "indexstream" in stream_names and "mainstream" in stream_names:
        # condensed duplicate of mainstream (same event types, far fewer
        # messages - looks like a seek/keyframe index). Skip to avoid
        # double-counting every room-level event. Note: still tracked in
        # all_flv_names so the xml-fallback loop below doesn't mistake its
        # .flv-having self for a stripped stream and reprocess it.
        stream_names.remove("indexstream")
        if log:
            log("skipping indexstream.flv (condensed duplicate of mainstream.flv)")

    for name in stream_names:
        path = os.path.join(extract_dir, f"{name}.flv")
        msg_count = 0
        min_ts, max_ts = None, None
        def _counting_iter(raw_iter):
            nonlocal msg_count, min_ts, max_ts
            for item in raw_iter:
                msg_count += 1
                t_ms = item[0]
                if t_ms is not None:
                    min_ts = t_ms if min_ts is None else min(min_ts, t_ms)
                    max_ts = t_ms if max_ts is None else max(max_ts, t_ms)
                yield item
        on_err = lambda t, e, n=name: record_tag_error(n, t, e)
        classify_stream_safely(_counting_iter(iter_script_messages(path, on_error=on_err)), name)
        if log:
            av = state["av_streams"].get(name)
            av_desc = (
                f", dur={av.get('duration_hms')} video={av.get('videocodecid')} audio={av.get('audiocodecid')}"
                if av else ""
            )
            pod_desc = f", pod={state['stream_podid'][name]}" if name in state["stream_podid"] else ""
            log(f"stream {name}.flv ({os.path.getsize(path):,} B): {msg_count} AMF0 msg(s), span=[{min_ts}..{max_ts}]ms{pod_desc}{av_desc}")

    # Streams whose .flv was stripped (e.g. to shrink an upload) but whose
    # .xml companion survives: best-effort fallback so we still learn
    # duration/codec ids/events, even though the XML can't carry actual
    # audio/video samples (and may be a redacted re-serialization - see
    # docs/FINDINGS.md section 4). Never overrides a stream already read
    # from its authoritative .flv.
    xml_only_names = []
    for f in sorted(glob.glob(os.path.join(extract_dir, "*.xml"))):
        name = os.path.splitext(os.path.basename(f))[0]
        if name in all_flv_names or name in ("document-metadata", "sco_metadata", "telephony-files"):
            continue
        on_err = lambda t, e, n=name: record_tag_error(n, t, e)
        classify_stream_safely(xml_amf.iter_script_messages(f, on_error=on_err), name)
        xml_only_names.append(name)
        if log:
            log(f"stream {name}.xml (XML fallback, .flv absent): parsed cleanly")
    stream_names = stream_names + xml_only_names

    if not stream_names:
        state["parse_errors"].append({
            "stream": None, "time_ms": None, "time_hms": None,
            "error": f"No .flv or .xml stream files found under '{extract_dir}' - "
                     f"is this really an extracted Adobe Connect archive?",
        })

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
        by_person[key]["fullName"] = a["fullName"] or by_person[key]["fullName"]
        by_person[key]["sessions"].append({
            "join_ms": a["join_ms"], "join_hms": ms_to_hms(a["join_ms"]),
            "leave_ms": a["leave_ms"], "leave_hms": ms_to_hms(a["leave_ms"]),
        })

    for s in state["streams"]:
        s["publisherName"] = state["users_raw"].get(s["publisherRecordId"], {}).get("fullName")

    pod_continuity = resolve_pod_continuity(state, stream_names)
    share_segments = build_share_segments(state)

    if log:
        room_sz = state["room_info"].get("roomSize") or {}
        log(
            f"summary: duration={state['meta'].get('duration_hms', '?')} "
            f"room={room_sz.get('w')}x{room_sz.get('h')} "
            f"people={len(by_person)} chat={len(state['chat'])} "
            f"shares={len(share_segments)} shapes={len(state['whiteboard_shapes'])} "
            f"cursor_samples={len(state['screen_cursor'])} layout_events={len(state['pod_layout_events'])}"
        )
        for pk, pinfo in pod_continuity.items():
            if pk != "_unresolved":
                log(f"pod continuity: {pk} ({pinfo.get('podType')} {pinfo.get('podName')!r}) <- {pinfo.get('files_in_order')}")
        for ctid, cat in sorted(state["content_catalog"].items(), key=lambda kv: str(kv[0])):
            log(f"catalog ctID={ctid}: type={cat.get('shareType')} label={cat.get('label')!r}")

    state["chat"].sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))
    state["chat_history"].sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))
    state["streams"].sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))
    state["pod_layout_events"].sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))
    state["whiteboard_shapes"].sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))
    state["pdf_state"].sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))
    state["screen_cursor"].sort(key=lambda c: (c["time_ms"] is None, c["time_ms"]))

    return {
        "meta": state["meta"],
        "streams_found": stream_names,
        "pod_continuity": pod_continuity,
        "people": by_person,
        "attendance_raw": state["attendance"],
        "chat": state["chat"],
        "chat_history_full": state["chat_history"],
        "streams": state["streams"],
        "av_streams": state["av_streams"],
        "content_catalog": state["content_catalog"],
        "share_segments": share_segments,
        "content_share_events": state["content_share_events"],
        "whiteboard_state": state["whiteboard_state"],
        "whiteboard_shapes": state["whiteboard_shapes"],
        "pdf_state": state["pdf_state"],
        "screen_viewport": state["screen_viewport"],
        "screen_cursor": state["screen_cursor"],
        "misc_events": state["misc_events"],
        "pod_layout_events": state["pod_layout_events"],
        "pod_snapshots_present": list(state["pod_snapshots"].keys()),
        "room_info": state["room_info"],
        "layout_geometry": state["layout_geometry"],
        "room_layout_changes": state["room_layout_changes"],
        "pod_info": state["pod_info"],
        "parse_errors": state["parse_errors"],
    }


def sanitize_for_json(obj):
    """AMF0 Number can decode to NaN/Infinity (seen in real archives - e.g.
    'linkedPodId': NaN in a podCreated record). Python's json module will
    happily emit the literal tokens NaN/Infinity by default, which is
    *invalid* per strict JSON (RFC 8259) and breaks non-Python consumers
    (e.g. JSON.parse in a browser). Recursively replace them with None."""
    if isinstance(obj, float) and (obj != obj or obj in (float("inf"), float("-inf"))):
        return None
    if isinstance(obj, dict):
        return {k: sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_for_json(v) for v in obj]
    return obj


def write_timeline_json(result, outp):
    clean = sanitize_for_json(result)
    # encoding="utf-8" is NOT optional: on Windows open() defaults to the legacy
    # ANSI codepage (e.g. cp1252), and with ensure_ascii=False below any real
    # archive content (Persian/Arabic names, chat text, doc titles...) raised
    # UnicodeEncodeError: 'charmap' codec can't encode characters ... - found on
    # a real Windows render. Read it back with the same encoding.
    with open(outp, "w", encoding="utf-8") as f:
        # allow_nan=False as a defense-in-depth belt-and-braces check: if a
        # NaN/Infinity somehow survives sanitize_for_json, fail loudly here
        # rather than silently writing invalid JSON.
        json.dump(clean, f, ensure_ascii=False, indent=2, allow_nan=False)


if __name__ == "__main__":
    # Standalone runs don't go through connect2mp4.py's UTF-8 stream
    # reconfigure - and this script prints archive-derived Unicode
    # (names, chat, share labels). See cli entrypoint for the full note.
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    args_pos = [a for a in sys.argv[1:] if a not in ("-v", "--verbose")]
    verb = any(a in ("-v", "--verbose") for a in sys.argv[1:])
    extract_dir = args_pos[0] if len(args_pos) > 0 else "extracted"
    outp = args_pos[1] if len(args_pos) > 1 else "timeline.json"
    result = parse_archive(extract_dir, verbose=verb)
    write_timeline_json(result, outp)

    if result["parse_errors"]:
        print(f"!! {len(result['parse_errors'])} parse error(s) (stream(s)/tags skipped, rest of archive still processed):")
        for pe in result["parse_errors"][:20]:
            print("   ", pe)
        if len(result["parse_errors"]) > 20:
            print(f"    ... and {len(result['parse_errors']) - 20} more")
    print("Streams found:", result["streams_found"])
    print("Pod continuity:", {k: v["files_in_order"] for k, v in result["pod_continuity"].items()})
    print("Meta:", result["meta"])
    print("Distinct people:", len(result["people"]))
    print("Chat (transcriptstream):", len(result["chat"]))
    print("Chat (full history incl. pre-join scrollback):", len(result["chat_history_full"]))
    print("Stream add/remove events:", len(result["streams"]))
    print("A/V streams (duration + codec presence):")
    for name, info in result["av_streams"].items():
        print(f"  {name}: {info['duration_hms']} video={info['has_video']}({info['videocodecid']}) audio={info['has_audio']}({info['audiocodecid']})")
    print("Content catalog entries:", len(result["content_catalog"]))
    print("Share segments:", len(result["share_segments"]))
    for seg in result["share_segments"]:
        print(f"  [{seg['start_hms']} -> {seg['end_hms']}] ctID={seg['ctID']} {seg['shareType']} '{seg['label']}' by {seg['sharerName']}")
    print("Whiteboard shapes:", len(result["whiteboard_shapes"]))
    print("PDF state changes:", len(result["pdf_state"]))
    print("Screen cursor samples:", len(result["screen_cursor"]))
    print("Pod layout events:", len(result["pod_layout_events"]))
    print("\nWrote", outp)
