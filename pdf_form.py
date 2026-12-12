import pdfcrypt
from pdfedit import (
    ContentBuilder,
    Name,
    PV_FIELD_KEY,
    build_cjk_font,
    has_non_latin,
)

def _as_dict(doc, val):
    if val is None:
        return None
    if isinstance(val, dict):
        return val
    v = doc.resolve(val)
    if isinstance(v, tuple) and len(v) == 2 and isinstance(v[0], dict):
        return v[0]
    return v if isinstance(v, dict) else None

def _decode(v):
    if isinstance(v, str):
        return v
    if not isinstance(v, (bytes, bytearray)):
        return ""
    raw = pdfcrypt.string_bytes(bytes(v))
    if raw[:2] == b"\xfe\xff":
        return raw[2:].decode("utf-16-be", "replace")
    if raw[:2] == b"\xff\xfe":
        return raw[2:].decode("utf-16-le", "replace")
    return raw.decode("latin-1", "replace")

def _pdf_string(s):
    if all(ord(c) < 128 for c in s):
        return s.encode("ascii")
    return b"\xfe\xff" + s.encode("utf-16-be")

def _walk(doc, node, key):
    seen = 0
    cur = node
    while isinstance(cur, dict) and seen < 24:
        v = cur.get(key)
        if v is not None:
            return v
        parent = cur.get("Parent")
        if parent is None:
            return None
        cur = _as_dict(doc, parent)
        seen += 1
    return None

def _full_name(doc, widget):
    parts = []
    seen = 0
    cur = widget
    while isinstance(cur, dict) and seen < 24:
        name = _decode(cur.get("T"))
        if name:
            parts.append(name)
        parent = cur.get("Parent")
        if parent is None:
            break
        cur = _as_dict(doc, parent)
        seen += 1
    return ".".join(reversed(parts))

def _collect_widgets(doc):
    out = []
    seen_refs = set()
    for pref in doc.page_refs():
        page = _as_dict(doc, pref)
        if page is None:
            continue
        annots = doc.resolve(page.get("Annots"))
        if not isinstance(annots, list):
            continue
        for aref in annots:
            wd = _as_dict(doc, aref)
            if not isinstance(wd, dict):
                continue
            if str(wd.get("Subtype")) != "Widget":
                continue
            key = tuple(aref) if hasattr(aref, "__len__") else id(wd)
            if key in seen_refs:
                continue
            seen_refs.add(key)
            out.append((wd, _full_name(doc, wd)))
    return out

def _text_appearance(doc, w, h, text, cid_ref, subset,
                     label="", label_w=0.0):
    cb = ContentBuilder()
    if cid_ref is not None and subset is not None:
        cb.set_cid_font(cid_ref, subset)

    size = max(6.0, min(h * 0.62, 18.0))
    y = max(1.0, (h - size) * 0.55)

    x_in = LABEL_PAD
    if label:
        lsize = _label_size(h)
        ly = max(1.0, (h - lsize) * 0.55)
        cb.text(LABEL_PAD, ly, label, lsize, (0, 0, 0),
                base_font="Helvetica",
                max_width=max(4.0, label_w if label_w > 0
                              else w - 2 * LABEL_PAD))
        x_in = LABEL_PAD + (label_w if label_w > 0 else 0.0) + LABEL_GAP
        iw = max(4.0, w - LABEL_PAD - x_in)
        cb.rect(x_in, 1.0, iw, max(1.0, h - 2.0), (0.45, 0.45, 0.45),
                fill=False, stroke=True, line_width=0.6)
        x_in += 2.0

    cb.text(x_in, y, text, size, (0, 0, 0),
            base_font="Helvetica", max_width=max(4.0, w - x_in - 2.0))

    data = ("\n".join(cb.ops) + "\n").encode("latin-1", "replace")

    fonts = dict(cb.fonts)
    if cb.cid_used and cid_ref is not None:
        fonts[cb.CID_ALIAS] = cid_ref
    res = {"Font": fonts} if fonts else {}

    sd = {
        "Type": Name("XObject"),
        "Subtype": Name("Form"),
        "BBox": [0, 0, round(w, 2), round(h, 2)],
        "Resources": res,
        "Length": len(data),
    }
    return doc.new_obj((sd, data))

