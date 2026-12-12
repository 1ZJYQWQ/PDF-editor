import math
import os
import re
import statistics
import struct
import time
import zlib

from pdfedit import PDFDocument, tokenize, Name, Ref
from pdfredact import (ContentStreamInterpreter, read_page_content,
                       mat_mul, mat_apply, IDENTITY, _read_array, _read_dict)
from pdfpara import build_page_model, table_cells, split_columns
import pdfstruct
import pdfoutline

TW = 20
EMU = 12700

_OPS = set(b"""
q Q cm Do BT ET Tf Td TD Tm T* Tj TJ Tc Tw Tz TL Ts Tr
re m l c v y h f F f* S s B b B* b* n W W* sh BI ID EI
gs gs0 gs1 gs2 d w J j M d0 d1 ri i CS cs SC scn SCN sc
G g RG rg K k BX EX MP DP BMC BDC EMC
""".split())

_SKIP = object()
_DEFAULT_FONT = "宋体"
_DEFAULT_LATIN = "Times New Roman"

def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default

def _esc(s):
    out = []
    for c in s:
        o = ord(c)
        if o < 0x20 and c not in "\t\n\r":
            continue
        if o == 0x7F or 0x80 <= o <= 0x9F:
            continue
        if c == "&":
            out.append("&amp;")
        elif c == "<":
            out.append("&lt;")
        elif c == ">":
            out.append("&gt;")
        elif c == '"':
            out.append("&quot;")
        else:
            out.append(c)
    return "".join(out)

def _is_wide(ch):
    o = ord(ch)
    return (0x2E80 <= o <= 0x9FFF or 0x3000 <= o <= 0x303F or
            0xFF00 <= o <= 0xFFEF or 0xAC00 <= o <= 0xD7AF)

def _ascii_word(ch):
    return ch.isascii() and (ch.isalnum() or ch in ".,;:!?()[]{}'\"-–—$%&/+*=<>")

_HEI = ("hei", "heiti", "黑体", "yahei", "雅黑", "gothic", "sans", "grotesk")
_SONG = ("song", "sum", "宋体", "simsun", "ming", "明朝", "serif", "roman")
_KAI = ("kai", "楷")
_FANG = ("fang", "仿")
_MONO = ("courier", "mono", "consol", "menlo")
_SANS = ("arial", "helvetica", "calibri", "verdana", "tahoma", "segoe")

def font_pair(base):
    b = (base or "").lower()
    latin, cjk = _DEFAULT_LATIN, _DEFAULT_FONT

    if any(k in b for k in _MONO):
        latin = "Consolas"
    elif any(k in b for k in _SANS):
        latin = "Arial"
    elif "times" in b or "georgia" in b or "garamond" in b:
        latin = "Times New Roman"

    if any(k in b for k in _KAI):
        cjk = "楷体"
    elif any(k in b for k in _FANG):
        cjk = "仿宋"
    elif any(k in b for k in _HEI):
        cjk = "黑体"
    elif any(k in b for k in _SONG):
        cjk = "宋体"

    if cjk == "黑体" and latin == _DEFAULT_LATIN:
        latin = "Arial"
    return latin, cjk

def font_style(base):
    b = (base or "").lower()
    bold = bool(re.search(r"bold|black|heavy|semibold|demi|extrabold", b))
    italic = bool(re.search(r"italic|oblique|(^|[-_ ])it($|[-_ ])", b))
    return bold, italic

def _row_runs(row, ch, base_size, font_of=None, style=None):
    gs = row["g"]
    if not gs:
        return []
    ys = [g.y0 for g in gs]
    base_y = statistics.median(ys)
    size0 = base_size or row.get("size") or 10.0

    runs = []
    prev = None
    prev_ch = ""
    for g in gs:
        t = ch(g)
        if not t:
            continue
        gs_size = max(1.0, g.y1 - g.y0 or size0)
        base = (font_of(g.font_alias) if font_of else "") or g.font_alias or ""
        bold, italic = font_style(base)
        if not bold and _glyph_bold(g, style):
            bold = True
        off = g.y0 - base_y
        va = ""
        if off > size0 * 0.28 and gs_size < size0 * 0.95:
            va = "superscript"
        elif off < -size0 * 0.28 and gs_size < size0 * 0.95:
            va = "subscript"

        if prev is not None and t and prev_ch:
            gap = g.x0 - prev.x1
            if (gap > max(1.2, size0 * 0.18) and _ascii_word(t[0]) and
                    _ascii_word(prev_ch[-1]) and t[0] != " " and prev_ch[-1] != " "):
                _push_run(runs, " ", gs_size, base, bold, italic, va, getattr(g, "link", ""))

        _push_run(runs, t, gs_size, base, bold, italic, va,
                  getattr(g, "link", ""))
        prev = g
        prev_ch = t
    return runs

def _push_run(runs, text, size, base, bold, italic, va, link=""):
    if not text:
        return
    if runs and not runs[-1].get("br") and (
            runs[-1]["size"] == size and runs[-1]["base"] == base and
            runs[-1]["bold"] == bold and runs[-1]["italic"] == italic and
            runs[-1]["va"] == va and (runs[-1].get("link") or "") == link):
        runs[-1]["text"] += text
        return
    r = {"text": text, "size": size, "base": base, "bold": bold,
         "italic": italic, "va": va}
    if link:
        r["link"] = link
    runs.append(r)

def _br_run():
    return {"br": True}

def _last_char(runs):
    for r in reversed(runs):
        if r.get("br"):
            continue
        t = r.get("text") or ""
        if t:
            return t[-1]
    return ""

def _join_lines(p, ch, right_edge, font_of=None, style=None):
    size = p.get("size") or 10.0
    runs = []
    prev_x1 = None
    prev_char = ""
    for r in p["rows"]:
        rr = _row_runs(r, ch, size, font_of, style)
        if not rr:
            continue
        if runs:
            hard = prev_x1 is not None and \
                (right_edge - prev_x1) > max(6.0, size * 1.5)
            first = rr[0]["text"].lstrip()[:1]
            if hard:
                runs.append(_br_run())
            elif prev_char and first and \
                    _ascii_word(prev_char) and _ascii_word(first):
                _push_run(runs, " ", size, "", False, False, "")
        runs.extend(rr)
        prev_x1 = r["x1"]
        prev_char = _last_char(rr) or ""
    return _trim_edges(runs)

def _trim_edges(runs):
    while runs and not runs[-1].get("br") and \
            not (runs[-1].get("text") or "").strip():
        runs.pop()
    if runs and not runs[-1].get("br"):
        runs[-1]["text"] = runs[-1]["text"].rstrip()
    if runs and not runs[0].get("br"):
        runs[0]["text"] = runs[0]["text"].lstrip()
    return [r for r in runs if r.get("br") or (r.get("text") or "").strip()]

def _run_xml(r, default_base=""):
    if r.get("br"):
        return "<w:r><w:br/></w:r>"
    latin, cjk = font_pair(r["base"] or default_base)
    rpr = ['<w:rFonts w:ascii="%s" w:hAnsi="%s" w:eastAsia="%s" w:cs="%s"/>'
           % (latin, latin, cjk, latin)]
    if r["bold"]:
        rpr.append("<w:b/><w:bCs/>")
    if r["italic"]:
        rpr.append("<w:i/><w:iCs/>")
    rpr.append('<w:sz w:val="%d"/><w:szCs w:val="%d"/>'
               % (max(2, round(r["size"] * 2)), max(2, round(r["size"] * 2))))
    if r["va"]:
        rpr.append('<w:vertAlign w:val="%s"/>' % r["va"])
    return ('<w:r><w:rPr>%s</w:rPr><w:t xml:space="preserve">%s</w:t></w:r>'
            % ("".join(rpr), _esc(r["text"])))

def _para_geom(p, geo, right_edge=None, left_edge=None):
    rows = p["rows"]
    x0s = [r["x0"] for r in rows]
    x1s = [r["x1"] for r in rows]
    if not left_edge:
        left_edge = geo["left"]
    if not right_edge:
        right_edge = geo["w"] - geo["right"]
    width = max(1.0, right_edge - left_edge)

    ind_left = max(0.0, min(x0s) - left_edge)
    first_line = 0.0
    if len(rows) > 1 and (x0s[0] - min(x0s[1:])) > 2.5:
        first_line = x0s[0] - min(x0s[1:])
        ind_left = max(0.0, min(x0s[1:]) - left_edge)

    lgap = min(x0s) - left_edge
    rgap = right_edge - max(x1s)
    align = ""
    if len(rows) == 1:
        if lgap > 6 and rgap > 6 and abs(lgap - rgap) <= max(8.0, width * 0.06):
            align = "center"
        elif rgap <= 6 and lgap > 6:
            align = "right"
    else:
        tight = sum(1 for x in x1s if right_edge - x <= 6)
        if tight >= max(2, len(rows) * 0.75):
            align = "both"
        elif all(abs((x - left_edge) - (right_edge - x1)) <= 8
                 for x, x1 in zip(x0s, x1s)) and lgap > 6:
            align = "center"
    if align in ("center", "right"):
        ind_left, first_line = 0.0, 0.0
    return ind_left, first_line, align

def _para_tag(p, tags, ratio=0.6):
    if not tags:
        return ""
    counts = {}
    total = 0
    for r in p.get("rows") or []:
        for g in r.get("g") or ():
            mid = getattr(g, "mc_id", -1)
            if mid < 0:
                continue
            t = tags.get(mid)
            if t:
                counts[t] = counts.get(t, 0) + 1
                total += 1
    if not total:
        return ""
    best = max(counts.items(), key=lambda kv: kv[1])
    if best[1] < total * ratio:
        return ""
    return best[0]

_OUTLINE_SLACK = 42.0

def _norm_text(s):
    return "".join(ch for ch in (s or "") if ch.isalnum()).lower()

def _consume_in_range(p, hits, used):
    size = p.get("size") or 10.0
    lo = p["bottom"] - size * 0.5
    hi = p["top"] + size * 0.5
    for j, h in enumerate(hits):
        y = h.get("y")
        if y is None:
            continue
        if lo <= y <= hi:
            used.add(j)

