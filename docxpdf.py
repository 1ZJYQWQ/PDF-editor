import hashlib
import struct
import sys
import unicodedata

import docxlayout
import docxread
import pdfedit
import pdffont
from pdfedit import Name, PDFDocument

class Fonts:

    def __init__(self, path=None):
        self.f = pdffont.load_default(path)
        self.upem = self.f.upem or 1000
        self.gid = self.f.cmap_map()
        self.missing = set()
        self._w = {}
        self._asc, self._desc, self._gap = self._vmetrics()

    def _vmetrics(self):
        try:
            hhea = self.f.tables["hhea"][0]
            asc, desc, gap = struct.unpack(">hhh",
                                           self.f.data[hhea + 4: hhea + 10])
        except (KeyError, struct.error):
            asc, desc, gap = 1000, -200, 0
        upem = float(self.upem)
        if asc <= 0:
            asc, desc, gap = 1000, -200, 0
        return asc / upem, -desc / upem, gap / upem

    def advance(self, ch, size):
        g = self.gid.get(ord(ch))
        if g is None:
            if ch.strip():
                self.missing.add(ch)
            return size * 0.5
        key = (g, round(size, 2))
        v = self._w.get(key)
        if v is None:
            v = self.f.advance(g) * size / self.upem
            self._w[key] = v
        return v

    def width(self, text, size):
        tot = 0.0
        for ch in text:
            tot += self.advance(ch, size)
        return tot

    def asc(self, size):
        return self._asc * size

    def desc(self, size):
        return self._desc * size

    def natural(self, size):
        return (self._asc + self._desc + self._gap) * size

def _rgb(c):
    if not c:
        return "0 0 0"
    return "%.4f %.4f %.4f" % (c[0], c[1], c[2])

def _same(a, b):
    ra, rb = a.run, b.run
    return (abs(a.size - b.size) < 0.01
            and abs(a.sx - b.sx) < 0.01
            and bool(ra.bold) == bool(rb.bold)
            and bool(ra.italic) == bool(rb.italic)
            and ra.vert == rb.vert
            and tuple(ra.color) == tuple(rb.color))

def _invisible(ch):
    return unicodedata.category(ch) in ("Cf", "Cc", "Zs", "Zl", "Zp")

def _img_key(data):
    return hashlib.sha1(data).hexdigest()[:12]

def _page_stream(page, subset, missing, img_map=None):
    h = page.h
    ops = []
    for (x, y, w, hh, rgb) in page.fills:
        if w <= 0 or hh <= 0:
            continue
        ops.append("q %s rg %.3f %.3f %.3f %.3f re f Q"
                   % (_rgb(rgb), x, h - y - hh, w, hh))
    for (x, y, w, hh, rgb, _lw) in page.strokes:
        if w <= 0 or hh <= 0:
            continue
        ops.append("q %s rg %.3f %.3f %.3f %.3f re f Q"
                   % (_rgb(rgb), x, h - y - hh, w, hh))

    for (x, y, w, hh, data) in page.images:
        ent = img_map.get(_img_key(data)) if img_map else None
        if not ent or w <= 0 or hh <= 0:
            continue
        ops.append("q %.3f 0 0 %.3f %.3f %.3f cm /%s Do Q"
                   % (w, hh, x, h - y - hh, ent[0]))

    items = page.items
    i = 0
    n = len(items)
    while i < n:
        it = items[i]
        parts = [it.text]
        end = it.x + it.w
        j = i + 1
        while j < n:
            nx = items[j]
            if (not _same(it, nx) or abs(nx.y - it.y) > 0.02
                    or abs(nx.x - end) > 0.05):
                break
            parts.append(nx.text)
            end = nx.x + nx.w
            j += 1
        text = "".join(parts)
        enc, miss = subset.encode(text)
        if miss:
            missing.update(ch for ch in miss if not _invisible(ch))
            text = "".join("" if _invisible(ch) else
                           "?" if ch in miss else ch for ch in text)
            enc, _ = subset.encode(text)
        i = j
        if not text or not enc:
            continue
        run = it.run
        ops.append("BT")
        ops.append("/F %.3f Tf" % it.size)
        ops.append("%.1f Tz" % (it.sx * 100.0))
        ops.append("%s rg" % _rgb(run.color))
        if run.bold:
            ops.append("2 Tr")
            ops.append("%.3f w" % max(0.2, it.size * 0.045))
            ops.append("%s RG" % _rgb(run.color))
        else:
            ops.append("0 Tr")
        if run.italic:
            ops.append("1 0 0.21 1 %.3f %.3f Tm" % (it.x, h - it.y))
        else:
            ops.append("1 0 0 1 %.3f %.3f Tm" % (it.x, h - it.y))
        ops.append("<%s> Tj" % enc.hex().upper())
        ops.append("ET")

    for (x, y, w, hh, data) in getattr(page, "images_front", ()):
        ent = img_map.get(_img_key(data)) if img_map else None
        if not ent or w <= 0 or hh <= 0:
            continue
        ops.append("q %.3f 0 0 %.3f %.3f %.3f cm /%s Do Q"
                   % (w, hh, x, h - y - hh, ent[0]))
    return ("\n".join(ops)).encode("latin-1")