def _set_ap(doc, widget, ap_ref):
    old = _as_dict(doc, widget.get("AP")) or {}
    new = dict(old)
    new["N"] = ap_ref
    widget["AP"] = new

def _label_of(wd):
    raw = wd.get(X_LABEL)
    text = _decode(raw) if raw is not None else ""
    try:
        lw = float(wd.get(X_LABEL_W) or 0.0)
    except (TypeError, ValueError):
        lw = 0.0
    return text, lw

def _fill_text(doc, wd, value, cid_ref, subset):
    rect = doc.resolve(wd.get("Rect"))
    if not isinstance(rect, list) or len(rect) != 4:
        return False
    try:
        x0, y0, x1, y1 = (float(v) for v in rect)
    except (TypeError, ValueError):
        return False
    w = abs(x1 - x0)
    h = abs(y1 - y0)
    if w < 4 or h < 4:
        return False

    label, label_w = _label_of(wd)
    wd["V"] = _pdf_string(value)
    _set_ap(doc, wd, _text_appearance(doc, w, h, value, cid_ref, subset,
                                      label, label_w))
    return True

def _fill_button(doc, wd, value):
    state = (value or "Off").strip() or "Off"

    ap = _as_dict(doc, wd.get("AP")) or {}
    normal = _as_dict(doc, ap.get("N"))
    states = set()
    if isinstance(normal, dict):
        for k in normal.keys():
            states.add(str(k))

    if state != "Off" and states and state not in states:
        for k in sorted(states):
            if k != "Off":
                state = k
                break

    wd["V"] = Name(state)
    wd["AS"] = Name(state)
    return True

def _value_targets(doc, wd):
    out = [wd]
    parent = wd.get("Parent")
    if parent is not None:
        p = doc.resolve(parent)
        if isinstance(p, dict) and p is not wd:
            out.append(p)
    return out

def _choice_options(doc, wd):
    raw = _walk(doc, wd, "Opt")
    raw = doc.resolve(raw)
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        item = doc.resolve(item)
        if isinstance(item, list) and len(item) >= 2:
            exp = item[0]
            disp = item[1]
            exp = _decode(exp) if isinstance(exp, bytes) else str(exp or "")
            disp = _decode(disp) if isinstance(disp, bytes) else str(disp or "")
            out.append((exp, disp))
        elif isinstance(item, bytes):
            s = _decode(item)
            out.append((s, s))
        elif item is not None:
            s = str(item)
            out.append((s, s))
    return out

def _choice_appearance(doc, w, h, text, cid_ref, subset, combo=True,
                       label="", label_w=0.0):
    cb = ContentBuilder()
    if cid_ref is not None and subset is not None:
        cb.set_cid_font(cid_ref, subset)

    x0 = 0.0
    inner_w = w
    if label:
        lsize = _label_size(h)
        ly = max(1.0, (h - lsize) * 0.55)
        cb.text(LABEL_PAD, ly, label, lsize, (0, 0, 0),
                base_font="Helvetica",
                max_width=max(4.0, label_w if label_w > 0
                              else w - 2 * LABEL_PAD))
        x0 = LABEL_PAD + (label_w if label_w > 0 else 0.0) + LABEL_GAP
        inner_w = max(4.0, w - x0)

    cb.rect(x0, 0, inner_w, h, (1, 1, 1), fill=True, stroke=False)
    cb.rect(x0 + 0.5, 0.5, max(1.0, inner_w - 1.0), max(1.0, h - 1.0),
            (0.55, 0.55, 0.55), fill=False, stroke=True, line_width=0.6)

    arrow_w = min(12.0, max(8.0, h * 0.5)) if combo else 2.0
    size = max(6.0, min(h * 0.6, 16.0))
    y = max(1.0, (h - size) * 0.55)
    cb.text(x0 + 3.0, y, text, size, (0, 0, 0), base_font="Helvetica",
            max_width=max(4.0, inner_w - arrow_w - 5.0))

    if combo:
        cx = x0 + inner_w - arrow_w / 2.0 - 1.5
        cy = h / 2.0
        aw = max(2.5, arrow_w * 0.30)
        ah = max(1.5, arrow_w * 0.18)
        cb.ops.append(
            "0.35 0.35 0.35 rg %.3f %.3f m %.3f %.3f l %.3f %.3f l f" % (
                cx - aw, cy + ah / 2.0,
                cx + aw, cy + ah / 2.0,
                cx, cy - ah / 2.0))

    data = ("\n".join(cb.ops) + "\n").encode("latin-1", "replace")
    fonts = dict(cb.fonts)
    if cb.cid_used and cid_ref is not None:
        fonts[cb.CID_ALIAS] = cid_ref
    res = {"Font": fonts} if fonts else {}
    sd = {
        "Type": Name("XObject"),
        "Subtype": Name("Form"),
        "BBox": [0, 0, round(w, 2), round(h, 2)],
        "Resources": res,
        "Length": len(data),
    }
    return doc.new_obj((sd, data))