def _outline_level(p, hits, used, base_size=0.0, prominent=False, text=""):
    if not hits:
        return 0

    t = _norm_text(text)
    if len(t) >= 2:
        for i, h in enumerate(hits):
            if i in used:
                continue
            ht = _norm_text(h.get("title"))
            if len(ht) >= 2 and (ht == t or t.startswith(ht)):
                used.add(i)
                _consume_in_range(p, hits, used)
                return h["level"]

    best = None
    for i, h in enumerate(hits):
        if i in used:
            continue
        y = h.get("y")
        if y is None:
            continue
        d = abs(p["top"] - y)
        if d <= _OUTLINE_SLACK and (best is None or d < best[0]):
            best = (d, i, h["level"])
    if best is not None:
        used.add(best[1])
        _consume_in_range(p, hits, used)
        return best[2]

    if not prominent or base_size <= 0:
        return 0
    if (p.get("size") or 0.0) < base_size * 1.15:
        return 0
    for i, h in enumerate(hits):
        if i in used or h.get("y") is not None:
            continue
        used.add(i)
        return h["level"]
    return 0

def _runs_xml(runs, ctx=None):
    if not ctx:
        return "".join(_run_xml(r) for r in runs)

    table = ctx.setdefault("links", {})
    out = []
    buf = []
    state = {"uri": ""}

    def flush():
        if not buf:
            return
        uri = state["uri"]
        if uri:
            rid = table.setdefault(uri, "rIdL%d" % (len(table) + 1))
            out.append('<w:hyperlink r:id="%s" w:history="1">%s</w:hyperlink>'
                       % (rid, "".join(buf)))
        else:
            out.extend(buf)
        del buf[:]

    for r in runs:
        uri = r.get("link") or ""
        if uri != state["uri"]:
            flush()
            state["uri"] = uri
        buf.append(_run_xml(r))
    flush()
    return "".join(out)

def _attr(v):
    return (str(v).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))

def _para_xml(runs, pf=None, ctx=None):
    pf = pf or {}
    ppr = []
    if pf.get("style"):
        ppr.append('<w:pStyle w:val="%s"/>' % pf["style"])
    sp = []
    for k in ("before", "after"):
        v = int(round(pf.get(k, 0)))
        if v > 0:
            sp.append('w:%s="%d"' % (k, v))
    if pf.get("line"):
        sp.append('w:line="%d" w:lineRule="exact"' % int(round(pf["line"])))
    if sp:
        ppr.append("<w:spacing %s/>" % " ".join(sp))
    ind = []
    if pf.get("ind_left"):
        ind.append('w:left="%d"' % int(round(pf["ind_left"])))
    if pf.get("ind_right"):
        ind.append('w:right="%d"' % int(round(pf["ind_right"])))
    if pf.get("first_line"):
        ind.append('w:firstLine="%d"' % int(round(pf["first_line"])))
    if ind:
        ppr.append("<w:ind %s/>" % " ".join(ind))
    if pf.get("align"):
        ppr.append('<w:jc w:val="%s"/>' % pf["align"])
    if pf.get("outline") is not None:
        ppr.append('<w:outlineLvl w:val="%d"/>' % int(pf["outline"]))
    if pf.get("sect"):
        ppr.append(pf["sect"])
    body = _runs_xml(runs, ctx)
    if not body:
        body = "<w:r><w:t></w:t></w:r>"
    return "<w:p>%s%s</w:p>" % (
        "<w:pPr>%s</w:pPr>" % "".join(ppr) if ppr else "", body)

def _para_plain(text, size=10.5, pf=None):
    runs = [{"text": text, "size": size, "base": "", "bold": False,
             "italic": False, "va": ""}]
    return _para_xml(runs, pf)

_PAGENO = re.compile(
    r"^\s*(?:(?:page|第)\s*)?[-–—]?\s*\d+\s*[-–—]?\s*"
    r"(?:(?:页|of\s*\d+|/\s*\d+|共\s*\d+\s*页?))?\s*$", re.I)

def scan_headers(doc, refs, geo, limit=10):
    from pdfreflow import char_of

    seen, counts = {}, {}
    hdr_images = []
    top_limit = geo["ph"] * 0.92
    for pref in refs[:limit]:
        try:
            _r, paras, images, size, ip, content, _t = page_model(doc, pref)
        except Exception:
            continue
        ch = char_of(ip)

        def font_of(a):
            fi = ip.fonts.get(a)
            return getattr(fi, "base_font", "") if fi else ""

        style = style_map(content)
        for p in paras:
            if p["top"] < top_limit:
                continue
            runs = _join_lines(p, ch, geo["w"] - geo["right"], font_of, style)
            txt = "".join(r.get("text") or "" for r in runs).strip()
            if not txt or len(txt) > 80:
                continue
            counts[txt] = counts.get(txt, 0) + 1
            if txt not in seen:
                seen[txt] = runs
        if not hdr_images:
            for im in images:
                if im["y0"] >= top_limit and \
                        (im["x1"] - im["x0"]) <= 80 and \
                        (im["y1"] - im["y0"]) <= 40:
                    hdr_images.append(im)
    texts = {t for t, c in counts.items() if c >= 2}
    if not texts:
        return {}
    runs = []
    for t in sorted(texts):
        runs.extend(seen[t])
    return {"texts": texts, "runs": runs, "images": hdr_images}

def _pageno_sample(blocks, geo):
    for b in blocks:
        if b["kind"] != "p":
            continue
        p = b["p"]
        if p["top"] > geo["bottom"] + 40:
            continue
        txt = "".join(r.get("text", "") for r in
                      _join_lines(p, b["ch"], geo["w"] - geo["right"],
                                  b.get("font_of")))
        if _PAGENO.match(txt):
            return txt
    return ""

def _footer_xml(sample):
    nums = list(re.finditer(r"\d+", sample))

    def fld(instr):
        return ('<w:fldSimple w:instr=" %s "><w:r><w:t>1</w:t></w:r>'
                '</w:fldSimple>' % instr)

    def txt(v):
        return ('<w:r><w:t xml:space="preserve">%s</w:t></w:r>' % _esc(v)) if v else ""

    if not nums:
        body = fld("PAGE")
    else:
        m1 = nums[0]
        body = (txt(sample[:m1.start()]) + fld("PAGE"))
        rest = sample[m1.end():]
        if len(nums) > 1:
            m2 = re.search(r"\d+", rest)
            if m2:
                body += (txt(rest[:m2.start()]) + fld("NUMPAGES") +
                         txt(rest[m2.end():]))
            else:
                body += txt(rest)
        elif rest.strip():
            body += txt(rest)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<w:p><w:pPr><w:jc w:val="center"/></w:pPr>%s</w:p></w:ftr>' % body
    )

def _sect_xml(geo, last=False, footer=False, header=False, ncols=1):
    refs = ""
    if header:
        refs += '<w:headerReference w:type="default" r:id="rIdHeader"/>'
    if footer:
        refs += '<w:footerReference w:type="default" r:id="rIdFooter"/>'

    pw_tw = max(1, round(geo["pw"] * TW))
    ph_tw = max(1, round(geo["ph"] * TW))
    l_tw = max(0, round(geo["left"] * TW))
    r_tw = max(0, round(geo["right"] * TW))
    t_tw = max(0, round(geo["top"] * TW))
    b_tw = max(0, round(geo["bottom"] * TW))
    if l_tw + r_tw >= pw_tw:
        f = 0.85 * pw_tw / float(l_tw + r_tw)
        l_tw, r_tw = max(0, int(l_tw * f)), max(0, int(r_tw * f))
    if t_tw + b_tw >= ph_tw:
        f = 0.85 * ph_tw / float(t_tw + b_tw)
        t_tw, b_tw = max(0, int(t_tw * f)), max(0, int(b_tw * f))

    return (
        '<w:sectPr>%s<w:pgSz w:w="%d" w:h="%d"/>'
        '<w:pgMar w:top="%d" w:right="%d" w:bottom="%d" w:left="%d" '
        'w:header="%d" w:footer="%d" w:gutter="0"/>'
        '%s%s</w:sectPr>'
        % (
            refs, pw_tw, ph_tw,
            t_tw, r_tw, b_tw, l_tw,
            min(t_tw, max(0, round(geo["top"] * TW * 0.5))),
            min(b_tw, max(0, round(geo["bottom"] * TW * 0.5))),
            '' if last else '<w:type w:val="nextPage"/>',
            '<w:cols w:num="%d" w:space="432"/>' % ncols if ncols > 1 else "",
        )
    )

def _cell_lines(cl, ch, font_of=None, style=None):
    gs = sorted(cl["glyphs"], key=lambda g: (-g.y0, g.x0))
    lines = []
    for g in gs:
        if lines and abs(lines[-1][0] - g.y0) <= 2.0:
            lines[-1][1].append(g)
        else:
            lines.append([g.y0, [g]])
    out = []
    for y, group in lines:
        group.sort(key=lambda g: g.x0)
        runs = []
        prev = None
        prev_ch = ""
        for g in group:
            t = ch(g)
            if not t:
                continue
            if prev is not None and t and prev_ch:
                gap = g.x0 - prev.x1
                if (gap > max(1.2, (g.y1 - g.y0) * 0.18) and
                        _ascii_word(t[0]) and _ascii_word(prev_ch[-1])):
                    _bold = font_style((font_of(g.font_alias) if font_of else "") or "")[0] \
                        or _glyph_bold(g, style)
                    _push_run(runs, " ", g.y1 - g.y0,
                              (font_of(g.font_alias) if font_of else "") or "",
                              _bold, False, "")
            _bold2 = font_style((font_of(g.font_alias) if font_of else "") or "")[0] \
                or _glyph_bold(g, style)
            _push_run(runs, t, g.y1 - g.y0,
                      (font_of(g.font_alias) if font_of else "") or "",
                      _bold2, False, "")
            prev = g
            prev_ch = t
        if runs:
            out.append(runs)
    return out

