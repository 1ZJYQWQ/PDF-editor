from pdfcrypt import string_bytes

import math

_MAX_LEVEL = 6
_MAX_DEPTH = 12
_MAX_ITEMS = 20000

def _num(doc, v):
    v = doc.resolve(v)
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
        return f if math.isfinite(f) else None
    return None

def decode_text(v):
    try:
        b = string_bytes(v)
    except Exception:
        return ""
    if not b:
        return ""
    if b[:2] == b"\xfe\xff":
        return b[2:].decode("utf-16-be", "replace")
    if b[:2] == b"\xff\xfe":
        return b[2:].decode("utf-16-le", "replace")
    return b.decode("latin-1", "replace")

def _dest_y(doc, arr):
    if len(arr) < 2:
        return None
    kind = arr[1]
    kind = str(kind) if kind is not None else ""
    if kind == "XYZ":
        return _num(doc, arr[3]) if len(arr) > 3 else None
    if kind in ("FitH", "FitBH"):
        return _num(doc, arr[2]) if len(arr) > 2 else None
    if kind == "FitR":
        return _num(doc, arr[4]) if len(arr) > 4 else None
    return None

def _dest_of(doc, item):
    dest = item.get("Dest")
    if dest is None:
        act = doc.resolve(item.get("A"))
        if isinstance(act, dict) and str(act.get("S")) == "GoTo":
            dest = act.get("D")
    dest = doc.resolve(dest)
    if not isinstance(dest, (list, tuple)) or not dest:
        return None, None
    first = dest[0]
    page = doc.resolve(first)
    target = page if isinstance(page, (int, float)) and not isinstance(page, bool) \
        else first
    return target, _dest_y(doc, dest)

def outlines(doc):
    root = doc.resolve(doc.root_ref)
    if not isinstance(root, dict):
        return []
    ol = doc.resolve(root.get("Outlines"))
    if not isinstance(ol, dict):
        return []

    refs = doc.page_refs()
    index_of = {}
    for i, r in enumerate(refs):
        try:
            index_of[tuple(r)] = i
        except TypeError:
            continue

    out = []

    def resolve_page(target):
        if target is None:
            return None
        if isinstance(target, (int, float)) and not isinstance(target, bool):
            n = int(target) - 1
            return n if 0 <= n < len(refs) else None
        try:
            return index_of.get(tuple(target))
        except TypeError:
            return None

    def walk(node, level, depth, seen):
        if depth > _MAX_DEPTH or len(out) >= _MAX_ITEMS:
            return
        cur = node
        while cur is not None and len(out) < _MAX_ITEMS:
            if isinstance(cur, tuple):
                if cur in seen:
                    return
                seen.add(cur)
            item = doc.resolve(cur)
            if not isinstance(item, dict):
                return
            target, y = _dest_of(doc, item)
            out.append({
                "level": min(level, _MAX_LEVEL),
                "title": decode_text(item.get("Title")).strip(),
                "page_index": resolve_page(target),
                "y": y,
            })
            kid = item.get("First")
            if kid is not None:
                walk(kid, level + 1, depth + 1, seen)
            cur = item.get("Next")

    walk(ol.get("First"), 1, 0, set())
    return out