def _fill_choice(doc, wd, value, cid_ref, subset):
    rect = doc.resolve(wd.get("Rect"))
    if not isinstance(rect, list) or len(rect) != 4:
        return False, "字段位置无效"
    try:
        x0, y0, x1, y1 = (float(v) for v in rect)
    except (TypeError, ValueError):
        return False, "字段位置无效"
    w = abs(x1 - x0)
    h = abs(y1 - y0)
    if w < 4 or h < 4:
        return False, "字段位置无效"

    opts = _choice_options(doc, wd)
    if not opts:
        return False, "字段没有可选项（/Opt 缺失）"

    want = (value or "").strip()
    idx = -1
    for i, (exp, disp) in enumerate(opts):
        if exp == want or disp == want:
            idx = i
            break
    if idx < 0:
        return False, "值不在选项里：%s" % (want[:40] or "（空）")

    exp, disp = opts[idx]
    ff = _walk(doc, wd, "Ff")
    try:
        ff = int(ff or 0)
    except (TypeError, ValueError):
        ff = 0
    combo = bool(ff & (1 << 17))

    for target in _value_targets(doc, wd):
        target["V"] = _pdf_string(exp)
        target["I"] = [idx]

    label, label_w = _label_of(wd)
    _set_ap(doc, wd, _choice_appearance(doc, w, h, disp, cid_ref, subset,
                                        combo=combo, label=label,
                                        label_w=label_w))
    return True, ""

def fill_form(doc, forms):
    if not isinstance(forms, dict) or not forms:
        return {"filled": 0, "skipped": []}

    widgets = _collect_widgets(doc)
    if not widgets:
        return {"filled": 0, "skipped": [
            {"field": k, "why": "文档里没有可填字段"} for k in forms]}

    plan = []
    need_cjk = set()
    skipped = []
    for wd, full in widgets:
        if full not in forms:
            continue
        ft = str(_walk(doc, wd, "FT") or "")
        raw = forms[full]

        if ft == "Tx":
            s = "" if raw is None else str(raw)
            plan.append((wd, ft, s))
            if has_non_latin(s):
                need_cjk.update(ord(c) for c in s)
        elif ft == "Btn":
            is_check = wd.get("AS") is not None or wd.get("AP") is not None
            if not is_check:
                skipped.append({"field": full, "why": "不是可勾选的按钮"})
                continue
            plan.append((wd, ft, "" if raw is None else str(raw)))
        elif ft == "Ch":
            s = "" if raw is None else str(raw)
            opts = _choice_options(doc, wd)
            if not opts:
                skipped.append({"field": full,
                                "why": "下拉框没有可选项（/Opt 缺失）"})
                continue
            hit = None
            for exp, disp in opts:
                if exp == s.strip() or disp == s.strip():
                    hit = disp
                    break
            if hit is None:
                skipped.append({"field": full,
                                "why": "值不在选项里：%s"
                                       % (s.strip()[:40] or "（空）")})
                continue
            plan.append((wd, ft, s))
            if has_non_latin(hit):
                need_cjk.update(ord(c) for c in hit)
            lbl, _lw = _label_of(wd)
            if lbl and has_non_latin(lbl):
                need_cjk.update(ord(c) for c in lbl)
        elif ft == "Sig":
            skipped.append({"field": full, "why": "签名域不能当文本填"})
        else:
            skipped.append({"field": full, "why": "未知字段类型"})

    if not plan:
        return {"filled": 0, "skipped": skipped}

    cid_ref = subset = None
    if need_cjk:
        cid_ref, subset = build_cjk_font(doc, need_cjk)

    filled = 0
    for wd, ft, val in plan:
        why = ""
        if ft == "Tx":
            ok = _fill_text(doc, wd, val, cid_ref, subset)
        elif ft == "Ch":
            ok, why = _fill_choice(doc, wd, val, cid_ref, subset)
        else:
            ok = _fill_button(doc, wd, val)
        if ok:
            filled += 1
        else:
            skipped.append({"field": _full_name(doc, wd),
                            "why": why or "字段位置无效"})

    return {"filled": filled, "skipped": skipped}