def _cell_shade(cl, fills, x0, x1):
    by0 = _num(cl.get("y0")) - 1.0
    by1 = _num(cl.get("y1")) + 1.0
    best = None
    for (fx0, fy0, fx1, fy1, rgb) in fills or ():
        if fx1 - fx0 < 4.0 or fy1 - fy0 < 4.0:
            continue
        ox = min(fx1, x1) - max(fx0, x0)
        ww = min(fx1 - fx0, x1 - x0)
        if ww <= 0 or ox < ww * 0.6:
            continue
        oy = min(fy1, by1) - max(fy0, by0)
        hh = min(fy1 - fy0, by1 - by0)
        if hh <= 0 or oy < hh * 0.6:
            continue
        area = (fx1 - fx0) * (fy1 - fy0)
        if best is None or area > best[0]:
            best = (area, rgb)
    if not best:
        return ""
    r, g, b = best[1]
    if r > 0.97 and g > 0.97 and b > 0.97:
        return ""
    return "%02X%02X%02X" % (
        max(0, min(255, int(round(r * 255)))),
        max(0, min(255, int(round(g * 255)))),
        max(0, min(255, int(round(b * 255)))))

def _table_xml(p, cells, cols, ch, geo, max_w, font_of=None, style=None):
    if not cells or len(cols) < 2:
        return None

    bx0 = p.get("bx0")
    bx1 = p.get("bx1")
    if not bx1:
        bx1 = max(max(cl["x1"] for cl in cells), max(cl["right"] for cl in cells))
    if bx0 is None:
        bx0 = cols[0]
    bounds = [max(bx0, 0.0)] + list(cols[1:]) + [max(bx1, cols[-1] + 12)]
    widths = [max(12.0, bounds[i + 1] - bounds[i]) for i in range(len(cols))]
    total = sum(widths)
    if total > max_w and total > 0:
        k = max_w / total
        widths = [w * k for w in widths]
        total = max_w

    order = []
    gmap = {}
    for cl in cells:
        gid = cl.get("gid", cl["row"])
        if gid not in gmap:
            gmap[gid] = []
            order.append(gid)
        gmap[gid].append(cl)

    grid_cells = {}
    for _ri, _gid in enumerate(order):
        for cl in gmap[_gid]:
            c = int(cl["col"])
            if 0 <= c < len(widths):
                grid_cells[(_ri, c)] = cl

    order.sort(key=lambda gid: -max(
        ((c.get("y1") if c.get("y1") is not None else c.get("y0", 0.0))
         for c in gmap[gid]), default=0.0))

    gline = p.get("rules") or []
    hrules = p.get("hrules") or []
    vmode = {}
    vgroup = {}

    def _covered(y, c0, c1):
        if not hrules:
            return True
        segs = sorted((h["x0"], h["x1"]) for h in hrules
                      if h.get("x0") is not None and
                      abs(_num(h.get("y")) - y) <= 1.5)
        if not segs:
            return False
        merged = []
        for a, b in segs:
            if merged and a <= merged[-1][1] + 2.0:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        tol = min(15.0, (c1 - c0) * 0.25)
        return any(a <= c0 + tol and b >= c1 - tol for a, b in merged)

    if len(order) >= 2 and len(gline) >= len(order):
        for ci in range(len(widths)):
            r = 0
            while r < len(order):
                start = r
                end = r
                while end + 1 < len(order):
                    y = _num(gline[order[end + 1]])
                    if _covered(y, bounds[ci], bounds[ci + 1]):
                        break
                    end += 1
                if end > start:
                    filled = sum(1 for k in range(start + 1, end + 1)
                                 if (k, ci) in grid_cells)
                    if filled < (end - start):
                        for k in range(start, end + 1):
                            vmode[(k, ci)] = ("restart" if k == start
                                              else "cont")
                        vgroup[(start, ci)] = list(range(start, end + 1))
                r = end + 1

    trs = []
    for ridx, gid in enumerate(order):
        by_col = {}
        for cl in sorted(gmap[gid], key=lambda c: c["col"]):
            by_col.setdefault(int(cl["col"]), cl)

        tcs = []
        ci = 0
        while ci < len(widths):
            vm = vmode.get((ridx, ci))
            if vm == "cont":
                tcs.append('<w:tc><w:tcPr><w:tcW w:w="%d" w:type="dxa"/>'
                           '<w:vMerge/></w:tcPr><w:p/></w:tc>'
                           % round(widths[ci] * TW))
                ci += 1
                continue

            cl = by_col.get(ci)
            if cl is None:
                tcs.append('<w:tc><w:tcPr><w:tcW w:w="%d" w:type="dxa"/>'
                           '</w:tcPr>%s</w:tc>'
                           % (round(widths[ci] * TW), _para_plain("", 9)))
                ci += 1
                continue

            span = 1
            while (ci + span < len(widths) and
                   cl["x1"] > cols[ci + span] + 3.0 and
                   (ci + span) not in by_col):
                span += 1

            src = cl
            if vm == "restart" and span == 1:
                for k in vgroup.get((ridx, ci)) or ():
                    cc = grid_cells.get((k, ci))
                    if cc and cc.get("text_rows"):
                        src = cc
                        break

            w = sum(widths[ci:ci + span])
            inner = _cell_lines(src, ch, font_of, style)
            size = cl.get("size") or 10.0
            if not inner:
                pxml = _para_plain("", min(size, 11.0),
                                   {"line": max(size * 1.2, 12.0) * TW})
            else:
                paras = []
                for runs in inner:
                    this = max((r["size"] for r in runs), default=size)
                    paras.append(_para_xml(runs, {
                        "line": max(this * 1.2, 11.0) * TW,
                    }))
                pxml = "".join(paras)
            shd = _cell_shade(src, p.get("fills"), bounds[ci], bounds[ci + span])
            tcs.append(
                '<w:tc><w:tcPr><w:tcW w:w="%d" w:type="dxa"/>%s%s%s'
                '<w:vAlign w:val="center"/></w:tcPr>%s</w:tc>'
                % (round(w * TW),
                   '<w:gridSpan w:val="%d"/>' % span if span > 1 else "",
                   '<w:vMerge w:val="restart"/>' if vm == "restart" else "",
                   '<w:shd w:val="clear" w:color="auto" w:fill="%s"/>' % shd
                   if shd else "",
                   pxml))
            ci += span
        hdr = "<w:tblHeader/>" if not trs else ""
        trs.append("<w:tr><w:trPr><w:cantSplit/>%s</w:trPr>%s</w:tr>"
                   % (hdr, "".join(tcs)))

    if not trs:
        return None

    grid = "".join('<w:gridCol w:w="%d"/>' % round(w * TW) for w in widths)
    borders = ("<w:tblBorders>"
               '<w:top w:val="single" w:sz="4" w:space="0" w:color="808080"/>'
               '<w:left w:val="single" w:sz="4" w:space="0" w:color="808080"/>'
               '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="808080"/>'
               '<w:right w:val="single" w:sz="4" w:space="0" w:color="808080"/>'
               '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="808080"/>'
               '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="808080"/>'
               "</w:tblBorders>")
    ind = max(0.0, (bx0 if bx0 is not None else cols[0]) - geo["left"])
    return (
        '<w:tbl><w:tblPr><w:tblW w:w="%d" w:type="dxa"/>'
        '<w:jc w:val="left"/>'
        '%s%s<w:tblLayout w:type="fixed"/>'
        '<w:tblCellMar><w:top w:w="28" w:type="dxa"/>'
        '<w:left w:w="57" w:type="dxa"/><w:bottom w:w="28" w:type="dxa"/>'
        '<w:right w:w="57" w:type="dxa"/></w:tblCellMar>'
        '</w:tblPr><w:tblGrid>%s</w:tblGrid>%s</w:tbl>'
        % (round(total * TW),
           '<w:tblInd w:w="%d" w:type="dxa"/>' % round(ind * TW) if ind > 1 else "",
           borders, grid, "".join(trs))
    )

_OPERAND_WORDS = {b"true", b"false", b"null", b"R"}

def style_map(content):
    toks = tokenize(content or b"")
    out = {}
    stack = []
    tr, lw = 0, 1.0
    op = 0
    i, n = 0, len(toks)
    while i < n:
        t = toks[i]
        if t == b"[":
            _arr, i = _read_array(toks, i)
            continue
        if t == b"<<":
            _d, i = _read_dict(toks, i)
            continue
        if t.startswith(b"/") or t.startswith(b"(") or t.startswith(b"<") \
                or t in _OPERAND_WORDS:
            i += 1
            continue
        try:
            float(t)
            i += 1
            continue
        except ValueError:
            pass
        if t == b"q":
            stack.append((tr, lw))
        elif t == b"Q":
            if stack:
                tr, lw = stack.pop()
        elif t == b"Tr":
            v = None
            for k in range(i - 1, max(-1, i - 4), -1):
                try:
                    v = int(float(toks[k]))
                    break
                except ValueError:
                    continue
            if v is not None:
                tr = v
        elif t == b"w":
            v = None
            for k in range(i - 1, max(-1, i - 4), -1):
                try:
                    v = float(toks[k])
                    break
                except ValueError:
                    continue
            if v is not None:
                lw = v
        out[op] = (tr, lw)
        op += 1
        i += 1
    return out

def _glyph_bold(g, style):
    if not style or getattr(g, "tag", None) is not None:
        return False
    tr, lw = style.get(g.op_index, (0, 0.0))
    return tr == 2 and lw >= 0.25

def _inline_drawing(cx, cy, rid, seq, name):
    return (
        '<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
        '<wp:extent cx="%d" cy="%d"/><wp:docPr id="%d" name="Picture %d"/>'
        '<a:graphic><a:graphicData '
        'uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:pic><pic:nvPicPr><pic:cNvPr id="%d" name="%s"/>'
        '<pic:cNvPicPr/></pic:nvPicPr>'
        '<pic:blipFill><a:blip r:embed="%s"/><a:stretch><a:fillRect/>'
        '</a:stretch></pic:blipFill>'
        '<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="%d" cy="%d"/>'
        '</a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        '</pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline>'
        '</w:drawing></w:r>'
        % (cx, cy, seq, seq, seq, name, rid, cx, cy))

