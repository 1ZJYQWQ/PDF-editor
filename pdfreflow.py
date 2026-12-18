import re
import statistics
import struct

from pdfedit import (NeedPassword, build_cjk_font,
                     _attach_font_resource, Ref)
from pdfredact import (PDFDocument, ContentStreamInterpreter,
                       read_page_content, _rewrite_text, PARA_MARK_KEY,
                       CELL_RIGHT_KEY)
from pdfpara import build_rows, build_page_model, table_cells

FALLBACK_ALIAS = "CJKfloor"

_TEXT_TOKEN = re.compile(rb"\((?:[^()\\]|\\.)*\)|<[0-9A-Fa-f\s]*>")
_GRAPHIC_OP = re.compile(rb"\b(?:Do|re|sh|BI)\b|(?<![A-Za-z])[mlc](?![A-Za-z])")
_BT_BLOCK = re.compile(rb"\bBT\b(.*?)\bET\b", re.S)

_PARA_BDC = b"/Span <</" + PARA_MARK_KEY.encode("ascii") + b" %d>> BDC"
_PARA_BDC_R = (b"/Span <</" + PARA_MARK_KEY.encode("ascii") + b" %d /"
               + CELL_RIGHT_KEY.encode("ascii") + b" %s>> BDC")
_PARA_MARK_BLOCK = re.compile(
    rb"/Span\s*<<\s*/" + PARA_MARK_KEY.encode("ascii") +
    rb"\s+(\d+)[^>]*>>\s*BDC\b.*?\bEMC\b", re.S)

def strip_para_marks(data, only=None):
    if b"/" + PARA_MARK_KEY.encode("ascii") not in data:
        return data
    if only is None:
        return _PARA_MARK_BLOCK.sub(b"", data)

    def _repl(m):
        return b"" if int(m.group(1)) == int(only) else m.group(0)
    return _PARA_MARK_BLOCK.sub(_repl, data)

def strip_empty_text_blocks(data):
    if b"BT" not in data:
        return data
    out = bytearray()
    pos = 0
    cut = False
    for m in _BT_BLOCK.finditer(data):
        block = m.group(1)
        has_text = False
        for t in _TEXT_TOKEN.finditer(block):
            s = t.group(0)
            if s.startswith(b"<"):
                if s[1:-1].strip(b"0 \t\r\n"):
                    has_text = True
                    break
            elif len(s) > 2:
                has_text = True
                break
        if has_text or _GRAPHIC_OP.search(block):
            continue
        out += data[pos:m.start()]
        pos = m.end()
        cut = True
    if not cut:
        return data
    out += data[pos:]
    return bytes(out)

def load_page_model(path, page_no=1):
    with open(path, "rb") as fp:
        doc = PDFDocument.load(fp.read())
    if doc.encrypted and not doc.password_ok:
        raise NeedPassword("这份文档有口令保护，请先输入口令再编辑")
    refs = doc.page_refs()
    if not (1 <= page_no <= len(refs)):
        raise ValueError("页码超出范围：%d（共 %d 页）" % (page_no, len(refs)))
    pref = refs[page_no - 1]
    content = read_page_content(doc, pref)
    resources = doc.resolve(doc.inherited(pref, "Resources"))
    ip = ContentStreamInterpreter(doc, resources)
    ip.run(content)
    rows, paras = build_page_model(ip.glyphs, rules=page_rules(content),
                                       rule_boxes=table_rules(content))
    return doc, pref, content, ip, rows, paras

def char_of(ip):
    _adopt_identity_fonts(ip)

    def f(g):
        fi = ip.fonts.get(g.font_alias)
        if not fi:
            return ""
        return fi.text_of([g.code])
    return f

def _adopt_identity_fonts(ip):
    if getattr(ip, "_id_scanned", False):
        return
    ip._id_scanned = True
    groups = {}
    for g in getattr(ip, "glyphs", ()):
        groups.setdefault(g.font_alias, []).append(g.code)
    for alias, codes in groups.items():
        fi = ip.fonts.get(alias)
        if fi is None or getattr(fi, "to_unicode", None):
            continue
        try:
            fi.adopt_identity(codes)
        except AttributeError:
            pass

def _rev_map(fi):
    rev = getattr(fi, "_rev", None)
    if rev is None:
        rev = {}
        for code, ch in (fi.to_unicode or {}).items():
            if ch and ch not in rev:
                rev[ch] = code
        if not rev and getattr(fi, "code_bytes", 1) == 1:
            for code in range(32, 256):
                try:
                    ch = bytes([code]).decode("cp1252")
                except UnicodeDecodeError:
                    continue
                if ch and ch not in rev:
                    rev[ch] = code
        fi._rev = rev
    return rev

def para_text(p, ch):
    return "\n".join("".join(ch(g) for g in r["g"]) for r in p["rows"])

def dominant_font(p):
    n = {}
    for r in p["rows"]:
        for g in r["g"]:
            n[g.font_alias] = n.get(g.font_alias, 0) + 1
    return max(n, key=n.get) if n else ""

def solid_glyphs(p):
    size = p["size"] or 12.0
    out = []
    for r in p["rows"]:
        for g in r["g"]:
            if (g.x1 - g.x0) > 0.15 * size:
                out.append(g)
    return out

def build_aligned_map(p, orig_text):
    size = p["size"] or 12.0
    glyphs = [g for r in p["rows"] for g in r["g"]]
    text = (orig_text or "").replace("\r", "").replace("\n", "")
    if not text.strip():
        raise ValueError("没有提供段落原文，无法建立字符映射")

    chars_all = list(text)
    chars_ns = [c for c in chars_all if not c.isspace()]
    narrow = max(0.15 * size, 0.5)
    solid = [g for g in glyphs if (g.x1 - g.x0) > narrow]

    def pair(gs, cs):
        table = {}
        conflicts = 0
        for g, c in zip(gs, cs):
            key = (g.font_alias, g.code)
            if c in table and table[c] != key:
                conflicts += 1
                continue
            table[c] = key
        return table, conflicts

    for gs in (glyphs, solid):
        if len(gs) == len(chars_ns):
            return pair(gs, chars_ns)
        if len(gs) == len(chars_all):
            return pair(gs, chars_all)

    raise ValueError(
        "段落原文与字形的字数对不上（原文 %d 字 / 去空白 %d 字，字形 %d 个 / 去窄字形 %d 个），"
        "为避免把字写错，已拒绝。\n"
        "常见原因：这段里含图片文字、或者原文少取/多取了几个字。"
        % (len(chars_all), len(chars_ns), len(glyphs), len(solid)))

def unique_font_alias(doc, page_ref, base):
    page = doc.resolve(page_ref)
    res = page.get("Resources") if isinstance(page, dict) else None
    if isinstance(res, Ref):
        res = doc.resolve(res)
    fonts = res.get("Font") if isinstance(res, dict) else None
    if isinstance(fonts, Ref):
        fonts = doc.resolve(fonts)
    used = set(fonts.keys()) if isinstance(fonts, dict) else set()

    name = base
    n = 1
    while name in used:
        n += 1
        name = "%s%d" % (base, n)
    return name

