import io
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
EMU = 12700.0

TW = 20.0
USE_PAGE_HINTS = True
MAX_DEPTH = 24
BR_PAGE = "\f"

A4 = (595.28, 841.89)
DEF_MARGIN = 72.0
DEF_HDR = 36.0
DEF_FTR = 36.0
DEF_TAB = 36.0

INLINE_BOX = frozenset(W + t for t in (
    "hyperlink", "ins", "smartTag", "sdt", "sdtContent", "customXml",
    "moveTo", "bdo", "dir"))
BLOCK_BOX = frozenset(W + t for t in ("sdt", "sdtContent", "customXml"))

def _w(el, name, default=None):
    if el is None:
        return default
    v = el.get(W + name)
    return default if v is None else v

def _tw(el, name, default=0.0):
    if el is None:
        return default
    v = el.get(W + name)
    if v is None:
        return default
    try:
        return float(v) / TW
    except (TypeError, ValueError):
        return default

def _int(el, name, default=0):
    if el is None:
        return default
    v = el.get(W + name)
    if v is None:
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        return default

def _flag(el, name=None):
    if el is None:
        return None
    v = el.get(W + "val")
    if v is None:
        return True
    return str(v).lower() not in ("0", "false", "off", "none")

def _hex_rgb(v, default=None):
    if not v or not isinstance(v, str):
        return default
    v = v.strip().lstrip("#")
    if v.lower() == "auto" or len(v) != 6:
        return default
    try:
        return (int(v[0:2], 16) / 255.0, int(v[2:4], 16) / 255.0,
                int(v[4:6], 16) / 255.0)
    except ValueError:
        return default

_HL = {
    "yellow": (1, 1, 0), "green": (0, 1, 0), "cyan": (0, 1, 1),
    "magenta": (1, 0, 1), "blue": (0, 0, 1), "red": (1, 0, 0),
    "darkBlue": (0, 0, .55), "darkCyan": (0, .55, .55),
    "darkGreen": (0, .5, 0), "darkMagenta": (.55, 0, .55),
    "darkRed": (.55, 0, 0), "darkYellow": (.55, .55, 0),
    "darkGray": (.5, .5, .5), "lightGray": (.8, .8, .8),
    "black": (0, 0, 0), "white": (1, 1, 1),
}

class Run:

    __slots__ = ("text", "size", "bold", "italic", "underline", "strike",
                 "color", "hl", "vert", "field", "rstyle", "hr", "image",
                 "anchor")

    def __init__(self):
        self.text = ""
        self.size = 10.5
        self.bold = False
        self.italic = False
        self.underline = False
        self.strike = False
        self.color = (0.0, 0.0, 0.0)
        self.hl = None
        self.vert = None
        self.field = None
        self.rstyle = None
        self.hr = None
        self.image = None
        self.anchor = None

class Para:

    __slots__ = ("runs", "align", "left", "right", "first", "before", "after",
                 "line", "rule", "keep_next", "page_break_before", "outline",
                 "snap", "tabs", "style_id", "number", "mark_size", "anchors")

    def __init__(self):
        self.runs = []
        self.align = "left"
        self.left = 0.0
        self.right = 0.0
        self.first = 0.0
        self.before = 0.0
        self.after = 0.0
        self.line = 1.0
        self.rule = "auto"
        self.keep_next = False
        self.page_break_before = False
        self.outline = None
        self.snap = True
        self.tabs = []
        self.style_id = None
        self.number = None
        self.mark_size = 10.5
        self.anchors = []

    def plain(self):
        return "".join(r.text for r in self.runs)

class Cell:
    __slots__ = ("blocks", "span", "vmerge", "width", "bg", "valign")

    def __init__(self):
        self.blocks = []
        self.span = 1
        self.vmerge = None
        self.width = 0.0
        self.bg = None
        self.valign = "top"

class Row:
    __slots__ = ("cells", "height", "rule", "header")

    def __init__(self):
        self.cells = []
        self.height = 0.0
        self.rule = "atleast"
        self.header = False

class Table:
    __slots__ = ("rows", "grid", "borders", "cell_mar", "align", "style_id")

    def __init__(self):
        self.rows = []
        self.grid = []
        self.borders = {}
        self.cell_mar = [5.4, 5.4, 0.0, 0.0]
        self.align = "left"
        self.style_id = None

class Sect:
    __slots__ = ("w", "h", "top", "bottom", "left", "right", "header_d",
                 "footer_d", "gutter", "grid", "cols", "col_gap", "kind",
                 "header", "footer", "title_pg")

    def __init__(self):
        self.w, self.h = A4
        self.top = self.bottom = DEF_MARGIN
        self.left = self.right = DEF_MARGIN
        self.header_d = DEF_HDR
        self.footer_d = DEF_FTR
        self.gutter = 0.0
        self.grid = 0.0
        self.cols = 1
        self.col_gap = 21.25
        self.kind = "nextPage"
        self.header = None
        self.footer = None
        self.title_pg = False

    def content(self):
        return (self.left + self.gutter, self.w - self.right,
                self.top, self.h - self.bottom)