def _header_xml(runs, images=None):
    parts = []
    for rid, cx, cy, name, seq in (images or []):
        parts.append(_inline_drawing(cx, cy, rid, seq, name))
    parts.extend(_run_xml(r) for r in (runs or []))
    body = "".join(parts) or "<w:r><w:t></w:t></w:r>"
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<w:p>%s</w:p></w:hdr>' % body)

def fill_rects(content):
    toks = tokenize(content or b"")
    out = []
    stack = []
    ctm = IDENTITY
    col = (0.0, 0.0, 0.0)
    nums = []
    pending = None
    i, n = 0, len(toks)

    def take_rect(rect):
        x, y, w, h = rect
        if w <= 0.0 or h <= 0.0:
            return
        pts = [mat_apply(ctm, px, py) for px, py in
               ((x, y), (x + w, y), (x, y + h), (x + w, y + h))]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        out.append((min(xs), min(ys), max(xs), max(ys), col))

    while i < n:
        t = toks[i]
        if t == b"[":
            _a, i = _read_array(toks, i)
            continue
        if t == b"<<":
            _d, i = _read_dict(toks, i)
            continue
        if t == b"q":
            stack.append((ctm, col))
            nums = []
        elif t == b"Q":
            if stack:
                ctm, col = stack.pop()
            nums = []
        elif t == b"cm":
            if len(nums) >= 6:
                ctm = mat_mul(tuple(nums[-6:]), ctm)
            nums = []
        elif t == b"g":
            if nums:
                col = (nums[-1],) * 3
            nums = []
        elif t == b"rg":
            if len(nums) >= 3:
                col = tuple(nums[-3:])
            nums = []
        elif t == b"k":
            if len(nums) >= 4:
                c_, m_, y_, k_ = nums[-4:]
                col = ((1 - c_) * (1 - k_), (1 - m_) * (1 - k_),
                       (1 - y_) * (1 - k_))
            nums = []
        elif t == b"re":
            if len(nums) >= 4:
                pending = tuple(nums[-4:])
            nums = []
        elif t in (b"f", b"F", b"f*"):
            if pending:
                take_rect(pending)
            pending = None
            nums = []
        elif t in (b"S", b"s", b"B", b"B*", b"b", b"b*", b"n"):
            pending = None
            nums = []
        else:
            try:
                nums.append(float(t))
            except ValueError:
                nums = []
        i += 1

    return out

def _bbox_of_ctm(ctm):
    xs, ys = [], []
    for u, v in ((0, 0), (1, 0), (0, 1), (1, 1)):
        x, y = mat_apply(ctm, u, v)
        xs.append(x)
        ys.append(y)
    return min(xs), min(ys), max(xs), max(ys)

def collect_images(doc, content, resources, depth=0, _out=None):
    out = _out if _out is not None else []
    if depth > 8 or not content:
        return out
    toks = tokenize(content)
    stack = []
    ctm = IDENTITY
    saved = []
    i, n = 0, len(toks)
    while i < n:
        t = toks[i]
        if t == b"[":
            arr, i = _read_array(toks, i)
            stack.append(arr)
            continue
        if t == b"<<":
            d, i = _read_dict(toks, i)
            stack.append(d)
            continue
        if t.startswith(b"/"):
            stack.append(Name(t[1:].decode("latin-1")))
            i += 1
            continue
        if not t.startswith(b"(") and not t.startswith(b"<"):
            try:
                stack.append(float(t))
                i += 1
                continue
            except ValueError:
                pass
        if t == b"q":
            saved.append(ctm)
            stack = []
        elif t == b"Q":
            if saved:
                ctm = saved.pop()
            stack = []
        elif t == b"cm":
            vals = [v for v in stack if isinstance(v, float)][-6:]
            if len(vals) == 6:
                ctm = mat_mul(tuple(vals), ctm)
            stack = []
        elif t == b"Do":
            name = next((v for v in reversed(stack) if isinstance(v, Name)), None)
            if name is not None:
                _do_image(doc, resources, name, ctm, out, depth)
            stack = []
        elif t == b"BI":
            j = i + 1
            while j < n and toks[j] != b"EI":
                j += 1
            i = j + 1
            stack = []
            continue
        else:
            stack = []
        i += 1
    return out

def _dict_of(doc, node):
    val = doc.resolve(node)
    if isinstance(val, tuple) and len(val) == 2 and isinstance(val[0], dict):
        return val[0]
    return val if isinstance(val, dict) else None

def _do_image(doc, resources, name, ctm, out, depth):
    xobjs = _dict_of(doc, resources.get("XObject")) if isinstance(resources, dict) else None
    if not isinstance(xobjs, dict):
        return
    node = xobjs.get(str(name))
    ref = node if isinstance(node, Ref) else None
    xo = _dict_of(doc, node)
    if not isinstance(xo, dict):
        return
    sub = xo.get("Subtype")
    sub = str(sub) if isinstance(sub, Name) else ""
    if sub == "Image":
        x0, y0, x1, y1 = _bbox_of_ctm(ctm)
        if x1 - x0 < 1.0 or y1 - y0 < 1.0:
            return
        out.append({"ref": ref, "dict": xo, "x0": x0, "y0": y0,
                    "x1": x1, "y1": y1})
    elif sub == "Form" and ref is not None:
        mat = doc.resolve(xo.get("Matrix")) or IDENTITY
        if not (isinstance(mat, (list, tuple)) and len(mat) == 6):
            mat = IDENTITY
        mat = tuple(_num(v) for v in mat)
        res = _dict_of(doc, xo.get("Resources"))
        if not isinstance(res, dict):
            res = resources
        data = doc.stream_data(ref) or b""
        collect_images(doc, data, res, depth + 1, out)

def png_encode(width, height, rows, ctype, palette=None):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + r for r in rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, ctype, 0, 0, 0)
    out = [b"\x89PNG\r\n\x1a\n", chunk(b"IHDR", ihdr),
           chunk(b"IDAT", zlib.compress(raw, 6))]
    if palette:
        out.append(chunk(b"PLTE", palette))
    out.append(chunk(b"IEND", b""))
    return b"".join(out)

def _cs_components(cs):
    cs = str(cs) if isinstance(cs, Name) else cs
    if isinstance(cs, list) and cs:
        head = str(cs[0]) if isinstance(cs[0], Name) else ""
        if head == "ICCBased":
            n = _num(cs[3] if len(cs) > 3 else 0, 3) if len(cs) > 3 else 3
            return int(n) if n in (1, 3, 4) else 3
        if head == "Indexed":
            return 1
        if head == "CalRGB":
            return 3
    if cs in ("DeviceRGB", "RGB"):
        return 3
    if cs in ("DeviceGray", "G", "CalGray"):
        return 1
    if cs in ("DeviceCMYK", "CMYK"):
        return 4
    return 3

def image_payload(doc, ref, dic):
    if ref is None:
        return None
    data = doc.stream_data(ref)
    if not data or len(data) < 16:
        return None
    filters = dic.get("Filter")
    fnames = []
    if isinstance(filters, Name):
        fnames = [str(filters)]
    elif isinstance(filters, list):
        fnames = [str(x) for x in filters if isinstance(x, Name)]

    if data[:2] == b"\xff\xd8":
        return ("jpg", data)
    if "DCTDecode" in fnames and data[:2] == b"\xff\xd8":
        return ("jpg", data)
    if "JPXDecode" in fnames or "JBIG2Decode" in fnames or "CCITTFaxDecode" in fnames:
        return None

    w = int(_num(dic.get("Width")))
    h = int(_num(dic.get("Height")))
    bpc = int(_num(dic.get("BitsPerComponent"), 8))
    if w <= 0 or h <= 0 or w * h > 40_000_000:
        return None
    comps = _cs_components(doc.resolve(dic.get("ColorSpace")))
    if comps == 4:
        return None

    raw = data
    if "FlateDecode" in fnames or raw[:1] == b"\x78":
        try:
            probe = zlib.decompress(raw)
            if len(probe) >= min(w * h * comps, 8):
                raw = probe
        except zlib.error:
            pass

    if bpc == 8:
        need = w * h * comps
        stride = w * comps
        if len(raw) < need:
            if len(raw) >= (stride + 1) * h:
                try:
                    from pdfimage import _unfilter
                    raw = _unfilter(raw, w, h, comps)
                except Exception:
                    return None
            else:
                return None
        elif len(raw) >= (stride + 1) * h and len(raw) != need:
            try:
                from pdfimage import _unfilter
                raw = _unfilter(raw, w, h, comps)
            except Exception:
                pass
        if len(raw) < need:
            return None
        rows = [raw[y * stride:(y + 1) * stride] for y in range(h)]
        return ("png", png_encode(w, h, rows, 2 if comps == 3 else 0))

    if bpc in (1, 2, 4):
        per = 8 // bpc
        stride = (w * bpc + 7) // 8
        if len(raw) < stride * h:
            return None
        rows = []
        mask = (1 << bpc) - 1
        scale = 255 // mask
        for y in range(h):
            line = raw[y * stride:(y + 1) * stride]
            px = bytearray()
            for x in range(w):
                byte = line[x // per]
                shift = 8 - bpc * (x % per + 1)
                v = (byte >> shift) & mask
                px.append(v * scale)
            rows.append(bytes(px))
        return ("png", png_encode(w, h, rows, 0))

    if bpc == 16:
        stride = w * comps * 2
        if len(raw) < stride * h:
            return None
        rows = [raw[y * stride:(y + 1) * stride][0::2] for y in range(h)]
        return ("png", png_encode(w, h, rows, 2 if comps == 3 else 0))
    return None

def _page_size(doc, pref):
    mb = doc.resolve(doc.inherited(pref, "MediaBox"))
    if isinstance(mb, (list, tuple)) and len(mb) == 4:
        x0, y0, x1, y1 = (_num(doc.resolve(v)) for v in mb)
    else:
        x0, y0, x1, y1 = 0.0, 0.0, 595.276, 841.89
    w, h = abs(x1 - x0), abs(y1 - y0)
    if not (math.isfinite(w) and math.isfinite(h)) or w < 72 or h < 72:
        w, h = 595.276, 841.89
    if not (math.isfinite(x0) and math.isfinite(y0)):
        x0, y0 = 0.0, 0.0
    rot = int(_num(doc.resolve(doc.inherited(pref, "Rotate"))))
    rot = rot % 360
    if rot in (90, 270):
        w, h = h, w
    return w, h, rot, (x0, y0)

def _text_of_pdf(doc, v):
    v = doc.resolve(v)
    if isinstance(v, str):
        return v
    if not isinstance(v, (bytes, bytearray)):
        return ""
    raw = bytes(v)
    try:
        from pdfcrypt import string_bytes
        raw = string_bytes(raw)
    except Exception:
        pass
    if raw[:2] == b"\xfe\xff":
        return raw[2:].decode("utf-16-be", "replace")
    if raw[:2] == b"\xff\xfe":
        return raw[2:].decode("utf-16-le", "replace")
    return raw.decode("latin-1", "replace")

def collect_links(doc, pref):
    annots = doc.resolve(doc.inherited(pref, "Annots"))
    if not isinstance(annots, list):
        return []
    out = []
    for node in annots:
        an = doc.resolve(node)
        if not isinstance(an, dict):
            continue
        sub = an.get("Subtype")
        if str(sub) != "Link":
            continue
        rect = doc.resolve(an.get("Rect"))
        if not isinstance(rect, (list, tuple)) or len(rect) != 4:
            continue
        xs = [_num(doc.resolve(rect[0])), _num(doc.resolve(rect[2]))]
        ys = [_num(doc.resolve(rect[1])), _num(doc.resolve(rect[3]))]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        if x1 - x0 < 1.0 or y1 - y0 < 1.0:
            continue
        act = doc.resolve(an.get("A"))
        uri = ""
        if isinstance(act, dict) and str(act.get("S")) == "URI":
            uri = _text_of_pdf(doc, act.get("URI")).strip()
        if not uri:
            continue
        out.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "uri": uri})
    return out

