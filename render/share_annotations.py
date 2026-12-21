#!/usr/bin/env python3
"""
connect2mp4 - SHARE-POD ANNOTATIONS: the old connect2mp4 project's exact
annotation logic, ported as DATA (not frames), rendered by the new project's
player on top of the new project's slide timeline.

ARCHITECTURE (user ruling, verbatim: "use the same Slide-Timeline Logic from
the new project - i only asked you to Port Exact Annotation from old project
- UNDO ANYTHING ELSE just the Annotation logic"):

  NEW project (untouched):  scene_model.py builds documents[] with
  page_changes[] + the player's computeCurrentPage() drives WHICH page is
  visible at time t; assets.py rasterizes the source PDF/PPT into page PNGs
  and the player contain-fits them into the Share pod (SVG viewBox meet).

  OLD project (this file, exact):  the ftcontent*.xml / mainstream.xml event
  logs are parsed with the old project's VERBATIM regex parsers, replayed
  through the old project's per-(document, page) shape-state semantics, and
  emitted as plain JSON shape events. The player replays them per page with
  the old add/delete semantics and draws them with the old project's EXACT
  draw_shapes() math:

      px = (bx + x*bw) * sx        (shape points are 0..1 inside the shape's
      py = (by + y*bh) * sy         box; the box lives in the document's
                                    contentW x contentH coordinate space)
      stroke width = weight * sx, rects/ellipses OUTLINE-ONLY (never filled),
      a lone point is a filled dot of radius lw, text at pts[0] sized H/30,
      alpha applied per shape.

  On the player side sx/sy become the single contain-fit scale of the
  content space into the pod box (identical to the old mapping whenever the
  display aspect matches the content aspect - the aligned case - and it
  letterboxes the strokes together with the page image otherwise, so strokes
  can never drift off the page).

No Pillow, no pre-rendered frames: annotations are vectors in the browser,
the slide timeline stays 100% the new project's.
"""
import functools
import html
import math
import os
import re
import xml.etree.ElementTree as ET

# Bump when the annotation EXTRACTION output changes. cli/render.py puts this
# into the assets stage fingerprint so an existing work dir never serves an
# older extraction (same mechanism the legacy frame renderer used).
#
# v3 (field-report fix, "only 1 annotation shows at the start of session"):
#   - the manifest is now built SCENE-FIRST: scene documents[].pages[].shapes
#     already carry every shape event on the PLAYER'S clock (the scene parser
#     reads the authoritative .flv with arg0.time and attributes shapes to
#     documents via the pod's share segments). The raw ftcontent*.xml/.flv
#     logs run on a DIFFERENT clock domain in real recordings (per-file tag
#     clocks restart across reconnects; the dump writer's <Message time> need
#     not equal arg0.time), so log-domain events failed the player's
#     ev.t <= now test and every stroke after the first stayed invisible.
#     (The old frame renderer was immune only because it laid frames out
#     back-to-back from t=0 - a self-consistent replay clock.)
#   - the old-project extractor (verbatim regex parsing) becomes the PER-POD
#     FALLBACK when the scene carries no shapes for that pod, with the
#     uploaded build's proven source priority restored: .xml regexes first,
#     then the no-CDATA ET variant, then the .flv re-serialization
#   - the player additionally falls back to scene shapes whenever the
#     manifest yields zero strokes for the current (document, page, time)
# v2 (field-report fix, "annotations not showing at all" on a real archive):
#   - .xml AND .flv are BOTH parsed per stream and the RICHER source wins
#     (FINDINGS.md #4: XML dumps can be lossy/redacted, the .flv is
#     authoritative - the old "xml first, flv only when xml is empty" rule
#     let a stripped dump suppress the full FLV data)
#   - one undecodable FLV tag (AMF3 marker, FINDINGS.md #5) no longer kills
#     the whole extraction (on_error skip + count)
#   - shape events the old pod log left without a ContentEvent (reconnect
#     files) are backfilled from the scene's own share attribution
#   - every ctid that carries events is GUARANTEED a content space
#     (mainstream contentW/H -> setWBSo natives -> scene doc natives ->
#     the shapes' own box extent): a missing space sent every stroke
#     outside the visible viewBox
#   - the re-serialized message time prefers the event's own room clock
#     (arg0.time, the scene's exact rule) over the FLV tag timestamp
# v4 (field-report fix, "whiteboard annotations perfect, PDF/slide
#     annotations never show"):
#   - the coordinate space is now VALIDATED against the strokes' own box
#     extent and setWBSo nativeWidth/Height (FINDINGS #6: the canvas size
#     shapes are normalized against) OVERRIDES the mainstream catalog's
#     contentW/H. A PDF's catalog entry describes the PDF's own page size -
#     its overlay whiteboard normalizes strokes against the POD's native
#     canvas (e.g. 1920x1080), so drawing them through the page-sized space
#     maps them far outside the player's viewBox where SVG clips them
#     silently = "no annotations on the PDF" while plain whiteboards (no
#     catalog W/H) keep working.
#   - each pod's manifest entry carries pagesByCtid (which pages carry
#     strokes) so the player can (a) diagnose a page-ruler mismatch and
#     (b) draw a single-page document's strokes even when the displayed
#     page number comes from a different ruler than the overlay's
#     set_WB_So_N pages (the old project always drew the pod's current
#     board; a one-page board cannot be shown on the wrong page).
# v5 (field-report fix, "the red circle must be around the x / the red
#     underline beneath b^y - still misplaced"):
#   - screenshot forensics (AC reference vs our player, page-relative stroke
#     registration) proved the overlay strokes were rendered at ~0.83x the
#     correct scale with the page full-bleed, while AC composites them on
#     the PDF VIEWER's own ~4:3 canvas with the page width-fit and
#     vertically centered inside it. The setWBSo nativeWidth/Height field
#     (1920x1080, 16:9) does NOT describe that canvas for PDF shares - the
#     authoritative aspect lives in the setPdfContentSo memento ('AR-1.33').
#   - the coordinate-space candidates for PDF-viewer ctids are therefore
#     ASPECT-VALIDATED against the memento AR (a 16:9 natives field is
#     rejected), and when every named candidate fails the space is derived
#     from the strokes' own box extent anchored to the AR (smallest
#     AR-aspect space containing the boxes; only the aspect matters - page
#     and strokes scale together).
#   - the player adds the same net (scene memento AR vs resolved space) so
#     stale v4 manifests render correctly too. Whiteboard path unchanged.
# v6 (field-report fix, "still not fixed" - REAL archive data finally
#     available: scene.json + timeline.json from the user's session):
#   - PIXEL REGISTRATION of the real stroke cloud against the AC reference
#     screenshot proved the PDF-overlay strokes are recorded in the PDF
#     PAGE's OWN coordinate space (960x540 pt for a 16:9 deck - the page
#     rect transform lands the recorded circle on AC's circle to 1.6px),
#     NOT in the 800x600 setWBSo native canvas: drawing them 1:1 into the
#     canvas stretched every stroke by 800/960 = 1.2x (the measured 0.83x
#     offset of the first field report). v4/v5 chased the wrong space.
#   - THE FIX: page-anchored mapping (player-side): document-share strokes
#     are mapped through the PAGE rect (x' = pageRect.x + x * pageRect.w /
#     pagePtW) using the PDF's real point size (pdfinfo via assets.py);
#     fallback = ink extent anchored to the page image's aspect. Plain
#     whiteboards (shareType wb) keep the exact canvas mapping - the user
#     confirmed those perfect.
#   - RE-BROADCAST DEDUP: the real archive re-sends the whole board state
#     (reconnect sync) with ids that round-trip differently (adds as AMF0
#     floats "4.0", deletes/refreshes as "4"): string-keyed replay kept
#     BOTH copies = double ink at mixed positions. shapeIds are now
#     normalized ("4.0" -> "4") at extraction and in the player's replay,
#     restoring the old last-event-wins board semantics (also repairs the
#     one delete event, which could never match its "16.0" add before).
# v7 (field-report fix, "a batch of annotation delete and a batch appears"
#     at 00:38:52-00:38:57 - diagnosed on the user's own scene/timeline.json):
#   - THE SCROLL RE-ANCHORING WAVE. After the presenter's last real stroke
#     (38:37) the AC server re-broadcasts the ENTIRE page-2 board - 117
#     re-adds over 38:54-39:24, tagged by a different sync marker (tID=51
#     vs tID=1 for live draws, 53 for genuine drags). The re-sends carry
#     the ink 100% identical (pts byte-equal) but each wave re-expresses
#     every position in a PAN-SHIFTED frame: 39 strokes shift by exactly
#     (-62.8, -38.8), 77 by (+210.5, -334.8). In the live meeting clients
#     pin strokes to the page, so nobody saw anything; our literal replay
#     teleported every stroke instead = strokes vanish here, appear there.
#   - THE FIX: _suppress_rebroadcast_waves() runs over each pod's manifest
#     events (both the scene-primary and the old-log fallback path feed it)
#     and drops re-adds that are PURE TRANSLATIONS of the stroke's current
#     geometry when they come in WAVE FORM - a burst of >= 8 same-delta
#     re-adds chained within 3s, or any pure-translation re-add after the
#     first wave on that board (singleton stragglers ride the same frame
#     shift). Genuine presenter drags are isolated, unique-delta re-adds
#     BEFORE any wave - they survive untouched, as do real adds, deletes
#     (the 38:48 erase) and any re-add that changes the ink itself.
#     Bonus: the coordinate-space box extent is now computed on the clean
#     stream, so wave offsets can no longer inflate the canvas estimate.
ANNOTATIONS_VERSION = 7