class Docx:
    def __init__(self):
        self.sections = []
        self.notes = []
        self.fonts = set()
        self.media = {}
        self.tab_stop = DEF_TAB
        self.hint_pages = 0
        self.compress_punct = False
        self.compressed = []

    def all_blocks(self):
        for s in self.sections:
            yield from s["blocks"]

    def note(self, msg):
        if msg not in self.notes and len(self.notes) < 40:
            self.notes.append(msg)

class _Package:
    def __init__(self, data):
        try:
            self.zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise ValueError("不是 docx（zip 都打不开）")
        self.names = {}
        for n in self.zf.namelist():
            self.names[n.lower()] = n
            self.names[posixpath.basename(n).lower()] = n

    def has(self, name):
        return name.lower() in self.names

    def read(self, name):
        real = self.names.get(name.lower())
        if real is None:
            return None
        return self.zf.read(real)

    def xml(self, name):
        raw = self.read(name)
        if raw is None:
            return None
        try:
            return ET.fromstring(raw)
        except ET.ParseError:
            return None

def _rels(pkg, part):
    d, base = posixpath.split(part)
    path = posixpath.join(d, "_rels", base + ".rels")
    root = pkg.xml(path)
    out = {}
    if root is None:
        return out
    for rel in root:
        rid = rel.get("Id")
        target = rel.get("Target") or ""
        mode = rel.get("TargetMode")
        if mode == "External":
            continue
        if target.startswith("/"):
            full = target.lstrip("/")
        else:
            full = posixpath.normpath(posixpath.join(d, target))
        out[rid] = (full, rel.get("Type") or "")
    return out

def _parse_rpr(el):
    d = {}
    if el is None:
        return d
    for c in el:
        tag = c.tag
        if tag == W + "rStyle":
            v = _w(c, "val")
            if v:
                d["rstyle"] = v
        elif tag == W + "sz" or tag == W + "szCs":
            v = _w(c, "val")
            try:
                d.setdefault("size", float(v) / 2.0)
            except (TypeError, ValueError):
                pass
        elif tag == W + "b":
            f = _flag(c)
            if f is not None:
                d["bold"] = f
        elif tag == W + "i":
            f = _flag(c)
            if f is not None:
                d["italic"] = f
        elif tag == W + "u":
            v = _w(c, "val", "single")
            d["underline"] = str(v).lower() != "none"
        elif tag == W + "strike":
            d["strike"] = bool(_flag(c))
        elif tag == W + "vanish":
            if _flag(c):
                d["vanish"] = True
        elif tag == W + "caps":
            if _flag(c):
                d["caps"] = True
        elif tag == W + "color":
            if _w(c, "themeColor"):
                d.setdefault("color", (0, 0, 0))
            else:
                rgb = _hex_rgb(_w(c, "val"), (0, 0, 0))
                if rgb is not None:
                    d["color"] = rgb
        elif tag == W + "highlight":
            rgb = _HL.get(_w(c, "val", ""))
            if rgb is not None:
                d["hl"] = tuple(v for v in rgb)
        elif tag == W + "shd":
            rgb = _hex_rgb(_w(c, "fill"))
            if rgb is not None:
                d["hl"] = rgb
        elif tag == W + "vertAlign":
            v = _w(c, "val", "")
            if v in ("superscript", "subscript"):
                d["vert"] = "sup" if v == "superscript" else "sub"
        elif tag == W + "rFonts":
            ea = _w(c, "eastAsia")
            asc = _w(c, "ascii") or _w(c, "hAnsi")
            if ea:
                d["ea"] = ea
            if asc:
                d["ascii"] = asc
    return d