def _field_value_text(doc, field, ft):
    val = doc.resolve(field.get("V"))
    if val is None:
        return ""
    vtext = _text_of_pdf(doc, val)
    if ft != "Ch":
        return vtext

    opts = doc.resolve(field.get("Opt"))
    items = []
    if isinstance(opts, (list, tuple)):
        for it in opts:
            it = doc.resolve(it)
            if isinstance(it, (list, tuple)) and len(it) >= 2:
                items.append((_text_of_pdf(doc, it[0]),
                              _text_of_pdf(doc, it[1])))
            else:
                s = _text_of_pdf(doc, it)
                items.append((s, s))
    if not items:
        return vtext

    idx = doc.resolve(field.get("I"))
    if isinstance(idx, (int, float)):
        k = int(idx)
        if 0 <= k < len(items):
            return items[k][1]
    if isinstance(idx, (list, tuple)) and idx:
        try:
            k = int(_num(doc.resolve(idx[0])))
            if 0 <= k < len(items):
                return items[k][1]
        except (TypeError, ValueError):
            pass
    for exp, disp in items:
        if exp == vtext:
            return disp
    return vtext

def _field_font_size(doc, wd, rect_h):
    da = _text_of_pdf(doc, wd.get("DA"))
    m = re.search(r"([\d.]+)\s+Tf", da or "")
    if m:
        try:
            v = float(m.group(1))
            if 3.0 <= v <= 72.0:
                return v
        except ValueError:
            pass
    return max(6.0, min(18.0, rect_h * 0.6))

def collect_form_values(doc, pref):
    page = doc.resolve(pref)
    if not isinstance(page, dict):
        return []
    annots = doc.resolve(page.get("Annots"))
    if not isinstance(annots, list):
        return []

    out = []
    for node in annots:
        wd = doc.resolve(node)
        if not isinstance(wd, dict):
            continue
        if str(wd.get("Subtype")) != "Widget":
            continue

        ft = ""
        field = wd
        for cand in (wd, doc.resolve(wd.get("Parent"))):
            if not isinstance(cand, dict):
                continue
            t = cand.get("FT")
            if t is not None and not ft:
                ft = str(t).lstrip("/")
                field = cand

        if ft not in ("Tx", "Ch"):
            continue
        holder = field
        if holder.get("V") is None:
            holder = wd
        text = _field_value_text(doc, holder, ft)
        text = (text or "").strip()
        if not text:
            continue

        rect = doc.resolve(wd.get("Rect"))
        if not isinstance(rect, (list, tuple)) or len(rect) != 4:
            continue
        xs = [_num(doc.resolve(rect[0])), _num(doc.resolve(rect[2]))]
        ys = [_num(doc.resolve(rect[1])), _num(doc.resolve(rect[3]))]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        if x1 - x0 < 2.0 or y1 - y0 < 2.0:
            continue

        out.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "text": text,
                    "size": _field_font_size(doc, wd, y1 - y0)})
    return out

def _raw_size(doc, pref):
    mb = doc.resolve(doc.inherited(pref, "MediaBox"))
    if isinstance(mb, (list, tuple)) and len(mb) == 4:
        x0, y0, x1, y1 = (_num(doc.resolve(v)) for v in mb)
    else:
        x0, y0, x1, y1 = 0.0, 0.0, 595.276, 841.89
    return abs(x1 - x0), abs(y1 - y0), x0, y0

def _rotate_rect(x0, y0, x1, y1, rot, w, h):
    if rot == 90:
        nx0, ny0, nx1, ny1 = y0, w - x1, y1, w - x0
    elif rot == 180:
        nx0, ny0, nx1, ny1 = w - x1, h - y1, w - x0, h - y0
    elif rot == 270:
        nx0, ny0, nx1, ny1 = h - y1, x0, h - y0, x1
    else:
        return x0, y0, x1, y1
    return min(nx0, nx1), min(ny0, ny1), max(nx0, nx1), max(ny0, ny1)

def page_model(doc, pref, page_no=1):
    content = read_page_content(doc, pref)
    resources = doc.resolve(doc.inherited(pref, "Resources"))
    ip = ContentStreamInterpreter(doc, resources)
    ip.run(content)
    w, h, rot, origin = _page_size(doc, pref)
    images = collect_images(doc, content,
                            resources if isinstance(resources, dict) else {})
    links = collect_links(doc, pref)
    ip.form_values = collect_form_values(doc, pref)
    ip.page_tags = pdfstruct.page_tags(doc, pref)

    rotated = rot in (90, 180, 270)
    if rotated:
        rw, rh, ox, oy = _raw_size(doc, pref)
        if ox or oy:
            for g in ip.glyphs:
                g.x0 -= ox
                g.x1 -= ox
                g.y0 -= oy
                g.y1 -= oy
            for im in images:
                im["x0"] -= ox
                im["x1"] -= ox
                im["y0"] -= oy
                im["y1"] -= oy
            for ln in links:
                ln["x0"] -= ox
                ln["x1"] -= ox
                ln["y0"] -= oy
                ln["y1"] -= oy
            for fv in ip.form_values:
                fv["x0"] -= ox
                fv["x1"] -= ox
                fv["y0"] -= oy
                fv["y1"] -= oy
        for g in ip.glyphs:
            g.x0, g.y0, g.x1, g.y1 = _rotate_rect(
                g.x0, g.y0, g.x1, g.y1, rot, rw, rh)
        for im in images:
            im["x0"], im["y0"], im["x1"], im["y1"] = _rotate_rect(
                im["x0"], im["y0"], im["x1"], im["y1"], rot, rw, rh)
        for ln in links:
            ln["x0"], ln["y0"], ln["x1"], ln["y1"] = _rotate_rect(
                ln["x0"], ln["y0"], ln["x1"], ln["y1"], rot, rw, rh)
        for fv in ip.form_values:
            fv["x0"], fv["y0"], fv["x1"], fv["y1"] = _rotate_rect(
                fv["x0"], fv["y0"], fv["x1"], fv["y1"], rot, rw, rh)

    if links:
        for g in ip.glyphs:
            cx = (g.x0 + g.x1) / 2
            cy = (g.y0 + g.y1) / 2
            for ln in links:
                if (ln["x0"] - 0.5 <= cx <= ln["x1"] + 0.5 and
                        ln["y0"] - 0.5 <= cy <= ln["y1"] + 0.5):
                    g.link = ln["uri"]
                    break

    if rotated:
        tables = []
        rows, paras = _text_model(ip.glyphs, h, [])
    else:
        trs = _table_rules(content)
        rules = [m["y"] for m in trs]
        tables, rest = _table_regions(ip.glyphs, trs)
        rows, paras = _text_model(rest, h, rules)
        if tables:
            _fills = fill_rects(content)
            for _t in tables:
                _x0 = _t.get("bx0")
                _x1 = _t.get("bx1")
                if _x0 is None or _x1 is None:
                    _t["fills"] = []
                    continue
                _t["fills"] = [f for f in _fills
                               if f[0] >= _x0 - 2.0 and f[2] <= _x1 + 2.0
                               and f[3] >= _t["bottom"] - 2.0
                               and f[1] <= _t["top"] + 2.0]

    return rows, paras, images, (w, h, rot, origin), ip, content, tables

def _text_model(glyphs, page_h, rules):
    from pdfpara import build_rows

    if not glyphs:
        return [], []

    head_line = page_h * 0.92
    foot_line = page_h * 0.08
    head = [g for g in glyphs if g.y0 >= head_line]
    foot = [g for g in glyphs if g.y0 <= foot_line]
    body = [g for g in glyphs if foot_line < g.y0 < head_line]

    paras = []
    for band, col in ((head, -1), (foot, 1000)):
        for r in build_rows(band):
            paras.append({
                "rows": [r], "left": r["x0"], "right": r["x1"],
                "size": r["size"], "fonts": list(r["fonts"]),
                "top": r["y"], "bottom": r["y"],
                "gap": max(r["size"] * 1.2, 1.0),
                "cols": r.get("cols", 1), "table_like": False, "col": col,
            })

    rows = []
    if body:
        bands = _bands_by_starts(body)
        rows, bp = build_page_model(body, rules=rules, bands=bands)
        paras.extend(bp)
    return rows, paras