FF_MULTILINE = 1 << 12

MIN_FIELD_PT = 8.0

MAX_FIELDS = 200

LABEL_GAP = 4.0
LABEL_PAD = 3.0
LABEL_SIZE_MIN = 6.0
LABEL_SIZE_MAX = 18.0

X_LABEL = "XLabel"
X_LABEL_W = "XLabelW"

def _label_size(h):
    return max(LABEL_SIZE_MIN, min(h * 0.62, LABEL_SIZE_MAX))

def _norm_rect(raw):
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(v) for v in raw)
    except (TypeError, ValueError):
        return None
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    return [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]

def _unique_name(base, taken):
    base = (base or "").strip()[:80] or "field"
    name = base
    n = 2
    while name in taken:
        name = "%s_%d" % (base, n)
        n += 1
    taken.add(name)
    return name

def _check_appearance(doc, w, h, on, label="", label_w=0.0,
                      cid_ref=None, subset=None):
    cb = ContentBuilder()
    if cid_ref is not None and subset is not None:
        cb.set_cid_font(cid_ref, subset)

    box = max(2.0, min(w, h))
    lw = max(0.6, box * 0.07)
    cb.rect(lw / 2, (h - box) / 2 + lw / 2,
            max(0.2, box - lw), max(0.2, box - lw),
            (0, 0, 0), fill=False, stroke=True, line_width=lw)

    if on:
        k = max(1.0, box * 0.13)
        y0 = (h - box) / 2
        cb.ops.append("q")
        cb.ops.append("0 0 0 RG")
        cb.ops.append("%.2f w" % k)
        cb.ops.append("%.2f %.2f m" % (box * 0.20, y0 + box * 0.52))
        cb.ops.append("%.2f %.2f l" % (box * 0.42, y0 + box * 0.26))
        cb.ops.append("%.2f %.2f l" % (box * 0.80, y0 + box * 0.76))
        cb.ops.append("S")
        cb.ops.append("Q")

    if label:
        size = _label_size(h)
        y = max(1.0, (h - size) * 0.55)
        cb.text(box + LABEL_GAP, y, label, size, (0, 0, 0),
                base_font="Helvetica",
                max_width=max(4.0, (w - box - LABEL_GAP) if w > box
                              else label_w))

    data = ("\n".join(cb.ops) + "\n").encode("latin-1", "replace")

    fonts = dict(cb.fonts)
    if cb.cid_used and cid_ref is not None:
        fonts[cb.CID_ALIAS] = cid_ref
    res = {"Font": fonts} if fonts else {}

    sd = {
        "Type": Name("XObject"),
        "Subtype": Name("Form"),
        "BBox": [0, 0, round(w, 2), round(h, 2)],
        "Resources": res,
        "Length": len(data),
    }
    return doc.new_obj((sd, data))

def _ensure_acroform(doc):
    cat = _as_dict(doc, doc.root_ref)
    if cat is None:
        return None

    acro = _as_dict(doc, cat.get("AcroForm"))
    if acro is None:
        acro = {"Fields": doc.new_obj([]), "DA": "/Helv 0 Tf 0 g"}
        cat["AcroForm"] = doc.new_obj(acro)
    elif not isinstance(doc.resolve(acro.get("Fields")), list):
        acro["Fields"] = doc.new_obj([])

    dr = _as_dict(doc, acro.get("DR"))
    if dr is None:
        dr = {}
        acro["DR"] = dr
    fonts = _as_dict(doc, dr.get("Font"))
    if fonts is None:
        fonts = {}
        dr["Font"] = fonts
    if "Helv" not in fonts:
        fonts["Helv"] = doc.new_obj({
            "Type": Name("Font"),
            "Subtype": Name("Type1"),
            "BaseFont": Name("Helvetica"),
            "Encoding": Name("WinAnsiEncoding"),
        })
    if not _decode(acro.get("DA")):
        acro["DA"] = "/Helv 0 Tf 0 g"
    return acro

