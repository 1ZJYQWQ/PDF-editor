import time
import uuid

from pdfedit import Name, Ref

SUBTYPES = {
    "highlight": "Highlight",
    "underline": "Underline",
    "wavy": "Squiggly",
    "strike": "StrikeOut",
    "box": "Square",
    "note": "Text",
}

TEXT_TYPES = ("Highlight", "Underline", "Squiggly", "StrikeOut")

AUTHOR = "PDF Viewer"

OWN_NM_PREFIX = "pv:"

def _literal_text(v):
    if isinstance(v, bytes) and v.startswith(b"(") and v.endswith(b")"):
        return v[1:-1].decode("latin-1", "replace")
    return ""

def _annot_signature(d):
    rect = d.get("Rect")
    try:
        rect = tuple(round(float(v), 1) for v in rect)
    except (TypeError, ValueError):
        return None
    col = d.get("C") or []
    try:
        col = tuple(round(float(v), 3) for v in col)
    except (TypeError, ValueError):
        col = ()
    return (str(d.get("Subtype")), rect, col, d.get("Contents") or b"")

def strip_own_annotations(doc, page_refs, ids):
    want = {OWN_NM_PREFIX + str(i) for i in (ids or ()) if i}
    if not want:
        return 0
    gone = 0
    for pref in page_refs:
        page = doc.resolve(pref)
        if not isinstance(page, dict):
            continue
        annots = doc.resolve(page.get("Annots"))
        if not isinstance(annots, list):
            continue
        kept = []
        hit = False
        seen = set()
        for a in annots:
            d = doc.resolve(a) if isinstance(a, Ref) else None
            if isinstance(d, dict):
                if _literal_text(d.get("NM")) in want:
                    doc.objects.pop(tuple(a), None)
                    gone += 1
                    hit = True
                    continue
                if _literal_text(d.get("T")) == AUTHOR:
                    sig = _annot_signature(d)
                    if sig is not None:
                        if sig in seen:
                            doc.objects.pop(tuple(a), None)
                            gone += 1
                            hit = True
                            continue
                        seen.add(sig)
            kept.append(a)
        if hit:
            page["Annots"] = kept
    return gone