def _bands_by_starts(glyphs, gap_min=12.0, tol=30.0, min_rows=3):
    from pdfpara import build_rows

    rows = build_rows(glyphs)
    if not rows:
        return [list(glyphs)]

    starts = []
    for r in rows:
        limit = max(r["size"] * 2.0, gap_min)
        prev = r["g"][0]
        starts.append(round(prev.x0, 1))
        for g in r["g"][1:]:
            if g.x0 - prev.x1 > limit:
                starts.append(round(g.x0, 1))
            prev = g

    buckets = []
    for x in sorted(starts):
        if buckets and x - buckets[-1][0] <= tol:
            buckets[-1][1] += 1
        else:
            buckets.append([x, 1])
    cols = [b[0] for b in buckets if b[1] >= min_rows]
    if len(cols) < 2:
        return [list(glyphs)]

    bands = [[] for _ in cols]
    for g in glyphs:
        idx = 0
        for i, c in enumerate(cols):
            if g.x0 >= c - 1.0:
                idx = i
        bands[idx].append(g)
    return bands

def _table_regions(glyphs, trs, max_gap=60.0):
    from pdfpara import build_rows, row_columns

    if len(trs) < 2 or not glyphs:
        return [], list(glyphs)

    ys = sorted({round(m.get("y", 0), 1) for m in trs}, reverse=True)
    groups = []
    cur = [ys[0]]
    for y in ys[1:]:
        if cur[-1] - y <= max_gap:
            cur.append(y)
        else:
            groups.append(cur)
            cur = [y]
    groups.append(cur)

    tables, rest = [], list(glyphs)
    for g in groups:
        if len(g) < 2:
            continue
        top, bot = g[0], g[-1]
        sub = [x for x in rest if bot - 8 <= x.y0 <= top + 2]
        if len(sub) < 4:
            continue
        rr = build_rows(sub)
        if len(rr) < 2:
            continue
        if max(row_columns(r)[0] for r in rr) < 2:
            continue
        members = [m for m in trs if round(m.get("y", 0), 1) in set(g)]
        bx0 = min((m.get("x0") or 0.0) for m in members) or None
        bx1 = max((m.get("x1") or 0.0) for m in members) or None
        tables.append({
            "rows": rr, "rules": g, "col": 0, "table_like": True,
            "bx0": bx0, "bx1": bx1,
            "hrules": [{"y": m.get("y"), "x0": m.get("x0"),
                        "x1": m.get("x1")} for m in members],
            "right": max(x.x1 for x in sub),
            "size": statistics.median(r["size"] for r in rr),
            "top": top, "bottom": bot,
            "left": min(x.x0 for x in sub),
        })
        rest = [x for x in rest if not (bot - 8 <= x.y0 <= top + 2)]
    return tables, rest

def _table_rules(content):
    try:
        from pdfreflow import table_rules
        return table_rules(content)
    except Exception:
        return []

def _blocks_of(paras, images, ip, bands, tables=None, content=b""):
    from pdfreflow import char_of
    ch = char_of(ip)

    def font_of(alias):
        fi = ip.fonts.get(alias)
        return getattr(fi, "base_font", "") if fi else ""

    style = style_map(content) if content else {}

    def col_of_x(x):
        for i, b in enumerate(bands):
            if b and min(g.x0 for g in b) - 2 <= x <= max(g.x1 for g in b) + 2:
                return i
        return None

    blocks = []
    for p in paras:
        item = {"kind": "p", "p": p, "col": int(p.get("col", 0)),
                "top": p["top"], "bottom": p["bottom"], "ch": ch,
                "font_of": font_of, "style": style}
        if p.get("table_like"):
            cs, cols = table_cells(p)
            if len(cs) >= 2 and len(cols) >= 2 and \
                    len({c.get("gid", c["row"]) for c in cs}) >= 2:
                item["kind"] = "tbl"
                item["cells"] = cs
                item["cols"] = cols
        blocks.append(item)

    for t in tables or []:
        cs, cols = table_cells(t)
        if len(cs) < 2 or len(cols) < 2:
            continue
        blocks.append({"kind": "tbl", "p": t, "cells": cs, "cols": cols,
                       "col": 0, "top": t["top"], "bottom": t["bottom"],
                       "ch": ch, "font_of": font_of, "style": style})

    for im in images:
        cx = (im["x0"] + im["x1"]) / 2
        col = col_of_x(cx)
        if col is None:
            col = 0 if not bands else min(
                range(len(bands)),
                key=lambda i: abs((min((g.x0 for g in bands[i]), default=cx)) - cx))
        blocks.append({"kind": "img", "im": im, "col": col,
                       "top": im["y1"], "bottom": im["y0"]})

    for fv in getattr(ip, "form_values", ()):
        cx = (fv["x0"] + fv["x1"]) / 2
        col = col_of_x(cx)
        blocks.append({"kind": "field", "text": fv["text"],
                       "size": fv["size"], "left": fv["x0"],
                       "right": fv["x1"], "top": fv["y1"],
                       "bottom": fv["y0"],
                       "col": 0 if col is None else col})

    blocks.sort(key=lambda b: (b["col"], -b["top"], b.get("left", 0)))
    return blocks

def _merge_indented_heads(paras, left):
    out = []
    for p in paras:
        if out and len(out[-1]["rows"]) == 1:
            prev = out[-1]
            head = prev["rows"][0]
            nxt = p["rows"][0] if p.get("rows") else None
            if (nxt is not None and head["x0"] - left > 3 and
                    nxt["x0"] - left <= 3 and
                    abs(p.get("size", 0) - prev.get("size", 0)) <= 0.6 and
                    head["y"] - nxt["y"] <= max(prev.get("size", 10), 10) * 2.2):
                prev["rows"].extend(p["rows"])
                prev["left"] = min(prev["left"], p["left"])
                prev["right"] = max(prev["right"], p["right"])
                prev["top"] = max(prev["top"], p["top"])
                prev["bottom"] = min(prev["bottom"], p["bottom"])
                continue
        out.append(p)
    return out

def _merge_column_spill(paras):
    groups, order, drop = {}, [], set()
    for p in paras:
        c = p.get("col", 0)
        if c not in groups:
            groups[c] = []
            order.append(c)
        groups[c].append(p)
    order.sort()

    for k in range(1, len(order)):
        pc, cc = order[k - 1], order[k]
        if pc < 0 or cc > 500:
            continue
        pl, cl = groups.get(pc), groups.get(cc)
        if not pl or not cl:
            continue
        tail, head = pl[-1], cl[0]
        if len(head["rows"]) != 1:
            continue
        r = head["rows"][0]
        lefts = [q["left"] for q in cl]
        col_left = max(set(lefts), key=lefts.count)
        if abs(r["x0"] - col_left) > 4:
            continue
        right = max(q["right"] for q in pl)
        last = tail["rows"][-1]
        if last["x1"] < right - max(last.get("size", 8), 8) * 2:
            continue
        width = max(q["right"] for q in cl) - col_left
        if width <= 0 or (r["x1"] - r["x0"]) > width * 0.7:
            continue
        tail["rows"].extend(head["rows"])
        tail["bottom"] = min(tail["bottom"], head["bottom"])
        drop.add(id(head))
        cl.pop(0)
    if drop:
        paras = [p for p in paras if id(p) not in drop]
    return paras

def _scale_geo(geo, pw, ph):
    kx = pw / max(1.0, geo["pw"])
    ky = ph / max(1.0, geo["ph"])
    g = dict(geo)
    g["pw"], g["ph"], g["w"] = pw, ph, pw
    g["left"] = geo["left"] * kx
    g["right"] = geo["right"] * kx
    g["top"] = geo["top"] * ky
    g["bottom"] = geo["bottom"] * ky
    return g

def _scale_content(ip, images, tables, k):
    for g in ip.glyphs:
        g.x0 *= k
        g.x1 *= k
        g.y0 *= k
        g.y1 *= k
        g.font_size *= k
    for im in images:
        for key in ("x0", "x1", "y0", "y1"):
            im[key] = im[key] * k
    for fv in getattr(ip, "form_values", ()):
        for key in ("x0", "x1", "y0", "y1"):
            fv[key] = fv[key] * k
        fv["size"] = fv.get("size", 10.0) * k
    for t in tables:
        for key in ("top", "bottom", "left", "right", "bx0", "bx1", "size"):
            if t.get(key) is not None:
                t[key] = t[key] * k
        t["rules"] = [y * k for y in (t.get("rules") or [])]
        for h in t.get("hrules") or []:
            for key in ("y", "x0", "x1"):
                if h.get(key) is not None:
                    h[key] = h[key] * k
        for r in t.get("rows") or []:
            for key in ("x0", "x1", "y", "size"):
                if r.get(key) is not None:
                    r[key] = r[key] * k
        t["fills"] = [(f[0] * k, f[1] * k, f[2] * k, f[3] * k) + tuple(f[4:])
                      for f in (t.get("fills") or [])]

WORD_MAX_PT = 1584.0

def _clamp_geo(geo, pw, ph):
    k = 1.0
    if pw > WORD_MAX_PT or ph > WORD_MAX_PT:
        k = min(WORD_MAX_PT / pw, WORD_MAX_PT / ph)
        pw, ph = pw * k, ph * k

    g = dict(geo)
    g["pw"], g["ph"], g["w"] = pw, ph, pw
    if k < 1.0:
        for key in ("left", "right", "top", "bottom"):
            g[key] = geo[key] * k

    lr = g["left"] + g["right"]
    if lr >= pw * 0.95 and lr > 0:
        f = pw * 0.85 / lr
        g["left"] *= f
        g["right"] *= f
    tb = g["top"] + g["bottom"]
    if tb >= ph * 0.95 and tb > 0:
        f = ph * 0.85 / tb
        g["top"] *= f
        g["bottom"] *= f
    return g, k