# ======================================================================
# VERBATIM PORT of old connect2mp4 model.py + parsing.py (dataclasses and
# regex parsers - 1:1 with the old project)
# ======================================================================

class Content:
    """A document shown in the share pod (old model.py)."""
    __slots__ = ("ct_id", "name", "share_type", "the_type", "sco_id", "width", "height", "sco", "sco_src")

    def __init__(self, ct_id, name="", share_type="", the_type="", sco_id="",
                 width=0.0, height=0.0, sco="", sco_src=""):
        self.ct_id = ct_id
        self.name = name
        self.share_type = share_type
        self.the_type = the_type
        self.sco_id = sco_id
        self.width = width          # content pixel size the whiteboard coordinates refer to
        self.height = height
        self.sco = sco              # sco id from playbackFileName*
        self.sco_src = sco_src      # sco id from theUrl


class Shape:
    """One whiteboard stroke/shape. Points are 0..1 inside `box`, box is in
    content pixels (old model.py)."""
    __slots__ = ("kind", "points", "box", "color", "weight", "alpha", "text")

    def __init__(self, kind, points, box, color, weight, alpha, text=""):
        self.kind = kind
        self.points = points
        self.box = box              # x, y, width, height
        self.color = color          # 0xRRGGBB
        self.weight = weight
        self.alpha = alpha
        self.text = text


class ContentEvent:
    __slots__ = ("time_ms", "ct_id")

    def __init__(self, time_ms, ct_id):
        self.time_ms = time_ms
        self.ct_id = ct_id


class SlideEvent:
    """The current document jumped to slide/page `index` (old model.py)."""
    __slots__ = ("time_ms", "index")

    def __init__(self, time_ms, index):
        self.time_ms = time_ms
        self.index = index


class ShapeAdded:
    __slots__ = ("time_ms", "page", "shape_id", "shape")

    def __init__(self, time_ms, page, shape_id, shape):
        self.time_ms = time_ms
        self.page = page
        self.shape_id = shape_id
        self.shape = shape


class ShapeRemoved:
    __slots__ = ("time_ms", "page", "shape_id")

    def __init__(self, time_ms, page, shape_id):
        self.time_ms = time_ms
        self.page = page
        self.shape_id = shape_id


class SizeEvent:
    """A setWBSo nativeWidth/nativeHeight observation (adapter-level event,
    not part of the old model): attributed to the pod's CURRENT document at
    replay time, exactly like shapes are."""
    __slots__ = ("time_ms", "key", "value")

    def __init__(self, time_ms, key, value):
        self.time_ms = time_ms
        self.key = key      # "width" | "height"
        self.value = float(value)