def _rgb(color):
    fallback = [1.0, 0.75, 0.1]
    if not isinstance(color, str):
        return fallback
    s = color.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return fallback
    try:
        return [int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    except ValueError:
        return fallback

def _norm_rects(rects):
    out = []
    for r in rects or []:
        try:
            x0, y0, x1, y1 = (float(v) for v in r)
        except (TypeError, ValueError):
            continue
        x0, x1 = min(x0, x1), max(x0, x1)
        y0, y1 = min(y0, y1), max(y0, y1)
        if x1 - x0 < 0.2 or y1 - y0 < 0.2:
            continue
        out.append((x0, y0, x1, y1))
    return out

def _pdf_text(s):
    if not s:
        return b"()"
    s = str(s)
    try:
        raw = s.encode("latin-1")
    except UnicodeEncodeError:
        raw = b"\xfe\xff" + s.encode("utf-16-be")
        return b"<" + raw.hex().upper().encode("ascii") + b">"
    out = bytearray(b"(")
    for byte in raw:
        if byte in (0x28, 0x29, 0x5C):
            out += b"\\" + bytes([byte])
        else:
            out += bytes([byte])
    out += b")"
    return bytes(out)

def _r(v):
    return round(float(v), 2)

def _clamp(v, lo, hi, default):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if f != f or f in (float("inf"), float("-inf")):
        return default
    return max(lo, min(hi, f))

def _appearance(doc, w, h, color, extra):
    bw = _clamp(extra.get("width"), 0.3, 8.0, 1.5)
    alpha = _clamp(extra.get("alpha"), 0.0, 0.8, 0.0)
    dash = bool(extra.get("dash"))
    r, g, b = _rgb(color)

    off = bw / 2.0
    iw = max(0.1, w - bw)
    ih = max(0.1, h - bw)

    ops = [b"q"]
    if dash:
        ops.append(b"[%.2f %.2f] 0 d" % (max(1.0, bw * 2.2), max(0.8, bw * 1.4)))
    ops.append(b"%.3f %.3f %.3f RG" % (r, g, b))
    if alpha > 0:
        ops.append(b"%.3f %.3f %.3f rg" % (r, g, b))
        ops.append(b"/GS0 gs")
    ops.append(b"%.2f w" % bw)
    ops.append(b"%.2f %.2f %.2f %.2f re" % (off, off, iw, ih))
    ops.append(b"B" if alpha > 0 else b"S")
    ops.append(b"Q")
    data = b"\n".join(ops) + b"\n"

    res = {"ExtGState": {"GS0": {"Type": Name("ExtGState"),
                                 "ca": round(alpha, 3), "CA": 1.0}}}
    sd = {
        "Type": Name("XObject"),
        "Subtype": Name("Form"),
        "BBox": [0, 0, round(w, 2), round(h, 2)],
        "Resources": res,
        "Length": len(data),
    }
    return doc.new_obj((sd, data))

def _annot_dict(doc, sub, rects, color, note, stamp, extra=None):
    extra = extra or {}
    x0 = min(r[0] for r in rects)
    y0 = min(r[1] for r in rects)
    x1 = max(r[2] for r in rects)
    y1 = max(r[3] for r in rects)

    d = {
        "Type": Name("Annot"),
        "Subtype": Name(sub),
        "Rect": [_r(x0), _r(y0), _r(x1), _r(y1)],
        "F": 4,
        "C": [round(c, 3) for c in _rgb(color)],
        "T": _pdf_text(AUTHOR),
        "NM": _pdf_text(OWN_NM_PREFIX + str(extra.get("id")
                                            or uuid.uuid4().hex[:16])),
    }
    if stamp:
        d["M"] = stamp
    if note:
        d["Contents"] = _pdf_text(note)

    if sub in TEXT_TYPES:
        qp = []
        for (rx0, ry0, rx1, ry1) in rects:
            qp += [_r(rx0), _r(ry1), _r(rx1), _r(ry1),
                   _r(rx0), _r(ry0), _r(rx1), _r(ry0)]
        d["QuadPoints"] = qp
        if sub == "Highlight":
            d["CA"] = 0.45

    elif sub == "Square":
        w = max(0.5, x1 - x0)
        h = max(0.5, y1 - y0)
        bw = _clamp(extra.get("width"), 0.3, 8.0, 1.5)
        alpha = _clamp(extra.get("alpha"), 0.0, 0.8, 0.0)
        d["C"] = [round(c, 3) for c in _rgb(color)]
        d["BS"] = {"W": round(bw, 2),
                   "S": Name("D" if extra.get("dash") else "S")}
        if alpha > 0:
            d["IC"] = [round(c, 3) for c in _rgb(color)]
        d["AP"] = {"N": _appearance(doc, w, h, color, extra)}

    elif sub == "Text":
        size = 18.0
        d["Name"] = Name("Comment")
        d["Rect"] = [_r(x0), _r(max(y0, y1 - size)), _r(x0 + size), _r(max(y0, y1 - size) + size)]
        d["Contents"] = _pdf_text(note or "笔记")

    return d

def _pdf_stamp(ms):
    if not ms:
        return None
    try:
        t = time.localtime(float(ms) / 1000.0)
    except (TypeError, ValueError, OSError, OverflowError):
        return None
    off = -(time.altzone if t.tm_isdst else time.timezone)
    sign = "+" if off >= 0 else "-"
    off = abs(int(off))
    return (time.strftime("D:%Y%m%d%H%M%S", t)
            + "%s%02d'%02d'" % (sign, off // 3600, (off % 3600) // 60))

def apply_annotations(doc, page_refs, items):
    per_page = {}
    skipped = 0

    strip_own_annotations(
        doc, page_refs,
        [it.get("id") for it in (items or []) if isinstance(it, dict)])

    for it in items or []:
        if not isinstance(it, dict):
            skipped += 1
            continue
        sub = SUBTYPES.get(str(it.get("type") or "").lower())
        if not sub:
            skipped += 1
            continue
        try:
            pno = int(it.get("page", 1))
        except (TypeError, ValueError):
            skipped += 1
            continue
        if not (1 <= pno <= len(page_refs)):
            skipped += 1
            continue

        rects = _norm_rects(it.get("rects"))
        if not rects:
            skipped += 1
            continue

        d = _annot_dict(doc, sub, rects, it.get("color"), it.get("note"),
                        _pdf_stamp(it.get("created")), it)
        per_page.setdefault(pno - 1, []).append(d)

    written = 0
    for pidx, dicts in per_page.items():
        pref = page_refs[pidx]
        page = doc.resolve(pref)
        if not isinstance(page, dict):
            continue
        annots = page.get("Annots")
        if isinstance(annots, Ref):
            annots = doc.resolve(annots)
        if not isinstance(annots, list):
            annots = []
        else:
            annots = list(annots)
        for d in dicts:
            annots.append(doc.new_obj(d))
            written += 1
        page["Annots"] = annots

    return {"written": written, "pages": len(per_page), "skipped": skipped}