def _parse_ppr(el, size):
    d = {}
    if el is None:
        return d
    for c in el:
        tag = c.tag
        if tag == W + "jc":
            v = _w(c, "val", "left")
            d["align"] = {"start": "left", "end": "right",
                          "both": "both", "distribute": "distribute",
                          "thaiDistribute": "distribute"}.get(v, v)
        elif tag == W + "ind":
            for key, names in (("left", ("left", "start")),
                               ("right", ("right", "end"))):
                for n in names:
                    if c.get(W + n) is not None:
                        d[key] = _tw(c, n)
            if c.get(W + "firstLine") is not None:
                d["first"] = _tw(c, "firstLine")
            elif c.get(W + "hanging") is not None:
                d["first"] = -_tw(c, "hanging")
            for n in ("leftChars", "startChars"):
                if c.get(W + n) is not None:
                    d["left_chars"] = _int(c, n) / 100.0 * size
            if c.get(W + "firstLineChars") is not None:
                d["first_chars"] = _int(c, "firstLineChars") / 100.0 * size
            elif c.get(W + "hangingChars") is not None:
                d["first_chars"] = -_int(c, "hangingChars") / 100.0 * size
        elif tag == W + "spacing":
            if c.get(W + "before") is not None:
                d["before"] = _tw(c, "before")
            elif c.get(W + "beforeLines") is not None:
                d["before"] = _int(c, "beforeLines") / 100.0 * size * 1.2
            if c.get(W + "after") is not None:
                d["after"] = _tw(c, "after")
            elif c.get(W + "afterLines") is not None:
                d["after"] = _int(c, "afterLines") / 100.0 * size * 1.2
            if c.get(W + "line") is not None:
                rule = _w(c, "lineRule", "auto")
                val = _tw(c, "line")
                d["rule"] = rule
                d["line"] = val / 12.0 if rule == "auto" else val
        elif tag == W + "keepNext":
            d["keep_next"] = bool(_flag(c))
        elif tag == W + "pageBreakBefore":
            d["page_break_before"] = bool(_flag(c))
        elif tag == W + "outlineLvl":
            try:
                d["outline"] = int(_w(c, "val", "9"))
            except (TypeError, ValueError):
                pass
        elif tag == W + "snapToGrid":
            d["snap"] = bool(_flag(c))
        elif tag == W + "numPr":
            nid = c.find(W + "numId")
            ilvl = c.find(W + "ilvl")
            if nid is not None:
                try:
                    d["num_id"] = int(_w(nid, "val", "0"))
                except (TypeError, ValueError):
                    pass
            if ilvl is not None:
                try:
                    d["ilvl"] = int(_w(ilvl, "val", "0"))
                except (TypeError, ValueError):
                    pass
        elif tag == W + "tabs":
            tabs = []
            for t in c.findall(W + "tab"):
                pos = _tw(t, "pos")
                tabs.append((pos, _w(t, "val", "left")))
            if tabs:
                d["tabs"] = tabs
        elif tag == W + "rPr":
            pass
    return d

def _style_chain(styles, sid):
    out = []
    seen = set()
    while sid and sid not in seen and len(out) < 16:
        seen.add(sid)
        st = styles.get(sid)
        if not st:
            break
        out.append(st)
        sid = st.get("basedOn")
    return out

def _roman(n):
    if n <= 0 or n > 3999:
        return str(n)
    vals = ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"),
            (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"),
            (5, "V"), (4, "IV"), (1, "I"))
    out = []
    for v, s in vals:
        while n >= v:
            out.append(s)
            n -= v
    return "".join(out)