def page_xml(doc, pref, geo, ctx, page_no):
    rows, paras, images, (pw, ph, rot, origin), ip, content, tables = page_model(doc, pref)

    if (round(pw), round(ph)) != (round(geo["pw"]), round(geo["ph"])):
        geo = _scale_geo(geo, pw, ph)

    geo, _k = _clamp_geo(geo, pw, ph)
    if _k < 1.0:
        _scale_content(ip, images, tables, _k)
        pw, ph = geo["pw"], geo["ph"]

    from pdfreflow import char_of
    _ch = char_of(ip)
    ctx["undecodable"] = ctx.get("undecodable", 0) + sum(
        1 for g in ip.glyphs if not _ch(g))

    paras = _merge_column_spill(_merge_indented_heads(paras, geo["left"]))
    bands = split_columns(ip.glyphs) if ip.glyphs else []
    blocks = _blocks_of(paras, images, ip, bands, tables, content)

    if not ctx.get("footer_sample"):
        sample = _pageno_sample(blocks, geo)
        if sample:
            ctx["footer_sample"] = sample
    hdr = ctx.get("headers") or {}
    hdr_texts = hdr.get("texts") or set()
    hdr_imgs = hdr.get("images") or []
    if hdr_texts:
        top_limit = geo["ph"] * 0.92
        kept = []
        for b in blocks:
            if b["kind"] == "p" and b["p"]["top"] >= top_limit:
                txt = "".join(r.get("text", "") for r in
                              _join_lines(b["p"], b["ch"],
                                          geo["w"] - geo["right"],
                                          b.get("font_of"), b.get("style"))).strip()
                if txt in hdr_texts:
                    ctx["header_dropped"] += 1
                    continue
            kept.append(b)
        blocks = kept

    if ctx.get("footer_sample"):
        kept = []
        for b in blocks:
            if b["kind"] == "p" and b["p"]["top"] <= geo["bottom"] + 40:
                txt = "".join(r.get("text", "") for r in
                              _join_lines(b["p"], b["ch"], geo["w"] - geo["right"],
                                          b.get("font_of")))
                if _PAGENO.match(txt):
                    ctx["footer_dropped"] += 1
                    continue
            kept.append(b)
        blocks = kept

    col_right = {}
    col_lefts = {}
    for p in paras:
        c = int(p.get("col", 0))
        col_right[c] = max(col_right.get(c, 0.0), p["right"])
        col_lefts.setdefault(c, []).append(round(p["left"], 1))
    col_left = {}
    for c, vs in col_lefts.items():
        col_left[c] = max(set(vs), key=vs.count)

    _single_col = len({int(p.get("col", 0)) for p in paras}) <= 1
    _body_right = geo["w"] - geo["right"]

    out = []
    hits = ctx.get("outline_hits") or []
    used_hits = set()
    _sizes = [q.get("size") or 10.0 for q in paras]
    _base_size = statistics.median(_sizes) if _sizes else 0.0
    _big_para = (max(paras, key=lambda q: (q.get("size") or 0.0, q["top"]))
                 if paras else None)
    prev_bottom = None
    last_kind = ""
    for b in blocks:
        if b["kind"] == "p":
            p = b["p"]
            _cright = _body_right if _single_col else \
                col_right.get(int(p.get("col", 0)), _body_right)
            runs = _join_lines(p, b["ch"], _cright,
                               b.get("font_of"), b.get("style"))
            if not runs:
                continue
            if not "".join(r.get("text") or "" for r in runs).strip():
                continue
            ind_l, first, align = _para_geom(
                p, geo, _cright, col_left.get(int(p.get("col", 0))))
            size = p.get("size") or 10.0
            gap = p.get("gap") or size * 1.2
            before = 0
            if prev_bottom is not None:
                raw = p["top"] - prev_bottom
                before = max(0.0, min(48.0, raw - gap))
            pf = {
                "before": before * TW,
                "line": max(gap, size * 1.06) * TW,
                "ind_left": ind_l * TW,
                "first_line": first * TW,
                "align": align,
            }
            if last_kind == "tbl":
                pf["before"] = max(pf.get("before", 0), 6 * TW)
            _tag = _para_tag(p, getattr(ip, "page_tags", None))
            _lv = pdfstruct.heading_level(_tag)
            if not _lv:
                _lv = _outline_level(
                    p, hits, used_hits, _base_size, p is _big_para,
                    "".join(r.get("text") or "" for r in runs))
                if _lv:
                    ctx["headings_outline"] = ctx.get("headings_outline", 0) + 1
            if _lv:
                pf["style"] = "Heading%d" % _lv
                pf["outline"] = _lv - 1
                ctx["headings"] = ctx.get("headings", 0) + 1
            out.append(_para_xml(runs, pf, ctx))
            ctx["paras"] += 1
            ctx["chars"] += sum(len(r.get("text") or "") for r in runs)
            prev_bottom = p["bottom"]
            last_kind = "p"

        elif b["kind"] == "tbl":
            xml = _table_xml(b["p"], b["cells"], b["cols"], b["ch"], geo,
                             (geo["w"] - geo["left"] - geo["right"]),
                             b.get("font_of"), b.get("style"))
            if not xml:
                continue
            if prev_bottom is not None:
                gap = max(0.0, min(30.0, b["top"] - prev_bottom - 4))
                if gap > 2:
                    out.append(_para_plain("", 2, {"line": gap * TW}))
            out.append(xml)
            ctx["tables"] += 1
            out.append(_para_plain("", 2, {"line": 2 * TW}))
            prev_bottom = b["bottom"] - 4
            last_kind = "tbl"

        elif b["kind"] == "img":
            if not ctx.get("want_images", True):
                continue
            im = b["im"]
            payload = image_payload(doc, im["ref"], im["dict"])
            if not payload:
                ctx["skipped_images"] += 1
                continue
            ext, data = payload
            ctx["img_seq"] += 1
            name = "image%d.%s" % (ctx["img_seq"], ext)
            rid = "rIdImg%d" % ctx["img_seq"]
            ctx["media"].append((name, data, rid))

            w = im["x1"] - im["x0"]
            h = im["y1"] - im["y0"]
            if w < 2.0 and h < 2.0:
                continue
            if hdr_imgs and any(abs(im["x0"] - x["x0"]) < 0.5 and
                                abs(im["y0"] - x["y0"]) < 0.5
                                for x in hdr_imgs):
                continue
            max_w = geo["w"] - geo["left"] - geo["right"]
            if w > max_w:
                h *= max_w / w
                w = max_w
            cx, cy = round(w * EMU), round(h * EMU)
            before = 0
            if prev_bottom is not None:
                before = max(0.0, min(60.0, b["top"] - prev_bottom))
            pf = {"before": before * TW, "line": max(h, 6) * TW + 6 * TW,
                  "align": "center"}
            pf["line"] = 0
            drawing = _inline_drawing(cx, cy, rid, ctx["img_seq"], name)
            out.append("<w:p>%s%s</w:p>" % (
                "<w:pPr>%s</w:pPr>" % "".join(
                    x for x in (
                        '<w:spacing w:before="%d" w:after="0"/>'
                        % int(before * TW) if before else "",
                        '<w:jc w:val="center"/>',
                    ) if x),
                drawing))
            ctx["images"] += 1
            prev_bottom = im["y0"]
            last_kind = "img"

        elif b["kind"] == "field":
            _sz = max(6.0, min(20.0, b["size"]))
            pf = {"line": max(_sz * 1.35, 9.0) * TW}
            _il = (b["left"] - geo["left"]) * TW
            if _il > 0:
                pf["ind_left"] = _il
            out.append(_para_plain(b["text"], _sz, pf))
            ctx["fields"] = ctx.get("fields", 0) + 1
            if prev_bottom is not None:
                prev_bottom = min(prev_bottom, b["bottom"])
            else:
                prev_bottom = b["bottom"]
            last_kind = "p"

    if not out:
        out.append(_para_plain("", 10))

    body_cols = [int(p.get("col", 0)) for p in paras
                 if 0 <= int(p.get("col", 0)) <= 500]
    ncols = (max(body_cols) + 1) if body_cols else 1
    ctx["page_key"] = (round(pw), round(ph), ncols)
    sect = _sect_xml(geo, last=ctx.get("last_page", False),
                     footer=bool(ctx.get("footer_sample")),
                     header=bool(ctx.get("headers")), ncols=ncols)
    if not ctx.get("last_page") and (
            ctx.get("prev_key") is None or
            ctx.get("page_key") == ctx.get("prev_key")):
        return "".join(out), ""
    if ctx.get("last_page"):
        return "".join(out), sect

    last = out[-1]
    if last.startswith("<w:p>") and last.endswith("</w:p>"):
        if "<w:pPr>" in last:
            last = last.replace("</w:pPr>", sect + "</w:pPr>", 1)
        else:
            last = last.replace("<w:p>", "<w:p><w:pPr>" + sect + "</w:pPr>", 1)
        out[-1] = last
    else:
        out.append("<w:p><w:pPr>%s</w:pPr></w:p>" % sect)
    return "".join(out), ""

_CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Default Extension="png" ContentType="image/png"/>
<Default Extension="jpg" ContentType="image/jpeg"/>
<Default Extension="jpeg" ContentType="image/jpeg"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>
</Types>"""

_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
<Relationship Id="rIdSettings" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>
%s</Relationships>"""

_SETTINGS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:updateFields w:val="true"/>
</w:settings>"""

_HEADING_STYLES = "".join(
    '<w:style w:type="paragraph" w:styleId="Heading%d">'
    '<w:name w:val="heading %d"/><w:basedOn w:val="Normal"/>'
    '<w:next w:val="Normal"/><w:qFormat/>'
    '<w:pPr><w:keepNext/><w:keepLines/>'
    '<w:spacing w:before="%d" w:after="60"/>'
    '<w:outlineLvl w:val="%d"/></w:pPr></w:style>'
    % (i, i, max(40, 240 - (i - 1) * 40), i - 1)
    for i in range(1, 7))

_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:docDefaults><w:rPrDefault><w:rPr>
<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="宋体" w:cs="Times New Roman"/>
<w:sz w:val="21"/><w:szCs w:val="21"/>
</w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr></w:pPrDefault>
</w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal">
<w:name w:val="Normal"/><w:qFormat/>
</w:style>
%s</w:styles>""" % _HEADING_STYLES

def _document_xml(body, body_sect):
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        "<w:body>%s%s</w:body></w:document>" % (body, body_sect or "")
    )