def _make_text_widget(doc, page_ref, rect, name, value, multiline,
                      cid_ref, subset, label="", label_w=0.0):
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    wd = {
        "Type": Name("Annot"),
        "Subtype": Name("Widget"),
        "FT": Name("Tx"),
        "T": _pdf_string(name),
        "Rect": list(rect), "F": 4, "P": page_ref,
        "DA": "/Helv 0 Tf 0 g",
        "V": _pdf_string(value),
        "Ff": FF_MULTILINE if multiline else 0,
        "AP": {"N": _text_appearance(doc, w, h, value, cid_ref, subset,
                                     label, label_w)},
        PV_FIELD_KEY: True,
    }
    _put_label(wd, label, label_w)
    return doc.new_obj(wd)

def _make_check_widget(doc, page_ref, rect, name, on, label="", label_w=0.0,
                       cid_ref=None, subset=None):
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    state = "Yes" if on else "Off"
    wd = {
        "Type": Name("Annot"),
        "Subtype": Name("Widget"),
        "FT": Name("Btn"),
        "T": _pdf_string(name),
        "Rect": list(rect), "F": 4, "P": page_ref,
        "DA": "/Helv 0 Tf 0 g",
        "V": Name(state),
        "AS": Name(state),
        "AP": {"N": {
            "Off": _check_appearance(doc, w, h, False, label, label_w,
                                     cid_ref, subset),
            "Yes": _check_appearance(doc, w, h, True, label, label_w,
                                     cid_ref, subset),
        }},
        PV_FIELD_KEY: True,
    }
    _put_label(wd, label, label_w)
    return doc.new_obj(wd)

def _make_choice_widget(doc, page_ref, rect, name, options, value="",
                        label="", label_w=0.0, cid_ref=None, subset=None):
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    opts = [o for o in (options or []) if isinstance(o, str) and o.strip()]
    cur = value if value in opts else (opts[0] if opts else "")
    try:
        idx = opts.index(cur)
    except ValueError:
        idx = 0

    wd = {
        "Type": Name("Annot"),
        "Subtype": Name("Widget"),
        "FT": Name("Ch"),
        "T": _pdf_string(name),
        "Rect": list(rect), "F": 4, "P": page_ref,
        "DA": "/Helv 0 Tf 0 g",
        "Ff": 1 << 17,
        "Opt": [_pdf_string(o) for o in opts],
        "V": _pdf_string(cur),
        "I": [idx],
        "AP": {"N": _choice_appearance(doc, w, h, cur, cid_ref, subset,
                                       combo=True, label=label,
                                       label_w=label_w)},
        PV_FIELD_KEY: True,
    }
    _put_label(wd, label, label_w)
    return doc.new_obj(wd)

def _put_label(wd, label, label_w):
    if not label:
        return
    wd[X_LABEL] = _pdf_string(label)
    try:
        wd[X_LABEL_W] = float(label_w)
    except (TypeError, ValueError):
        wd[X_LABEL_W] = 0.0

