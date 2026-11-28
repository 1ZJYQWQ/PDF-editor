import hashlib
import json
import os
import re
import shutil
import time

SCHEMA_ANNOT = 2
SCHEMA_EDITS = 1

DEFAULT_BOX = {"width": 1.5, "alpha": 0.0, "dash": False}

CSS_COLORS = {
    "yellow": "#ffff00", "red": "#ff0000", "green": "#008000", "blue": "#0000ff",
    "orange": "#ffa500", "purple": "#800080", "black": "#000000", "white": "#ffffff",
    "gray": "#808080", "grey": "#808080", "pink": "#ffc0cb", "cyan": "#00ffff",
    "magenta": "#ff00ff", "teal": "#008080", "brown": "#a52a2a", "navy": "#000080",
    "lime": "#00ff00", "olive": "#808000", "amber": "#f59e0b", "gold": "#ffd700",
}

FALLBACK_COLOR = "#f59e0b"

_HEX6 = re.compile(r"^#[0-9a-fA-F]{6}$")
_HEX3 = re.compile(r"^#[0-9a-fA-F]{3}$")
_RGB = re.compile(
    r"^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$")

def normalize_color(v):
    if not isinstance(v, str):
        return ""
    s = v.strip()
    if _HEX6.match(s):
        return s.lower()
    if _HEX3.match(s):
        return ("#" + "".join(c * 2 for c in s[1:])).lower()
    m = _RGB.match(s)
    if m:
        return "#%02x%02x%02x" % tuple(min(255, int(x)) for x in m.groups())
    named = CSS_COLORS.get(s.lower())
    if named:
        return named
    return ""

def safe_color(v):
    return normalize_color(v) or FALLBACK_COLOR

def version_of(data):
    if not isinstance(data, dict):
        return 0
    v = _as_int(data.get("schemaVersion"), 0)
    return v if v > 0 else 1

def _as_int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return default

class SchemaTooNew(ValueError):

    def __init__(self, path, found, current):
        self.path = path
        self.found = found
        self.current = current
        super().__init__(
            "这份数据的结构版本是 v%d，当前程序只认到 v%d。"
            "为避免把新版本才有的内容覆盖掉，本次保存已拒绝。"
            "请用较新的版本打开。" % (found, current))

def peek_version(path):
    if not os.path.isfile(path):
        return 0, False
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except Exception:
        return 1, True
    return version_of(data), True

def _ok_stamp(v):
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and 946684800000 <= v <= (time.time() + 86400) * 1000)

def _updated_ms(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if v <= 0:
        return None
    return int(v * 1000) if v < 1e11 else int(v)

def _migrate_item(it, idx, fallback_ms=None):
    if not isinstance(it, dict):
        return None, False

    out = dict(it)
    touched = False

    parts = out.get("parts")
    if not isinstance(parts, list):
        parts = []
    if not parts:
        a = out.get("anchor")
        if isinstance(a, dict):
            ii = a.get("itemIndex")
            cs = _as_int(a.get("charStart"), 0)
            ce = _as_int(a.get("charEnd"), 0)
            if ii is not None and ce > cs:
                parts = [{"itemIndex": _as_int(ii), "charStart": cs, "charEnd": ce}]
                touched = True
            if _as_int(out.get("page"), 0) < 1 and _as_int(a.get("page"), 0) >= 1:
                out["page"] = _as_int(a.get("page"))
                touched = True

    raw = out.get("color")
    if isinstance(raw, str) and raw.strip():
        hexv = normalize_color(raw)
        if hexv and hexv != raw:
            out["color"] = hexv
            touched = True
        elif not hexv:
            out["color"] = FALLBACK_COLOR
            touched = True

    if str(out.get("type") or "").lower() == "box":
        for k, dv in DEFAULT_BOX.items():
            if k not in out:
                out[k] = dv
                touched = True

    p = _as_int(out.get("page"), 0)
    if p < 1:
        out["page"] = 1
        touched = True
    elif not isinstance(out.get("page"), int):
        out["page"] = p
        touched = True

    if not out.get("id"):
        seed = "%s|%s|%s" % (out.get("page"), out.get("created"), idx)
        out["id"] = "legacy" + hashlib.md5(seed.encode("utf-8")).hexdigest()[:10]
        touched = True

    if parts:
        out["parts"] = parts

    c = out.get("created")
    if not _ok_stamp(c):
        fb = fallback_ms if _ok_stamp(fallback_ms) else time.time() * 1000
        out["created"] = int(fb)
        touched = True

    return out, touched

def normalize_items(items):
    out = []
    for i, it in enumerate(items or []):
        ni, _touched = _migrate_item(it, i)
        if ni is not None:
            out.append(ni)
    return out

def migrate_annotations(data):
    if not isinstance(data, dict):
        return data, None

    ver = version_of(data)
    if ver > SCHEMA_ANNOT:
        data["schemaVersion"] = ver
        data["newer"] = True
        return data, {"newer": ver, "to": SCHEMA_ANNOT}

    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        raw_items = []

    items = []
    touched = 0
    dropped = 0
    fb = _updated_ms(data.get("updated"))
    for i, it in enumerate(raw_items):
        ni, t = _migrate_item(it, i, fb)
        if ni is None:
            dropped += 1
            continue
        items.append(ni)
        if t:
            touched += 1

    changed = ver < SCHEMA_ANNOT or touched or dropped
    data["items"] = items
    data["schemaVersion"] = SCHEMA_ANNOT

    if not changed:
        return data, None
    return data, {
        "from": ver,
        "to": SCHEMA_ANNOT,
        "items": len(items),
        "touched": touched,
        "dropped": dropped,
    }

PAGE_KEYS = (("order", None), ("delete", []), ("rotate", {}), ("insert", []))

def migrate_edits(data):
    if not isinstance(data, dict):
        return data, None

    ver = version_of(data)
    if ver > SCHEMA_EDITS:
        data["schemaVersion"] = ver
        data["newer"] = True
        return data, {"newer": ver, "to": SCHEMA_EDITS}

    changed = False

    pages = data.get("pages")
    if not isinstance(pages, dict):
        pages = {}
        changed = True
    for k, dv in PAGE_KEYS:
        if k not in pages:
            pages[k] = list(dv) if isinstance(dv, list) else (
                dict(dv) if isinstance(dv, dict) else dv)
            changed = True
    data["pages"] = pages

    objects = data.get("objects")
    if not isinstance(objects, list):
        objects = []
        changed = True
    for o in objects:
        if not isinstance(o, dict):
            continue
        if _as_int(o.get("page"), 0) < 1:
            o["page"] = 1
            changed = True
    data["objects"] = objects

    data["schemaVersion"] = SCHEMA_EDITS
    if not changed:
        return data, None
    return data, {"from": ver, "to": SCHEMA_EDITS, "objects": len(objects)}

def backup_legacy(path, legacy_dir, current):
    try:
        ver, exists = peek_version(path)
        if not exists or ver >= current:
            return None
        os.makedirs(legacy_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(path))[0]
        dst = os.path.join(legacy_dir, "%s.v%d.json" % (base, ver))
        if os.path.exists(dst):
            return None
        shutil.copy2(path, dst)
        return dst
    except Exception:
        return None