def write_docx(path, document_xml, media, footer_sample="", header=None,
               links=None):
    rels = "".join(
        '<Relationship Id="%s" Type="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships/image" Target="media/%s"/>'
        % (rid, name) for name, _d, rid in media)
    if footer_sample:
        rels += ('<Relationship Id="rIdFooter" Type="http://schemas.openxmlformats.org/'
                 'officeDocument/2006/relationships/footer" Target="footer1.xml"/>')
    if header:
        rels += ('<Relationship Id="rIdHeader" Type="http://schemas.openxmlformats.org/'
                 'officeDocument/2006/relationships/header" Target="header1.xml"/>')
    for uri, rid in (links or {}).items():
        rels += ('<Relationship Id="%s" Type="http://schemas.openxmlformats.org/'
                 'officeDocument/2006/relationships/hyperlink" Target="%s" '
                 'TargetMode="External"/>' % (rid, _attr(uri)))
    ct = _CT
    if footer_sample:
        ct = ct.replace(
            "</Types>",
            '<Override PartName="/word/footer1.xml" ContentType="application/'
            'vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>\n'
            "</Types>")
    if header:
        ct = ct.replace(
            "</Types>",
            '<Override PartName="/word/header1.xml" ContentType="application/'
            'vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>\n'
            "</Types>")
    files = [
        ("[Content_Types].xml", ct.encode("utf-8")),
        ("_rels/.rels", _RELS.encode("utf-8")),
        ("word/document.xml", document_xml.encode("utf-8")),
        ("word/styles.xml", _STYLES.encode("utf-8")),
        ("word/settings.xml", _SETTINGS.encode("utf-8")),
        ("word/_rels/document.xml.rels", (_DOC_RELS % rels).encode("utf-8")),
    ]
    if footer_sample:
        files.append(("word/footer1.xml", _footer_xml(footer_sample).encode("utf-8")))
    if header:
        files.append(("word/header1.xml",
                      _header_xml(header.get("runs"),
                                  header.get("images")).encode("utf-8")))
        hm = header.get("media") or []
        if hm:
            hrels = "".join(
                '<Relationship Id="%s" Type="http://schemas.openxmlformats.org/'
                'officeDocument/2006/relationships/image" Target="media/%s"/>'
                % (rid, name) for name, _d, rid in hm)
            files.append(("word/_rels/header1.xml.rels",
                          ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                           '<Relationships xmlns="http://schemas.openxmlformats.org/'
                           'package/2006/relationships">%s</Relationships>'
                           % hrels).encode("utf-8")))
            for name, data, _rid in hm:
                files.append(("word/media/" + name, data))
    for name, data, _rid in media:
        files.append(("word/media/" + name, data))

    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with _ZipWriter(tmp) as z:
        for name, data in files:
            z.add(name, data)
    os.replace(tmp, path)
    return path

class _ZipWriter:

    def __init__(self, path):
        self.path = path
        self.fp = open(path, "wb")
        self.entries = []
        self.offset = 0

    def _write(self, data):
        self.fp.write(data)
        self.offset += len(data)

    def add(self, name, data):
        nb = name.encode("utf-8")
        crc = zlib.crc32(data) & 0xFFFFFFFF
        co = zlib.compressobj(9, zlib.DEFLATED, -15)
        comp = co.compress(data) + co.flush()
        if len(comp) >= len(data):
            comp = data
            method = 0
        else:
            method = 8
        start = self.offset
        self._write(struct.pack("<IHHHHHIIIHH", 0x04034b50, 20, 0, method, 0,
                                0x21, crc, len(comp), len(data), len(nb), 0))
        self._write(nb)
        self._write(comp)
        self.entries.append((nb, crc, len(comp), len(data), start, method))

    def close(self):
        cd_start = self.offset
        for nb, crc, csize, size, start, method in self.entries:
            self._write(struct.pack("<IHHHHHHIIIHHHHHII", 0x02014b50, 20, 20, 0,
                                    method, 0, 0x21, crc, csize, size, len(nb),
                                    0, 0, 0, 0, 0, start))
            self._write(nb)
        cd_size = self.offset - cd_start
        self._write(struct.pack("<IHHHHIIH", 0x06054b50, 0, 0,
                                len(self.entries), len(self.entries),
                                cd_size, cd_start, 0))
        self.fp.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

def build(src, out_path, opts=None):
    opts = opts or {}
    with open(src, "rb") as fp:
        doc = PDFDocument.load(fp.read())
    if doc.encrypted and not doc.password_ok:
        raise ValueError("这份文档有口令保护，请先输入口令")

    refs = doc.page_refs()
    if not refs:
        raise ValueError("这份文档没有页面")

    limit = int(opts.get("max_pages") or 0)
    if limit > 0:
        refs = refs[:limit]

    geo = _global_geo(doc, refs)
    headers = scan_headers(doc, refs, geo) if len(refs) >= 2 else {}
    want_images = bool(opts.get("images", True))
    ctx = {"img_seq": 0, "media": [], "images": 0, "skipped_images": 0,
           "prev_key": None, "page_key": None,
           "undecodable": 0, "links": {},
           "tables": 0, "paras": 0, "chars": 0, "want_images": want_images,
           "footer_sample": "", "footer_dropped": 0,
           "headers": headers, "header_dropped": 0}
    by_page = {}
    for _it in pdfoutline.outlines(doc):
        _pi = _it.get("page_index")
        if _pi is not None:
            by_page.setdefault(_pi, []).append(_it)

    body = []
    last_sect = ""
    for i, pref in enumerate(refs):
        ctx["last_page"] = (i == len(refs) - 1)
        ctx["outline_hits"] = by_page.get(i, [])
        try:
            xml, lsect = page_xml(doc, pref, geo, ctx, i + 1)
        except Exception as exc:
            xml = _para_plain("（第 %d 页无法解析：%s）" % (i + 1, exc), 10)
            lsect = _sect_xml(geo, last=True)
            ctx.setdefault("bad_pages", []).append(i + 1)
        ctx["prev_key"] = ctx.get("page_key")
        body.append(xml)
        last_sect = lsect

    document = _document_xml("".join(body), last_sect)
    hdr = ctx.get("headers") or {}
    header = None
    if hdr:
        himgs, hmedia = [], []
        for im in hdr.get("images") or []:
            payload = image_payload(doc, im["ref"], im["dict"])
            if not payload:
                continue
            ext, data = payload
            ctx["img_seq"] += 1
            name = "image%d.%s" % (ctx["img_seq"], ext)
            rid = "rIdHdr%d" % ctx["img_seq"]
            hmedia.append((name, data, rid))
            himgs.append((rid, round((im["x1"] - im["x0"]) * EMU),
                          round((im["y1"] - im["y0"]) * EMU), name,
                          ctx["img_seq"]))
        header = {"runs": hdr.get("runs") or [], "images": himgs,
                  "media": hmedia}
        ctx["images"] += len(himgs)
    write_docx(out_path, document,
               ctx["media"] if opts.get("images", True) else [],
               ctx.get("footer_sample") or "", header, ctx.get("links"))
    size = os.path.getsize(out_path) if os.path.exists(out_path) else 0
    return {
        "ok": True,
        "path": out_path,
        "pages": len(refs),
        "tables": ctx["tables"],
        "images": ctx["images"],
        "skippedImages": ctx["skipped_images"],
        "undecodable": ctx.get("undecodable", 0),
        "links": len(ctx.get("links") or {}),
        "fields": ctx.get("fields", 0),
        "headings": ctx.get("headings", 0),
        "headingsOutline": ctx.get("headings_outline", 0),
        "size": size,
        "badPages": ctx.get("bad_pages", []),
        "margins": {k: round(geo[k], 1) for k in ("left", "right", "top", "bottom")},
        "page": {k: round(geo[k], 1) for k in ("pw", "ph")},
    }

def _global_geo(doc, refs):
    lefts, rights, tops, bottoms, gaps_all = [], [], [], [], []
    sizes = {}
    stats = []
    for pref in refs[:40]:
        try:
            rows, paras, _imgs, size, ip, _c, _t = page_model(doc, pref)
        except Exception:
            continue
        key = (round(size[0]), round(size[1]))
        sizes[key] = sizes.get(key, 0) + 1
        stats.append((key, paras))

    if sizes:
        pw, ph = max(sizes.items(), key=lambda kv: (kv[1], -kv[0][0]))[0]
    else:
        pw, ph = 595.276, 841.89
    main = (round(pw), round(ph))

    for key, paras in stats:
        if key != main:
            continue
        for p in paras:
            if p.get("table_like"):
                continue
            c = int(p.get("col", 0))
            if c < 0 or c > 500:
                continue
            if p["right"] - p["left"] < 6:
                continue
            lefts.append(round(p["left"], 1))
            rights.append(round(p["right"], 1))
            tops.append(p["top"])
            bottoms.append(p["bottom"])
            if p.get("gap"):
                gaps_all.append(p["gap"])
    def pick(vals, q, default):
        if not vals:
            return default
        counts = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        best, cnt = max(counts.items(), key=lambda kv: kv[1])
        if cnt >= 2:
            return best
        vs = sorted(vals)
        return vs[min(len(vs) - 1, int(len(vs) * q))]

    left = pick(lefts, 0.2, 56.7)
    right_edge = pick(rights, 0.9, pw - 56.7)
    right = pw - right_edge
    if not (0 <= left <= pw * 0.35):
        left = 56.7
    if not (0 <= right <= pw * 0.35):
        right = 56.7
    body_w = pw - left - right
    if body_w < pw * 0.4 or body_w > pw:
        left, right = 56.7, 56.7
    line_med = 0.0
    if gaps_all:
        gs = sorted(gaps_all)
        line_med = gs[len(gs) // 2]
    top = (ph - max(tops) - max(0.0, line_med * 0.8)) if tops else 56.7
    bottom = min(bottoms) if bottoms else 56.7
    top = min(max(18.0, top), ph * 0.12)
    bottom = min(max(18.0, bottom), ph * 0.12)
    return {"pw": pw, "ph": ph, "w": pw, "left": left, "right": right,
            "top": top, "bottom": bottom}