def create_fields(doc, fields):
    if not isinstance(fields, list) or not fields:
        return {"created": 0, "names": [], "skipped": []}

    pages = doc.page_refs()
    if not pages:
        return {"created": 0, "names": [],
                "skipped": [{"why": "文档没有页面"}]}

    taken = set()
    for _, full in _collect_widgets(doc):
        if full:
            taken.add(full)

    plan = []
    skipped = []
    need_cjk = set()
    for i, f in enumerate(fields[:MAX_FIELDS]):
        if not isinstance(f, dict):
            skipped.append({"index": i, "why": "数据格式无效"})
            continue
        try:
            pno = int(f.get("page") or 1)
        except (TypeError, ValueError):
            pno = 1
        if pno < 1 or pno > len(pages):
            skipped.append({"index": i, "why": "页码超出范围"})
            continue

        rect = _norm_rect(f.get("rect"))
        if rect is None:
            skipped.append({"index": i, "why": "位置无效"})
            continue
        w = rect[2] - rect[0]
        h = rect[3] - rect[1]
        if w < MIN_FIELD_PT or h < MIN_FIELD_PT:
            skipped.append({"index": i,
                            "why": "框太小，至少 %.0fpt" % MIN_FIELD_PT})
            continue

        kind = str(f.get("type") or "text")
        if kind not in ("text", "check", "choice"):
            skipped.append({"index": i, "why": "暂不支持这种字段类型"})
            continue

        raw = f.get("value")
        raw_label = f.get("label")
        try:
            label_w = float(f.get("labelW") or 0.0)
        except (TypeError, ValueError):
            label_w = 0.0
        if kind == "check":
            val = "Yes" if raw in (True, 1, "1", "Yes", "On",
                                   "on", "true") else "Off"
        else:
            val = "" if raw is None else str(raw)[:500]
            if has_non_latin(val):
                need_cjk.update(ord(c) for c in val)

        label = "" if raw_label is None else str(raw_label)[:200]
        if label and has_non_latin(label):
            need_cjk.update(ord(c) for c in label)

        if kind == "check" and label:
            box = min(w, h)
            need = box + LABEL_GAP + label_w + LABEL_PAD
            if w < need - 0.01:
                rect = [rect[0], rect[1], rect[0] + need, rect[3]]
                w = need

        opts = []
        if kind == "choice":
            raw_opts = f.get("options")
            if isinstance(raw_opts, str):
                raw_opts = raw_opts.splitlines()
            if isinstance(raw_opts, (list, tuple)):
                seen = set()
                for o in raw_opts:
                    if not isinstance(o, str):
                        continue
                    t_ = o.strip()[:120]
                    if t_ and t_ not in seen:
                        seen.add(t_)
                        opts.append(t_)
            if not opts:
                skipped.append({"index": i, "why": "下拉框至少要有 1 个选项"})
                continue
            for o in opts:
                if has_non_latin(o):
                    need_cjk.update(ord(c) for c in o)
            need = (label_w + LABEL_GAP + LABEL_PAD if label else LABEL_PAD) + 60.0
            if w < need - 0.01:
                rect = [rect[0], rect[1], rect[0] + need, rect[3]]
                w = need

        plan.append((i, pno, rect, kind, val,
                     str(f.get("name") or ""),
                     bool(f.get("multiline")), label, label_w, opts))

    if not plan:
        return {"created": 0, "names": [], "skipped": skipped}

    acro = _ensure_acroform(doc)
    if acro is None:
        skipped.append({"why": "文档没有 /Catalog，无法建立表单"})
        return {"created": 0, "names": [], "skipped": skipped}
    field_list = doc.resolve(acro.get("Fields"))
    if not isinstance(field_list, list):
        skipped.append({"why": "/AcroForm 的 /Fields 不是数组"})
        return {"created": 0, "names": [], "skipped": skipped}

    cid_ref = subset = None
    if need_cjk:
        cid_ref, subset = build_cjk_font(doc, need_cjk)

    created = 0
    names = []
    for i, pno, rect, kind, val, raw_name, multiline, label, label_w, opts in plan:
        page_ref = pages[pno - 1]
        page = _as_dict(doc, page_ref)
        name = _unique_name(
            raw_name or ("%s%d" % ("text" if kind == "text" else "check",
                                   len(names) + 1)), taken)
        if kind == "text":
            wref = _make_text_widget(doc, page_ref, rect, name, val,
                                     multiline, cid_ref, subset,
                                     label, label_w)
        elif kind == "choice":
            wref = _make_choice_widget(doc, page_ref, rect, name, opts,
                                       val, label, label_w,
                                       cid_ref, subset)
        else:
            wref = _make_check_widget(doc, page_ref, rect, name,
                                      val == "Yes", label, label_w,
                                      cid_ref, subset)

        annots = doc.resolve(page.get("Annots"))
        if isinstance(annots, list):
            annots.append(wref)
        else:
            page["Annots"] = [wref]

        field_list.append(wref)
        created += 1
        names.append({"index": i, "name": name, "was": raw_name})

    return {"created": created, "names": names, "skipped": skipped}

def _key_of(val):
    if isinstance(val, tuple) and len(val) == 2:
        try:
            return (int(val[0]), int(val[1]))
        except (TypeError, ValueError):
            return None
    return None