def _norm_shape_id(value):
    """shapeId as the board-replay key: AMF0 floats round-trip as '4.0'
    while deletes/re-syncs carry '4' - the old project's last-event-wins
    board semantics key by the INTEGER id, so normalize here (v6: the
    real archive's re-broadcast states doubled every stroke otherwise,
    and the archive's one delete could never match its '16.0' add)."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    s = str(value)
    if s.endswith(".0") and s[:-2].isdigit():
        return s[:-2]
    return s


# --- old parsing.py, verbatim ----------------------------------------------------------------
_MESSAGE_RE = re.compile(r'<Message time="(\d+)"[^>]*>(.*?)</Message>', re.S)
_EVENT_NAME_RE = re.compile(r"</Object>\s*<String><!\[CDATA\[(.*?)\]\]></String>", re.S)
_NEW_VALUE_RE = re.compile(r"<newValue>(.*?)</newValue>", re.S)
_SCO_IN_PATH_RE = re.compile(r"/_?a?\d*/?(p[0-9a-z]+)/")
# path words that look like an sco id ('/players/...') but are not one
_PATH_WORDS = frozenset({"player", "players", "plugins", "present", "preview", "public", "portal"})
_POINT_RE = re.compile(r"<x><!\[CDATA\[([-\d.eE]+)\]\]></x>\s*<y><!\[CDATA\[([-\d.eE]+)\]\]></y>")
_PTS_RE = re.compile(r"<pts>(.*?)</pts>", re.S)
_WB_OBJECT_RE = re.compile(
    r"<Object>\s*<code><!\[CDATA\[(\w+)\]\]></code>\s*<name><!\[CDATA\[(.*?)\]\]></name>\s*"
    r"(?:<newValue>(.*?)</newValue>|<newValue><!\[CDATA\[(.*?)\]\]></newValue>)", re.S)


@functools.lru_cache(maxsize=None)
def cdata(tag):
    """Regex matching <tag><![CDATA[...]]></tag> (old parsing.py)."""
    return re.compile(r"<%s><!\[CDATA\[(.*?)\]\]></%s>" % (tag, tag), re.S)


def _named_value(tag_name, body, numeric=True):
    """Value of <name><![CDATA[tag_name]]></name><newValue><![CDATA[123...

    numeric keeps the old strict behaviour for slideIndex/currentPage; ctID may be any string
    ('2326', but also 'whiteboard' on some servers), so it is read without the digit check.
    (old parsing.py, verbatim)"""
    pattern = (r"<name><!\[CDATA\[%s\]\]></name>\s*<newValue><!\[CDATA\[(\d+)" % tag_name
               if numeric else
               r"<name><!\[CDATA\[%s\]\]></name>\s*<newValue><!\[CDATA\[(.*?)\]\]>" % tag_name)
    m = re.search(pattern, body)
    return m.group(1) if m else None


def iter_messages_text(text):
    """Yield (time_ms, event_name, body) for every <Message> in a Connect stream xml
    (old parsing.py iter_messages, split so it can also run on in-memory text)."""
    for m in _MESSAGE_RE.finditer(text):
        time_ms, body = int(m.group(1)), m.group(2)
        ev = _EVENT_NAME_RE.search(body)
        yield time_ms, (ev.group(1) if ev else ""), body


def iter_messages(xml_path):
    """Old parsing.py iter_messages - file-based wrapper around iter_messages_text."""
    with open(xml_path, encoding="utf-8", errors="replace") as f:
        yield from iter_messages_text(f.read())


# ---------------------------------------------------------------- mainstream.xml
def parse_mainstream(path):
    """Returns (streams, contents by ctID, last timestamp in ms). (old parsing.py)"""
    streams = {}
    contents = {}
    last_ms = 0
    for time_ms, event, body in iter_messages(path):
        last_ms = max(last_ms, time_ms)
        if event in ("streamAdded", "streamRemoved"):
            _update_streams(streams, event, body, time_ms)
        elif event == "setContentSo":
            for obj in _NEW_VALUE_RE.findall(body):
                _update_content(contents, obj)
    return list(streams.values()), contents, last_ms


class _Stream:
    """An audio/video stream announced in mainstream.xml (old model.py Stream)."""
    __slots__ = ("name", "type", "start_ms", "end_ms")

    def __init__(self, name, stype, start_ms):
        self.name, self.type, self.start_ms, self.end_ms = name, stype, start_ms, None


def _update_streams(streams, event, body, time_ms):
    for name, stype in zip(cdata("streamName").findall(body), cdata("streamType").findall(body)):
        name = name.strip("/")
        stream = streams.setdefault(name, _Stream(name=name, stype=stype, start_ms=time_ms))
        if event == "streamRemoved":
            stream.end_ms = time_ms


def _first(tag, obj):
    values = cdata(tag).findall(obj)
    return values[0] if values and values[0] else ""


def _update_content(contents, obj):
    ct_id = _first("ctID", obj)
    if not ct_id:
        return
    content = contents.setdefault(ct_id, Content(ct_id=ct_id))
    for tag, attr in (("theName", "name"), ("shareType", "share_type"), ("theType", "the_type"),
                      ("scoID", "sco_id")):
        if value := _first(tag, obj):
            setattr(content, attr, value)
    for tag, attr in (("contentW", "width"), ("contentH", "height")):
        if value := _first(tag, obj):
            try:
                setattr(content, attr, float(value))
            except ValueError:
                pass
    for tag, attr in (("playbackFileName", "sco"), ("playbackFileNameHTMLClient", "sco"), ("theUrl", "sco_src")):
        value = _first(tag, obj)
        m = _SCO_IN_PATH_RE.search(value) if value else None
        if m and m.group(1) not in _PATH_WORDS and not getattr(content, attr):
            setattr(content, attr, m.group(1))


# ---------------------------------------------------------------- ftcontent*.xml
def parse_ftcontent_text(text):
    """Share pod log -> events sorted by time (document switch, slide change, shape add/remove).
    (old parsing.py parse_ftcontent, text-based core)"""
    events = []
    for time_ms, event, body in iter_messages_text(text):
        if event == "setContentSo":
            if (ct_id := _named_value("ctID", body, numeric=False)) is not None:
                events.append(ContentEvent(time_ms, ct_id))
        elif event == "setPptLoaderSo":
            if (index := _named_value("slideIndex", body)) is not None:
                events.append(SlideEvent(time_ms, int(index)))
        elif event == "setWBSo":  # pdf / whiteboard-only pods
            if (page := _named_value("currentPage", body)) is not None:
                events.append(SlideEvent(time_ms, int(page)))
        elif event.startswith("set_WB_So_"):
            page = int(event.rsplit("_", 1)[1])
            events.extend(_whiteboard_events(time_ms, page, body))
    events.sort(key=lambda e: e.time_ms)
    return events


def parse_ftcontent(path):
    """Old parsing.py parse_ftcontent - file-based wrapper."""
    with open(path, encoding="utf-8", errors="replace") as f:
        return parse_ftcontent_text(f.read())


def _whiteboard_events(time_ms, page, body):
    for m in _WB_OBJECT_RE.finditer(body):
        code, name, new_value = m.group(1), m.group(2), m.group(3)
        if not name.isdigit():
            continue  # tID, lastDepthOnPage ...
        if code == "delete":
            yield ShapeRemoved(time_ms, page, name)
        elif code == "change" and new_value and "<pts>" in new_value:
            yield ShapeAdded(time_ms, page, name, _parse_shape(new_value))


def _parse_shape(xml):
    inner = _PTS_RE.search(xml).group(1)
    points = [(float(x), float(y)) for x, y in _POINT_RE.findall(inner)]
    outer = _PTS_RE.sub("", xml)

    def prop(tag, default):
        return (cdata(tag).findall(outer) or [default])[0]

    return Shape(
        kind=prop("type", "pencil"),
        points=points,
        box=(float(prop("x", "0")), float(prop("y", "0")), float(prop("width", "0")), float(prop("height", "0"))),
        color=int(float(prop("strokeCol", "0"))),
        weight=float(prop("strokeWeight", "2")),
        alpha=float(prop("alpha", "1")),
        text=html.unescape(re.sub("<[^>]+>", "", prop("htmlText", ""))),
    )


# ======================================================================
# Re-serialization adapters (verbatim from the Task 6 port): any archive
# shape (old CDATA dumps, no-CDATA XML variants, FLV-only script data) is
# normalized into the exact old dump format so THE SAME old regex parsers
# above handle every case.
# ======================================================================

def _cdata_str(value):
    """Serialize one scalar as old-dump CDATA (']]>' cannot appear raw)."""
    return "<![CDATA[%s]]>" % str(value).replace("]]>", "]] >")


def _cdata_scalar(value):
    """Serialize a scalar the way the old dumps carry it: AMF0 decodes every
    number as float, so a ctID 13 would round-trip as '13.0' and never match
    the string ctIDs the scene/regex side keys by - write whole floats as
    plain integers, everything else verbatim."""
    if isinstance(value, float) and value.is_integer():
        return _cdata_str(int(value))
    return _cdata_str(value)


def _num(value):
    """Plain number formatting for point coordinates (0.15 -> '0.15', 4 -> '4')."""
    f = float(value)
    return str(int(f)) if f.is_integer() else repr(f)


def _shape_value_xml(shape_dict):
    """One AMF shape dict -> the old dump's bare <newValue> inner XML:
    <pts> with CDATA-wrapped x/y pairs first, then CDATA-wrapped properties.
    (Shape mirrors old _parse_shape's expectations exactly.)"""
    parts = ["<pts>"]
    for p in (shape_dict.get("pts") or []):
        if isinstance(p, dict):
            parts.append("<x>%s</x><y>%s</y>" % (_cdata_str(_num(p.get("x", 0))),
                                                 _cdata_str(_num(p.get("y", 0)))))
    parts.append("</pts>")
    for tag in ("type", "x", "y", "width", "height", "strokeCol", "strokeWeight",
                "fillCol", "alpha", "htmlText"):
        if shape_dict.get(tag) is not None:
            parts.append("<%s>%s</%s>" % (tag, _cdata_str(shape_dict[tag]), tag))
    return "".join(parts)


def _change_object_xml(code, name, value_xml):
    return ("<Object><code>%s</code><name>%s</name>"
            "<newValue>%s</newValue></Object>" % (_cdata_str(code), _cdata_str(name), value_xml))


def _message_args(item):
    """Normalize the two message tuple shapes used in this codebase:
    (ts, method, args_list) from amf0.iter_script_messages and
    (ts, method, arg0, arg1, ...) from _xml_to_messages ->
    (ts, method, [args...]). (A lone list as arg0 is always the packed
    form for playEvent data - arg0 itself is a dict or string.)"""
    if len(item) == 3 and isinstance(item[2], list):
        return int(item[0]), item[1], list(item[2])
    return int(item[0]), item[1], list(item[2:])


def synthesize_stream_xml(messages):
    """[(tag_time_ms, method, args...)] -> old-dump-format XML text that the
    verbatim regex parsers above consume 1:1.

    Message layout mirrors the old project's expectations:
      <Message time="T"> <Object>...changes...</Object> <String><![CDATA[SO name]]></String> </Message>
    so _EVENT_NAME_RE (</Object><String><![CDATA[...) resolves the event name
    and _WB_OBJECT_RE / _named_value find the change objects before it.

    The Message time prefers the event's OWN room-clock time (arg0.time) over
    the FLV tag timestamp - exactly the new project's classify_messages rule
    ("ev_time = arg0.time else tag_time") - so annotation events share ONE
    clock with the scene/page timeline even when a stream's tag timestamps
    are relative to the stream's own start (reconnect files)."""
    out = []
    for item in messages:
        ts, method, args = _message_args(item)
        if method != "playEvent" or not args:
            continue
        arg0 = args[0]
        if isinstance(arg0, dict):
            ev_name = str(arg0.get("name") or "")
        else:
            continue
        ev_time = arg0.get("time")
        if not isinstance(ev_time, (int, float)) or isinstance(ev_time, bool):
            ev_time = ts
        arg1 = args[1] if len(args) > 1 else None
        arg2 = args[2] if len(args) > 2 else None
        so_name = str(arg1) if arg1 is not None else ev_name
        objects = []

        if so_name == "setContentSo":
            for ch in (arg2 or []):
                if not isinstance(ch, dict):
                    continue
                name = str(ch.get("name", ""))
                value = ch.get("newValue")
                if isinstance(value, dict):
                    # content catalog entry (mainstream): flatten to old fields
                    inner = []
                    inner.append("<ctID>%s</ctID>" % _cdata_str(name))
                    wb = value.get("whiteboardDescriptor") or {}
                    dd = value.get("documentDescriptor") or {}
                    for tag, v in (("theName", value.get("label") or wb.get("theName") or dd.get("name")),
                                   ("shareType", value.get("shareType")),
                                   ("contentW", value.get("contentW")),
                                   ("contentH", value.get("contentH")),
                                   ("scoID", value.get("scoID"))):
                        if v is not None:
                            inner.append("<%s>%s</%s>" % (tag, _cdata_str(v), tag))
                    objects.append(_change_object_xml(str(ch.get("code", "change")), name, "".join(inner)))
                else:
                    objects.append(_change_object_xml(str(ch.get("code", "change")), name,
                                                      _cdata_scalar(value) if value is not None else ""))
        elif so_name == "setWBSo":
            for ch in (arg2 or []):
                if isinstance(ch, dict):
                    objects.append(_change_object_xml(str(ch.get("code", "change")),
                                                      str(ch.get("name", "")),
                                                      _cdata_scalar(ch.get("newValue")) if ch.get("newValue") is not None else ""))
        elif so_name == "setPptLoaderSo":
            for ch in (arg2 or []):
                if isinstance(ch, dict):
                    objects.append(_change_object_xml(str(ch.get("code", "change")),
                                                      str(ch.get("name", "")),
                                                      _cdata_scalar(ch.get("newValue")) if ch.get("newValue") is not None else ""))
        elif so_name.startswith("set_WB_So_"):
            for ch in (arg2 or []):
                if not isinstance(ch, dict):
                    continue
                value = ch.get("newValue")
                if ch.get("code") == "delete" or value is None:
                    objects.append(_change_object_xml("delete", str(ch.get("name", "")), ""))
                elif isinstance(value, dict):
                    objects.append(_change_object_xml("change", str(ch.get("name", "")),
                                                      _shape_value_xml(value)))
        if not objects:
            continue
        out.append('<Message time="%d">%s<String>%s</String></Message>'
                   % (int(ev_time), "".join(objects), _cdata_str(so_name)))
    return "".join(out)


def _xml_to_messages(path):
    """ElementTree fallback for archive XML dumps that do not use the old
    CDATA style (defensive; same event tuples as amf0.iter_script_messages).
    Value typing mirrors legacy/parse_xml_archive.py: Object/Array/String/
    Number are type wrappers; Object/Array MEMBERS are named by their own
    tag, so a field's children being wrappers decides list-vs-dict."""
    _WRAPPERS = {"String", "Number", "Object", "Array"}
    messages = []
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return messages

    def to_value(el):
        children = list(el)
        if not children:
            txt = (el.text or "").strip()
            if txt == "":
                return None
            try:
                f = float(txt)
                return int(f) if f.is_integer() else f
            except ValueError:
                return txt
        if {c.tag for c in children} <= _WRAPPERS:
            vals = [to_value(c) for c in children]
            return vals[0] if len(vals) == 1 else vals
        return {c.tag: to_value(c) for c in children}

    for msg in root.findall("Message"):
        ts = int(msg.get("time", 0))
        method, args = None, []
        for child in msg:
            if child.tag == "Method":
                method = (child.text or "").strip()
            elif child.tag == "Object":
                args.append({c.tag: to_value(c) for c in child})
            elif child.tag == "String":
                args.append(child.text or "")
            elif child.tag == "Array":
                args.append([to_value(item) for item in child])
        if method:
            messages.append((ts, method, *args))
    return messages


def _events_for_stream(extracted_dir, stream_name, log=None):
    """Old-project events for one ftcontent stream. EVERY available source is
    parsed and the RICHEST one wins (most shape-add events; ties keep the
    earlier candidate, i.e. a complete .xml keeps the old project's path):

      1. <stream>.xml through the verbatim old regexes (the old project's path)
      2. <stream>.flv script messages re-serialized into the old dump format
         (the AUTHORED data - docs/FINDINGS.md #4: a paired XML dump can be a
         lossy/redacted re-serialization while the .flv binary is untouched;
         the old "xml first, flv only when xml is empty" rule let a stripped
         dump suppress the full FLV shape data)
      3. a no-CDATA <stream>.xml variant via ElementTree re-serialization
         (defensive fallback when the regexes match nothing)

    One undecodable FLV tag (e.g. the AMF3 switch byte, FINDINGS.md #5) must
    not kill the extraction: such tags are skipped and counted, never fatal.

    Returns (events, size_events) where size_events carries setWBSo
    nativeWidth/nativeHeight observations (time, 'width'|'height', value)
    used to backfill the contentW/H coordinate space for newer archives."""
    xml_path = os.path.join(extracted_dir, f"{stream_name}.xml")
    flv_path = os.path.join(extracted_dir, f"{stream_name}.flv")

    def _count(events):
        return sum(1 for e in events if isinstance(e, ShapeAdded))

    candidates = []  # (n_add, n_total, events, size_events, label)

    if os.path.exists(xml_path):
        with open(xml_path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        try:
            events = parse_ftcontent_text(text)
        except Exception as e:  # noqa: BLE001 - one broken file must not kill extraction
            events = []
            if log:
                log(f"annotations: {stream_name}.xml regex parse failed ({e})")
        if events:
            candidates.append((_count(events), len(events), events,
                               _size_events_from_text(text),
                               f"{stream_name}.xml (old-format regex path)"))
        else:
            # regexes matched nothing: maybe a no-CDATA dump - try the ET fallback
            try:
                et_messages = _xml_to_messages(xml_path)
                et_events = parse_ftcontent_text(synthesize_stream_xml(et_messages))
            except Exception as e:  # noqa: BLE001
                et_events = []
                if log:
                    log(f"annotations: {stream_name}.xml ET fallback failed ({e})")
            if et_events:
                candidates.append((_count(et_events), len(et_events), et_events,
                                   _size_events_from_messages(et_messages),
                                   f"{stream_name}.xml (no-CDATA variant, re-serialized)"))
            elif log:
                log(f"annotations: {stream_name}.xml parsed to 0 events")

    if os.path.exists(flv_path):
        try:
            from amf0 import iter_script_messages  # lib/ is on sys.path via assets.py
        except ImportError:
            iter_script_messages = None
            if log:
                log("annotations: lib/amf0.py not importable - the FLV annotation source is unavailable")
        if iter_script_messages is not None:
            bad_tags = []

            def _on_tag_error(tag_time_ms, exc):
                bad_tags.append((tag_time_ms, exc))

            try:
                messages = list(iter_script_messages(flv_path, on_error=_on_tag_error))
            except Exception as e:  # noqa: BLE001 - a hard decode failure must not kill extraction
                messages = []
                if log:
                    log(f"annotations: {stream_name}.flv unreadable ({e})")
            if bad_tags and log:
                log(f"annotations: {stream_name}.flv - {len(bad_tags)} undecodable script tag(s) skipped "
                    f"(first at t={bad_tags[0][0]}ms: {bad_tags[0][1]})")
            events = parse_ftcontent_text(synthesize_stream_xml(messages))
            candidates.append((_count(events), len(events), events,
                               _size_events_from_messages(messages),
                               f"{stream_name}.flv (re-serialized script data)"))

    if not candidates:
        return [], []
    if len(candidates) > 1 and log:
        richness = ", ".join(f"{label} -> {n_add} add(s)" for n_add, _n, _e, _s, label in candidates)
        log(f"annotations: {stream_name} source richness: {richness}")
    # richest wins; ties keep the FIRST candidate (stable key, no reverse)
    n_add, n_total, events, size_events, label = min(
        candidates, key=lambda c: (-c[0], -c[1]))
    if log:
        log(f"annotations: {label} -> {n_total} event(s)")
    return events, size_events


def _size_events_from_text(text):
    """setWBSo nativeWidth/nativeHeight observations from raw old-dump text."""
    out = []
    for time_ms, event, body in iter_messages_text(text):
        if event != "setWBSo":
            continue
        for name, key in (("nativeWidth", "width"), ("nativeHeight", "height")):
            value = _named_value(name, body)
            if value is not None:
                out.append(SizeEvent(time_ms, key, float(value)))
    return out


def _size_events_from_messages(messages):
    """setWBSo nativeWidth/nativeHeight observations from FLV/ET message tuples."""
    out = []
    for item in messages:
        ts, _method, args = _message_args(item)
        if len(args) < 2 or not isinstance(args[1], str) or args[1] != "setWBSo":
            continue
        for ch in (args[2] if len(args) > 2 and isinstance(args[2], list) else []):
            if isinstance(ch, dict) and ch.get("name") in ("nativeWidth", "nativeHeight"):
                try:
                    out.append(SizeEvent(int(ts), ch["name"][6:].lower(), float(ch.get("newValue"))))
                except (TypeError, ValueError):
                    pass
    return out


def _norm_ctid(value):
    """ctID as the scene/manifest key it: AMF0 floats round-trip as '13.0'
    through re-serialization; the scene and mainstream key ctIDs as '13'."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    s = str(value)
    if s.endswith(".0") and s[:-2].isdigit():
        return s[:-2]
    return s


def _scene_ctid_windows(scene):
    """Per-pod [(start_ms, end_ms, ctID)] from the scene's share_start/
    share_stop events - the NEW project's own share attribution (pod
    continuity resolved, reconnect-proof). Used ONLY to backfill shape
    events the old pod log left without a ContentEvent (e.g. shapes that
    arrive in a reconnect file before its first setContentSo) - the old
    log's own ContentEvent sequence stays the primary attribution."""
    windows = {}
    open_seg = {}
    for ev in scene.get("events") or []:
        if not isinstance(ev, dict):
            continue
        pod_key = ev.get("podKey")
        if ev.get("type") == "share_start":
            open_seg[pod_key] = (ev.get("t"), ev.get("ctID"))
        elif ev.get("type") == "share_stop" and pod_key in open_seg:
            t0, ctid = open_seg.pop(pod_key)
            windows.setdefault(pod_key, []).append((t0, ev.get("t"), ctid))
    for pod_key, (t0, ctid) in open_seg.items():
        windows.setdefault(pod_key, []).append((t0, None, ctid))
    return windows


def _scene_ctid_at(windows, pod_key, t_ms):
    for t0, t1, ctid in windows.get(pod_key, ()):
        if (t0 is None or t0 <= t_ms) and (t1 is None or t_ms < t1):
            return ctid
    return None


def _scene_doc_for(scene, ctid):
    """Scene document for a ctid, tolerating '13' vs '13.0' key drift."""
    docs = scene.get("documents") or {}
    doc = docs.get(ctid)
    if doc is not None:
        return doc
    for key, d in docs.items():
        if _norm_ctid(key) == ctid:
            return d
    return None


def _pod_box_extent(events, ctid):
    """Content space derived from the shapes' own boxes (max extent) - the
    least-wrong assumption when nothing in the archive names the space
    (shape points are 0..1 INSIDE the box, so the boxes bound the strokes)."""
    mx = my = 0.0
    for e in events:
        if e.get("ctid") != ctid or e.get("action") != "add":
            continue
        box = (e.get("shape") or {}).get("box") or []
        if len(box) == 4:
            try:
                mx = max(mx, float(box[0]) + float(box[2]))
                my = max(my, float(box[1]) + float(box[3]))
            except (TypeError, ValueError):
                continue
    if mx <= 0 or my <= 0:
        return None, None, "shape boxes (empty)"
    return float(math.ceil(mx)), float(math.ceil(my)), "derived from the shapes' own boxes"


def _space_fits(w, h, extent_w, extent_h):
    """A candidate content space is only usable if the strokes' own boxes
    actually fit inside it: shape boxes live IN the space, so a space
    smaller than the box extent is PROVABLY wrong (1% tolerance for float
    noise) - drawing through it maps the strokes outside the player's
    viewBox where SVG clips them (invisible strokes)."""
    if not w or not h:
        return False
    if not extent_w or not extent_h:
        return True
    return w * 1.01 >= extent_w and h * 1.01 >= extent_h


def _doc_viewer_ars(scene, ctid, pod_ctids):
    """PDF-viewer viewport aspect ratios (setPdfContentSo memento 'AR',
    e.g. 1.33) for this ctid's document, else for documents shown on the
    same pod. AC composites a PDF share's overlay on the VIEWER's own
    canvas - AR-1.33 (4:3) in every archive seen so far - NOT on the
    setWBSo native canvas: field evidence shows overlay strokes recorded
    against a 1920x1080 natives field landing on a 4:3 viewer canvas with
    the page width-fit and vertically centered inside it."""
    ars = []

    def _collect(doc):
        for st in (doc or {}).get("pdf_state") or []:
            memento = st.get("memento") or {}
            try:
                ar = float(memento.get("AR"))
            except (TypeError, ValueError):
                continue
            if ar > 0.2:  # sane-aspect guard
                ars.append(round(ar, 3))

    _collect(_scene_doc_for(scene, ctid))
    if not ars:
        for other in pod_ctids:
            if other != ctid:
                _collect(_scene_doc_for(scene, other))
    return sorted(set(ars))


def _pod_ctids(scene, pod_key, events):
    """Every ctid displayed on this pod: the shape events' ctids PLUS every
    ctid in the pod's share_start/share_stop events (an overlay whiteboard
    rides a PDF viewer that may carry no strokes of its own - the viewer's
    memento AR is still the overlay's display canvas)."""
    ctids = {str(e.get("ctid") or "") for e in events} - {""}
    for ev in scene.get("events") or []:
        if not isinstance(ev, dict) or ev.get("podKey") != pod_key:
            continue
        if ev.get("type") in ("share_start", "share_stop") and ev.get("ctID") is not None:
            ctids.add(str(ev["ctID"]))
    return sorted(ctids)


def _aspect_ok(w, h, ars, tol=0.12):
    """True when the candidate space's aspect matches the PDF viewer's
    memento AR (12% tolerance). A 16:9 natives field (1.78) against a 4:3
    viewer (1.33) fails - drawing the strokes through it squeezes them to
    ~0.83x and full-bleeds the page, exactly the field-reported offset."""
    if not w or not h or not ars:
        return True
    aspect = float(w) / float(h)
    return any(abs(aspect / ar - 1.0) <= tol for ar in ars)


def _ar_anchored_extent(ext_w, ext_h, ar):
    """Smallest AR-aspect space that contains the strokes' box extent.
    Handwriting never fills the canvas, so the extent alone under-estimates
    it; anchoring the larger axis and closing the other with the memento AR
    reconstructs the viewer canvas up to a uniform scale - and only the
    aspect matters, because the page meet-fits the space and the strokes
    draw 1:1 in it (they scale together, so their relative geometry is
    preserved exactly)."""
    w = max(float(ext_w), float(ext_h) * ar)
    return math.ceil(w), math.ceil(w / ar)


def _pages_by_ctid(events):
    """ctid -> sorted list of pages that carry add-events (page evidence for
    the player's page-ruler diagnostics / single-page fallback)."""
    pages = {}
    for e in events:
        if e.get("action") != "add":
            continue
        key = str(e.get("ctid") or "")
        if not key:
            continue
        try:
            page = int(e.get("page"))
        except (TypeError, ValueError):
            continue
        if page not in pages.setdefault(key, []):
            pages[key].append(page)
    for key in pages:
        pages[key].sort()
    return pages


def _pod_groups(scene, extracted_dir, log=None):
    """[(pod_key, [ftcontent stream names])] - one event stream per Share pod,
    reconnect files merged in time order (this project's pod continuity),
    plus a single '_default' group for anything the layout didn't claim."""
    groups = []
    claimed = set()
    for pod_key, info in (scene.get("pods") or {}).items():
        if pod_key == "_unresolved_streams" or not isinstance(info, dict):
            continue
        if info.get("podType") != "FtContent":
            continue
        files = [f for f in (info.get("files") or []) if f.startswith("ftcontent")]
        if files:
            groups.append((pod_key, files))
            claimed.update(files)

    available = []
    for f in sorted(os.listdir(extracted_dir)):
        stem, ext = os.path.splitext(f)
        if ext.lower() in (".xml", ".flv") and stem.startswith("ftcontent") and stem not in claimed:
            available.append(stem)
    if available:
        groups.append(("_default", sorted(set(available))))
        claimed.update(available)

    # drop groups whose streams are entirely absent from the archive
    real = []
    for pod_key, files in groups:
        present = [f for f in files
                   if os.path.exists(os.path.join(extracted_dir, f + ".xml"))
                   or os.path.exists(os.path.join(extracted_dir, f + ".flv"))]
        if present:
            real.append((pod_key, present))
    if log and real:
        log("annotations: pod groups -> " + ", ".join(f"{k}: {len(f)} stream(s)" for k, f in real))
    return real


def _build_contents(scene, extracted_dir, sizes_by_ctid, log=None):
    """contents by ctID for the old coordinate space. mainstream.xml (old
    format) wins; the stream's own setWBSo nativeWidth/Height (attributed to
    the pod's current document at replay time) and scene.json fill the gaps -
    the same contentW/contentH the old project read."""
    contents = {}
    mainstream = os.path.join(extracted_dir, "mainstream.xml")
    if os.path.exists(mainstream):
        try:
            _, contents, _last_ms = parse_mainstream(mainstream)
        except Exception as e:  # noqa: BLE001 - a broken mainstream.xml must not kill rendering
            if log:
                log(f"annotations: mainstream.xml unparseable ({e}); using scene catalog")
            contents = {}
    for ctid, doc in (scene.get("documents") or {}).items():
        content = contents.setdefault(str(ctid), Content(ct_id=str(ctid)))
        if not content.name:
            content.name = doc.get("label") or content.name
        if not content.share_type:
            content.share_type = doc.get("shareType") or content.share_type
    # backfill the coordinate space: the pod's own setWBSo native sizes first
    # (attributed per document during the replay), then scene docs
    for ctid, sizes in (sizes_by_ctid or {}).items():
        content = contents.get(str(ctid))
        if content is None:
            continue
        if not content.width and sizes.get("width"):
            content.width = float(sizes["width"])
        if not content.height and sizes.get("height"):
            content.height = float(sizes["height"])
    for ctid, doc in (scene.get("documents") or {}).items():
        content = contents.get(str(ctid))
        if content is None:
            continue
        if not content.width and doc.get("nativeWidth"):
            content.width = float(doc["nativeWidth"])
        if not content.height and doc.get("nativeHeight"):
            content.height = float(doc["nativeHeight"])
    if log:
        sized = {k: (v.width, v.height) for k, v in contents.items() if v.width and v.height}
        log(f"annotations: coordinate spaces={sized or '{}'}")
    return contents


# ======================================================================
# EXTRACTION: old parsing + old replay attribution -> JSON shape events
# ======================================================================

def _shape_to_dict(s):
    """Shape -> plain JSON dict (the old data model, nothing added)."""
    return {
        "kind": s.kind,
        "box": [s.box[0], s.box[1], s.box[2], s.box[3]],
        "pts": [[x, y] for x, y in s.points],
        "color": s.color,
        "weight": s.weight,
        "alpha": s.alpha,
        "text": s.text,
    }


def _scene_shape_to_old(s):
    """Raw AMF0 shape dict (as stored by the scene parser) -> the old project's
    Shape data model as a JSON dict. Mirrors _parse_shape's defaults and the
    player's sceneShapeToOldDict 1:1 so both sources produce IDENTICAL
    stroke data (pts normalized to [x, y] pairs, html tags stripped)."""
    def _f(value, default=0.0):
        try:
            return float(value)
        except (TypeError, ValueError):
            return float(default)

    raw_pts = s.get("pts") or []
    pts = []
    for p in raw_pts:
        if isinstance(p, dict):
            pts.append([_f(p.get("x")), _f(p.get("y"))])
        elif isinstance(p, (list, tuple)) and len(p) >= 2:
            pts.append([_f(p[0]), _f(p[1])])
    text = s.get("htmlText")
    if isinstance(text, str):
        text = html.unescape(re.sub("<[^>]+>", "", text))
    else:
        text = s.get("text") or ""
    try:
        color = int(float(s.get("strokeCol", 0) or 0))
    except (TypeError, ValueError):
        color = 0
    return {
        "kind": str(s.get("type") or "pencil"),
        "box": [_f(s.get("x")), _f(s.get("y")), _f(s.get("width")), _f(s.get("height"))],
        "pts": pts,
        "color": color,
        "weight": _f(s.get("strokeWeight"), 2),
        "alpha": _f(s.get("alpha"), 1),
        "text": text,
    }


def _pods_for_ctid(ctid_windows):
    """Reverse map ctid -> [pod_key] from _scene_ctid_windows output."""
    rev = {}
    for pod_key, windows in ctid_windows.items():
        for _t0, _t1, ctid in windows:
            if ctid is None:
                continue
            rev.setdefault(_norm_ctid(ctid), []).append(pod_key)
    return rev


def _scene_events(scene, log=None):
    """PRIMARY source (v3): the scene's own per-document shape streams.

    scene documents[].pages[].shapes[] IS the annotation event stream - the
    scene parser read it from the authoritative .flv script data and already
    (a) put every t on the player's playback clock, (b) resolved pod
    continuity and (c) attributed each event to its document via the pod's
    share segments. Grouping per pod: a shape event belongs to the pod whose
    share window covers its t for that document (first match; a document
    shown by several pods sequentially replays in each pod's own window).

    Returns (by_pod events dict, n_events) - no coordinate data here, the
    content-space chain in extract_annotations handles that."""
    ctid_windows = _scene_ctid_windows(scene)
    pods_for = _pods_for_ctid(ctid_windows)
    single_ft_pod = None
    ft_pods = [k for k, info in (scene.get("pods") or {}).items()
               if isinstance(info, dict) and info.get("podType") == "FtContent"]
    if len(ft_pods) == 1:
        single_ft_pod = ft_pods[0]

    by_pod = {}
    n_total = 0
    for ctid, doc in (scene.get("documents") or {}).items():
        key = _norm_ctid(ctid)
        owner_pods = pods_for.get(key) or ([single_ft_pod] if single_ft_pod else [])
        if not owner_pods:
            if log:
                log(f"annotations: scene shapes for ctID {key} cannot be "
                    f"attributed to a share pod - skipped")
            continue
        for page_key, page_data in (doc.get("pages") or {}).items():
            try:
                page_n = int(page_key)
            except (TypeError, ValueError):
                continue
            for s in (page_data or {}).get("shapes") or []:
                t = s.get("t")
                if not isinstance(t, (int, float)) or isinstance(t, bool):
                    continue
                action = "delete" if s.get("action") == "delete" else "add"
                shape_raw = s.get("shape")
                if action == "add" and not isinstance(shape_raw, dict):
                    continue
                t_i = int(round(t))
                pod_key = None
                for pk in owner_pods:
                    if _scene_ctid_at(ctid_windows, pk, t_i) is not None \
                            and _norm_ctid(_scene_ctid_at(ctid_windows, pk, t_i) or "") == key:
                        pod_key = pk
                        break
                if pod_key is None:
                    pod_key = owner_pods[0]
                ev = {"t": t_i, "ctid": key, "page": page_n, "action": action,
                      "shapeId": _norm_shape_id(s.get("shapeId", ""))}
                if action == "add":
                    ev["shape"] = _scene_shape_to_old(shape_raw)
                by_pod.setdefault(pod_key, []).append(ev)
                n_total += 1
    for pod_key, events in by_pod.items():
        events.sort(key=lambda e: e["t"])
    return by_pod, n_total


# ----------------------------------------------------------------------
# v7 RE-BROADCAST SUPPRESSION - the scroll re-anchoring wave fix.
#
# Field evidence (the user's own scene.json): after the presenter's last
# real stroke the AC server re-broadcasts the whole board in waves over
# ~30s. Each re-add carries IDENTICAL ink (pts byte-equal, same size,
# same style) but positions re-expressed in a pan-shifted frame - every
# stroke in a wave shifts by ONE constant (dx, dy). Replaying those
# events literally teleports the board: strokes vanish from where they
# were and reappear elsewhere ("a batch of annotation delete and a batch
# appears"). Live AC clients pin strokes to the page and never show the
# frame shift, so the faithful render is the PRE-wave geometry.
#
# Discriminator (no marker-field guessing): a genuine presenter drag is
# an ISOLATED re-add with a UNIQUE delta at its own moment in time; a
# re-broadcast is a BURST of same-delta re-adds. Once one wave is seen
# on a board, the board's frame is considered shifted and every later
# pure-translation re-add rides the same shift - singleton stragglers
# between wave chunks are suppressed too.
# ----------------------------------------------------------------------

# a "wave" needs this many time-dense re-adds (a real board re-sync
# resends dozens-hundreds ~20ms apart; even a heavy multi-select drag
# produces far fewer, spread over seconds)
_REBROADCAST_MIN_BURST = 8
# max gap between consecutive members of one burst (field wave: ~20ms;
# the two wave chunks were 8.6s and 17.8s apart and each still huge)
_REBROADCAST_CHAIN_GAP_MS = 3000
# a wave's deltas CLUSTER around the frame shift: the dominant (dx,dy)
# must cover this fraction of the burst. Per-stroke outliers are EXPECTED
# (a stroke dragged before the wave re-anchors from its canonical, not
# its dragged, position - field evidence: 38/39 of wave 1 shared one
# delta, 1 outlier). A genuine multi-stroke drag shows per-stroke deltas
# with no dominant cluster (field evidence: 4-stroke drag at 37:11, all
# deltas different) - so this check is what separates waves from drags.
_REBROADCAST_DOMINANT_FRAC = 0.6
# deltas are float-summed AMF0 values - compare with a small tolerance
_REBROADCAST_EPS = 0.05


def _translation_delta(prev, new):
    """(dx, dy) when `new` is exactly `prev` re-anchored - identical ink,
    size and style, only the box origin moves - else None."""
    if not isinstance(prev, dict) or not isinstance(new, dict):
        return None
    pb, nb = prev.get("box"), new.get("box")
    if not (isinstance(pb, (list, tuple)) and isinstance(nb, (list, tuple))
            and len(pb) >= 4 and len(nb) >= 4):
        return None
    if prev.get("pts") != new.get("pts"):
        return None
    if prev.get("kind") != new.get("kind") or prev.get("color") != new.get("color"):
        return None
    if prev.get("weight") != new.get("weight") or prev.get("alpha") != new.get("alpha"):
        return None
    if prev.get("text") != new.get("text"):
        return None
    if abs(nb[2] - pb[2]) > _REBROADCAST_EPS or abs(nb[3] - pb[3]) > _REBROADCAST_EPS:
        return None
    return (nb[0] - pb[0], nb[1] - pb[1])


def _suppress_rebroadcast_waves(events, log=None):
    """Return a filtered copy of one pod's manifest event list.

    Per (ctid, page) board:
      - identical re-sends (delta ~ 0,0) are visual no-ops -> dropped;
      - pure-translation re-adds are chained into TIME-DENSE bursts
        (gap <= 3s); a burst of >= 8 whose dominant (dx,dy) covers >= 60%
        of members is a re-broadcast wave -> dropped, and from that
        moment the board's frame counts as shifted;
      - after the first wave every remaining pure-translation re-add on
        that board is dropped as well (frame-shift stragglers);
      - anything that changes the ink itself (pts/size/style) is a real
        edit and always survives, as do brand-new stroke ids, deletes
        and every event before the first wave.
    """
    groups = {}
    for idx, ev in enumerate(events):
        if ev.get("action") == "add" and isinstance(ev.get("shape"), dict):
            groups.setdefault((str(ev.get("ctid")), ev.get("page")), []).append(idx)

    keep = [True] * len(events)
    for (ctid, page), idxs in groups.items():
        current = {}          # shapeId -> current geometry (post-replay)
        cands = []            # (idx, t, dx, dy) pure-translation re-adds
        for idx in idxs:      # events arrive time-sorted per pod
            ev = events[idx]
            sid = str(ev.get("shapeId"))
            shape = ev["shape"]
            prev = current.get(sid)
            if prev is None:
                current[sid] = shape
                continue
            delta = _translation_delta(prev, shape)
            if delta is None:
                # ink/style/size changed: a genuine edit, always honored
                current[sid] = shape
                continue
            if abs(delta[0]) <= _REBROADCAST_EPS and abs(delta[1]) <= _REBROADCAST_EPS:
                keep[idx] = False   # identical re-send: visual no-op
                continue
            cands.append((idx, ev.get("t"), delta[0], delta[1]))

        if not cands:
            continue

        # chain candidates into time-dense bursts - by TIME only: inside
        # one wave the per-stroke delta can legitimately differ (a stroke
        # dragged before the wave re-anchors from its canonical position,
        # not its dragged one), so delta-equality must not break the chain
        bursts = []           # [ [idx, t, dx, dy], ... ]
        for cand in cands:
            if (bursts
                    and cand[1] - bursts[-1][-1][1] <= _REBROADCAST_CHAIN_GAP_MS):
                bursts[-1].append(cand)
            else:
                bursts.append([cand])

        def _dominant_frac(burst):
            """fraction of the burst sharing the modal (dx, dy) within eps"""
            best = 0
            for anchor in burst:
                n = sum(1 for c in burst
                        if abs(c[2] - anchor[2]) <= _REBROADCAST_EPS
                        and abs(c[3] - anchor[3]) <= _REBROADCAST_EPS)
                best = max(best, n)
            return best / len(burst)

        wave_seen = False
        first_wave_t = None
        n_dropped = 0
        for burst in bursts:
            is_wave = (len(burst) >= _REBROADCAST_MIN_BURST
                       and _dominant_frac(burst) >= _REBROADCAST_DOMINANT_FRAC)
            if not is_wave and wave_seen:
                is_wave = True   # post-frame-shift straggler (any size)
            if is_wave:
                wave_seen = True
                if first_wave_t is None:
                    first_wave_t = burst[0][1]
                for idx, _t, _dx, _dy in burst:
                    keep[idx] = False
                    n_dropped += 1
        if n_dropped and log:
            log(f"annotations: suppressed {n_dropped} re-broadcast event(s) on "
                f"ctID {ctid} page {page} (scroll re-anchoring wave, first at "
                f"t={first_wave_t}ms) - board stays pinned to its pre-wave "
                f"geometry like a live AC client")
    return [ev for ev, k in zip(events, keep) if k]


def extract_annotations(scene, extracted_dir, log=None):
    """Build the `annotations` manifest for assets.json (or None when the
    archive carries no share-pod annotation data).

    Manifest shape:
      {
        "version": ANNOTATIONS_VERSION,
        "content": { "<ctID>": {"contentW": w, "contentH": h}, ... },   # old draw_shapes coordinate space
        "byPod": {
            "<podKey>": {"events": [
                {"t": ms, "ctid": "<ctID>", "page": int,
                 "action": "add"|"delete", "shapeId": str,
                 "shape": {kind, box, pts, color, weight, alpha, text}}, ...
            ]},
            "_default": <alias of the single real pod, when there is exactly one>
        }
      }

    PRIMARY SOURCE (v3): the scene's documents[].pages[].shapes - every t on
    the player's clock, every event already document-attributed. The old
    project's extractor (verbatim regex parsing of the ftcontent*.xml dumps,
    the exact pipeline the old connect2mp4 rendered from) runs as the PER-POD
    FALLBACK only when the scene carries no shapes for that pod - e.g. the
    .flv is missing/corrupt but the .xml dump survived.

    WHICH page is on screen at time t is NOT decided here - the player keeps
    using the new project's slide timeline (documents[].page_changes) for
    that; this manifest only says which annotations exist per (doc, page).
    """
    # ---- v3 primary: scene-carried shape events (player clock, pre-attributed)
    by_pod = {}
    doc_sizes = {}
    scene_by_pod, n_scene = _scene_events(scene, log=log)
    if n_scene and log:
        log(f"annotations: scene-first source -> {n_scene} event(s) on the "
            f"player clock across {len(scene_by_pod)} pod(s)")
    for pod_key, events in scene_by_pod.items():
        by_pod[pod_key] = {"events": events}
        if log:
            n_add = sum(1 for e in events if e["action"] == "add")
            if events:
                log(f"annotations: pod {pod_key} -> {n_add} shape(s), "
                    f"{len(events) - n_add} deletion(s), "
                    f"t=[{events[0]['t']}..{events[-1]['t']}]ms")
            else:
                log(f"annotations: pod {pod_key} -> 0 event(s)")

    # ---- per-pod fallback: the old project's extractor, ONLY for pods the
    # scene could not cover (missing/corrupt .flv, .xml-only archive)
    groups = _pod_groups(scene, extracted_dir, log=log)
    ctid_windows = _scene_ctid_windows(scene)
    for pod_key, files in groups:
        if pod_key in by_pod:
            continue
        events = []
        size_events = []
        for stream_name in files:
            stream_events, stream_sizes = _events_for_stream(extracted_dir, stream_name, log=log)
            events.extend(stream_events)
            size_events.extend(stream_sizes)
        events.sort(key=lambda e: e.time_ms)
        if not events:
            continue
        if log:
            span = (events[0].time_ms, events[-1].time_ms)
            log(f"annotations: pod {pod_key} fell back to the old log extractor "
                f"(scene had no shapes) - {len(events)} event(s), t=[{span[0]}..{span[1]}]ms")
            # clock sanity: if the pod's scene share windows live on a very
            # different clock, say so loudly instead of failing silently
            windows = ctid_windows.get(pod_key) or []
            if windows:
                w0 = min(w[0] for w in windows if w[0] is not None)
                if span[1] < w0 - 60000 or span[0] > w0 + 60000:
                    log(f"annotations: WARNING - pod {pod_key} old-log times "
                        f"[{span[0]}..{span[1]}]ms sit far from the scene share "
                        f"window start {w0}ms; the dump may use a different clock")

        # old _PodState attribution walk (verbatim semantics): track the pod's
        # current ctID, attach shape events (and setWBSo native sizes) to it.
        # ctID '13.0' -> '13': FLV/ET re-serialization round-trips numeric
        # AMF0 values as floats; the scene and mainstream key ctIDs as strings.
        ct_id = None
        out_events = []
        n_backfilled = 0
        timeline = sorted([*events, *size_events], key=lambda e: e.time_ms)
        for ev in timeline:
            if isinstance(ev, ContentEvent):
                ct_id = _norm_ctid(ev.ct_id)
            elif isinstance(ev, SizeEvent):
                if ct_id is not None:
                    doc_sizes.setdefault(ct_id, {})[ev.key] = ev.value
            elif isinstance(ev, ShapeAdded):
                ev_ctid = ct_id
                if ev_ctid is None:
                    # reconnect case: the old log never named a document for
                    # this shape - fall back to the scene's share attribution
                    sc = _scene_ctid_at(ctid_windows, pod_key, ev.time_ms)
                    if sc is not None:
                        ev_ctid = _norm_ctid(sc)
                        n_backfilled += 1
                out_events.append({"t": ev.time_ms, "ctid": ev_ctid or "", "page": ev.page,
                                   "action": "add", "shapeId": _norm_shape_id(ev.shape_id),
                                   "shape": _shape_to_dict(ev.shape)})
            elif isinstance(ev, ShapeRemoved):
                ev_ctid = ct_id
                if ev_ctid is None:
                    sc = _scene_ctid_at(ctid_windows, pod_key, ev.time_ms)
                    if sc is not None:
                        ev_ctid = _norm_ctid(sc)
                        n_backfilled += 1
                out_events.append({"t": ev.time_ms, "ctid": ev_ctid or "", "page": ev.page,
                                   "action": "delete", "shapeId": _norm_shape_id(ev.shape_id)})
        if n_backfilled and log:
            log(f"annotations: pod {pod_key} - {n_backfilled} event(s) attributed "
                f"via the scene's share timeline (no ContentEvent in the old log)")
        if out_events:
            by_pod[pod_key] = {"events": out_events}
            if log:
                n_add = sum(1 for e in out_events if e["action"] == "add")
                log(f"annotations: pod {pod_key} -> {n_add} shape(s), "
                    f"{sum(1 for e in out_events if e['action'] == 'delete')} deletion(s)")

    # v7 RE-BROADCAST SUPPRESSION (single choke point for both sources):
    # drop the server's scroll re-anchoring waves before anything downstream
    # (replay, box extent, pagesByCtid) sees frame-shifted duplicates.
    for pod_key, pod in by_pod.items():
        if pod_key == "_default":
            continue
        before = len(pod["events"])
        pod["events"] = _suppress_rebroadcast_waves(pod["events"], log=log)
        if log and len(pod["events"]) != before:
            log(f"annotations: pod {pod_key} events {before} -> {len(pod['events'])} "
                f"after re-broadcast suppression")

    if not by_pod:
        if log:
            log("annotations: no share-pod shape events in the archive")
        return None
    if len(by_pod) == 1:
        by_pod["_default"] = next(iter(by_pod.values()))

    contents = _build_contents(scene, extracted_dir, doc_sizes, log=log)
    content = {}
    for ctid, c in contents.items():
        if c.width or c.height:
            content[str(ctid)] = {"contentW": c.width or None, "contentH": c.height or None}

    # GUARANTEE + VALIDATION: every ctid that carries events gets a content
    # coordinate space the strokes are KNOWN to fit in. The old draw formula
    # divides by it - a missing space OR a wrong one (a PDF's catalog
    # contentW/H is the PDF's own page size, while its overlay strokes are
    # normalized against the pod's setWBSo native canvas) sent every stroke
    # outside the visible viewBox and looked like "no annotations at all".
    #
    # Candidate chain per ctid (first one that FITS the strokes' own box
    # extent AND - for PDF-viewer ctids - the setPdfContentSo memento's
    # viewer AR wins):
    #   1. setWBSo natives attributed during the old-log replay (doc_sizes)
    #   2. the scene document's nativeWidth/Height (same setWBSo signal,
    #      scene-attributed)
    #   3. the mainstream catalog's contentW/H (the old project's source)
    #   4. the strokes' own box extent - AR-ANCHORED when the ctid rides a
    #      PDF viewer (memento AR): the viewer canvas is 4:3-ish in the
    #      field while a 16:9 natives field describes a different surface,
    #      so aspect validation outranks the natives and the anchored
    #      extent reconstructs the canvas up to a uniform scale.
    for pod_key, pod in by_pod.items():
        if pod_key == "_default":
            continue
        pod_ctids = _pod_ctids(scene, pod_key, pod["events"])
        for key in pod_ctids:
            ext_w, ext_h, _src = _pod_box_extent(pod["events"], key)
            doc = _scene_doc_for(scene, key)
            ars = _doc_viewer_ars(scene, key, pod_ctids)
            candidates = []
            sizes = (doc_sizes or {}).get(key) or {}
            if sizes.get("width") and sizes.get("height"):
                candidates.append((float(sizes["width"]), float(sizes["height"]),
                                   "setWBSo nativeWidth/Height (log replay)"))
            if doc and doc.get("nativeWidth") and doc.get("nativeHeight"):
                candidates.append((float(doc["nativeWidth"]), float(doc["nativeHeight"]),
                                   "scene doc nativeWidth/Height"))
            entry = content.get(key)
            if entry and entry.get("contentW") and entry.get("contentH"):
                candidates.append((float(entry["contentW"]), float(entry["contentH"]),
                                   "mainstream catalog contentW/H"))
            if ars and ext_w and ext_h:
                # PDF-viewer ctid: the anchored extent REPLACES the raw one -
                # handwriting never fills the viewer canvas, so the raw
                # extent's aspect is the ink's, not the canvas's.
                ar = ars[len(ars) // 2]
                aw, ah = _ar_anchored_extent(ext_w, ext_h, ar)
                candidates.append((aw, ah,
                                   f"box extent anchored to the PDF viewer's AR {ar:g}"))
            elif ext_w and ext_h:
                candidates.append((ext_w, ext_h, "the strokes' own box extent"))
            chosen = None
            for w, h, src in candidates:
                if not _space_fits(w, h, ext_w, ext_h):
                    if log:
                        log(f"annotations: coordinate space candidate {w:g}x{h:g} ({src}) "
                            f"REJECTED for ctID {key} - smaller than the strokes' own "
                            f"extent {ext_w:g}x{ext_h:g}; drawing through it would clip "
                            f"every stroke outside the viewBox")
                    continue
                if not _aspect_ok(w, h, ars):
                    if log:
                        aspect = float(w) / float(h)
                        log(f"annotations: coordinate space candidate {w:g}x{h:g} ({src}) "
                            f"REJECTED for ctID {key} - aspect {aspect:.3f} disagrees with "
                            f"the PDF viewer's memento AR {ars}; AC composites the overlay "
                            f"on the viewer's canvas, not on this space")
                    continue
                chosen = (w, h, src)
                break
            if chosen:
                w, h, src = chosen
                if not content.get(key) or \
                        content[key].get("contentW") != w or content[key].get("contentH") != h:
                    content[key] = {"contentW": w, "contentH": h}
                    if log:
                        log(f"annotations: coordinate space for ctID {key} -> "
                            f"{w:g}x{h:g} ({src})")

    # v6 ANCHOR MARKING: document-share ctids are PAGE-anchored - pixel
    # registration of the real archive against the AC reference proved the
    # overlay strokes are recorded in the PDF PAGE's own coordinate space
    # (page-rect mapping reproduces AC to 1.6px; 1:1 canvas mapping is off
    # by 33px). The player maps such strokes through the page rect (assets.py
    # carries each page's real point size from pdfinfo). Plain whiteboards
    # (shareType wb) stay canvas-anchored - the user confirmed those exact.
    for key in list(content.keys()):
        doc = _scene_doc_for(scene, key)
        if doc and str(doc.get("shareType") or "").lower() in ("document", "pdf", "ppt", "pptx"):
            content[key]["anchor"] = "page"
            if log:
                log(f"annotations: ctID {key} marked page-anchored "
                    f"(PDF-overlay strokes live in the page's own coordinate space)")

    # Page evidence per pod: which pages carry strokes per ctid. The player
    # uses it to diagnose page-ruler mismatches and to keep single-page
    # boards visible when the displayed page number comes from a different
    # ruler than the overlay's set_WB_So_N pages.
    for pod_key, pod in by_pod.items():
        pod["pagesByCtid"] = _pages_by_ctid(pod["events"])

    manifest = {"version": ANNOTATIONS_VERSION, "content": content, "byPod": by_pod}
    if log:
        log(f"annotations: manifest ready - pods={[k for k in by_pod if k != '_default']}, "
            f"events/pod={ {k: len(v['events']) for k, v in by_pod.items()} }")
    return manifest
