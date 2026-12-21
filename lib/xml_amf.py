"""Fallback reader for the AMF0-as-XML dump some archives ship alongside (or
instead of) a stream's .flv binary.

Prefer the raw .flv + amf0.py whenever it's available (see docs/FINDINGS.md
section 4 - the XML can be a lossy/redacted re-serialization of the same
data). This module exists for the case where only the .xml survived (e.g. a
large A/V stream's .flv was stripped out to shrink an upload, but its .xml
companion - which the exporter generates from the *original* FLV tags -
still carries useful structural data like onMetaData's duration/codec ids,
even if it can't carry the actual audio/video samples at all, XML being
text).
"""
import xml.etree.ElementTree as ET

_WRAPPER_TAGS = {"String", "Number", "Object", "Array"}


def _leaf_text(el):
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
    tag = el.tag
    children = list(el)
    if tag == "Array":
        return [_parse_value(c) for c in children]
    if tag == "Object":
        return {c.tag: _parse_value(c) for c in children}
    if tag in ("String", "Number"):
        return _leaf_text(el)
    if not children:
        return _leaf_text(el)
    child_tags = {c.tag for c in children}
    if child_tags <= _WRAPPER_TAGS:
        vals = [_parse_value(c) for c in children]
        return vals[0] if len(vals) == 1 else vals
    return {c.tag: _parse_value(c) for c in children}


def iter_script_messages(path, on_error=None):
    """Yield (tag_time_ms, method, args[]) for every <Message> - same shape
    as amf0.iter_script_messages, so callers can treat the two sources
    interchangeably. See amf0.iter_script_messages for the `on_error`
    contract: per-message failures are reported and skipped rather than
    aborting the whole file when `on_error` is given; a failure to parse the
    XML file at all (corrupt/truncated/empty) always propagates - there's no
    partial-file recovery possible once the XML itself doesn't parse."""
    tree = ET.parse(path)
    root = tree.getroot()
    for msg in root.findall("Message"):
        tag_time = int(msg.get("time", 0))
        try:
            method = None
            args = []
            for child in msg:
                if child.tag == "Method":
                    method = (child.text or "").strip()
                else:
                    args.append(_parse_value(child))
        except Exception as e:  # noqa: BLE001 - deliberately broad, see docstring
            if on_error is None:
                raise
            on_error(tag_time, e)
            continue
        yield tag_time, method, args