def strip_own_fields(doc, names=None):
    want = set()
    for n in (names or ()):
        if isinstance(n, str) and n.strip():
            want.add(n.strip())
    if not want:
        return {"fields": 0, "names": []}

    cat = _as_dict(doc, doc.root_ref)
    if cat is None:
        return {"fields": 0, "names": []}
    acro = _as_dict(doc, cat.get("AcroForm"))
    if acro is None:
        return {"fields": 0, "names": []}
    fields = doc.resolve(acro.get("Fields"))

    doomed = set()
    hit_names = []
    if isinstance(fields, list):
        keep = []
        for f in fields:
            d = _as_dict(doc, f)
            full = _full_name(doc, d) if isinstance(d, dict) else ""
            if isinstance(d, dict) and d.get(PV_FIELD_KEY) and full in want:
                k = _key_of(f)
                if k:
                    doomed.add(k)
                hit_names.append(full)
                continue
            keep.append(f)
        if doomed:
            fields[:] = keep

    if not doomed:
        return {"fields": 0, "names": []}

    for pref in doc.page_refs():
        page = _as_dict(doc, pref)
        if not isinstance(page, dict):
            continue
        annots = doc.resolve(page.get("Annots"))
        if not isinstance(annots, list):
            continue
        keep_a = []
        for a in annots:
            if _key_of(a) in doomed:
                continue
            keep_a.append(a)
        if len(keep_a) != len(annots):
            annots[:] = keep_a

    def _drop_ap(wd):
        ap = doc.resolve(wd.get("AP"))
        if not isinstance(ap, dict):
            return
        for key in ("N", "D", "R"):
            v = ap.get(key)
            if isinstance(v, dict):
                for sub in list(v.values()):
                    kk = _key_of(sub)
                    if kk:
                        doc.objects.pop(kk, None)
            else:
                kk = _key_of(v)
                if kk:
                    doc.objects.pop(kk, None)

    for k in doomed:
        obj = doc.objects.get(k)
        if isinstance(obj, dict):
            kids = doc.resolve(obj.get("Kids"))
            if isinstance(kids, list):
                for kid in kids:
                    kk = _key_of(kid)
                    if kk:
                        kd = doc.resolve(kid)
                        if isinstance(kd, dict):
                            _drop_ap(kd)
                        doc.objects.pop(kk, None)
            _drop_ap(obj)
        doc.objects.pop(k, None)
    return {"fields": len(doomed), "names": hit_names}

def delete_fields(doc, names):
    want = set()
    for n in (names or []):
        if isinstance(n, str) and n.strip():
            want.add(n.strip())
    if not want:
        return {"deleted": 0, "names": [], "missing": []}

    hit = set()

    for pref in doc.page_refs():
        page = _as_dict(doc, pref)
        if not isinstance(page, dict):
            continue
        annots = doc.resolve(page.get("Annots"))
        if not isinstance(annots, list):
            continue
        keep = []
        for aref in annots:
            wd = _as_dict(doc, aref)
            if (isinstance(wd, dict)
                    and str(wd.get("Subtype")) == "Widget"):
                full = _full_name(doc, wd)
                if full in want:
                    hit.add(full)
                    continue
            keep.append(aref)
        if len(keep) != len(annots):
            annots[:] = keep

    cat = _as_dict(doc, doc.root_ref)
    acro = _as_dict(doc, cat.get("AcroForm")) if cat is not None else None
    if acro is not None:
        fields = doc.resolve(acro.get("Fields"))
        if isinstance(fields, list):
            fields[:] = _prune_fields(doc, fields, want, hit)

    return {
        "deleted": len(hit),
        "names": sorted(hit),
        "missing": sorted(want - hit),
    }

def _prune_fields(doc, arr, want, hit):
    keep = []
    for fref in arr:
        f = _as_dict(doc, fref)
        if not isinstance(f, dict):
            keep.append(fref)
            continue

        full = _full_name(doc, f)
        if full and full in want:
            hit.add(full)
            continue

        kids = doc.resolve(f.get("Kids"))
        if isinstance(kids, list) and kids:
            left = _prune_fields(doc, kids, want, hit)
            if len(left) != len(kids):
                kids[:] = left
            if not kids and _decode(f.get("T")):
                continue

        keep.append(fref)
    return keep
