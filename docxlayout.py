from pdfreflow import NO_LINE_END, NO_LINE_START

TOL = 0.35
MAX_HANG = 1
BIG = 1e9

def is_cjk(ch):
    o = ord(ch)
    return (0x2E80 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF
            or 0xFE30 <= o <= 0xFE4F or 0xFF00 <= o <= 0xFFEF
            or 0x20000 <= o <= 0x2FA1F)

PUNCT = frozenset(
    "，。、；：？！…—～·．「」『』（）【】《》〈〉“”‘’"
    "﹐﹑﹒﹔﹕﹖﹗"
)

def is_punct(ch):
    return ch in PUNCT

class Item:

    __slots__ = ("x", "y", "w", "text", "run", "size", "sx")

    def __init__(self, x, y, w, text, run, size, sx=1.0):
        self.x = x
        self.y = y
        self.w = w
        self.text = text
        self.run = run
        self.size = size
        self.sx = sx

    def __repr__(self):
        return "Item(%.1f,%.1f,'%s')" % (self.x, self.y, self.text)

class Page:
    __slots__ = ("w", "h", "sect", "items", "fills", "strokes", "images", "no",
                 "images_front")

    def __init__(self, w, h, sect, no):
        self.w = w
        self.h = h
        self.sect = sect
        self.items = []
        self.fills = []
        self.strokes = []
        self.images = []
        self.images_front = []
        self.no = no

    def text(self):
        return "".join(i.text for i in self.items)

class Frame:

    __slots__ = ("x0", "x1", "top", "bottom")

    def __init__(self, x0, x1, top, bottom):
        self.x0 = x0
        self.x1 = x1
        self.top = top
        self.bottom = bottom

    @property
    def width(self):
        return self.x1 - self.x0