def _embed(doc, subset, chars):
    tag = hashlib.sha1(
        (",".join(str(c) for c in sorted(chars))).encode("ascii", "ignore")
    ).hexdigest()[:6].upper()
    used = {}
    for c in chars:
        g = subset.gid_of.get(c)
        if g is not None:
            used[c] = g
    return pdfedit.embed_cid_font(doc, subset, ps_name="%s-NotoSansSC-Subset"
                                  % tag, unicode_map=used)

def build(doc, pages, m, out_path):
    chars = set()
    for p in pages:
        for it in p.items:
            for ch in it.text:
                chars.add(ord(ch))
    chars = {c for c in chars if c in m.gid}

    pd = PDFDocument()
    cat = pd.new_obj({"Type": Name("Catalog")})
    pages_ref = pd.new_obj({"Type": Name("Pages"), "Kids": [],
                            "Count": 0})
    pd.root_ref = cat
    pd.pages_ref = pages_ref
    pd.objects[tuple(cat)]["Pages"] = pages_ref
    pd.trailer = {"Root": cat}

    subset = m.f.subset(chars) if chars else None

    img_map = {}
    skipped_img = 0
    for page in pages:
        for (_x, _y, _w, _h, data) in list(page.images) + list(
                getattr(page, "images_front", ())):
            key = _img_key(data)
            if key in img_map:
                continue
            try:
                ref = pdfedit._embed_image(pd, data)
            except Exception:
                skipped_img += 1
                continue
            img_map[key] = ("Im%d" % (len(img_map) + 1), ref)

    res = {}
    if subset is not None:
        font_ref = _embed(pd, subset, chars)
        res["Font"] = {"F": font_ref}
    if img_map:
        res["XObject"] = {name: ref for name, ref in img_map.values()}
    res_ref = pd.new_obj(res) if res else None

    missing = set()
    kids = []
    for page in pages:
        data = (_page_stream(page, subset, missing, img_map)
                if (subset is not None or img_map) else b"")
        sref = pd.new_obj(({"Length": len(data)}, data))
        pg = {"Type": Name("Page"), "Parent": pages_ref,
              "MediaBox": [0, 0, round(page.w, 2), round(page.h, 2)],
              "Contents": sref}
        if res_ref is not None:
            pg["Resources"] = res_ref
        kids.append(pd.new_obj(pg))

    ptree = pd.objects[tuple(pages_ref)]
    ptree["Kids"] = kids
    ptree["Count"] = len(kids)

    pdfedit.build_pdf(pd, {}, out_path)
    return {"pages": len(kids), "chars": len(chars),
            "images": len(img_map), "images_skipped": skipped_img,
            "missing": "".join(sorted(missing))}

def convert(src, out_path, use_hints=True):
    doc = docxread.read(src, use_hints=use_hints)
    m = Fonts()
    pages, notes = docxlayout.layout(doc, m)
    if not pages:
        raise ValueError("这份 docx 里没有可以排版的页面")
    stats = build(doc, pages, m, out_path)
    if doc.compressed:
        worst = min(k for _n, k in doc.compressed)
        doc.note("%d 页按 Word 分页点收紧了行距（最多 %.0f%%），以对齐页数"
                 % (len(doc.compressed), (1.0 - worst) * 100))
    stats["notes"] = list(notes)
    stats["hint_pages"] = getattr(doc, "hint_pages", 0)
    stats["missing"] = "".join(sorted(set(m.missing) | set(stats["missing"])))
    return stats

def main(argv):
    if not argv:
        print(__doc__)
        return 2
    src = argv[0]
    out = argv[1] if len(argv) > 1 else "out.pdf"
    stats = convert(src, out)
    print("页数 %d  字符集 %d  字节 %d  分页点 %d"
          % (stats["pages"], stats["chars"],
             __import__("os").path.getsize(out), stats["hint_pages"]))
    if stats["missing"]:
        print("字体缺字：" + stats["missing"])
    for n in stats["notes"]:
        print("· " + n)
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