def _letters(n, upper=False):
    if n <= 0:
        return str(n)
    s = chr(ord("A") + (n - 1) % 26) * (1 + (n - 1) // 26)
    return s if upper else s.lower()

_RTL = {"decimal": lambda n: str(n),
        "decimalZero": lambda n: "%02d" % n,
        "lowerLetter": lambda n: _letters(n, False),
        "upperLetter": lambda n: _letters(n, True),
        "lowerRoman": lambda n: _roman(n).lower(),
        "upperRoman": lambda n: _roman(n),
        "none": lambda n: ""}

_BULLET = {"\uf0b7": "•", "\uf0a7": "▪", "\uf06c": "●", "\uf0d8": "➢",
           "\uf0e0": "→", "\uf0fc": "✓", "o": "o", "\uf0a8": "◆"}

class Numbering:
    def __init__(self):
        self.levels = {}
        self.counters = {}

    def add_num(self, num_id, abstract, overrides):
        self.levels[num_id] = dict(abstract)
        self.levels[num_id].update(overrides)

    def label(self, num_id, ilvl):
        lvls = self.levels.get(num_id)
        if not lvls:
            return None
        lvl = lvls.get(ilvl) or lvls.get(0)
        if not lvl:
            return None
        cnt = self.counters.setdefault(num_id, {})
        start = lvl.get("start", 1)
        cur = cnt.get(ilvl, start - 1) + 1
        cnt[ilvl] = cur
        for k in list(cnt):
            if k > ilvl:
                del cnt[k]
        fmt = lvl.get("fmt", "decimal")
        if fmt == "bullet":
            ch = lvl.get("text") or "•"
            text = _BULLET.get(ch, ch)
        else:
            text = lvl.get("text") or ""
            for i in range(9, 0, -1):
                if "%%%d" % i in text:
                    n = cur if i - 1 == ilvl else cnt.get(i - 1, 1)
                    text = text.replace("%%%d" % i,
                                        _RTL.get(fmt, str)(n))
            if not text:
                text = _RTL.get(fmt, str)(cur)
        return {"text": text, "left": lvl.get("left", 0.0),
                "hang": lvl.get("hang", 0.0), "size": lvl.get("size"),
                "bold": lvl.get("bold", False)}

def _read_numbering(pkg):
    num = Numbering()
    root = pkg.xml("word/numbering.xml")
    if root is None:
        return num
    abstract = {}
    for an in root.findall(W + "abstractNum"):
        aid = _w(an, "abstractNumId", "")
        lvls = {}
        for lv in an.findall(W + "lvl"):
            try:
                ilvl = int(_w(lv, "ilvl", "0"))
            except (TypeError, ValueError):
                continue
            d = {"start": 1, "fmt": "decimal", "text": "",
                 "left": 0.0, "hang": 0.0}
            st = lv.find(W + "start")
            if st is not None:
                try:
                    d["start"] = int(_w(st, "val", "1"))
                except (TypeError, ValueError):
                    pass
            nf = lv.find(W + "numFmt")
            if nf is not None:
                d["fmt"] = _w(nf, "val", "decimal")
            lt = lv.find(W + "lvlText")
            if lt is not None:
                d["text"] = _w(lt, "val", "")
            pp = lv.find(W + "pPr")
            if pp is not None:
                ind = pp.find(W + "ind")
                if ind is not None:
                    d["left"] = _tw(ind, "left")
                    d["hang"] = _tw(ind, "hanging")
            rp = lv.find(W + "rPr")
            if rp is not None:
                rr = _parse_rpr(rp)
                if "size" in rr:
                    d["size"] = rr["size"]
                if rr.get("bold"):
                    d["bold"] = True
            lvls[ilvl] = d
        abstract[aid] = lvls

    for n in root.findall(W + "num"):
        nid = _w(n, "numId", "")
        ref = n.find(W + "abstractNumId")
        aid = _w(ref, "val", "") if ref is not None else ""
        lvls = abstract.get(aid, {})
        over = {}
        for lo in n.findall(W + "lvlOverride"):
            try:
                ilvl = int(_w(lo, "ilvl", "0"))
            except (TypeError, ValueError):
                continue
            so = lo.find(W + "startOverride")
            lv = lo.find(W + "lvl")
            if lv is not None:
                pass
            if so is not None and ilvl in lvls:
                over[ilvl] = dict(lvls[ilvl])
                try:
                    over[ilvl]["start"] = int(_w(so, "val", "1"))
                except (TypeError, ValueError):
                    pass
        try:
            num.add_num(int(nid), lvls, over)
        except (TypeError, ValueError):
            pass
    return num

def _read_styles(pkg):
    styles = {}
    dp, dr = {}, {}
    root = pkg.xml("word/styles.xml")
    if root is None:
        return styles, dp, dr
    dd = root.find(W + "docDefaults")
    if dd is not None:
        rp = dd.find(W + "rPrDefault/" + W + "rPr")
        if rp is not None:
            dr = _parse_rpr(rp)
        pp = dd.find(W + "pPrDefault/" + W + "pPr")
        if pp is not None:
            dp = _parse_ppr(pp, dr.get("size", 10.5))
    for st in root.findall(W + "style"):
        sid = st.get(W + "styleId")
        if not sid:
            continue
        d = {"type": st.get(W + "type"), "basedOn": None, "p": {}, "r": {}}
        b = st.find(W + "basedOn")
        if b is not None:
            d["basedOn"] = b.get(W + "val")
        pp = st.find(W + "pPr")
        if pp is not None:
            d["p"] = _parse_ppr(pp, 10.5)
        rp = st.find(W + "rPr")
        if rp is not None:
            d["r"] = _parse_rpr(rp)
        styles[sid] = d
    return styles, dp, dr

def _read_sect(el, ctx):
    s = Sect()
    if el is None:
        return s
    pgsz = el.find(W + "pgSz")
    if pgsz is not None:
        w = _tw(pgsz, "w", 0.0)
        h = _tw(pgsz, "h", 0.0)
        if _w(pgsz, "orient") == "landscape" and w < h:
            w, h = h, w
        if w > 1 and h > 1:
            s.w, s.h = w, h
    mar = el.find(W + "pgMar")
    if mar is not None:
        s.top = _tw(mar, "top", DEF_MARGIN)
        s.bottom = _tw(mar, "bottom", DEF_MARGIN)
        s.left = _tw(mar, "left", DEF_MARGIN)
        s.right = _tw(mar, "right", DEF_MARGIN)
        s.header_d = _tw(mar, "header", DEF_HDR)
        s.footer_d = _tw(mar, "footer", DEF_FTR)
        s.gutter = _tw(mar, "gutter", 0.0)
    grid = el.find(W + "docGrid")
    if grid is not None:
        pitch = _tw(grid, "linePitch", 0.0)
        if _w(grid, "type", "default") in ("lines", "linesAndChars",
                                           "snapToChars"):
            s.grid = max(0.0, pitch)
    cols = el.find(W + "cols")
    if cols is not None:
        try:
            s.cols = max(1, int(_w(cols, "num", "1")))
        except (TypeError, ValueError):
            pass
        g = cols.get(W + "space")
        if g is not None:
            try:
                s.col_gap = float(g) / TW
            except ValueError:
                pass
    kind = _w(el.find(W + "type"), "val", "nextPage")
    s.kind = kind or "nextPage"
    tp = el.find(W + "titlePg")
    if tp is not None and _flag(tp):
        s.title_pg = True

    for ref in el.findall(W + "headerReference"):
        if _w(ref, "type", "default") != "default":
            continue
        rid = ref.get(R + "id")
        if rid:
            s.header = _read_part(ctx, rid)
    for ref in el.findall(W + "footerReference"):
        if _w(ref, "type", "default") != "default":
            continue
        rid = ref.get(R + "id")
        if rid:
            s.footer = _read_part(ctx, rid)
    return s

def _read_part(ctx, rid):
    target = ctx.rels.get(rid)
    if not target:
        return None
    root = ctx.pkg.xml(target[0])
    if root is None:
        return None
    return _read_blocks(root, ctx)

def _table_borders(tbl, ctx):
    b = {}
    pr = tbl.find(W + "tblPr")
    style = _w(pr.find(W + "tblStyle"), "val") if pr is not None else None
    grid_style = (style or "").lower() in ("tablegrid", "grid")
    if grid_style:
        for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
            b[side] = (0.5, (0, 0, 0))
    if pr is not None:
        tb = pr.find(W + "tblBorders")
        if tb is not None:
            for side in ("top", "left", "bottom", "right", "insideH",
                         "insideV"):
                e = tb.find(W + side)
                if e is None:
                    continue
                v = _w(e, "val", "single")
                if v in ("none", "nil"):
                    b.pop(side, None)
                    continue
                sz = _tw(e, "sz", 0.0)
                rgb = _hex_rgb(_w(e, "color"), (0, 0, 0))
                b[side] = (max(0.25, sz * 0.125), rgb or (0, 0, 0))
    return b, style

def _read_table(tbl, ctx, depth=0):
    t = Table()
    if depth > 3:
        ctx.doc.note("嵌套表格超过 3 层，已跳过")
        return t
    t.borders, t.style_id = _table_borders(tbl, ctx)

    grid = tbl.find(W + "tblGrid")
    if grid is not None:
        for gc in grid.findall(W + "gridCol"):
            t.grid.append(_tw(gc, "w", 0.0))

    pr = tbl.find(W + "tblPr")
    if pr is not None:
        jc = pr.find(W + "jc")
        if jc is not None:
            t.align = _w(jc, "val", "left")
        cm = pr.find(W + "tblCellMar")
        if cm is not None:
            for i, side in enumerate(("left", "right", "top", "bottom")):
                e = cm.find(W + side)
                if e is not None:
                    t.cell_mar[i] = _tw(e, "w", t.cell_mar[i])

    for tr in tbl.findall(W + "tr"):
        row = Row()
        trpr = tr.find(W + "trPr")
        if trpr is not None:
            h = trpr.find(W + "trHeight")
            if h is not None:
                row.height = _tw(h, "val", 0.0)
                row.rule = _w(h, "hRule", "atleast") or "atleast"
            if _flag(trpr.find(W + "tblHeader")):
                row.header = True
        ci = 0
        for tc in tr.findall(W + "tc"):
            cell = Cell()
            tcpr = tc.find(W + "tcPr")
            if tcpr is not None:
                gs = tcpr.find(W + "gridSpan")
                if gs is not None:
                    try:
                        cell.span = max(1, int(_w(gs, "val", "1")))
                    except (TypeError, ValueError):
                        pass
                vm = tcpr.find(W + "vMerge")
                if vm is not None:
                    cell.vmerge = "restart" if _w(vm, "val") == "restart" \
                        else "continue"
                shd = tcpr.find(W + "shd")
                if shd is not None:
                    cell.bg = _hex_rgb(_w(shd, "fill"))
                va = tcpr.find(W + "vAlign")
                if va is not None:
                    cell.valign = _w(va, "val", "top")
            width = 0.0
            if tcpr is not None:
                tw = tcpr.find(W + "tcW")
                if tw is not None and _w(tw, "type", "dxa") == "dxa":
                    width = _tw(tw, "w", 0.0)
            if width <= 0:
                width = sum(t.grid[ci:ci + cell.span]) if t.grid else 0.0
            cell.width = width
            cell.blocks = _read_blocks(tc, ctx, depth + 1)
            row.cells.append(cell)
            ci += cell.span
        t.rows.append(row)
    if not t.grid and t.rows:
        t.grid = [c.width or 0.0 for c in t.rows[0].cells]
    return t

def _read_doc_media(pkg, ctx):
    root = pkg.xml("word/_rels/document.xml.rels")
    if root is None:
        return
    for rel in root:
        rid = rel.get("Id")
        target = rel.get("Target") or ""
        if not rid or not target or "media/" not in target.lower():
            continue
        path = posixpath.normpath(posixpath.join("word", target))
        data = pkg.read(path)
        if data:
            ctx.doc.media[rid] = (data, posixpath.splitext(path)[1].lower())

def _read_drawing(el, ctx):
    inline = el.find(".//" + WP + "inline")
    node = inline if inline is not None else el.find(".//" + WP + "anchor")
    if node is None:
        return None

    w = h = 0.0
    ext = node.find(WP + "extent")
    if ext is not None:
        try:
            w = int(ext.get("cx") or 0) / EMU
            h = int(ext.get("cy") or 0) / EMU
        except (TypeError, ValueError):
            w = h = 0.0
    if w <= 0 or h <= 0:
        ctx.doc.note("图片：没有尺寸信息，已跳过")
        return None

    blip = node.find(".//" + A + "blip")
    rid = blip.get(R + "embed") if blip is not None else None
    data, name = ctx.doc.media.get(rid, (None, None)) if rid else (None, None)
    if not data:
        ctx.doc.note("图片：找不到图像数据，已跳过")
        return None

    img = {"w": w, "h": h, "data": data, "ext": name}
    if inline is None:
        img["anchor"] = _read_anchor(node)
    return img

def _read_anchor(el):
    def _pos(node, default_rel):
        if node is None:
            return {"rel": default_rel, "off": 0.0, "align": ""}
        off = 0.0
        no = node.find(WP + "posOffset")
        if no is not None and (no.text or "").strip():
            try:
                off = int(no.text) / EMU
            except ValueError:
                off = 0.0
        na = node.find(WP + "align")
        return {"rel": (node.get("relativeFrom") or default_rel),
                "off": off,
                "align": (na.text or "").strip() if na is not None else ""}

    wraps = {"wrapNone": "none", "wrapSquare": "square",
             "wrapTight": "tight", "wrapThrough": "through",
             "wrapTopAndBottom": "topAndBottom"}
    wrap, side = "none", "bothSides"
    dist = [0.0, 0.0, 0.0, 0.0]
    for tag, name in wraps.items():
        node = el.find(WP + tag)
        if node is None:
            continue
        wrap = name
        side = node.get("wrapText") or "bothSides"
        for i, k in enumerate(("distT", "distB", "distL", "distR")):
            try:
                dist[i] = int(node.get(k) or 0) / EMU
            except ValueError:
                dist[i] = 0.0
        break

    hpos = _pos(el.find(WP + "positionH"), "margin")
    vpos = _pos(el.find(WP + "positionV"), "paragraph")

    return {
        "h": hpos,
        "v": vpos,
        "wrap": wrap,
        "side": side,
        "dist": dist,
        "behind": el.get("behindDoc") == "1",
        "fixed": hpos["rel"] in ("page", "margin", "leftMargin",
                                 "rightMargin", "insideMargin",
                                 "outsideMargin"),
    }

def _pos_rel(node, default):
    return (node.get("relativeFrom") or default) if node is not None else default

def _vml_hr(el):
    for node in el.iter():
        tag = node.tag
        if not (tag.endswith("}rect") or tag.endswith("}line")
                or tag.endswith("}shape")):
            continue
        hr = node.get("{urn:schemas-microsoft-com:office:office}hr")
        if hr not in ("t", "true"):
            continue
        style = node.get("style") or ""
        h = 1.0
        m = re.search(r"height:\s*([\d.]+)\s*pt", style)
        if m:
            try:
                h = float(m.group(1))
            except ValueError:
                pass
        rgb = _hex_rgb(node.get("fillcolor"), (0.63, 0.63, 0.63))
        return (max(0.25, h), rgb)
    return None

def _read_run(r, rbase, out, state, ctx):
    rpr = r.find(W + "rPr")
    props = dict(rbase)
    if rpr is not None:
        direct = _parse_rpr(rpr)
        rs = direct.pop("rstyle", None)
        if rs:
            for st in reversed(_style_chain(ctx.styles, rs)):
                props.update(st["r"])
        props.update(direct)
    if props.get("vanish"):
        return
    size = props.get("size", 10.5)

    def make(text, field=None):
        if text is None:
            return
        if text:
            text = text.replace("\xa0", " ").replace("\u202f", " ") \
                       .replace("\u2009", " ").replace("\u2007", " ")
        if not text and field is None:
            return
        run = Run()
        run.text = text
        run.size = size
        run.bold = bool(props.get("bold"))
        run.italic = bool(props.get("italic"))
        run.underline = bool(props.get("underline"))
        run.strike = bool(props.get("strike"))
        run.color = props.get("color", (0, 0, 0))
        run.hl = props.get("hl")
        run.vert = props.get("vert")
        run.field = field
        out.append(run)

    for c in r:
        tag = c.tag
        if tag == W + "t":
            text = "".join(c.itertext())
            if props.get("caps"):
                text = text.upper()
            make(text)
        elif tag == W + "br":
            make(BR_PAGE if _w(c, "type") == "page" else "\n")
        elif tag == W + "cr":
            make("\n")
        elif tag == W + "tab":
            make("\t")
        elif tag == W + "lastRenderedPageBreak" and ctx.use_hints:
            ctx.doc.hint_pages += 1
            make(BR_PAGE)
        elif tag == W + "noBreakHyphen":
            make("-")
        elif tag == W + "sym":
            try:
                make(chr(int(_w(c, "char", "0"), 16)))
            except (TypeError, ValueError):
                pass
        elif tag == W + "fldChar":
            kind = _w(c, "fldCharType", "")
            if kind == "begin":
                state["instr"] = ""
                state["skip"] = False
            elif kind == "separate":
                ins = (state.get("instr") or "").upper()
                state["field"] = ("PAGE" if "PAGE" in ins and
                                  "NUMPAGES" not in ins else
                                  "NUMPAGES" if "NUMPAGES" in ins else None)
                state["skip"] = state["field"] is not None
            elif kind == "end":
                state["instr"] = None
                state["skip"] = False
                state["field"] = None
        elif tag == W + "instrText":
            if state.get("instr") is not None:
                state["instr"] = (state["instr"] or "") + "".join(
                    c.itertext())
        elif tag in (W + "pict", W + "drawing", W + "object"):
            hr = _vml_hr(c)
            if hr is not None:
                run = Run()
                run.text = ""
                run.size = size
                run.color = hr[1]
                run.hr = hr
                out.append(run)
            elif tag == W + "drawing":
                img = _read_drawing(c, ctx)
                if img is not None:
                    run = Run()
                    run.text = ""
                    run.size = size
                    if img.get("anchor"):
                        run.anchor = (img, img.pop("anchor"))
                    else:
                        run.image = img
                    out.append(run)
            else:
                ctx.doc.note("图形对象（非图片）：已跳过")

def _read_runs(parent, ctx, rbase, depth=0):
    out = []
    state = {"instr": None, "skip": False, "field": None}

    def walk(el, base, dep):
        for c in el:
            tag = c.tag
            if tag == W + "r":
                if state.get("skip"):
                    run_holder = []
                    _read_run(c, base, run_holder, state, ctx)
                    continue
                _read_run(c, base, out, state, ctx)
                if state.get("skip") and state.get("field"):
                    size = base.get("size", 10.5)
                    run = Run()
                    run.text = "1"
                    run.size = size
                    run.field = state["field"]
                    out.append(run)
            elif tag == W + "fldSimple":
                instr = (c.get(W + "instr") or "").upper()
                if "PAGE" in instr or "NUMPAGES" in instr:
                    size = base.get("size", 10.5)
                    run = Run()
                    run.text = "1"
                    run.size = size
                    run.field = ("NUMPAGES" if "NUMPAGES" in instr
                                 else "PAGE")
                    out.append(run)
                elif dep < MAX_DEPTH:
                    walk(c, base, dep + 1)
            elif tag in INLINE_BOX:
                if dep < MAX_DEPTH:
                    walk(c, base, dep + 1)
            elif tag in (W + "del", W + "moveFrom"):
                continue
    walk(parent, rbase, depth)
    return out

def _read_para(p, ctx):
    para = Para()
    ppr_el = p.find(W + "pPr")
    sid = None
    if ppr_el is not None:
        sid = _w(ppr_el.find(W + "pStyle"), "val")
    para.style_id = sid

    rbase = dict(ctx.defaults_r)
    for st in reversed(_style_chain(ctx.styles, sid)):
        rbase.update(st["r"])
    if ppr_el is not None:
        mr = ppr_el.find(W + "rPr")
        if mr is not None:
            rbase.update(_parse_rpr(mr))
    para.mark_size = rbase.get("size", 10.5)

    pbase = dict(ctx.defaults_p)
    for st in reversed(_style_chain(ctx.styles, sid)):
        pbase.update(st["p"])
    if ppr_el is not None:
        pbase.update(_parse_ppr(ppr_el, para.mark_size))

    if "left_chars" in pbase and "left" not in pbase:
        para.left = pbase["left_chars"]
    else:
        para.left = pbase.get("left", 0.0)
    if "first_chars" in pbase and "first" not in pbase:
        para.first = pbase["first_chars"]
    else:
        para.first = pbase.get("first", 0.0)
    para.right = pbase.get("right", 0.0)
    para.align = pbase.get("align", "left")
    para.before = pbase.get("before", 0.0)
    para.after = pbase.get("after", 0.0)
    para.line = pbase.get("line", 1.0)
    para.rule = pbase.get("rule", "auto")
    para.keep_next = bool(pbase.get("keep_next"))
    para.page_break_before = bool(pbase.get("page_break_before"))
    para.outline = pbase.get("outline")
    para.snap = pbase.get("snap", True)
    para.tabs = pbase.get("tabs") or []

    nid = pbase.get("num_id")
    if nid is not None and nid != 0:
        lab = ctx.numbering.label(nid, pbase.get("ilvl", 0))
        if lab:
            if "left" not in pbase and "left_chars" not in pbase:
                para.left = lab["left"]
            if "first" not in pbase and "first_chars" not in pbase:
                para.first = 0.0
                lab["x"] = lab["left"] - lab["hang"]
            else:
                lab["x"] = para.left + para.first
            para.number = lab

    para.runs = _read_runs(p, ctx, rbase)
    if any(getattr(r, "anchor", None) for r in para.runs):
        keep = []
        for r in para.runs:
            if getattr(r, "anchor", None):
                para.anchors.append(r.anchor)
                continue
            keep.append(r)
        para.runs = keep
    return para

def _read_blocks(parent, ctx, depth=0):
    out = []
    for el in parent:
        tag = el.tag
        if tag == W + "p":
            out.append(_read_para(el, ctx))
        elif tag == W + "tbl":
            out.append(_read_table(el, ctx, depth))
        elif tag in BLOCK_BOX and depth < MAX_DEPTH:
            out.extend(_read_blocks(el, ctx, depth + 1))
        elif tag in (W + "bookmarkStart", W + "bookmarkEnd", W + "commentRangeStart",
                     W + "commentRangeEnd", W + "proofErr"):
            continue
    return out

def _read_body(body, ctx):
    sections = []
    buf = []
    final = None
    for el in body:
        tag = el.tag
        if tag == W + "p":
            buf.append(_read_para(el, ctx))
            sp = el.find(W + "pPr/" + W + "sectPr")
            if sp is not None:
                sections.append({"sect": _read_sect(sp, ctx), "blocks": buf})
                buf = []
        elif tag == W + "tbl":
            buf.append(_read_table(el, ctx))
        elif tag == W + "sectPr":
            final = _read_sect(el, ctx)
        elif tag in BLOCK_BOX:
            buf.extend(_read_blocks(el, ctx))
    if buf or not sections:
        sections.append({"sect": final or Sect(), "blocks": buf})
    return sections

class _Ctx:
    def __init__(self, pkg, use_hints=True):
        self.pkg = pkg
        self.use_hints = use_hints
        self.doc = Docx()
        self.styles, self.defaults_p, self.defaults_r = _read_styles(pkg)
        self.numbering = _read_numbering(pkg)
        self.rels = _rels(pkg, "word/document.xml")

def read(src, use_hints=None):
    if isinstance(src, (bytes, bytearray)):
        data = bytes(src)
    else:
        with open(src, "rb") as fp:
            data = fp.read()
    pkg = _Package(data)
    ctx = _Ctx(pkg, USE_PAGE_HINTS if use_hints is None else bool(use_hints))
    root = pkg.xml("word/document.xml")
    if root is None:
        if not pkg.has("word/document.xml"):
            raise ValueError("docx 里没有 word/document.xml")
        raise ValueError("word/document.xml 不是合法 XML（文件可能已损坏）")
    body = root.find(W + "body")
    if body is None:
        raise ValueError("document.xml 里没有 body")
    _read_doc_media(pkg, ctx)
    ctx.doc.sections = _read_body(body, ctx)

    settings = pkg.xml("word/settings.xml")
    if settings is not None:
        cs = settings.find(W + "characterSpacingControl")
        if cs is not None:
            ctx.doc.compress_punct = \
                _w(cs, "val", "") in ("compressPunctuation",
                                      "compressPunctuationAndJapaneseKana")
        dz = settings.find(W + "defaultTabStop")
        if dz is not None:
            ctx.doc.tab_stop = _tw(dz, "val", DEF_TAB)
    return ctx.doc

def dump(src, limit=40):
    d = read(src)
    lines = []
    for si, sec in enumerate(d.sections):
        s = sec["sect"]
        lines.append("[节 %d] 页面 %.1f×%.1f 边距 上%.1f 下%.1f 左%.1f 右%.1f"
                     " 网格%.1f" % (si + 1, s.w, s.h, s.top, s.bottom,
                                    s.left, s.right, s.grid))
        for b in sec["blocks"]:
            if isinstance(b, Para):
                fmt = "%s sz%.1f x%.1f/%s" % (b.align, b.mark_size, b.left,
                                              b.rule)
                num = (b.number["text"] + " ") if b.number else ""
                lines.append("  段[%s] %s%s" % (fmt, num, b.plain()[:70]))
            elif isinstance(b, Table):
                lines.append("  表 %d×%d 列宽 %s" % (
                    len(b.rows), len(b.grid),
                    ",".join("%.0f" % g for g in b.grid)))
    if d.notes:
        lines.append("备注：" + "；".join(d.notes))
    return "\n".join(lines[:limit])

if __name__ == "__main__":
    import sys
    print(dump(sys.argv[1]))