class Flow:
    def __init__(self, m, doc=None):
        self.m = m
        self.doc = doc
        self.pages = []
        self.cur = None
        self.y = 0.0
        self.frame = None
        self.sect = None
        self.emit = True
        self.tab_stop = getattr(doc, "tab_stop", 36.0) if doc else 36.0
        self.col_frames = None
        self.col_i = 0
        self.hint_mode = bool(getattr(doc, "hint_pages", 0))
        self.compress_punct = bool(getattr(doc, "compress_punct", False))
        self.locked = False
        self.obs = []

    def new_page(self):
        if not self.emit:
            return
        self.cur = Page(self.sect.w, self.sect.h, self.sect,
                        len(self.pages) + 1)
        self.pages.append(self.cur)
        self.col_i = 0
        if self.col_frames:
            self.frame = self.col_frames[0]
        self.y = self.frame.top
        self.obs = []

    def _page_fresh(self):
        return self.cur is not None and abs(self.y - self.frame.top) < 0.01

    def _line_height(self, size, p):
        m = self.m
        natural = m.natural(size)
        if p.rule == "exact":
            h = max(p.line, 0.0)
        elif p.rule == "atleast":
            h = max(p.line, natural)
        else:
            h = natural * max(p.line, 0.0)
        grid = self.sect.grid if self.sect else 0.0
        if grid > 0.5 and p.snap and p.rule == "auto":
            base = max(1, int(natural / grid + 0.999)) * grid
            h = max(base, grid * max(p.line, 0.0))
        return h

    def layout_blocks(self, blocks, frame):
        for b in blocks:
            name = type(b).__name__
            if name == "Para":
                self.layout_para(b, frame)
            elif name == "Table":
                self.layout_table(b, frame)

    def layout_para(self, p, frame=None):
        lock = frame is not None and frame is not self.frame
        old = self.locked
        if lock:
            self.locked = True
        elif frame is None:
            frame = self.frame
        try:
            self._layout_para(p, frame)
        finally:
            self.locked = old

    def _line_x(self, p, fr, idx):
        x = fr.x0 + p.left + (p.first if idx == 0 else 0.0)
        return max(x, fr.x0)

    def _anchor_rect(self, im, an, fr, para_top):
        sect = self.sect
        w, h = im["w"], im["h"]

        hp = an.get("h") or {}
        rel = hp.get("rel") or "margin"
        off = hp.get("off") or 0.0
        al = hp.get("align") or ""
        if rel == "page":
            b0, b1 = 0.0, sect.w
        elif rel == "rightMargin":
            b0, b1 = fr.x1 - w, fr.x1 - w
            off = -off
        elif rel in ("leftMargin", "insideMargin", "outsideMargin",
                     "margin", "column", "character"):
            b0, b1 = fr.x0, fr.x1
        else:
            b0, b1 = fr.x0, fr.x1
        if al == "center":
            x = b0 + (b1 - b0 - w) / 2.0
        elif al == "right":
            x = b1 - w - off
        else:
            x = b0 + off

        vp = an.get("v") or {}
        vrel = vp.get("rel") or "paragraph"
        voff = vp.get("off") or 0.0
        val = vp.get("align") or ""
        if vrel == "page":
            c0, c1 = 0.0, sect.h
        elif vrel == "bottomMargin":
            c0, c1 = fr.bottom - h, fr.bottom - h
            voff = -voff
        elif vrel in ("paragraph", "line", "character"):
            c0, c1 = para_top, fr.bottom
        else:
            c0, c1 = fr.top, fr.bottom
        if val == "center":
            y = c0 + (c1 - c0 - h) / 2.0
        elif val == "bottom":
            y = c1 - h - voff
        else:
            y = c0 + voff
        return x, y

    def _place_anchors(self, p, fr):
        anchors = getattr(p, "anchors", None)
        if not anchors or not self.emit or self.cur is None or self.locked:
            return
        for im, an in anchors:
            x, y = self._anchor_rect(im, an, fr, self.y)
            w, h = im["w"], im["h"]
            if w <= 0 or h <= 0:
                continue
            bucket = self.cur.images if an.get("behind") else \
                self.cur.images_front
            bucket.append((x, y, w, h, im["data"]))

            wrap = an.get("wrap") or "none"
            if wrap == "none":
                continue
            dT, dB, dL, dR = (an.get("dist") or [0.0, 0.0, 0.0, 0.0])
            if wrap == "topAndBottom":
                if y <= self.y + 1.0 and y + h + dB > self.y:
                    self.y = min(fr.bottom, y + h + dB)
                continue
            self.obs.append({
                "x0": x, "y0": y - dT, "x1": x + w, "y1": y + h + dB,
                "wrap": wrap, "side": an.get("side") or "bothSides",
                "distL": dL, "distR": dR,
            })

    def _wrap_bounds(self, fr, p, heights):
        obs = [o for o in self.obs if o["y1"] > o["y0"]]
        if not obs:
            return None
        bands = []
        y = self.y
        for h in heights:
            bands.append((y, y + h))
            y += h
        if not bands:
            return None

        def bounds(no):
            left = fr.x0 + p.left + (p.first if no == 0 else 0.0)
            right = fr.x1 - p.right
            if no < len(bands):
                t0, t1 = bands[no]
                for o in obs:
                    if o["y1"] <= t0 or o["y0"] >= t1:
                        continue
                    if o["x1"] <= left or o["x0"] >= right:
                        continue
                    side = o.get("side") or "bothSides"
                    dl = o.get("distL") or 0.0
                    dr = o.get("distR") or 0.0
                    if side == "left":
                        nl, nr = left, min(right, o["x0"] - dl)
                    elif side == "right":
                        nl, nr = max(left, o["x1"] + dr), right
                    else:
                        room_l = o["x0"] - dl - left
                        room_r = right - (o["x1"] + dr)
                        if room_l >= room_r:
                            nl, nr = left, min(right, o["x0"] - dl)
                        else:
                            nl, nr = max(left, o["x1"] + dr), right
                    if nr - nl > max(6.0, p.mark_size * 0.6):
                        left, right = nl, nr
            return left, right

        return bounds

    def _layout_para(self, p, frame):
        m = self.m
        fr = frame if self.locked else self.frame
        avail_left = fr.x0 + p.left
        right = fr.x1 - p.right
        first_x = max(avail_left + p.first, fr.x0)
        atoms = self._atoms(p)
        if self.compress_punct:
            self._compress(atoms)
        limit = right - avail_left
        for a in atoms:
            if a[0] == "img" and a[2] > limit > 0:
                k = limit / a[2]
                a[1] = a[1] * k
                a[2] = limit
        lines = self._break(atoms, first_x, avail_left, right)

        if p.number and lines:
            lines[0]["number"] = p.number

        heights = self._heights(lines, p)

        if not self._page_fresh():
            self.y += p.before

        if p.keep_next and self.emit and self.cur is not None:
            total = sum(heights)
            if self.y > 0 and self.y + total > fr.bottom + TOL:
                self._break_page()
                self.y = max(self.y, fr.top) + p.before

        if p.page_break_before and not self._page_fresh():
            self._break_page()

        if getattr(p, "anchors", None):
            cur_fr = frame if self.locked else self.frame
            self._place_anchors(p, cur_fr)
            bounds = self._wrap_bounds(cur_fr, p, heights)
            for _ in range(2 if bounds is not None else 0):
                lines = self._break(atoms, first_x, avail_left, right,
                                    bounds=bounds)
                if p.number and lines:
                    lines[0]["number"] = p.number
                heights = self._heights(lines, p)
                nb = self._wrap_bounds(cur_fr, p, heights)
                if nb is None:
                    break
                bounds = nb

        if self.hint_mode and not self.locked:
            for k in range(len(lines)):
                fr = self.frame
                right = fr.x1 - p.right
                self._place(lines[k], k, len(lines), fr, p, right, first_x,
                            heights[k])
            self.y += p.after
            return

        i = 0
        guard = 0
        while i < len(lines):
            guard += 1
            if guard > len(lines) * 3 + 16:
                break
            fr = frame if self.locked else self.frame
            right = fr.x1 - p.right
            room, yy = 0, self.y
            for h in heights[i:]:
                if yy + h > fr.bottom + TOL:
                    break
                yy += h
                room += 1
            left = len(lines) - i

            if room >= left:
                for k in range(i, len(lines)):
                    self._place(lines[k], k, len(lines), fr, p, right,
                                first_x, heights[k])
                i = len(lines)
                continue

            if room == 0:
                if self._page_fresh() or self.locked:
                    self._place(lines[i], i, len(lines), fr, p, right,
                                first_x, heights[i])
                    i += 1
                else:
                    self._break_page()
                continue

            if i == 0 and room == 1 and left >= 2 and not self._page_fresh():
                self._break_page()
                continue

            take = room
            if left - take == 1 and take >= 2:
                take -= 1
            for k in range(i, i + take):
                self._place(lines[k], k, len(lines), fr, p, right, first_x,
                            heights[k])
            i += take
            self._break_page()

        self.y += p.after

    def _place(self, ln, idx, total, fr, p, right, first_x, h):
        if ln.get("wrap_right") is not None:
            right = ln["wrap_right"]
        else:
            ln["x"] = self._line_x(p, fr, idx)
        self._draw_line(ln, fr, p, idx, total, right, first_x)
        self.y += h
        if ln.get("page") and idx < total - 1 and not self._page_fresh():
            self._fit_page(fr)
            self._break_page()

    def _fit_page(self, fr, min_scale=0.85):
        if self.cur is None or self.emit is False:
            return
        top = fr.top
        used = self.y - top
        avail = fr.bottom - top
        if used <= avail + 0.5 or used <= 0:
            return
        k = max(min_scale, avail / used)
        if k < 0.995 and self.doc is not None:
            self.doc.compressed.append((len(self.pages), k))
        for it in self.cur.items:
            it.y = top + (it.y - top) * k
        for i, (x, y, w, hh, rgb) in enumerate(self.cur.fills):
            self.cur.fills[i] = (x, top + (y - top) * k, w, hh * k, rgb)
        for i, (x, y, w, hh, rgb, lw) in enumerate(self.cur.strokes):
            self.cur.strokes[i] = (x, top + (y - top) * k, w, hh, rgb, lw)
        self.y = top + avail

    def _line_size(self, ln, p):
        sizes = [a[4] for a in ln["items"] if a[0] not in ("space", "tab", "hr")]
        return max(sizes) if sizes else max(p.mark_size, 1.0)

    def _heights(self, lines, p):
        out = []
        for ln in lines:
            h = self._line_height(self._line_size(ln, p), p)
            imh = max([a[1] for a in ln["items"] if a[0] == "img"] or [0.0])
            out.append(max(h, imh))
        return out

    def _draw_line(self, ln, frame, p, idx, total, right, first_x):
        m = self.m
        items = ln["items"]
        size = self._line_size(ln, p)
        limit = right - ln["x"]
        align = p.align
        last = idx == total - 1
        extra = 0.0
        marks = ()
        if (align == "both" and ln["cut"]) or (align == "distribute"
                                              and (not last or ln["cut"])):
            marks = self._stretch_points(items)
            n = sum(1 for v in marks if v)
            if n:
                extra = max(0.0, (limit - ln["w"]) / n)
        if extra <= 0:
            if align == "right":
                ln["x"] += max(0.0, limit - ln["w"])
            elif align == "center":
                ln["x"] += max(0.0, (limit - ln["w"]) / 2.0)
        elif align == "center":
            pass

        x = ln["x"]
        y = self.y + m.asc(size)
        if ln.get("number") and self.emit and self.cur is not None:
            self._put_number(ln, p, y)
        for k, a in enumerate(items):
            kind, text, w, run, sz = a
            if k < len(marks) and marks[k]:
                x += extra
            if kind == "img":
                ih = a[1]
                if self.emit and self.cur is not None:
                    self.cur.images.append((x, self.y, w, ih,
                                            run.image["data"]))
                x += w
                continue
            if kind == "hr":
                hh, rgb = run.hr
                if self.emit and self.cur is not None:
                    self.cur.strokes.append((frame.x0, y - size * 0.30,
                                             frame.x1 - frame.x0, hh, rgb, hh))
                continue
            if kind in ("space", "tab"):
                if kind == "space" and self.emit and self.cur is not None:
                    self.cur.items.append(Item(x, y, w, " ", run, sz))
                x += w
                continue
            if self.emit and self.cur is not None and text:
                dy = 0.0
                if run.vert == "sup":
                    dy = -sz * 0.36
                elif run.vert == "sub":
                    dy = sz * 0.24
                ry = y + dy
                sx = 0.5 if kind == "punct_c" else 1.0
                self._add_fill(x, ry - m.asc(sz) + sz * 0.12, w, sz * 1.12,
                               run.hl)
                self.cur.items.append(Item(x, ry, w, text, run, sz, sx))
                if run.underline:
                    lw = max(0.5, sz * 0.06)
                    self.cur.strokes.append((x, ry + sz * 0.11, w, lw,
                                             run.color, lw))
                if run.strike:
                    lw = max(0.5, sz * 0.05)
                    self.cur.strokes.append((x, ry - sz * 0.28, w, lw,
                                             run.color, lw))
            x += w

    def _add_fill(self, x, y, w, h, rgb):
        if rgb and self.cur is not None:
            self.cur.fills.append((x, y, w, h, rgb))

    def _put_number(self, ln, p, y):
        num = ln["number"]
        size = num.get("size") or p.mark_size

        class _R:
            __slots__ = ("text", "size", "bold", "italic", "underline",
                         "strike", "color", "hl", "vert", "field")

        r = _R()
        r.text = num["text"]
        r.size = size
        r.bold = bool(num.get("bold"))
        r.italic = False
        r.underline = False
        r.strike = False
        r.color = (0, 0, 0)
        r.hl = None
        r.vert = None
        r.field = None
        w = self.m.width(num["text"], size)
        x = self.frame.x0 + num.get("x", p.left)
        self.cur.items.append(Item(x, y, w, num["text"], r, size))

    def _stretch_points(self, items):
        marks = []
        prev = None
        for a in items:
            pts = a[0] == "space"
            if not pts and a[0] in ("cjk", "punct") and prev is not None \
                    and prev[0] in ("cjk", "punct"):
                pts = True
            marks.append(pts)
            prev = a
        return marks

    def _atoms(self, p):
        out = []
        m = self.m
        for run in p.runs:
            size = run.size
            if run.vert:
                size = size * 0.65
            if getattr(run, "image", None):
                im = run.image
                out.append(["img", im["h"], im["w"], run, size])
                continue
            if getattr(run, "hr", None):
                out.append(["hr", "", 0.0, run, size])
                continue
            if run.field:
                out.append(["field", run.text, m.width(run.text, size), run,
                            size])
                continue
            buf = ""
            for ch in run.text:
                if ch == "\n":
                    if buf:
                        out.append(["word", buf, m.width(buf, size), run, size])
                        buf = ""
                    out.append(["break", "", 0.0, run, size])
                elif ch == "\t":
                    if buf:
                        out.append(["word", buf, m.width(buf, size), run, size])
                        buf = ""
                    out.append(["tab", "", 0.0, run, size])
                elif ch == "\f":
                    if buf:
                        out.append(["word", buf, m.width(buf, size), run, size])
                        buf = ""
                    out.append(["page", "", 0.0, run, size])
                elif is_punct(ch):
                    if buf:
                        out.append(["word", buf, m.width(buf, size), run, size])
                        buf = ""
                    out.append(["punct", ch, m.width(ch, size), run, size])
                elif is_cjk(ch):
                    if buf:
                        out.append(["word", buf, m.width(buf, size), run, size])
                        buf = ""
                    out.append(["cjk", ch, m.width(ch, size), run, size])
                elif ch == " " or ch == "\u3000":
                    if buf:
                        out.append(["word", buf, m.width(buf, size), run, size])
                        buf = ""
                    out.append(["space", ch, m.width(ch, size), run, size])
                else:
                    buf += ch
            if buf:
                out.append(["word", buf, m.width(buf, size), run, size])
        return out

    def _compress(self, atoms):
        i, n = 0, len(atoms)
        while i < n:
            if atoms[i][0] != "punct":
                i += 1
                continue
            j = i
            while j < n and atoms[j][0] == "punct":
                j += 1
            if j - i >= 2:
                for k in range(i, j):
                    atoms[k][2] = atoms[k][2] * 0.5
                    atoms[k][0] = "punct_c"
            i = j

    def _break(self, atoms, first_x, cont_x, right, bounds=None):
        lines = []
        cur = []
        lim = bounds(0)[1] if bounds else right
        x = bounds(0)[0] if bounds else first_x
        start = x
        hang = 0

        def flush(cut, nxt=None):
            nonlocal cur, x, start, hang, lim
            while cur and cur[-1][0] == "space":
                x -= cur[-1][2]
                cur.pop()
            lines.append({"items": cur, "x": start, "w": max(0.0, x - start),
                          "cut": cut})
            if bounds is not None:
                lines[-1]["wrap_right"] = lim
            cur = []
            if nxt is None:
                nxt = bounds(len(lines))[0] if bounds else cont_x
            if bounds is not None:
                lim = bounds(len(lines))[1]
            x = nxt
            start = nxt
            hang = 0

        def next_tab(x):
            stop = self.tab_stop if self.tab_stop > 0 else 36.0
            n = int(x / stop) + 1
            return n * stop

        i = 0
        n = len(atoms)
        while i < n:
            a = atoms[i]
            kind = a[0]
            if kind == "page":
                flush(True)
                lines[-1]["page"] = True
                i += 1
                continue
            if kind == "break":
                flush(True)
                i += 1
                continue
            if kind == "hr":
                if cur:
                    flush(True)
                cur.append(a)
                x += 0.0
                i += 1
                continue
            w = a[2]
            if kind == "tab":
                nx = next_tab(x)
                w = max(0.0, nx - x)
                if cur and x + w > lim + TOL:
                    flush(True)
                    nx = next_tab(x)
                    w = max(0.0, nx - x)
                a[2] = w
            if cur and x + w > lim + TOL:
                tail = a[1][0] if a[1] else ""
                end = cur[-1][1][-1] if cur[-1][1] else ""
                if tail and tail in NO_LINE_START and hang < MAX_HANG:
                    hang += 1
                else:
                    hold = None
                    if end in NO_LINE_END and len(cur) > 1:
                        hold = cur.pop()
                        x -= hold[2]
                    flush(True)
                    if hold is not None:
                        cur.append(hold)
                        x += hold[2]
            cur.append(a)
            x += w
            i += 1
        flush(False)
        if not lines:
            lines.append({"items": [], "x": bounds(0)[0] if bounds else first_x,
                          "w": 0.0, "cut": False})
        return lines

    def _break_page(self):
        if not self.emit or self.locked:
            self.y = self.frame.top
            return
        if self.col_frames and self.col_i + 1 < len(self.col_frames):
            self.col_i += 1
            self.frame = self.col_frames[self.col_i]
            self.y = self.frame.top
            return
        self.new_page()

    def set_section(self, sect):
        self.sect = sect
        c = sect.content()
        base = Frame(c[0], c[1], c[2], c[3])
        n = max(1, int(getattr(sect, "cols", 1) or 1))
        if n > 1:
            gap = getattr(sect, "col_gap", 0.0) or 21.25
            w = (base.width - gap * (n - 1)) / n
            self.col_frames = [Frame(base.x0 + i * (w + gap),
                                     base.x0 + i * (w + gap) + w,
                                     base.top, base.bottom)
                               for i in range(n)]
        else:
            self.col_frames = None
        self.col_i = 0
        self.frame = self.col_frames[0] if self.col_frames else base
        return self.frame

    def layout_table(self, t, frame=None):
        lock = frame is not None and frame is not self.frame
        old = self.locked
        if lock:
            self.locked = True
        elif frame is None:
            frame = self.frame
        try:
            self._layout_table(t, frame)
        finally:
            self.locked = old

    def _col_widths(self, t, frame):
        ncol = max((sum(max(1, c.span) for c in r.cells) for r in t.rows),
                   default=0)
        widths = list(t.grid)
        if ncol and len(widths) < ncol:
            cand = []
            if t.rows:
                for c in t.rows[0].cells:
                    span = max(1, c.span)
                    each = (c.width or 0.0) / span
                    cand.extend([each] * span)
            if len(cand) >= ncol and sum(cand) > 0:
                widths = cand[:ncol]
        avail = frame.width
        if not widths or sum(widths) <= 0:
            k = max(1, ncol or 1)
            widths = [avail / k] * k
        total = sum(widths)
        if total > avail + 0.5:
            k = avail / total
            widths = [w * k for w in widths]
        return widths

    def _cell_frame(self, t, widths, ci, span, x0, y, height, row):
        left = x0 + sum(widths[:ci])
        w = sum(widths[ci:ci + span])
        ml, mr, mt, mb = t.cell_mar
        return Frame(left + ml, left + w - mr, y + mt, y + height - mb), w

    def _row_height(self, t, row, widths, x0):
        ci = 0
        need = row.height
        for cell in row.cells:
            sub, _w = self._cell_frame(t, widths, ci, cell.span, x0,
                                       self.y, 0.0, row)
            sub.bottom = BIG
            if cell.vmerge == "continue":
                ci += cell.span
                continue
            h = self._measure(cell.blocks, sub)
            need = max(need, h + t.cell_mar[2] + t.cell_mar[3])
            ci += cell.span
        return max(need, self.m.natural(10.5))

    def _repeat_header(self, t, hdr, widths, x0):
        for row in hdr:
            need = self._row_height(t, row, widths, x0)
            self._draw_row(t, row, widths, x0, need)
            self.y += need

    def _layout_table(self, t, frame):
        widths = self._col_widths(t, frame)
        total = sum(widths)
        x0 = frame.x0
        if t.align == "center":
            x0 = frame.x0 + (frame.width - total) / 2.0
        elif t.align == "right":
            x0 = frame.x1 - total

        hdr = []
        for row in t.rows:
            if getattr(row, "header", False):
                hdr.append(row)
            else:
                break
        if len(hdr) == len(t.rows):
            hdr = []
        hdr_h = sum(self._row_height(t, r, widths, x0) for r in hdr) if hdr else 0.0

        done = set()
        for row in t.rows:
            need = self._row_height(t, row, widths, x0)
            key = (id(self.cur), id(self.frame))
            if (self.y + need > frame.bottom + TOL and not self._page_fresh()
                    and key not in done):
                self._break_page()
                frame = self.frame
                self.y = frame.top
                if hdr and frame.top + hdr_h + need <= frame.bottom + TOL:
                    self._repeat_header(t, hdr, widths, x0)
                    done.add((id(self.cur), id(self.frame)))
            self._draw_row(t, row, widths, x0, need)
            self.y += need
        self.y += 3.0

    def _measure(self, blocks, frame):
        save_pages, save_cur, save_y = self.pages, self.cur, self.y
        save_emit = self.emit
        self.pages, self.cur = [], None
        self.emit = False
        self.y = frame.top
        try:
            self.layout_blocks(blocks, frame)
            return max(0.0, self.y - frame.top)
        finally:
            self.emit = save_emit
            self.pages, self.cur, self.y = save_pages, save_cur, save_y

    def _draw_row(self, t, row, widths, x0, height):
        y = self.y
        ci = 0
        for cell in row.cells:
            left = x0 + sum(widths[:ci])
            w = sum(widths[ci:ci + cell.span])
            if cell.bg and self.emit and self.cur is not None:
                self.cur.fills.append((left, y, w, height, cell.bg))
            sub, _w = self._cell_frame(t, widths, ci, cell.span, x0, y,
                                       height, row)
            if cell.vmerge != "continue":
                sub.bottom = y + height
                saved = self.y
                self.y = sub.top
                if cell.valign == "center":
                    h = self._measure(cell.blocks, sub)
                    self.y = sub.top + (height - h - t.cell_mar[2]
                                        - t.cell_mar[3]) / 2.0
                elif cell.valign == "bottom":
                    h = self._measure(cell.blocks, sub)
                    self.y = sub.top + (height - h - t.cell_mar[2]
                                        - t.cell_mar[3])
                self.layout_blocks(cell.blocks, sub)
                self.y = saved
            ci += cell.span
        self._draw_borders(t, row, widths, x0, y, height)

    def _draw_borders(self, t, row, widths, x0, y, height):
        if not self.emit or self.cur is None or not t.borders:
            return
        b = t.borders
        black = (0, 0, 0)
        lw, lc = b.get("top", (0.5, black))
        total = sum(widths)
        last = t.rows[-1] is row
        if "top" in b:
            self.cur.strokes.append((x0, y, total, lw, lc, lw))
        if "bottom" in b and last:
            self.cur.strokes.append((x0, y + height - lw, total, lw, lc, lw))
        lw2, lc2 = b.get("insideH", (0.5, black))
        if "insideH" in b and not last:
            self.cur.strokes.append((x0, y + height - lw2, total, lw2, lc2,
                                     lw2))
        lv, lvc = b.get("left", (0.5, black))
        if "left" in b:
            self.cur.strokes.append((x0, y, lv, height, lvc, lv))
        rv, rvc = b.get("right", (0.5, black))
        if "right" in b:
            self.cur.strokes.append((x0 + total - rv, y, rv, height, rvc, rv))
        iv, ivc = b.get("insideV", (0.5, black))
        if "insideV" in b:
            xx = x0
            for w in widths[:-1]:
                xx += w
                self.cur.strokes.append((xx - iv / 2.0, y, iv, height, ivc,
                                         iv))

    def finish(self):
        total = len(self.pages)
        for page in self.pages:
            sect = page.sect
            for part, is_header in ((sect.header, True), (sect.footer, False)):
                if not part:
                    continue
                self._decorate(page, part, is_header, total)
            for it in page.items:
                if it.run is not None and it.run.field:
                    txt = str(page.no if it.run.field == "PAGE" else total)
                    it.text = txt
                    it.w = self.m.width(txt, it.size)

    def _decorate(self, page, blocks, is_header, total):
        fr = Frame(page.sect.left + page.sect.gutter,
                   page.w - page.sect.right,
                   page.sect.header_d,
                   page.sect.top - 2 if is_header else page.h)
        h = self._measure(blocks, Frame(fr.x0, fr.x1, 0.0, BIG))
        save_pages, save_cur, save_y, save_frame = (self.pages, self.cur,
                                                    self.y, self.frame)
        save_emit = self.emit
        self.pages, self.cur, self.emit = [page], page, True
        self.frame = fr
        if is_header:
            self.y = page.sect.header_d
        else:
            self.y = page.h - page.sect.footer_d - h
        try:
            self.layout_blocks(blocks, fr)
        finally:
            self.pages, self.cur, self.y = save_pages, save_cur, save_y
            self.frame = save_frame
            self.emit = save_emit

def layout(doc, m):
    flow = Flow(m, doc)
    for si, sec in enumerate(doc.sections):
        flow.set_section(sec["sect"])
        if si == 0:
            flow.new_page()
        elif sec["sect"].kind != "continuous" or flow.cur is None:
            flow.new_page()
        flow.y = flow.frame.top
        flow.layout_blocks(sec["blocks"], None)
    if flow.cur is None:
        if doc.sections:
            flow.set_section(doc.sections[0]["sect"])
            flow.new_page()
    flow.finish()
    return flow.pages, doc.notes