def measured_glyphs(rows, ch, size, tol=0.6):
    buckets = {}
    for r in rows:
        gs = r["g"]
        for i, g in enumerate(gs):
            if abs((g.font_size or 0) - size) > tol:
                continue
            t = ch(g)
            if not t or t == "\n":
                continue
            if i + 1 < len(gs):
                adv = gs[i + 1].x0 - g.x0
                if adv > max(size * 2.5, 1.0):
                    adv = g.x1 - g.x0
            else:
                adv = g.x1 - g.x0
            if adv <= 0:
                continue
            buckets.setdefault((t, g.font_alias), []).append((adv, g.code))

    exact = {}
    loose = {}
    for k, v in buckets.items():
        v.sort(key=lambda x: x[0])
        adv, code = v[len(v) // 2]
        exact[k] = (k[1], code, adv)
        loose.setdefault(k[0], []).append((adv, k[1], code))
    merged = dict(exact)
    for t, ws in loose.items():
        if t not in merged:
            ws.sort(key=lambda x: x[0])
            adv, alias, code = ws[len(ws) // 2]
            merged[t] = (alias, code, adv)
    return merged

def char_runs(text, fi, alias, size, subset, extra=None, fonts=None,
              fallback_alias=None, glyphs=None):
    floor = fallback_alias or FALLBACK_ALIAS
    rev = _rev_map(fi)

    out = []
    for ch in text:
        if ch == "\n":
            out.append((ch, None, None, 0.0, 0, False))
            continue
        if glyphs:
            hit = glyphs.get(ch)
            if hit is not None:
                a, code, w = hit
                fi2 = (fonts or {}).get(a)
                if fi2 is not None:
                    out.append((ch, a, code, w, fi2.code_bytes, False))
                    continue
        if extra:
            hit = extra.get(ch)
            if hit is not None:
                a, code = hit
                fi2 = (fonts or {}).get(a) or fi
                w = fi2.width_of(code) / 1000.0 * size
                out.append((ch, a, code, w, fi2.code_bytes, False))
                continue
        code = rev.get(ch)
        if code is not None:
            w = fi.width_of(code) / 1000.0 * size
            out.append((ch, alias, code, w, fi.code_bytes, False))
            continue
        g = None
        if subset is not None:
            g = subset.gid_of.get(ord(ch))
        if g is not None:
            upem = float(subset.upem or 1000)
            w = subset.widths.get(g, upem) / upem * size
            out.append((ch, floor, g, w, 2, True))
            continue
        if ch.isspace():
            out.append((ch, alias, 32, size * 0.5, fi.code_bytes, True))
        else:
            out.append((ch, None, None, size * 0.5, 0, True))
    return out

NO_LINE_START = frozenset(
    "，。、；：？！…—～·．"
    ",.;:?!"
    "）】》」』〉”’)]}"
    "％‰℃°"
)
NO_LINE_END = frozenset(
    "（【《「『〈“‘([{"
    "￥$£#@"
)

def _kinsoku_split(head, tail):
    guard = 0
    while tail and head and head[-1][0] != " " and guard < 6:
        if tail[0][0] not in NO_LINE_START:
            break
        head.append(tail.pop(0))
        guard += 1

    guard = 0
    while head and len(head) > 1 and guard < 6:
        if head[-1][0] not in NO_LINE_END:
            break
        tail.insert(0, head.pop())
        guard += 1

    return head, tail

def wrap_runs(runs, first_x, cont_x, right, tol=0.5):
    hard = [[]]
    for r in runs:
        if r[0] == "\n":
            hard.append([])
        else:
            hard[-1].append(r)

    lines = []

    def push(cur, x, cut=False):
        lines.append({"runs": cur, "x": x, "cut": cut})

    for hi, hr in enumerate(hard):
        start_x = first_x if hi == 0 else cont_x
        if not hr:
            push([], start_x)
            continue

        cur = []
        x = start_x
        cur_x = start_x
        last_space = -1

        i = 0
        while i < len(hr):
            run = hr[i]
            step = 1
            if cur and x + run[3] > right + tol:
                head, tail = cur, [run]
                if last_space > 0:
                    cand = cur[:last_space + 1]
                    if sum(r[3] for r in cand) >= (right - cur_x) * 0.5:
                        head = cand
                        tail = cur[last_space + 1:] + [run]

                head, tail = _kinsoku_split(head, tail)

                eaten = 0
                while (not tail and i + 1 + eaten < len(hr) and eaten < 2
                       and hr[i + 1 + eaten][0] in NO_LINE_START):
                    eaten += 1
                    head.append(hr[i + eaten])
                step += eaten

                push(head, cur_x, cut=True)
                cur = tail
                cur_x = cont_x
                x = cont_x + sum(r[3] for r in tail)
                last_space = -1
            else:
                if run[0] == " ":
                    last_space = len(cur)
                cur.append(run)
                x += run[3]
            i += step

        if cur:
            push(cur, cur_x)

    return lines

def fit_line(line, right):
    runs = line["runs"]
    if not runs:
        return runs
    total = sum(r[3] for r in runs)
    end = line["x"] + total
    if end <= right + 0.01 or total <= 0:
        return runs
    k = max(0.1, (right - line["x"]) / total)
    return [(r[0], r[1], r[2], r[3] * k, r[4], r[5]) for r in runs]

def justify(line, right):
    runs = line["runs"]
    if not runs:
        return runs
    used = sum(r[3] for r in runs)
    room = right - (line["x"] + used)
    if room <= 0.2:
        return runs
    span = right - line["x"]
    if span > 0 and room > span * 0.4:
        return runs
    body = runs
    while body and body[-1][0] == " ":
        body = body[:-1]
    if not body:
        return runs
    extra = room / len(body)
    out = []
    for i, r in enumerate(runs):
        if i < len(body):
            out.append((r[0], r[1], r[2], r[3] + extra, r[4], r[5]))
        else:
            out.append(r)
    return out

def _hex(code, nbytes):
    return "%0*X" % (max(1, nbytes) * 2, int(code) & ((1 << (8 * max(1, nbytes))) - 1))

def _emit_text_items(out, items):
    for (x, y, alias, size, hx) in items:
        out.append(b"/%s %s Tf" % (alias.encode("latin-1"),
                                   ("%.3f" % size).rstrip("0").rstrip(".").encode()))
        out.append(b"1 0 0 1 %s %s Tm"
                   % (("%.3f" % x).rstrip("0").rstrip(".").encode(),
                      ("%.3f" % y).rstrip("0").rstrip(".").encode()))
        out.append(b"<" + hx.encode() + b"> Tj")

def grouped_ops(groups):
    out = [b"q", b"0 0 0 rg"]
    cur = None
    opened = False
    for mark, items in groups:
        if not items:
            continue
        if not opened or mark != cur:
            if opened:
                out.append(b"ET")
                if cur is not None:
                    out.append(b"EMC")
            if mark is not None:
                if isinstance(mark, tuple):
                    out.append(_PARA_BDC_R % (int(mark[0]),
                                              _fmt_num(float(mark[1])).encode("ascii")))
                else:
                    out.append(_PARA_BDC % int(mark))
            out.append(b"BT")
            cur = mark
            opened = True
        _emit_text_items(out, items)
    if opened:
        out.append(b"ET")
        if cur is not None:
            out.append(b"EMC")
    out.append(b"Q")
    return b"\n".join(out) + b"\n"

def runs_to_ops(items):
    return grouped_ops([(None, items)])

def _row_para_map(paras):
    m = {}
    for pi, q in enumerate(paras or ()):
        for r in q.get("rows") or ():
            m[id(r)] = pi
    return m

def _row_items(rows, code_bytes, dy=0.0, alias_map=None):
    items = []
    for r in rows:
        for g in r["g"]:
            a = alias_map.get(g.font_alias, g.font_alias) if alias_map else g.font_alias
            items.append((g.x0, g.y0 + dy, a,
                          g.y1 - g.y0, _hex(g.code, code_bytes.get(g.font_alias, 1))))
    return items

def _split_row_by_cell(rows, code_bytes, dy=0.0, alias_map=None):
    out = []
    cur_cr, buf = None, []
    for r in rows:
        for g in r["g"]:
            cr = getattr(g, "cell_right", None)
            if buf and cr != cur_cr:
                out.append((cur_cr, buf))
                buf = []
            cur_cr = cr
            a = alias_map.get(g.font_alias, g.font_alias) if alias_map else g.font_alias
            buf.append((g.x0, g.y0 + dy, a, g.y1 - g.y0,
                        _hex(g.code, code_bytes.get(g.font_alias, 1))))
    if buf:
        out.append((cur_cr, buf))
    return out

def _cell_text_lines(cl, ch):
    gs = sorted(cl.get("glyphs") or [], key=lambda g: (-round(g.y0, 1), g.x0))
    lines, buf, line_y = [], [], None
    for g in gs:
        if line_y is None or abs(g.y0 - line_y) <= 1.5:
            if line_y is None:
                line_y = g.y0
            buf.append(ch(g))
        else:
            lines.append("".join(buf))
            buf = [ch(g)]
            line_y = g.y0
    if buf:
        lines.append("".join(buf))
    return lines or [""]

_NUM = r'[-+]?(?:\d+\.?\d*|\.\d+)'
_RE_RECT = re.compile(
    r'(%s)\s+(%s)\s+(%s)\s+(%s)\s+re(?![A-Za-z])' % (_NUM, _NUM, _NUM, _NUM))

_PATH_PT = re.compile(r'((?:%s\s+){2,6})(m|l|c|v|y)(?![A-Za-z])' % _NUM)
_PATH_END = re.compile(
    r'(?<![A-Za-z])(f\*|f|S|s|B\*|B|b\*|b|n|W\*|W)(?![A-Za-z])')
_PATH_Y_IDX = {"m": [1], "l": [1], "c": [1, 3, 5], "v": [1, 3], "y": [1, 3]}

def _fmt_num(v):
    s = ('%.6f' % v).rstrip('0').rstrip('.')
    return '0' if s in ('', '-0') else s

def _next_op(text, pos):
    tail = text[pos:pos + 12].lstrip()
    sp = tail.split()
    return sp[0] if sp else ''

_PAINT_OPS = ("f", "F", "f*", "B", "B*", "S", "s", "b", "b*")

def _op_span(text, pos, limit=16):
    i = pos
    n = len(text)
    while i < n and i < pos + limit and text[i] in " \t\r\n":
        i += 1
    j = i
    while j < n and (text[j].isalpha() or text[j] == "*"):
        j += 1
    if j == i:
        return None
    return (i, j, text[i:j])

def drop_rules(content, ys, tol=1.0):
    if not ys:
        return content
    text = content.decode("latin-1")
    masked = _mask_strings(text)

    events = []
    for m in _QS_RE.finditer(masked):
        events.append((m.start(), "q" if m.group(1) == "q" else "Q", m))
    for m in _CTM_RE.finditer(masked):
        events.append((m.start(), "cm",
                       tuple(float(m.group(i)) for i in range(1, 7))))
    for m in _RE_RECT.finditer(masked):
        events.append((m.start(), "re", m))
    events.sort(key=lambda e: e[0])

    edits = []
    stack = []
    ctm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for _pos, kind, payload in events:
        if kind == "q":
            stack.append(ctm)
            continue
        if kind == "Q":
            if stack:
                ctm = stack.pop()
            continue
        if kind == "cm":
            ctm = _mat_mul(ctm, payload)
            continue
        if abs(ctm[1]) > 1e-9 or abs(ctm[2]) > 1e-9:
            continue
        a, b, c, d = (float(payload.group(i)) for i in range(1, 5))
        x0, y0 = _map_pt(ctm, a, b)
        x1, y1 = _map_pt(ctm, a + c, b + d)
        if abs(x1 - x0) < 30.0 or abs(y1 - y0) > 2.0:
            continue
        cy = (min(y0, y1) + max(y0, y1)) / 2.0
        if not any(abs(cy - y) <= tol for y in ys):
            continue
        sp = _op_span(text, payload.end())
        if not sp or sp[2] not in _PAINT_OPS:
            continue
        edits.append((sp[0], sp[1], "n"))

    if not edits:
        return content
    out, last = [], 0
    for s0, e0, rep in edits:
        out.append(text[last:s0])
        out.append(rep)
        last = e0
    out.append(text[last:])
    return "".join(out).encode("latin-1")

def _cut_rects(content, x_lo, x_hi, y_lo=None, y_hi=None,
               only_vertical=False, min_len=0.5):
    text = content.decode("latin-1")
    masked = _mask_strings(text)
    events = []
    for m in _QS_RE.finditer(masked):
        events.append((m.start(), "q" if m.group(1) == "q" else "Q", m))
    for m in _CTM_RE.finditer(masked):
        events.append((m.start(), "cm",
                       tuple(float(m.group(i)) for i in range(1, 7))))
    for m in _RE_RECT.finditer(masked):
        events.append((m.start(), "re", m))
    events.sort(key=lambda e: e[0])

    edits = []
    removed = 0
    stack = []
    ctm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for _pos, kind, payload in events:
        if kind == "q":
            stack.append(ctm)
            continue
        if kind == "Q":
            if stack:
                ctm = stack.pop()
            continue
        if kind == "cm":
            ctm = _mat_mul(ctm, payload)
            continue
        if abs(ctm[1]) > 1e-9 or abs(ctm[2]) > 1e-9:
            continue
        m = payload
        sp = _op_span(text, m.end())
        if not sp or sp[2] not in _PAINT_OPS:
            continue
        if _next_op(text, m.end()) in ("W", "W*", "n", ""):
            continue
        a, b, c, d = (float(m.group(i)) for i in range(1, 5))
        (px0, py0) = _map_pt(ctm, a, b)
        (px1, py1) = _map_pt(ctm, a + c, b + d)
        bx0, bx1 = min(px0, px1), max(px0, px1)
        by0, by1 = min(py0, py1), max(py0, py1)
        if only_vertical and not ((bx1 - bx0) < 1.5 and (by1 - by0) > 1.5):
            continue
        cx = (bx0 + bx1) / 2.0
        if cx < x_lo - 1.0 or cx > x_hi + 1.0:
            continue
        c0 = by0 if y_lo is None else max(by0, y_lo)
        c1 = by1 if y_hi is None else min(by1, y_hi)
        if c1 <= c0 + 1e-6:
            continue
        keeps = []
        if by0 < c0 - 1e-6:
            keeps.append((by0, c0))
        if by1 > c1 + 1e-6:
            keeps.append((c1, by1))
        removed += 1
        d3 = ctm[3] or 1e-9
        def _ly(py):
            return (py - ctm[5]) / d3
        segs = []
        for (p0, p1) in keeps:
            l0, l1 = sorted((_ly(p0), _ly(p1)))
            if abs(l1 - l0) * abs(d3) < min_len:
                continue
            segs.append("%s %s %s %s re" % (_fmt_num(a), _fmt_num(l0),
                                            _fmt_num(c), _fmt_num(l1 - l0)))
        rep = (" ".join(segs) + " " + sp[2]) if segs else "n"
        edits.append((m.start(), sp[1], rep))

    if not edits:
        return content, 0
    out, last = [], 0
    for s0, e0, rep in edits:
        out.append(text[last:s0])
        out.append(rep)
        last = e0
    out.append(text[last:])
    return "".join(out).encode("latin-1"), removed

def h_lines(content, x0, x1, tol=2.0):
    return [m["y"] for m in table_rules(content)
            if not (m["x1"] < x0 - tol or m["x0"] > x1 + tol)]

def _mask_strings(text):
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '(':
            depth, j = 1, i + 1
            while j < n and depth > 0:
                c = text[j]
                if c == '\\':
                    out[j] = ' '
                    if j + 1 < n:
                        out[j + 1] = ' '
                    j += 2
                    continue
                if c == '(':
                    depth += 1
                elif c == ')':
                    depth -= 1
                if depth > 0:
                    out[j] = ' '
                j += 1
            i = j
        elif ch == '<' and text[i:i + 2] != '<<':
            j = text.find('>', i)
            j = n if j < 0 else j + 1
            for k in range(i + 1, j - 1):
                out[k] = ' '
            i = j
        else:
            i += 1
    return ''.join(out)

_CTM_RE = re.compile(
    r'(%s)\s+(%s)\s+(%s)\s+(%s)\s+(%s)\s+(%s)\s+cm(?![A-Za-z])' % ((_NUM,) * 6))
_QS_RE = re.compile(r'(?<![A-Za-z0-9])([qQ])(?![A-Za-z0-9])')

def _mat_mul(m, c):
    a, b, cc, d, e, f = m
    ca, cb, ccc, cd, ce, cf = c
    return (a * ca + cc * cb,
            b * ca + d * cb,
            a * ccc + cc * cd,
            b * ccc + d * cd,
            a * ce + cc * cf + e,
            b * ce + d * cf + f)

def _map_pt(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)

def table_rules(content, min_w=30.0, max_h=2.0, merge_tol=0.6):
    if not content or not content.strip():
        return []
    text = content.decode("latin-1")
    masked = _mask_strings(text)

    events = []
    for m in _QS_RE.finditer(masked):
        events.append((m.start(), "q" if m.group(1) == "q" else "Q", m))
    for m in _CTM_RE.finditer(masked):
        events.append((m.start(), "cm",
                       tuple(float(m.group(i)) for i in range(1, 7))))
    for m in _RE_RECT.finditer(masked):
        events.append((m.start(), "re", m))
    events.sort(key=lambda e: e[0])

    stack = []
    ctm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    segs = []
    for _pos, kind, payload in events:
        if kind == "q":
            stack.append(ctm)
            continue
        if kind == "Q":
            if stack:
                ctm = stack.pop()
            continue
        if kind == "cm":
            ctm = _mat_mul(ctm, payload)
            continue
        if _next_op(text, payload.end()) in ("W", "W*", "n", ""):
            continue
        if abs(ctm[1]) > 1e-9 or abs(ctm[2]) > 1e-9:
            continue
        a, b, c, d = (float(payload.group(i)) for i in range(1, 5))
        x0, y0 = _map_pt(ctm, a, b)
        x1, y1 = _map_pt(ctm, a + c, b + d)
        w = abs(x1 - x0)
        h = abs(y1 - y0)
        if h <= max_h and w >= min_w:
            segs.append((min(x0, x1), max(x0, x1),
                         min(y0, y1), max(y0, y1)))

    segs.sort(key=lambda t: (t[2] + t[3]) / 2.0)
    merged = []
    for lo, hi, by0, by1 in segs:
        cy = (by0 + by1) / 2.0
        if merged and abs(merged[-1]["y"] - cy) <= merge_tol:
            m = merged[-1]
            m["x0"] = min(m["x0"], lo)
            m["x1"] = max(m["x1"], hi)
            m["top"] = max(m["top"], by1)
            m["bottom"] = min(m["bottom"], by0)
            m["w"] = m["x1"] - m["x0"]
            m["parts"] += 1
        else:
            merged.append({"y": cy, "top": by1, "bottom": by0,
                           "x0": lo, "x1": hi, "w": hi - lo, "parts": 1})

    for m in merged:
        for k in ("y", "top", "bottom", "x0", "x1", "w"):
            m[k] = round(m[k], 4)
    return sorted(merged, key=lambda m: -m["y"])

def page_rules(content, min_w=30.0, max_h=2.0, merge_tol=0.6):
    return [m["y"] for m in table_rules(content, min_w, max_h, merge_tol)]

def shift_vectors(content, y_bot, delta, x0, x1, tol=2.0, y_min=0.0,
                  stretch=True):
    if abs(delta) < 1e-6:
        return content, {"moved": 0, "stretched": 0, "ctm_skipped": 0, "paths": 0}

    text = content.decode('latin-1')
    masked = _mask_strings(text)
    stat = {"moved": 0, "stretched": 0, "ctm_skipped": 0, "paths": 0}

    events = []
    for m in _QS_RE.finditer(masked):
        events.append((m.start(), "q" if m.group(1) == "q" else "Q", m))
    for m in _CTM_RE.finditer(masked):
        events.append((m.start(), "cm",
                       tuple(float(m.group(i)) for i in range(1, 7))))
    for m in _RE_RECT.finditer(masked):
        events.append((m.start(), "re", m))
    for m in _PATH_PT.finditer(masked):
        events.append((m.start(), "pt", m))
    for m in _PATH_END.finditer(masked):
        events.append((m.start(), "end", m))
    events.sort(key=lambda e: e[0])

    edits = []
    stack = []
    path = {"xs": [], "ys": [], "spans": [], "dy": 0.0}

    def flush_path():
        if path["spans"] and path["xs"]:
            bx0, bx1 = min(path["xs"]), max(path["xs"])
            by0, by1 = min(path["ys"]), max(path["ys"])
            ok = (not (bx1 < x0 - tol or bx0 > x1 + tol)
                  and by1 > y_min + 1.0
                  and (by0 + by1) / 2.0 <= y_bot + tol
                  and path["dy"] is not None)
            if ok:
                for (s, e, v) in path["spans"]:
                    edits.append((s, e, _fmt_num(v + path["dy"])))
                stat["paths"] += 1
        path["xs"].clear()
        path["ys"].clear()
        path["spans"].clear()
        path["dy"] = 0.0

    ctm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

    for _pos, kind, payload in events:
        if kind == "q":
            stack.append(ctm)
            continue
        if kind == "Q":
            if stack:
                ctm = stack.pop()
            continue
        if kind == "cm":
            ctm = _mat_mul(ctm, payload)
            continue

        if kind == "pt":
            op2 = payload.group(2)
            base = payload.start(1)
            nums = [(base + mm.start(), base + mm.end(), float(mm.group(0)))
                    for mm in re.finditer(_NUM, payload.group(1))]
            for idx in _PATH_Y_IDX.get(op2, []):
                if idx < len(nums):
                    path["spans"].append(nums[idx])
            for i in range(0, len(nums) - 1, 2):
                X, Y = _map_pt(ctm, nums[i][2], nums[i + 1][2])
                path["xs"].append(X)
                path["ys"].append(Y)
            if path["dy"] is None:
                pass
            elif abs(ctm[1]) > 1e-9 or abs(ctm[2]) > 1e-9 or abs(ctm[3]) < 1e-9:
                path["dy"] = None
                stat["ctm_skipped"] += 1
            else:
                path["dy"] = -delta / ctm[3]
            continue

        if kind == "end":
            if payload.group(1) in ("n", "W", "W*"):
                path["xs"].clear()
                path["ys"].clear()
                path["spans"].clear()
                path["dy"] = 0.0
            else:
                flush_path()
            continue

        m = payload
        op = _next_op(text, m.end())
        if op in ("W", "W*", "n", ""):
            continue
        a, b, c, d = (float(m.group(i)) for i in range(1, 5))
        if abs(ctm[1]) > 1e-9 or abs(ctm[2]) > 1e-9 or abs(ctm[3]) < 1e-9:
            stat["ctm_skipped"] += 1
            continue
        (px0, py0) = _map_pt(ctm, a, b)
        (px1, py1) = _map_pt(ctm, a + c, b + d)
        bx0, bx1 = min(px0, px1), max(px0, px1)
        by0, by1 = min(py0, py1), max(py0, py1)
        bw, bh = bx1 - bx0, by1 - by0
        if bx1 < x0 - tol or bx0 > x1 + tol:
            continue
        if by1 <= y_min + 1.0:
            continue

        local_dy = -delta / ctm[3]
        local_h = delta / abs(ctm[3]) if stretch else 0.0

        vertical = bw < 1.5 and bh > 1.5
        if stretch and vertical and by0 <= y_bot + tol and by1 > y_bot + tol:
            stat["stretched"] += 1
            edits.append((m.start(), m.end(),
                          '%s %s %s %s re' % (_fmt_num(a), _fmt_num(b + local_dy),
                                              _fmt_num(c), _fmt_num(d + local_h))))
            continue
        if (by0 + by1) / 2.0 <= y_bot + tol:
            stat["moved"] += 1
            edits.append((m.start(), m.end(),
                          '%s %s %s %s re' % (_fmt_num(a), _fmt_num(b + local_dy),
                                              _fmt_num(c), _fmt_num(d))))

    if not edits:
        return content, stat
    out, last = [], 0
    for s, e, rep in edits:
        out.append(text[last:s])
        out.append(rep)
        last = e
    out.append(text[last:])
    return ''.join(out).encode('latin-1'), stat

def take_vectors(content, y_cut, x0, x1, tol=2.0, y_min=0.0):
    text = content.decode("latin-1")
    masked = _mask_strings(text)
    picked = []

    events = []
    for m in _QS_RE.finditer(masked):
        events.append((m.start(), "q" if m.group(1) == "q" else "Q", m))
    for m in _CTM_RE.finditer(masked):
        events.append((m.start(), "cm",
                       tuple(float(m.group(i)) for i in range(1, 7))))
    for m in _RE_RECT.finditer(masked):
        events.append((m.start(), "re", m))
    events.sort(key=lambda e: e[0])

    edits = []
    stack = []
    ctm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for _pos, kind, payload in events:
        if kind == "q":
            stack.append(ctm)
            continue
        if kind == "Q":
            if stack:
                ctm = stack.pop()
            continue
        if kind == "cm":
            ctm = _mat_mul(ctm, payload)
            continue

        m = payload
        op = _next_op(text, m.end())
        if op in ("W", "W*", "n", ""):
            continue
        if abs(ctm[1]) > 1e-9 or abs(ctm[2]) > 1e-9:
            continue
        a, b, c, d = (float(m.group(i)) for i in range(1, 5))
        (px0, py0) = _map_pt(ctm, a, b)
        (px1, py1) = _map_pt(ctm, a + c, b + d)
        bx0, bx1 = min(px0, px1), max(px0, px1)
        by0, by1 = min(py0, py1), max(py0, py1)
        if bx1 < x0 - tol or bx0 > x1 + tol:
            continue
        if by1 <= y_min + 1.0:
            continue
        if (by0 + by1) / 2.0 >= y_cut - tol:
            continue
        picked.append((bx0, by0, bx1 - bx0, by1 - by0))
        edits.append((m.start(), m.end(), m.group(0) + " n"))

    if not edits:
        return content, picked
    out, last = [], 0
    for s, e, rep in edits:
        out.append(text[last:s])
        out.append(rep)
        last = e
    out.append(text[last:])
    return "".join(out).encode("latin-1"), picked

def rect_ops(rects, dy, gray=0.0):
    if not rects:
        return b""
    g = _fmt_num(gray)
    parts = ["q", "%s g" % g, "0 G"]
    for (a, b, c, d) in rects:
        parts.append("%s %s %s %s re" % (_fmt_num(a), _fmt_num(b + dy),
                                         _fmt_num(c), _fmt_num(d)))
        parts.append("f*")
    parts.append("Q")
    return ("\n".join(parts) + "\n").encode("latin-1")

def shift_table_borders(content, p, delta, y_min=24.0):
    ty0 = p.get("_table_y0", p["bottom"])
    ty1 = p.get("_table_y1", p["top"])
    span = None
    for m in table_rules(content):
        if None in (ty0, ty1):
            break
        if not (ty0 - 3.0 <= m["y"] <= ty1 + 3.0):
            continue
        span = ((m["x0"], m["x1"]) if span is None
                else (min(span[0], m["x0"]), max(span[1], m["x1"])))

    if span is None:
        x0 = p.get("_table_x0", p["left"]) - 2.0
        x1 = p.get("_table_x1", p["right"]) + 2.0
    else:
        x0, x1 = span[0] - 1.0, span[1] + 1.0

    y_bot = None
    for y in h_lines(content, x0, x1):
        if y <= p["bottom"] + 2.0:
            y_bot = y
            break
    if y_bot is None:
        return content, {"moved": 0, "stretched": 0, "y_bot": None}

    new_content, stat = shift_vectors(content, y_bot, delta, x0, x1, y_min=y_min)
    stat["y_bot"] = y_bot
    return new_content, stat

def _row_band(content, g):
    top, bot = g["top"], g["bottom"]
    rules = table_rules(content)
    above = [m for m in rules if m["y"] >= top - 0.6]
    below = [m for m in rules if m["y"] <= bot + 0.6]
    if not above or not below:
        return None, None, 0.0
    upper = min(above, key=lambda m: m["y"])
    lower = max(below, key=lambda m: m["y"])
    return upper, lower, upper["y"] - lower["y"]

def _footer_line(rows, bottom_limit, col):
    body = [r for r in rows
            if r["y"] >= bottom_limit - 1 and r.get("col", 0) == col]
    if len(body) < 2:
        return None
    ys = sorted(r["y"] for r in body)
    diffs = [b - a for a, b in zip(ys, ys[1:])]
    typical = statistics.median(diffs) if diffs else 0.0
    if typical > 0 and (ys[1] - ys[0]) > typical * 3:
        return ys[0]
    return None

def _row_vbars(content, lower, upper):
    text = content.decode("latin-1")
    masked = _mask_strings(text)
    events = []
    for m in _QS_RE.finditer(masked):
        events.append((m.start(), "q" if m.group(1) == "q" else "Q", m))
    for m in _CTM_RE.finditer(masked):
        events.append((m.start(), "cm",
                       tuple(float(m.group(i)) for i in range(1, 7))))
    for m in _RE_RECT.finditer(masked):
        events.append((m.start(), "re", m))
    events.sort(key=lambda e: e[0])

    out = []
    stack = []
    ctm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for _pos, kind, payload in events:
        if kind == "q":
            stack.append(ctm)
            continue
        if kind == "Q":
            if stack:
                ctm = stack.pop()
            continue
        if kind == "cm":
            ctm = _mat_mul(ctm, payload)
            continue
        if _next_op(text, payload.end()) in ("W", "W*", "n", ""):
            continue
        if abs(ctm[1]) > 1e-9 or abs(ctm[2]) > 1e-9:
            continue
        a, b, c, d = (float(payload.group(i)) for i in range(1, 5))
        x0, y0 = _map_pt(ctm, a, b)
        x1, y1 = _map_pt(ctm, a + c, b + d)
        bx0, bx1 = min(x0, x1), max(x0, x1)
        by0, by1 = min(y0, y1), max(y0, y1)
        if (bx1 - bx0) > 1.5 or (by1 - by0) < 1.5:
            continue
        if by0 < lower["top"] - 1.5 or by1 > upper["bottom"] + 1.5:
            continue
        out.append((bx0, bx1 - bx0, by0, by1 - by0))
    seen, uniq = set(), []
    for vb in sorted(out, key=lambda t: t[0]):
        k = round(vb[0], 2)
        if k in seen:
            continue
        seen.add(k)
        uniq.append(vb)
    return uniq

def _insert_row_ops(rule, height, vbars=(), above=False):
    th = max(rule["top"] - rule["bottom"], 0.3)
    if above:
        y_line = rule["bottom"]
        shifted = [(x, w, y0 + h - height, h) for (x, w, y0, h) in vbars]
    else:
        y_line = rule["bottom"] - height
        shifted = [(x, w, y0 - height, h) for (x, w, y0, h) in vbars]
    parts = ["q", "0 g", "0 G"]
    parts.append("%s %s %s %s re f*" % (_fmt_num(rule["x0"]),
                                        _fmt_num(y_line),
                                        _fmt_num(rule["x1"] - rule["x0"]),
                                        _fmt_num(th)))
    for (x, w, y0, h) in shifted:
        parts.append("%s %s %s %s re f*" % (_fmt_num(x),
                                            _fmt_num(y0),
                                            _fmt_num(w), _fmt_num(h)))
    parts.append("Q")
    return ("\n".join(parts) + "\n").encode("latin-1")

def insert_table_row(src_path, out_path, page_no, para_index, gid,
                     bottom_limit=24.0, where="below"):
    above = (where == "above")
    if where not in ("below", "above"):
        raise ValueError("where 只能是 below 或 above。")
    doc, pref, content, ip, rows, paras = load_page_model(src_path, page_no)
    if not (0 <= para_index < len(paras)):
        raise ValueError("段号超出范围。")
    p = paras[para_index]
    if not p.get("table_like"):
        raise ValueError("这一段不是表格，不能加行。")

    cells, _cols = table_cells(p)
    tgt = [cl for cl in cells if cl.get("gid") == gid]
    if not tgt:
        raise ValueError("没找到这一行（表格结构可能已变化），请刷新后重试。")
    gs_all = [g for cl in tgt for g in cl["glyphs"]]
    if not gs_all:
        raise ValueError("这一行没有文字，定位不到它的上下边框。")

    box = {"top": max(g.y1 for g in gs_all),
           "bottom": min(g.y0 for g in gs_all)}
    upper, lower, height = _row_band(content, box)
    if upper is None:
        raise ValueError("这一行缺少完整的上下表格线，暂时不能加行。")
    if height <= 1.0:
        raise ValueError("算不出这一行的高度（上下线贴在一起）。")

    col = p.get("col", 0)
    footer_y = _footer_line(rows, bottom_limit, col)
    y_min = (footer_y + 1.0) if footer_y is not None else bottom_limit

    body = [r for r in rows if r["y"] >= y_min - 0.5 and r.get("col", 0) == col]
    lowest = min((r["y"] for r in body), default=None)
    if lowest is not None and lowest - height < y_min - 0.5:
        raise ValueError(
            "页底放不下了：这一行高 %.1fpt，但最下面一行离页底只剩 %.1fpt。\n"
            "可以先删掉几行、或把下面的内容改短一点。"
            % (height, max(0.0, lowest - y_min)))

    x0 = min(upper["x0"], lower["x0"]) - 1.0
    x1 = max(upper["x1"], lower["x1"]) + 1.0
    vbars = _row_vbars(content, lower, upper)

    code_bytes = {a: fi.code_bytes for a, fi in ip.fonts.items()}
    killed = {(g.op_index, g.char_index) for g in ip.glyphs}

    out_content = _rewrite_text(content, killed, code_bytes)
    out_content = strip_para_marks(out_content)

    cut_y = (upper["y"] + 2.0) if above else (lower["y"] - 4.0)
    out_content, stat = shift_vectors(out_content, cut_y, height,
                                      x0, x1, y_min=y_min, stretch=False)

    out_content = out_content + _insert_row_ops(lower if not above else upper,
                                                height, vbars, above=above)

    cut_row = (upper["y"] + 0.5) if above else (lower["y"] - 0.5)
    copy_dy = 0.0 if above else -height
    hit_ids = {id(r) for r in rows
               if any(id(g) in {id(x) for cl in tgt for x in cl["glyphs"]}
                      for g in r["g"])}
    row_para = _row_para_map(paras)
    groups = []
    moved_rows = 0
    for r in rows:
        dy = 0.0
        if (r.get("col", 0) == col and r["y"] < cut_row
                and r["y"] > y_min):
            dy = -height
            moved_rows += 1
        pi = row_para.get(id(r), para_index)
        for (cr, its) in _split_row_by_cell([r], code_bytes, dy=dy):
            groups.append((((pi + 1, cr) if cr is not None else (pi + 1)), its))
        if id(r) in hit_ids:
            for (cr, its) in _split_row_by_cell([r], code_bytes, dy=copy_dy):
                groups.append((((pi + 1, cr) if cr is not None else (pi + 1)), its))
    ops = grouped_ops(groups)

    page = doc.resolve(pref)
    page["Contents"] = [
        doc.new_obj(({"Length": len(out_content)}, out_content)),
        doc.new_obj(({"Length": len(ops)}, ops)),
    ]

    from pdfedit import build_pdf
    size_bytes = build_pdf(doc, {}, out_path)

    return {
        "ok": True,
        "page": page_no,
        "para": para_index,
        "gid": gid,
        "where": "above" if above else "below",
        "height": round(height, 2),
        "above": round(upper["y"], 2),
        "below": round(lower["y"], 2),
        "moved_rows": moved_rows,
        "vlines": len(vbars),
        "border_shift": stat,
        "size": size_bytes,
    }

def delete_table_row(src_path, out_path, page_no, para_index, gid,
                     bottom_limit=24.0):
    doc, pref, content, ip, rows, paras = load_page_model(src_path, page_no)
    if not (0 <= para_index < len(paras)):
        raise ValueError("段号超出范围。")
    p = paras[para_index]
    if not p.get("table_like"):
        raise ValueError("这一段不是表格，没有行可删。")

    cells, _cols = table_cells(p)
    tgt = [cl for cl in cells if cl.get("gid") == gid]
    if not tgt:
        raise ValueError("没找到这一行（表格结构可能已变化），请刷新后重试。")

    kill_ids = {id(g) for cl in tgt for g in cl["glyphs"]}
    if not kill_ids:
        raise ValueError("这一行没有文字。")

    hit = [r for r in p["rows"] if any(id(g) in kill_ids for g in r["g"])]
    if not hit:
        raise ValueError("没找到这一行的文字。")

    ch = char_of(ip)
    gs_all = [g for cl in tgt for g in cl["glyphs"]]
    text = "".join(ch(g) for g in sorted(
        gs_all, key=lambda g: (-round(g.y0, 2), g.x0)))

    box = {"top": max(g.y1 for g in gs_all),
           "bottom": min(g.y0 for g in gs_all)}
    upper, lower, height = _row_band(content, box)
    if upper is None:
        raise ValueError("这一行缺少完整的上下表格线，暂时不能删。")
    if height <= 1.0:
        raise ValueError("算不出这一行的高度（上下线贴在一起）。")

    col = p.get("col", 0)
    footer_y = _footer_line(rows, bottom_limit, col)
    y_min = (footer_y + 1.0) if footer_y is not None else bottom_limit

    x0 = min(upper["x0"], lower["x0"]) - 1.0
    x1 = max(upper["x1"], lower["x1"]) + 1.0

    code_bytes = {a: fi.code_bytes for a, fi in ip.fonts.items()}
    killed = {(g.op_index, g.char_index) for g in ip.glyphs}

    out_content = _rewrite_text(content, killed, code_bytes)
    out_content = strip_para_marks(out_content)

    out_content = drop_rules(out_content, [lower["y"]], tol=1.5)

    out_content, stat = shift_vectors(out_content, lower["y"] - 4.0, -height,
                                      x0, x1, y_min=y_min, stretch=False)

    hit_ids = {id(r) for r in hit}
    row_para = _row_para_map(paras)
    groups = []
    moved_rows = 0
    for r in rows:
        if id(r) in hit_ids:
            continue
        dy = 0.0
        if (r.get("col", 0) == col and r["y"] < lower["y"] - 0.5
                and r["y"] > y_min):
            dy = height
            moved_rows += 1
        pi = row_para.get(id(r), para_index)
        for (cr, its) in _split_row_by_cell([r], code_bytes, dy=dy):
            groups.append((((pi + 1, cr) if cr is not None else (pi + 1)), its))
    ops = grouped_ops(groups)

    page = doc.resolve(pref)
    page["Contents"] = [
        doc.new_obj(({"Length": len(out_content)}, out_content)),
        doc.new_obj(({"Length": len(ops)}, ops)),
    ]

    from pdfedit import build_pdf
    size_bytes = build_pdf(doc, {}, out_path)

    return {
        "ok": True,
        "page": page_no,
        "para": para_index,
        "gid": gid,
        "text": text,
        "height": round(height, 2),
        "upper": round(upper["y"], 2),
        "lower": round(lower["y"], 2),
        "moved_rows": moved_rows,
        "lines_removed": 1,
        "border_shift": stat,
        "size": size_bytes,
    }

def _cell_as_para(p, cl):
    grow = cl.get("rows") or [p["rows"][cl["row"]]]
    ids = {id(g) for g in cl["glyphs"]}

    sub_rows = []
    rest_rows = []
    for r in grow:
        gs = [g for g in r["g"] if id(g) in ids]
        if gs:
            sub = dict(r)
            sub["g"] = gs
            sub["x0"], sub["x1"] = gs[0].x0, gs[-1].x1
            sub["cols"], sub["maxgap"] = 1, 0.0
            sub_rows.append(sub)
        other = [g for g in r["g"] if id(g) not in ids]
        if other:
            rest = dict(r)
            rest["g"] = other
            rest["x0"] = other[0].x0
            rest["x1"] = other[-1].x1
            rest_rows.append(rest)

    if not sub_rows:
        sub_rows = [dict(grow[0])]

    pseudo = dict(p)
    pseudo.update({
        "rows": sub_rows,
        "left": cl["x0"],
        "right": cl["right"],
        "top": sub_rows[0]["y"] + cl["size"],
        "bottom": sub_rows[-1]["y"],
        "size": cl["size"],
        "gap": cl["size"] * 1.25,
        "table_like": False,
        "_cell": True,
        "_orig_row": grow[0] if len(grow) == 1 else None,
        "_orig_rows": list(grow),
        "_extra_rows": rest_rows,
        "_force_right": cl["right"],
        "_table_x0": p.get("left", cl["x0"]),
        "_table_x1": p.get("right", cl["right"]),
        "_table_y0": p.get("bottom", cl["y0"]),
        "_table_y1": p.get("top", cl["y1"]),
        "_cell_gid": cl.get("gid"),
        "_cell_mark_right": cl.get("mark_right"),
    })
    return pseudo

def _prepare_edit(src_path, page_no, para_index, new_text,
                  orig_text=None, page_text=None, cell=None, size_scale=1.0,
                  merge_right=False):
    doc, pref, content, ip, rows, paras = load_page_model(src_path, page_no)
    if not (0 <= para_index < len(paras)):
        raise ValueError("段落下标超出范围：%d（本页共 %d 段）"
                         % (para_index, len(paras)))

    p = paras[para_index]
    merge_info = None
    if cell is not None:
        _ch = char_of(ip)
        merge_info = None
        if merge_right:
            want = []
            for q in paras:
                if not q.get("table_like"):
                    continue
                cells_q, _ = table_cells(q)
                hit = [cl for cl in cells_q
                       if cl["row"] == cell[0] and cl["col"] == cell[1]]
                if hit:
                    want = [(q, hit[0])]
                    break
        else:
            by_text = []
            if orig_text:
                for q in paras:
                    if not q.get("table_like"):
                        continue
                    cells_q, _ = table_cells(q)
                    for cl in cells_q:
                        if "".join(_ch(g) for g in cl["glyphs"]) == orig_text:
                            by_text.append((q, cl))
            if len(by_text) == 1:
                want = by_text
            else:
                want = []
                for q in paras:
                    if not q.get("table_like"):
                        continue
                    cells_q, _ = table_cells(q)
                    hit = [cl for cl in cells_q
                           if cl["row"] == cell[0] and cl["col"] == cell[1]]
                    if hit:
                        got = "".join(_ch(g) for g in hit[0]["glyphs"])
                        if not orig_text or got == orig_text:
                            want = [(q, hit[0])]
                        break
                if not want and by_text:
                    by_text.sort(key=lambda z: (abs(z[1]["row"] - cell[0]) +
                                                abs(z[1]["col"] - cell[1])))
                    want = by_text[:1]
        if not want:
            raise ValueError("没找到这个单元格（表格结构可能已变化）。")
        q_tbl, cl_base = want[0]
        if merge_right:
            cells_q, _ = table_cells(q_tbl)
            right_cells = sorted(
                [cl for cl in cells_q
                 if cl.get("gid") == cl_base.get("gid")
                 and cl["x0"] > cl_base["x0"] + 1.0],
                key=lambda cl: cl["x0"])
            if not right_cells:
                raise ValueError("这一行右边没有可合并的单元格。")
            nb = right_cells[0]
            rows_u, seen_r = [], set()
            for rr in list(cl_base.get("rows") or []) + list(nb.get("rows") or []):
                if id(rr) not in seen_r:
                    seen_r.add(id(rr))
                    rows_u.append(rr)
            rows_u.sort(key=lambda rr: -rr["y"])
            allg = list(cl_base["glyphs"]) + list(nb["glyphs"])
            box = {"top": max(g.y1 for g in allg),
                   "bottom": min(g.y0 for g in allg)}
            up_r, lo_r, _hh = _row_band(content, box)
            if up_r is not None and lo_r is not None:
                y_lo_m, y_hi_m = lo_r["y"], up_r["y"]
            else:
                sz = max(cl_base.get("size") or 0.0, nb.get("size") or 0.0) or 10.0
                y_lo_m, y_hi_m = box["bottom"] - sz, box["top"] + sz
            merge_info = {
                "x_lo": cl_base["x1"] - 1.5,
                "x_hi": nb["x0"] + 3.0,
                "y_lo": y_lo_m,
                "y_hi": y_hi_m,
            }
            merged = dict(cl_base)
            merged.update({
                "x0": min(cl_base["x0"], nb["x0"]),
                "x1": max(cl_base["x1"], nb["x1"]),
                "y0": min(cl_base["y0"], nb["y0"]),
                "y1": max(cl_base["y1"], nb["y1"]),
                "right": max(cl_base["right"], nb["right"]),
                "size": (max(cl_base.get("size") or 0.0, nb.get("size") or 0.0)
                         or cl_base.get("size")),
                "rows": rows_u,
                "glyphs": allg,
                "mark_right": None,
            })
            cl_base = merged
        p = _cell_as_para(q_tbl, cl_base)
        p["_merge_info"] = merge_info
    elif p.get("table_like"):
        raise ValueError(
            "这块是多列/表格区域（最多 %d 列）。段落重排会按段宽重新折行、"
            "把各列拼成一列，表格结构会被破坏，所以这里不提供整段改写。\n"
            "请点选具体的**单元格**来改，或者用「替换」工具逐处处理。"
            % int(p.get("cols") or 1))
    ch = char_of(ip)
    code_bytes = {a: fi.code_bytes for a, fi in ip.fonts.items()}

    alias = dominant_font(p)
    fi = ip.fonts.get(alias)
    if fi is None:
        raise ValueError("该段没有可用的源字体，无法编辑")

    own_text = para_text(p, ch)
    extra_map = {}
    map_source = "tounicode"
    conflicts = 0
    if not own_text.strip():
        if not (orig_text and orig_text.strip()):
            raise ValueError(
                "这份文档的字体里没有 ToUnicode 映射。\n"
                "可以把段落原文一起提交（orig 参数），我们会按字对齐反推字符映射；"
                "否则请改用「替换」工具逐段处理。")
        extra_map, conflicts = build_aligned_map(p, orig_text)
        map_source = "aligned"

        if page_text and page_text.strip():
            try:
                psize = p["size"] or 12.0
                pmap, _pc = build_aligned_map(
                    {"rows": rows, "size": psize}, page_text)
            except ValueError:
                pmap = {}
            if pmap:
                merged = dict(pmap)
                merged.update(extra_map)
                extra_map = merged
                map_source = "aligned-page"

    size = p["size"] * (size_scale or 1.0)
    first_x = p["rows"][0]["x0"]
    cont_x = min(r["x0"] for r in p["rows"])
    if p.get("_force_right"):
        right = p["_force_right"]
    elif len(p["rows"]) > 1:
        right = max(r["x1"] for r in p["rows"])
    else:
        right = max((r["x1"] for r in rows), default=0.0)
    gap = p["gap"] or (rows[0]["y"] - rows[1]["y"] if len(rows) > 1 else size * 1.6)
    if gap <= 0:
        gap = size * 1.4
    if p.get("_cell") and size_scale and size_scale != 1.0:
        gap = gap * size_scale

    rev = _rev_map(fi)
    miss = {c for c in new_text
            if c != "\n" and not c.isspace()
            and c not in rev and c not in extra_map}
    subset = None
    floor_alias = FALLBACK_ALIAS
    if miss:
        floor_alias = unique_font_alias(doc, pref, FALLBACK_ALIAS)
        cjk_ref, subset = build_cjk_font(doc, {ord(c) for c in miss})
        _attach_font_resource(doc, pref, {floor_alias: cjk_ref})
        subset = subset

    runs = char_runs(new_text, fi, alias, size, subset,
                    extra=extra_map, fonts=ip.fonts,
                    fallback_alias=floor_alias,
                    glyphs=measured_glyphs(p["rows"], char_of(ip), size))
    lines = wrap_runs(runs, first_x, cont_x, right, tol=max(0.5, size * 0.5))

    cols = {q.get("col", 0) for q in paras}
    if len(cols) > 1:
        col = p.get("col", 0)
        same = [q for q in paras if q.get("col", 0) == col]
        shift_x0 = min(q["left"] for q in same) - 2.0
        shift_x1 = max(q["right"] for q in same) + 2.0
    else:
        mb = doc.inherited(pref, "MediaBox")
        pw = (abs(float(mb[2]) - float(mb[0]))
              if isinstance(mb, list) and len(mb) == 4 else 595.32)
        shift_x0, shift_x1 = 6.0, pw - 6.0

    return {
        "doc": doc, "pref": pref, "content": content, "ip": ip,
        "rows": rows, "paras": paras, "p": p,
        "code_bytes": code_bytes, "alias": alias, "fi": fi,
        "size": size, "first_x": first_x, "cont_x": cont_x, "right": right,
        "gap": gap, "lines": lines, "subset": subset, "miss": miss,
        "runs": runs,
        "extra_map": extra_map, "map_source": map_source,
        "conflicts": conflicts, "floor_alias": floor_alias,
        "shift_x0": shift_x0, "shift_x1": shift_x1,
        "merge": merge_info,
    }

def _apply_cell_row_flow(ctx, out_path, page_no, para_index, new_text,
                         lines, delta, bottom_limit=24.0):
    from pdfedit import build_pdf, insert_blank_page

    doc, pref, content, ip = ctx["doc"], ctx["pref"], ctx["content"], ctx["ip"]
    rows, p = ctx["rows"], ctx["p"]
    code_bytes, size, gap = ctx["code_bytes"], ctx["size"], ctx["gap"]
    right, alias = ctx["right"], ctx["alias"]

    gid = p.get("_cell_gid")
    paras = ctx.get("paras") or []
    q = paras[para_index] if 0 <= para_index < len(paras) else None
    if not p.get("_cell") or gid is None or q is None or not q.get("table_like"):
        raise ValueError(
            "这一格放不下：找不到所属的表格行，无法整行搬到下一页。\n"
            "请缩短这一格的文字。")

    paras_ys = [r["y"] for r in q["rows"]]
    q_top, q_bot = max(paras_ys), min(paras_ys)
    q_size = q.get("size") or size or 10.0
    pad = max(q_size * 2.5, 20.0)
    rules_sub = [m for m in table_rules(content)
                 if q_bot - pad <= m["y"] <= q_top + pad]
    rules_sub.sort(key=lambda m: -m["y"])
    if gid < 0 or gid + 1 >= len(rules_sub):
        raise ValueError(
            "这一格放不下：表格行线不完整，无法整行搬到下一页。\n"
            "请缩短这一格的文字。")
    upper_rule = rules_sub[gid]
    rules_moving = rules_sub[gid:]

    mb = doc.inherited(pref, "MediaBox")
    page_w, page_h = 595.32, 842.0
    if isinstance(mb, list) and len(mb) == 4:
        page_w = abs(float(mb[2]) - float(mb[0]))
        page_h = abs(float(mb[3]) - float(mb[1]))
    new_top = page_h - max(40.0, page_h * 0.05)
    min_y = max(bottom_limit, page_h * 0.04)
    block_h = (upper_rule["y"] - rules_moving[-1]["y"]) + delta
    if new_top - block_h < min_y - 1e-6:
        raise ValueError(
            "这一格放不下：整行搬到下一页也放不下（这块要 %.1fpt，新页可用 %.1fpt）。\n"
            "请缩短这一格的文字。" % (block_h, new_top - min_y))
    dy_block = new_top - upper_rule["y"]

    def rule_new_y(j):
        return rules_sub[j]["y"] + dy_block - (delta if j > gid else 0.0)

    tx0 = min(upper_rule["x0"], rules_moving[-1]["x0"]) - 2.0
    tx1 = max(upper_rule["x1"], rules_moving[-1]["x1"]) + 2.0

    def band_of(y):
        if y > upper_rule["y"] + 1.5:
            return None
        for j in range(gid, len(rules_sub) - 1):
            if rules_sub[j + 1]["y"] - 1.5 <= y <= rules_sub[j]["y"] + 1.5:
                return j
        return None

    own = {id(r) for r in p["rows"]}
    skip = {id(r) for r in (p.get("_orig_rows") or [])}
    if p.get("_orig_row") is not None:
        skip.add(id(p["_orig_row"]))
    row_para = _row_para_map(ctx.get("paras"))

    def key_of(r, fallback_pi):
        pi_r = row_para.get(id(r))
        return (pi_r if pi_r is not None else fallback_pi) + 1

    p1_groups = []
    for r in rows:
        if id(r) in own or id(r) in skip:
            continue
        if band_of(r["y"]) is not None:
            continue
        base = key_of(r, para_index)
        for (cr, its) in _split_row_by_cell([r], code_bytes, dy=0.0):
            p1_groups.append((((base, cr) if cr is not None else base), its))
    p1_ops = grouped_ops(p1_groups)

    killed = {(g.op_index, g.char_index) for g in ip.glyphs}
    p1_del = _rewrite_text(content, killed, code_bytes)
    p1_del = strip_empty_text_blocks(p1_del)
    p1_del = strip_para_marks(p1_del)
    y_cut = upper_rule["bottom"] - 0.02
    p1_del, cut_n = _cut_rects(p1_del, x_lo=tx0, x_hi=tx1, y_lo=None, y_hi=y_cut)

    vbars_by_row = {}
    for j in range(gid, len(rules_sub) - 1):
        vbars_by_row[j] = _row_vbars(content, rules_sub[j + 1], rules_sub[j])
    flow_bars_removed = 0
    mi = ctx.get("merge")
    if mi and gid in vbars_by_row:
        before_n = len(vbars_by_row[gid])
        vbars_by_row[gid] = [
            b for b in vbars_by_row[gid]
            if not (mi["x_lo"] - 1.0 <= b[0] + b[1] / 2.0 <= mi["x_hi"] + 1.0)]
        flow_bars_removed = before_n - len(vbars_by_row[gid])

    border_parts = ["q", "0 g", "0 G"]
    for j in range(gid, len(rules_sub)):
        m = rules_sub[j]
        th = max(m["top"] - m["bottom"], 0.3)
        border_parts.append("%s %s %s %s re f" % (
            _fmt_num(m["x0"]), _fmt_num(rule_new_y(j) - th / 2.0),
            _fmt_num(m["x1"] - m["x0"]), _fmt_num(th)))
    for j in range(gid, len(rules_sub) - 1):
        old_top = rules_sub[j]["y"]
        old_bot = rules_sub[j + 1]["y"]
        nt, nb_ = rule_new_y(j), rule_new_y(j + 1)
        for (x, w, y0, h) in vbars_by_row.get(j, []):
            t_new = nt - (old_top - (y0 + h))
            b_new = nb_ + (y0 - old_bot)
            if t_new - b_new > 0.05:
                border_parts.append("%s %s %s %s re f" % (
                    _fmt_num(x), _fmt_num(b_new), _fmt_num(w),
                    _fmt_num(t_new - b_new)))
    border_parts.append("Q")
    border_ops = ("\n".join(border_parts) + "\n").encode("latin-1")

    p2_groups = []
    extra_dy = -delta / 2.0
    for r in (p.get("_extra_rows") or []):
        base = para_index + 1
        for (cr, its) in _split_row_by_cell([r], code_bytes,
                                            dy=(dy_block + extra_dy)):
            p2_groups.append((((base, cr) if cr is not None else base), its))
    for r in rows:
        if id(r) in own or id(r) in skip:
            continue
        j = band_of(r["y"])
        if j is None:
            continue
        dy = (dy_block + extra_dy) if j == gid else (dy_block - delta)
        base = key_of(r, para_index)
        for (cr, its) in _split_row_by_cell([r], code_bytes, dy=dy):
            p2_groups.append((((base, cr) if cr is not None else base), its))

    target_items = []
    y = p["rows"][0]["y"] + dy_block
    for li, ln in enumerate(lines):
        ln_runs = ln["runs"]
        if li < len(lines) - 1 and ln.get("cut"):
            ln_runs = justify(ln, right)
        ln_runs = fit_line({"x": ln["x"], "runs": ln_runs}, right)
        x = ln["x"]
        for (chr_, a, code, w, nb, _fb) in ln_runs:
            if a is None or code is None:
                x += w
                continue
            target_items.append((x, y, a, size, _hex(code, nb)))
            x += w
        y -= gap
    if target_items:
        p2_groups.append(((para_index + 1, right), target_items))

    p2_ops = border_ops + grouped_ops(p2_groups)

    font_src = _font_resources(doc, pref)
    used = set()
    for (_k, its) in p2_groups:
        for it in its:
            used.add(it[2])
    attach = {}
    for a in used:
        v = font_src.get(a)
        if v is None:
            raise ValueError(
                "这一格放不下：搬运需要的字体资源缺失，无法整行搬到下一页。\n"
                "请缩短这一格的文字。")
        attach[a] = v
    new_ref = insert_blank_page(doc, page_no, page_w, page_h)
    if new_ref is None:
        raise ValueError("这一格放不下：无法新建续页。\n请缩短这一格的文字。")
    if attach:
        _attach_font_resource(doc, new_ref, attach)
    new_page = doc.resolve(new_ref)
    new_page["Contents"] = [doc.new_obj(({"Length": len(p2_ops)}, p2_ops))]

    page = doc.resolve(pref)
    old = page.get("Contents")
    for it_ in (old if isinstance(old, list) else
                ([old] if old is not None else [])):
        if isinstance(it_, Ref):
            doc.objects.pop((int(it_[0]), int(it_[1])), None)
    page["Contents"] = [
        doc.new_obj(({"Length": len(p1_del)}, p1_del)),
        doc.new_obj(({"Length": len(p1_ops)}, p1_ops)),
    ]

    size_bytes = build_pdf(doc, {}, out_path)
    return {
        "ok": True,
        "size": size_bytes,
        "page": page_no,
        "para": para_index,
        "chars": len([c for c in new_text if c != "\n"]),
        "lines_before": len(p["rows"]),
        "lines_after": len(lines),
        "shift": round(delta, 2),
        "shifted_rows": 0,
        "border_shift": {"moved": cut_n, "stretched": 0, "y_bot": None},
        "pages_affected": 2,
        "new_pages": 1,
        "last_page": page_no + 1,
        "row_flow": {
            "to_page": page_no + 1,
            "rows": len(rules_moving) - 1,
            "block_height": round(block_h, 2),
        },
        "font": alias,
        "map_source": ctx["map_source"],
        "mapped_chars": len(ctx["extra_map"]),
        "map_conflicts": ctx["conflicts"],
        "fallback_chars": "".join(sorted(ctx["miss"])),
        "removed_bars": flow_bars_removed,
        "merged": bool(mi),
    }

def apply_paragraph_edit(src_path, out_path, page_no, para_index, new_text,
                         bottom_limit=24.0, orig_text=None, page_text=None,
                         cell=None, size_scale=1.0,
                         merge_right=False, row_flow=False):
    ctx = _prepare_edit(src_path, page_no, para_index, new_text,
                        orig_text=orig_text, page_text=page_text, cell=cell,
                        size_scale=size_scale, merge_right=merge_right)
    doc, pref, content, ip = ctx["doc"], ctx["pref"], ctx["content"], ctx["ip"]
    rows, p, code_bytes = ctx["rows"], ctx["p"], ctx["code_bytes"]
    size, lines, gap = ctx["size"], ctx["lines"], ctx["gap"]
    right = ctx["right"]
    alias, miss, subset = ctx["alias"], ctx["miss"], ctx["subset"]
    extra_map = ctx["extra_map"]
    map_source, conflicts = ctx["map_source"], ctx["conflicts"]

    old_n = len(p["rows"])
    new_n = len(lines)
    delta = (new_n - old_n) * gap

    pcol = p.get("col", 0)
    body_rows = [r for r in rows
                 if r["y"] >= bottom_limit - 1 and r.get("col", 0) == pcol]

    footer_y = None
    if len(body_rows) >= 2:
        ys = sorted(r["y"] for r in body_rows)
        diffs = [b - a for a, b in zip(ys, ys[1:])]
        typical = statistics.median(diffs) if diffs else 0.0
        if typical > 0 and (ys[1] - ys[0]) > typical * 3:
            footer_y = ys[0]
            body_rows = [r for r in body_rows if r["y"] > footer_y + 0.5]

    below = [r for r in body_rows if r["y"] < p["bottom"] - 0.5]
    lowest = min((r["y"] for r in body_rows), default=bottom_limit)
    avail = lowest - bottom_limit
    if delta > avail + 1e-6:
        if p.get("_cell") and row_flow:
            return _apply_cell_row_flow(
                ctx, out_path, page_no, para_index, new_text, lines, delta,
                bottom_limit=bottom_limit)
        if p.get("_cell"):
            raise ValueError(
                "这一格放不下：文字变成 %d 行后，整行要加高 %.1fpt，"
                "但页底只剩 %.1fpt。\n"
                "请缩短文字，或先把表格下面的内容往下挪一点。"
                % (new_n, delta, max(0.0, avail)))
        raise ValueError(
            "这一段放不下：重排后本页还需下移 %.1fpt，但页底只剩 %.1fpt。\n"
            "请缩短这段文字，或先手动在末尾插入空白页再分段编辑。"
            % (delta, max(0.0, avail)))

    own = {id(r) for r in p["rows"]}
    skip = {id(r) for r in (p.get("_orig_rows") or [])}
    if p.get("_orig_row") is not None:
        skip.add(id(p["_orig_row"]))

    row_para = _row_para_map(ctx.get("paras"))
    groups = []

    def _emit(pi, its, key=None):
        if its:
            if key is None:
                key = (pi if pi is not None else para_index) + 1
            groups.append((key, its))

    def _emit_row(base, r, dy):
        for (cr, its) in _split_row_by_cell([r], code_bytes, dy=dy):
            _emit(None, its, key=((base, cr) if cr is not None else base))

    extra_dy = -delta / 2.0 if p.get("_cell") else 0.0
    for r in (p.get("_extra_rows") or []):
        _emit_row(para_index + 1, r, extra_dy)
    for r in rows:
        if id(r) in own or id(r) in skip:
            continue
        if r.get("col", 0) != pcol:
            dy = 0.0
        elif r["y"] < bottom_limit - 1 or (
                footer_y is not None and abs(r["y"] - footer_y) < 1.0):
            dy = 0.0
        elif r["y"] < p["bottom"] - 0.5:
            dy = -delta
        else:
            dy = 0.0
        pi_r = row_para.get(id(r))
        base_r = (pi_r if pi_r is not None else para_index) + 1
        _emit_row(base_r, r, dy)

    target_items = []
    y = p["rows"][0]["y"]
    for li, ln in enumerate(lines):
        ln_runs = ln["runs"]
        if li < len(lines) - 1 and ln.get("cut"):
            ln_runs = justify(ln, right)
        ln_runs = fit_line({"x": ln["x"], "runs": ln_runs}, right)
        x = ln["x"]
        for (chr_, a, code, w, nb, _fb) in ln_runs:
            if a is None or code is None:
                x += w
                continue
            target_items.append((x, y, a, size, _hex(code, nb)))
            x += w
        y -= gap
    if p.get("_cell"):
        _emit(None, target_items, key=(para_index + 1, p["_force_right"]))
    else:
        _emit(para_index, target_items)

    ops = grouped_ops(groups)

    border = {"moved": 0, "stretched": 0, "y_bot": None}
    if abs(delta) > 1e-6:
        y_min = (footer_y + 1.0) if footer_y is not None else bottom_limit
        if p.get("_cell"):
            content, border = shift_table_borders(content, p, delta, y_min=y_min)
        else:
            content, border = shift_vectors(
                content, p["bottom"], delta,
                ctx.get("shift_x0", 0.0), ctx.get("shift_x1", 1e9),
                y_min=y_min, stretch=False)

    killed = {(g.op_index, g.char_index) for g in ip.glyphs}
    del_content = _rewrite_text(content, killed, code_bytes)
    del_content = strip_empty_text_blocks(del_content)
    del_content = strip_para_marks(del_content)
    removed_bars = 0
    mi = ctx.get("merge")
    if mi and del_content:
        del_content, removed_bars = _cut_rects(
            del_content, x_lo=mi["x_lo"], x_hi=mi["x_hi"],
            y_lo=mi["y_lo"], y_hi=mi["y_hi"], only_vertical=True)
    page = doc.resolve(pref)
    old = page.get("Contents")
    for it_ in (old if isinstance(old, list) else
                ([old] if old is not None else [])):
        if isinstance(it_, Ref):
            doc.objects.pop((int(it_[0]), int(it_[1])), None)
    page["Contents"] = [
        doc.new_obj(({"Length": len(del_content)}, del_content)),
        doc.new_obj(({"Length": len(ops)}, ops)),
    ]

    from pdfedit import build_pdf
    size_bytes = build_pdf(doc, {}, out_path)

    return {
        "ok": True,
        "size": size_bytes,
        "page": page_no,
        "para": para_index,
        "chars": len([c for c in new_text if c != "\n"]),
        "lines_before": old_n,
        "lines_after": new_n,
        "shift": round(delta, 2),
        "shifted_rows": len(below),
        "border_shift": border,
        "pages_affected": 1,
        "new_pages": 0,
        "last_page": page_no,
        "font": alias,
        "map_source": map_source,
        "mapped_chars": len(extra_map),
        "map_conflicts": conflicts,
        "fallback_chars": "".join(sorted(miss)),
        "size_scale": round(size_scale, 3),
        "removed_bars": removed_bars,
        "merged": bool(mi),
    }

def merge_table_cells(src_path, out_path, page_no, para_index, gid, col,
                      bottom_limit=24.0, orig_text=None, page_text=None):
    doc, pref, content, ip, rows, paras = load_page_model(src_path, page_no)
    if not (0 <= para_index < len(paras)):
        raise ValueError("段号超出范围。")
    p = paras[para_index]
    if not p.get("table_like"):
        raise ValueError("这一段不是表格，不能合并单元格。")
    cells, _cols = table_cells(p)
    tgt = [cl for cl in cells
           if cl.get("gid") == gid and cl.get("col") == col]
    if not tgt:
        raise ValueError("没找到这个单元格（表格结构可能已变化），请刷新后重试。")
    a = tgt[0]
    right_cells = sorted(
        [cl for cl in cells
         if cl.get("gid") == gid and cl["x0"] > a["x0"] + 1.0],
        key=lambda cl: cl["x0"])
    if not right_cells:
        raise ValueError("这一行右边没有可合并的单元格。")
    b = right_cells[0]
    ch = char_of(ip)
    ta = "\n".join(_cell_text_lines(a, ch))
    tb = "\n".join(_cell_text_lines(b, ch))
    new_text = ta + (" " if ta and tb else "") + tb
    if not new_text.strip():
        raise ValueError("两格都没有文字，合并后无法定位边框。")

    res = apply_paragraph_edit(
        src_path, out_path, page_no, para_index, new_text,
        bottom_limit=bottom_limit,
        orig_text=orig_text or new_text, page_text=page_text,
        cell=(a["row"], a["col"]), merge_right=True, row_flow=True)
    res["merged"] = {
        "row": a["row"], "col": a["col"],
        "x0": round(a["x0"], 2), "x1": round(b["x1"], 2),
        "right": round(b["right"], 2),
        "text": new_text,
        "removed_bars": res.get("removed_bars", 0),
    }
    return res

def apply_paragraph_repair(src_path, out_path, page_no, para_index, new_text,
                           orig_text=None, page_text=None, cell=None,
                           max_ratio=0.08):
    ctx = _prepare_edit(src_path, page_no, para_index, new_text,
                        orig_text=orig_text, page_text=page_text, cell=cell)
    doc, pref, content, ip = ctx["doc"], ctx["pref"], ctx["content"], ctx["ip"]
    p = ctx["p"]
    rows = p["rows"]
    size, extra_map = ctx["size"], ctx["extra_map"]

    lines = [[]]
    for r in ctx["runs"]:
        if r[0] == "\n":
            lines.append([])
        else:
            lines[-1].append(r)

    if len(lines) != len(rows):
        raise ValueError("行数从 %d 变成 %d，需要重排"
                         % (len(rows), len(lines)))

    code_bytes = ctx.get("code_bytes") or {a: fi.code_bytes
                                           for a, fi in ip.fonts.items()}
    items = []
    worst = 0.0
    for li, (runs, row) in enumerate(zip(lines, rows)):
        new_w = sum(r[3] for r in runs)
        orig_w = row["x1"] - row["x0"]
        if new_w <= 0.01 or orig_w <= 0.01:
            raise ValueError("第 %d 行变成空的，需要重排" % (li + 1))
        drift = (new_w - orig_w) / orig_w
        worst = max(worst, abs(drift))
        if abs(drift) > max_ratio:
            raise ValueError(
                "第 %d 行宽度变了 %.0f%%（超过 %.0f%% 就不敢原地改了，"
                "否则字会被压扁），需要重排"
                % (li + 1, abs(drift) * 100, max_ratio * 100))
        if any(r[1] is None or r[2] is None for r in runs):
            raise ValueError("这段里有字当前字体排不出来，需要重排")

        scale = orig_w / new_w
        x = row["x0"]
        for (_c, a, code, w, nb, _fb) in runs:
            items.append((x, row["y"], a, size, _hex(code, nb)))
            x += w * scale

    _marks = {g.para_mark for r in rows for g in r["g"]
              if getattr(g, "para_mark", None) is not None}
    old_mark = next(iter(_marks)) if len(_marks) == 1 else None
    _all_marks = {g.para_mark for g in ip.glyphs
                  if getattr(g, "para_mark", None) is not None}
    mark = old_mark if old_mark is not None else (
        (max(_all_marks) + 1) if _all_marks else 1)
    gmark = (mark, p["_force_right"]) if p.get("_cell") else mark
    ops = grouped_ops([(gmark, items)])

    killed = {(g.op_index, g.char_index) for r in rows for g in r["g"]}
    del_content = _rewrite_text(content, killed, code_bytes)
    del_content = strip_empty_text_blocks(del_content)
    if old_mark is not None:
        del_content = strip_para_marks(del_content, only=old_mark)

    page = doc.resolve(pref)
    old = page.get("Contents")
    for it_ in (old if isinstance(old, list) else
                ([old] if old is not None else [])):
        if isinstance(it_, Ref):
            doc.objects.pop((int(it_[0]), int(it_[1])), None)
    page["Contents"] = [
        doc.new_obj(({"Length": len(del_content)}, del_content)),
        doc.new_obj(({"Length": len(ops)}, ops)),
    ]

    from pdfedit import build_pdf
    size_bytes = build_pdf(doc, {}, out_path)
    return {
        "ok": True,
        "mode": "repair",
        "size": size_bytes,
        "page": page_no,
        "para": para_index,
        "chars": len([c for c in new_text if c != "\n"]),
        "max_drift": round(worst, 4),
        "mapped_chars": len(extra_map),
        "lines_before": len(rows),
        "lines_after": len(rows),
        "shift": 0.0,
        "font": ctx["alias"],
        "map_source": ctx["map_source"],
        "pages_affected": 1,
        "new_pages": 0,
        "last_page": page_no,
        "fallback_chars": "",
    }

def list_paragraphs(src_path, page_no=1):
    doc, pref, content, ip, rows, paras = load_page_model(src_path, page_no)
    ch = char_of(ip)
    out = []
    for i, p in enumerate(paras):
        _ptext = para_text(p, ch)
        item = {
            "index": i,
            "text": _ptext if _ptext.strip() else "",
            "lines": len(p["rows"]),
            "size": round(p["size"], 2),
            "gap": round(p["gap"], 2),
            "font": dominant_font(p),
            "table_like": bool(p.get("table_like")),
            "cols": int(p.get("cols") or 1),
            "col": int(p.get("col", 0)),
            "needs_text": not bool(_ptext.strip()),
            "x0": round(min(r["x0"] for r in p["rows"]), 2),
            "y0": round(p["bottom"], 2),
            "x1": round(max(r["x1"] for r in p["rows"]), 2),
            "y1": round(p["rows"][0]["y"] + p["size"], 2),
        }
        if p.get("table_like"):
            cs, _cstarts = table_cells(p)
            item["cells"] = [{
                "row": cl["row"], "col": cl["col"],
                "gid": cl.get("gid", cl["row"]),
                "x0": round(cl["x0"], 2), "y0": round(cl["y0"], 2),
                "x1": round(cl["right"], 2), "y1": round(cl["y1"], 2),
                "text": "".join(ch(g) for g in cl["glyphs"]),
            } for cl in cs]
        item["rows"] = [{
            "x": round(r["x0"], 2),
            "y": round(r["y"], 2),
            "x1": round(r["x1"], 2),
            "size": round(r["size"] or 0, 2),
            "font": (r["fonts"][0] if r.get("fonts") else ""),
            "text": "".join(ch(g) for g in r["g"]),
        } for r in p["rows"]]
        out.append(item)
    return {"ok": True, "page": page_no, "count": len(out), "paragraphs": out}

def _font_resources(doc, pref):
    page = doc.resolve(pref)
    res = doc.resolve(page.get("Resources")) if isinstance(page, dict) else None
    if not isinstance(res, dict):
        return {}
    fonts = doc.resolve(res.get("Font"))
    if not isinstance(fonts, dict):
        return {}
    return {str(k): v for k, v in fonts.items()}

def apply_paragraph_flow(src_path, out_path, page_no, para_index, new_text,
                         orig_text=None, page_text=None,
                         bottom_ratio=0.05, max_new_pages=20, cell=None,
                         max_cascade=20):
    from pdfedit import build_pdf, insert_blank_page

    if cell is not None:
        raise ValueError(
            "单元格不支持跨页重排：表格的行高是固定的，把它撑成两行会毁掉整张表。\n"
            "请把文字缩短到当前列宽能放下的长度。")

    ctx = _prepare_edit(src_path, page_no, para_index, new_text,
                        orig_text=orig_text, page_text=page_text, cell=cell)
    doc, ip, rows, p = ctx["doc"], ctx["ip"], ctx["rows"], ctx["p"]
    code_bytes, size, gap, right = (ctx["code_bytes"], ctx["size"],
                                    ctx["gap"], ctx["right"])
    lines = ctx["lines"]

    refs = doc.page_refs()
    total = len(refs)
    total0 = total

    page_h = 842.0
    mb = doc.inherited(refs[0], "MediaBox")
    if isinstance(mb, list) and len(mb) == 4:
        page_h = abs(float(mb[3]) - float(mb[1]))
    bottom = max(18.0, page_h * bottom_ratio)
    page_w = 595.0
    if isinstance(mb, list) and len(mb) == 4:
        page_w = abs(float(mb[2]) - float(mb[0]))

    for li, ln in enumerate(lines):
        if li < len(lines) - 1 and ln.get("cut"):
            ln["runs"] = justify(ln, right)

    cache = {}

    def model_of(k):
        if k in cache:
            return cache[k]
        if k == page_no:
            m = {"ref": ctx["pref"], "content": ctx["content"],
                 "ip": ip, "rows": rows, "paras": ctx["paras"]}
        else:
            pref_k = refs[k - 1]
            c = read_page_content(doc, pref_k)
            ipk = ContentStreamInterpreter(
                doc, doc.resolve(doc.inherited(pref_k, "Resources")))
            ipk.run(c)
            rows_k, paras_k = build_page_model(ipk.glyphs, rules=page_rules(c),
                                                rule_boxes=table_rules(c))
            m = {"ref": pref_k, "content": c, "ip": ipk,
                 "rows": rows_k, "paras": paras_k}
        m["row_para"] = _row_para_map(m.get("paras"))
        cache[k] = m
        return m

    own = {id(r) for r in p["rows"]}
    para_top_y = p["rows"][0]["y"]
    gaps = [rows[i]["y"] - rows[i + 1]["y"] for i in range(len(rows) - 1)]
    default_gap = gap or (sorted(gaps)[len(gaps) // 2] if gaps else size * 1.6)

    def items_for(k):
        m = model_of(k)
        out = []
        fixed = []
        prev_y = None
        replaced = False
        after_y = None
        for r in m["rows"]:
            if r["y"] < bottom - 1:
                fixed.append(r)
                continue
            if k == page_no and id(r) in own:
                if not replaced:
                    for li, ln in enumerate(lines):
                        out.append({"line": ln, "src": k, "pi": para_index,
                                    "gap": (prev_y - para_top_y) if (li == 0 and prev_y is not None)
                                           else gap})
                    replaced = True
                    after_y = p["rows"][-1]["y"]
                    prev_y = para_top_y - (len(lines) - 1) * gap
                continue
            if after_y is not None:
                g = after_y - r["y"]
                after_y = None
            else:
                g = (prev_y - r["y"]) if prev_y is not None else default_gap
            out.append({"row": r, "gap": g, "src": k,
                        "pi": m["row_para"].get(id(r))})
            prev_y = r["y"]
        return out, fixed

    top_default = max((r["y"] for r in rows), default=page_h - bottom)

    page = page_no
    carry = []
    plan = []
    moved = []
    carry_cut, carry_from = None, None
    while True:
        m = model_of(page)
        items, fixed = items_for(page)
        if carry:
            items = [dict(it) for it in carry] + items

        top = max((r["y"] for r in m["rows"]), default=top_default)
        if carry_cut is not None:
            moved.append((carry_from, carry_cut, page, top - carry_cut))
            carry_cut = None
        placed, spill = [], []
        y = top
        first = True
        for it in items:
            if spill:
                spill.append(it)
                continue
            yy = y if first else y - it["gap"]
            if yy < bottom:
                spill.append(it)
                continue
            placed.append((it, yy))
            y = yy
            first = False

        plan.append((page, placed, fixed))
        if not spill:
            break

        page += 1
        first_row = next((it for it in spill if "row" in it), None)
        if first_row is not None:
            carry_cut, carry_from = first_row["row"]["y"], page - 1
        else:
            carry_cut = None
        if page - page_no > max_cascade:
            raise ValueError(
                "这一段太长：要推动后面 %d 页以上才能放下（上限 %d 页）。\n"
                "请缩短文字；确实需要这么长，可以手动在末尾插入一页再改。"
                % (max_cascade + 1, max_cascade))
        if page > total:
            if page - total > max_new_pages:
                raise ValueError("内容太长：需要新增超过 %d 页，已中止" % max_new_pages)
            insert_blank_page(doc, total, page_w, page_h)
            total += 1
            refs = doc.page_refs()
            cache.pop(page, None)
        carry = spill

    new_line_aliases = set()
    for ln in lines:
        for (_c, a, _code, _w, _nb, _fb) in ln["runs"]:
            if a:
                new_line_aliases.add(a)
    font_src = _font_resources(doc, ctx["pref"])
    floor_alias = ctx.get("floor_alias") or FALLBACK_ALIAS
    font_src.setdefault(floor_alias, None)

    taken = {}
    give = {}
    for (src, cut, dst, dy) in moved:
        if src in taken:
            continue
        ms = model_of(src)
        base = _rewrite_text(ms["content"],
                             {(g.op_index, g.char_index) for g in ms["ip"].glyphs},
                             {a: fi.code_bytes for a, fi in ms["ip"].fonts.items()})
        new_raw, picked = take_vectors(
            base, cut,
            ctx.get("shift_x0", 0.0), ctx.get("shift_x1", 1e9),
            y_min=bottom)
        taken[src] = (new_raw, picked)
        give[dst] = (picked, dy)

    cache_amap = {}

    def _carry_font(doc_, dst_ref, dst_pg, src_pg, alias, model_of_, cache_):
        key = (dst_pg, src_pg, alias)
        if key in cache_:
            return cache_[key]
        ms = model_of_(src_pg)
        res = doc_.resolve(doc_.inherited(ms["ref"], "Resources")) or {}
        fonts = doc_.resolve(res.get("Font")) if isinstance(res, dict) else None
        fref = fonts.get(alias) if isinstance(fonts, dict) else None
        new_name = unique_font_alias(doc_, dst_ref, "%s_p%d" % (alias, src_pg))
        if fref is not None:
            _attach_font_resource(doc_, dst_ref, {new_name: fref})
        cache_[key] = new_name
        return new_name

    for (pg, placed, fixed) in plan:
        m = model_of(pg)
        ref = m["ref"]
        need = {}
        for a in new_line_aliases:
            v = font_src.get(a)
            if v is not None:
                need[a] = v
        if pg == page_no:
            need[floor_alias] = None
        need = {k: v for k, v in need.items() if v is not None}
        if need:
            _attach_font_resource(doc, ref, need)

        cb = {a: fi.code_bytes for a, fi in m["ip"].fonts.items()}
        killed = {(g.op_index, g.char_index) for g in m["ip"].glyphs}

        dys = [yy - it["row"]["y"] for (it, yy) in placed if "row" in it]
        page_dy = dys[-1] if dys else 0.0
        pre_cleaned = pg in taken
        raw, _picked = taken.get(pg, (m["content"], []))
        if abs(page_dy) > 0.01 and raw.strip():
            y_cut = p["bottom"] if pg == page_no else page_h + 1.0
            raw, _sstat = shift_vectors(
                raw, y_cut, -page_dy,
                ctx.get("shift_x0", 0.0), ctx.get("shift_x1", 1e9),
                y_min=bottom, stretch=False)
        del_content = (raw if pre_cleaned
                       else _rewrite_text(raw, killed, cb)) if raw.strip() else b""
        if del_content:
            del_content = strip_empty_text_blocks(del_content)
            del_content = strip_para_marks(del_content)

        groups = []
        _pmarks = {}

        def _add(key, its, right=None):
            if not its:
                return
            pk = (key, right)
            if pk not in _pmarks:
                _pmarks[pk] = len(_pmarks) + 1
            n = _pmarks[pk]
            groups.append(((n, right) if right is not None else n, its))

        def _row_key(it):
            src = it.get("src", pg)
            pi = it.get("pi")
            if pi is None:
                return ("row", id(it["row"]))
            return (src, pi)

        for r in fixed:
            for (cr, its) in _split_row_by_cell([r], cb, dy=0.0):
                _add((pg, m["row_para"].get(id(r))), its, right=cr)
        for (it, yy) in placed:
            if "row" in it:
                src = it.get("src", pg)
                if src == pg:
                    for (cr, its) in _split_row_by_cell(
                            [it["row"]], cb, dy=(yy - it["row"]["y"])):
                        _add(_row_key(it), its, right=cr)
                else:
                    ms = model_of(src)
                    cbs = {a: fi.code_bytes for a, fi in ms["ip"].fonts.items()}
                    amap = {}
                    for g in it["row"]["g"]:
                        if g.font_alias not in amap:
                            amap[g.font_alias] = _carry_font(
                                doc, ref, pg, src, g.font_alias, model_of, cache_amap)
                    for (cr, its) in _split_row_by_cell(
                            [it["row"]], cbs,
                            dy=(yy - it["row"]["y"]), alias_map=amap):
                        _add(_row_key(it), its, right=cr)
            else:
                ln = it["line"]
                line_items = []
                x = ln["x"]
                for (chr_, a, code, w, nb, _fb) in ln["runs"]:
                    if a is None or code is None:
                        x += w
                        continue
                    line_items.append((x, yy, a, size, _hex(code, nb)))
                    x += w
                _add((it.get("src", page_no), it.get("pi", para_index)),
                     line_items)
        ops = grouped_ops(groups)

        page_dict = doc.resolve(ref)
        if del_content:
            old = page_dict.get("Contents")
            olds = old if isinstance(old, list) else (
                [old] if old is not None else [])
            for it_ in olds:
                if isinstance(it_, Ref):
                    doc.objects.pop((int(it_[0]), int(it_[1])), None)
        streams = []
        if del_content:
            streams.append(doc.new_obj(({"Length": len(del_content)}, del_content)))
        streams.append(doc.new_obj(({"Length": len(ops)}, ops)))
        if pg in give:
            rects, gdy = give[pg]
            moved_ops = rect_ops(rects, gdy)
            if moved_ops:
                streams.append(doc.new_obj(
                    ({"Length": len(moved_ops)}, moved_ops)))
        page_dict["Contents"] = streams

    size_bytes = build_pdf(doc, {}, out_path)
    return {
        "ok": True,
        "size": size_bytes,
        "page": page_no,
        "para": para_index,
        "chars": len([c for c in new_text if c != "\n"]),
        "lines_before": len(p["rows"]),
        "lines_after": len(lines),
        "shift": 0.0,
        "pages_affected": len(plan),
        "cascade_pages": plan[-1][0] - page_no,
        "new_pages": total - total0,
        "last_page": plan[-1][0],
        "map_source": ctx["map_source"],
        "mapped_chars": len(ctx["extra_map"]),
        "map_conflicts": ctx["conflicts"],
        "fallback_chars": "".join(sorted(ctx["miss"])),
        "font": ctx["alias"],
    }
