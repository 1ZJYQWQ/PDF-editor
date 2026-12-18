import re

from pdfedit import (
    PDFDocument, NeedPassword, Ref, Name, tokenize, _is_number, _to_number,
    _escape_literal, STANDARD_WIDTHS,
)

def mat_mul(m, n):
    a1, b1, c1, d1, e1, f1 = m
    a2, b2, c2, d2, e2, f2 = n
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )

def mat_apply(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

PARA_MARK_KEY = "PVPara"
CELL_RIGHT_KEY = "PVRight"

class GlyphBox:

    __slots__ = ("x0", "y0", "x1", "y1", "op_index", "char_index", "code",
                 "font_alias", "font_size", "tag", "link", "mc_id", "mc_tag",
                 "tm", "adv", "base", "em", "para_mark", "cell_right")

    def __init__(self, x0, y0, x1, y1, op_index=-1, char_index=0, code=-1,
                 font_alias="", font_size=12.0, tag=None, mc_id=-1,
                 mc_tag="", tm=None, adv=0.0, base=None, em=0.0,
                 para_mark=None, cell_right=None):
        self.x0 = min(x0, x1)
        self.x1 = max(x0, x1)
        self.y0 = min(y0, y1)
        self.y1 = max(y0, y1)
        self.link = ""
        self.op_index = op_index
        self.char_index = char_index
        self.code = code
        self.font_alias = font_alias
        self.font_size = font_size
        self.tm = tm if tm is not None else (1.0, 0.0, 0.0, 1.0, x0, y0)
        self.adv = adv
        self.base = base if base is not None else (x0, y0)
        self.em = em or (x1 - x0) or 1.0
        self.tag = tag
        self.mc_id = mc_id
        self.mc_tag = mc_tag
        self.para_mark = para_mark
        self.cell_right = cell_right

    def intersects(self, rect):
        rx0, ry0, rx1, ry1 = rect
        return not (self.x1 <= rx0 or self.x0 >= rx1 or
                    self.y1 <= ry0 or self.y0 >= ry1)

    def __repr__(self):
        return (f"GlyphBox({self.x0:.1f},{self.y0:.1f} - "
                f"{self.x1:.1f},{self.y1:.1f})")

_GLYPH_NAMES = {
    "space": " ", "exclam": "!", "quotedbl": '"', "numbersign": "#",
    "dollar": "$", "percent": "%", "ampersand": "&", "quotesingle": "'",
    "parenleft": "(", "parenright": ")", "asterisk": "*", "plus": "+",
    "comma": ",", "hyphen": "-", "period": ".", "slash": "/",
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "colon": ":", "semicolon": ";", "less": "<", "equal": "=",
    "greater": ">", "question": "?", "at": "@",
    "bracketleft": "[", "backslash": "\\", "bracketright": "]",
    "asciicircum": "^", "underscore": "_", "grave": "`",
    "braceleft": "{", "bar": "|", "braceright": "}", "asciitilde": "~",
    "quoteleft": "\u2018", "quoteright": "\u2019",
    "quotedblleft": "\u201c", "quotedblright": "\u201d",
    "quotesinglbase": "\u201a", "quotedblbase": "\u201e",
    "endash": "\u2013", "emdash": "\u2014", "ellipsis": "\u2026",
    "bullet": "\u2022", "periodcentered": "\u00b7",
    "dagger": "\u2020", "daggerdbl": "\u2021", "perthousand": "\u2030",
    "guillemotleft": "\u00ab", "guillemotright": "\u00bb",
    "guilsinglleft": "\u2039", "guilsinglright": "\u203a",
    "degree": "\u00b0", "section": "\u00a7", "paragraph": "\u00b6",
    "trademark": "\u2122", "copyright": "\u00a9", "registered": "\u00ae",
    "nbspace": "\u00a0", "minus": "\u2212", "multiply": "\u00d7",
    "divide": "\u00f7", "plusminus": "\u00b1", "mu": "\u00b5",
    "sterling": "\u00a3", "yen": "\u00a5", "Euro": "\u20ac",
    "cent": "\u00a2", "currency": "\u00a4", "brokenbar": "\u00a6",
    "florin": "\u0192", "logicalnot": "\u00ac", "macron": "\u00af",
    "acute": "\u00b4", "cedilla": "\u00b8", "dieresis": "\u00a8",
    "ordfeminine": "\u00aa", "ordmasculine": "\u00ba",
    "germandbls": "\u00df", "ae": "\u00e6", "AE": "\u00c6",
    "oslash": "\u00f8", "Oslash": "\u00d8", "dotlessi": "\u0131",
    "fi": "fi", "fl": "fl", "ff": "ff", "ffi": "ffi", "ffl": "ffl",
}

def _glyph_name_to_char(nm):
    if not nm:
        return ""
    nm = str(nm)
    if nm.startswith("/"):
        nm = nm[1:]
    if "." in nm:
        nm = nm.split(".", 1)[0]
    if not nm:
        return ""

    low = nm.lower()
    if low.startswith("uni") and 7 <= len(nm) <= 11:
        try:
            return chr(int(nm[3:7], 16))
        except (ValueError, OverflowError):
            return ""
    if low.startswith("u") and 5 <= len(nm) <= 7:
        try:
            return chr(int(nm[1:], 16))
        except (ValueError, OverflowError):
            return ""

    if nm in _GLYPH_NAMES:
        return _GLYPH_NAMES[nm]
    if len(nm) == 1:
        return nm
    return ""

def _plausible_codepoint(c):
    return (0x20 <= c <= 0x7E or
            0xA0 <= c <= 0xFF or
            0x2000 <= c <= 0x206F or
            0x3000 <= c <= 0x303F or
            0x4E00 <= c <= 0x9FFF or
            0xFF00 <= c <= 0xFFEF)

class FontInfo:

    def __init__(self, doc, font_dict):
        self.missing_width = 500.0
        self.widths = {}
        self.base_font = ""
        self.is_cid = False
        self.code_bytes = 1
        self.to_unicode = {}
        self.diffs = {}
        self.enc_name = ""
        self.identity_unicode = False
        self._resolve(doc, font_dict)

    def _resolve(self, doc, fd):
        if not isinstance(fd, dict):
            return

        base = fd.get("BaseFont")
        if isinstance(base, Name):
            self.base_font = str(base)

        subtype = fd.get("Subtype")
        subtype = str(subtype) if isinstance(subtype, Name) else ""
        self.is_cid = (subtype == "Type0")

        if self.is_cid:
            self.code_bytes = 2

        self._resolve_tounicode(doc, fd)
        self._resolve_encoding(doc, fd)

        dw = fd.get("DW")
        if isinstance(dw, (int, float)):
            self.missing_width = float(dw)

        widths = doc.resolve(fd.get("Widths"))
        first = fd.get("FirstChar")
        if isinstance(widths, list) and isinstance(first, (int, float)):
            base_code = int(first)
            for i, w in enumerate(widths):
                w = doc.resolve(w)
                if isinstance(w, (int, float)):
                    self.widths[base_code + i] = float(w)

        if self.is_cid:
            self._resolve_cid(doc, fd)

    def _resolve_cid(self, doc, fd):
        desc = doc.resolve(fd.get("DescendantFonts"))
        if not isinstance(desc, list) or not desc:
            return
        sub = doc.resolve(desc[0])
        if not isinstance(sub, dict):
            return
        dw = sub.get("DW")
        if isinstance(dw, (int, float)):
            self.missing_width = float(dw)
        warr = doc.resolve(sub.get("W"))
        if not isinstance(warr, list):
            return
        i = 0
        while i < len(warr):
            key = doc.resolve(warr[i])
            if not isinstance(key, (int, float)):
                i += 1
                continue
            if i + 1 >= len(warr):
                break
            nxt = warr[i + 1]
            nxt_res = doc.resolve(nxt)
            if isinstance(nxt_res, list):
                for k, w in enumerate(nxt_res):
                    w = doc.resolve(w)
                    if isinstance(w, (int, float)):
                        self.widths[int(key) + k] = float(w)
                i += 2
            else:
                if i + 2 < len(warr):
                    end = doc.resolve(warr[i + 1])
                    w = doc.resolve(warr[i + 2])
                    if isinstance(end, (int, float)) and \
                            isinstance(w, (int, float)):
                        for c in range(int(key), int(end) + 1):
                            self.widths[c] = float(w)
                i += 3

    @staticmethod
    def _parse_tounicode(raw):
        out = {}

        def dst_text(hexstr):
            try:
                b = bytes.fromhex(hexstr)
            except ValueError:
                return ""
            if len(b) % 2:
                b += b"\x00"
            try:
                return b.decode("utf-16-be", "replace")
            except (UnicodeDecodeError, ValueError):
                return ""

        for blk in re.findall(r"beginbfchar(.*?)endbfchar", raw, re.S):
            for src, dst in re.findall(
                    r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", blk):
                try:
                    out[int(src, 16)] = dst_text(dst)
                except ValueError:
                    pass

        for blk in re.findall(r"beginbfrange(.*?)endbfrange", raw, re.S):
            pat = (r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*"
                   r"(<[0-9A-Fa-f]+>|\[[^\]]*\])")
            for m in re.finditer(pat, blk):
                try:
                    lo = int(m.group(1), 16)
                    hi = int(m.group(2), 16)
                except ValueError:
                    continue
                if hi < lo or hi - lo > 0x10000:
                    continue
                dst = m.group(3)
                if dst.startswith("["):
                    for k, item in enumerate(
                            re.findall(r"<([0-9A-Fa-f]+)>", dst)):
                        out[lo + k] = dst_text(item)
                    continue
                try:
                    base = bytes.fromhex(dst[1:-1])
                except ValueError:
                    continue
                if not base or len(base) % 2:
                    continue
                start = int.from_bytes(base, "big")
                for k in range(hi - lo + 1):
                    try:
                        out[lo + k] = (start + k).to_bytes(
                            len(base), "big").decode("utf-16-be", "replace")
                    except (OverflowError, UnicodeDecodeError):
                        break
        return out

    def _resolve_tounicode(self, doc, fd):
        ref = fd.get("ToUnicode")
        if ref is None:
            return
        try:
            raw = doc.stream_data(ref)
        except Exception:
            return
        if not raw:
            return
        try:
            text = raw.decode("latin-1")
        except (UnicodeDecodeError, ValueError):
            return
        self.to_unicode = self._parse_tounicode(text)

    def _resolve_encoding(self, doc, fd):
        enc = doc.resolve(fd.get("Encoding"))
        if isinstance(enc, Name):
            self.enc_name = str(enc)
            return
        if not isinstance(enc, dict):
            return
        base = enc.get("BaseEncoding")
        if isinstance(base, Name):
            self.enc_name = str(base)
        arr = doc.resolve(enc.get("Differences"))
        if not isinstance(arr, list):
            return
        code = 0
        for item in arr:
            item = doc.resolve(item)
            if isinstance(item, (int, float)):
                code = int(item)
            elif isinstance(item, Name):
                self.diffs[code] = str(item)
                code += 1

    def adopt_identity(self, codes):
        if self.to_unicode or self.diffs or not self.is_cid or not codes:
            return False
        uniq = {int(c) for c in codes if c}
        if not uniq:
            return False

        han = sum(1 for c in uniq if 0x3400 <= c <= 0x9FFF)
        if han >= 2:
            bad = sum(1 for c in uniq if not _plausible_codepoint(c))
            if bad <= len(uniq) * 0.5:
                self.identity_unicode = True
                return True
            return False

        if len(uniq) < 8:
            return False
        ok = sum(1 for c in uniq if _plausible_codepoint(c))
        if ok < len(uniq) * 0.8:
            return False
        if sum(1 for c in uniq if c < 0x20) > len(uniq) * 0.1:
            return False
        self.identity_unicode = True
        return True

    def _simple_char(self, code):
        b = bytes([code & 0xFF])
        codec = "mac_roman" if "MacRoman" in self.enc_name else "cp1252"
        try:
            return b.decode(codec)
        except (UnicodeDecodeError, LookupError):
            pass
        try:
            return b.decode("latin-1")
        except UnicodeDecodeError:
            return ""

    def text_of(self, codes):
        if self.to_unicode:
            return "".join(self.to_unicode.get(c, "") for c in codes)

        if self.diffs:
            hit = [c for c in codes if c in self.diffs]
            if hit:
                out = []
                for c in codes:
                    if c in self.diffs:
                        out.append(_glyph_name_to_char(self.diffs[c]))
                    elif self.code_bytes == 1:
                        out.append(self._simple_char(c))
                    else:
                        out.append("")
                return "".join(out)

        if self.code_bytes == 1:
            return "".join(self._simple_char(c) for c in codes)

        if self.is_cid and self.identity_unicode:
            return "".join(chr(c) if _plausible_codepoint(c) else ""
                           for c in codes)
        return ""

    def width_of(self, code):
        if code in self.widths:
            return self.widths[code]
        if not self.is_cid and 0 <= code <= 255:
            table = STANDARD_WIDTHS.get(
                self.base_font.lstrip("/"), STANDARD_WIDTHS["Helvetica"])
            try:
                ch = bytes([code]).decode("cp1252")
            except (ValueError, LookupError):
                ch = None
            if ch is not None:
                return float(table.get(ch, self.missing_width))
        return self.missing_width

_MAX_XOBJ_DEPTH = 8

class ContentStreamInterpreter:

    def __init__(self, doc, resources, tag=None, depth=0):
        self.doc = doc
        self.resources = resources if isinstance(resources, dict) else {}
        self.fonts = {}
        self.glyphs = []
        self.ops = []
        self.tag = tag
        self.depth = depth
        self.xobjs = {}
        self.mcid_stack = []
        self.objects = []
        self._q_open = []
        self._path_start = None
        self._path_box = None

    def font(self, alias):
        if alias in self.fonts:
            return self.fonts[alias]
        fonts = self.doc.resolve(self.resources.get("Font"))
        fd = None
        if isinstance(fonts, dict):
            fd = self.doc.resolve(fonts.get(alias))
        info = FontInfo(self.doc, fd)
        self.fonts[alias] = info
        return info

    def run(self, data, gs0=None):
        tokens = tokenize(data)
        operand_stack = []
        gs = gs0 if gs0 is not None else _GraphState()

        i = 0
        n = len(tokens)
        op_index = 0

        while i < n:
            tok = tokens[i]

            if tok == b"[":
                arr, i = _read_array(tokens, i)
                operand_stack.append(arr)
                continue

            if tok == b"<<":
                d, i = _read_dict(tokens, i)
                operand_stack.append(d)
                continue

            if tok.startswith(b"/"):
                operand_stack.append(Name(tok[1:].decode("latin-1")))
                i += 1
                continue

            if tok.startswith(b"(") or tok.startswith(b"<"):
                operand_stack.append(tok)
                i += 1
                continue

            if _is_number(tok):
                operand_stack.append(_to_number(tok))
                i += 1
                continue

            op = tok.decode("latin-1")
            self._exec(gs, op, operand_stack, op_index)
            self.ops.append(op)
            operand_stack.clear()
            op_index += 1
            i += 1

        return self.ops

    def _exec(self, gs, op, stack, op_index):
        if op in ("BDC", "BMC"):
            name, mcid, pmark, cright = "", -1, None, None
            for v in stack:
                if isinstance(v, Name):
                    name = str(v)
                elif isinstance(v, dict):
                    got = v.get("MCID")
                    if isinstance(got, (int, float)):
                        mcid = int(got)
                    pm = v.get(PARA_MARK_KEY)
                    if isinstance(pm, (int, float)) and not isinstance(pm, bool):
                        pmark = int(pm)
                    cr = v.get(CELL_RIGHT_KEY)
                    if isinstance(cr, (int, float)) and not isinstance(cr, bool):
                        cright = float(cr)
            self.mcid_stack.append((name, mcid, pmark, cright))
            return

        if op == "EMC":
            if self.mcid_stack:
                self.mcid_stack.pop()
            return

        if op == "q":
            gs.push()
            self._q_open.append(op_index)
            return
        if op == "Q":
            gs.pop()
            if self._q_open:
                self._q_open.pop()
            return

        if op == "cm":
            if len(stack) >= 6:
                vals = _pop_nums(stack, 6)
                gs.ctm = mat_mul(tuple(vals), gs.ctm)
            return

        if op == "BT":
            gs.in_text = True
            gs.tm = IDENTITY
            gs.tlm = IDENTITY
            return

        if op == "ET":
            gs.in_text = False
            return

        if op == "Tf":
            if len(stack) >= 2:
                size, alias = stack[-1], stack[-2]
                if isinstance(size, (int, float)):
                    gs.font_size = float(size)
                if isinstance(alias, Name):
                    gs.font_alias = str(alias)
            return

        if op == "Tc":
            v = _last_num(stack)
            if v is not None:
                gs.char_space = v
            return

        if op == "Tw":
            v = _last_num(stack)
            if v is not None:
                gs.word_space = v
            return

        if op == "Tz":
            v = _last_num(stack)
            if v is not None:
                gs.h_scale = v / 100.0
            return

        if op == "TL":
            v = _last_num(stack)
            if v is not None:
                gs.leading = v
            return

        if op == "Ts":
            v = _last_num(stack)
            if v is not None:
                gs.rise = v
            return

        if op == "Tm":
            if len(stack) >= 6:
                vals = _pop_nums(stack, 6)
                gs.tm = tuple(vals)
                gs.tlm = tuple(vals)
            return

        if op in ("Td", "TD"):
            if len(stack) >= 2:
                tx, ty = _pop_nums(stack, 2)
                gs.tlm = mat_mul((1, 0, 0, 1, tx, ty), gs.tlm)
                gs.tm = tuple(gs.tlm)
                if op == "TD":
                    gs.leading = -ty
            return

        if op == "T*":
            gs.tlm = mat_mul((1, 0, 0, 1, 0, -gs.leading), gs.tlm)
            gs.tm = tuple(gs.tlm)
            return

        if op == "Do":
            if stack and isinstance(stack[-1], Name):
                alias = str(stack[-1])
                self._note_xobject(gs, alias, op_index)
                self._do_xobject(gs, alias, op_index)
            return

        if op in ("Tj", "TJ", "'", '"'):
            if op in ("'", '"'):
                if op == '"' and len(stack) >= 3:
                    aw = stack[-3] if isinstance(stack[-3], (int, float)) else 0.0
                    ac = stack[-2] if isinstance(stack[-2], (int, float)) else 0.0
                    gs.word_space = float(aw)
                    gs.char_space = float(ac)
                gs.tlm = mat_mul((1, 0, 0, 1, 0, -gs.leading), gs.tlm)
                gs.tm = tuple(gs.tlm)

            operand = stack[-1] if stack else b"()"
            self._show_text(gs, operand, op_index)
            return

        if op in ("m", "l"):
            if len(stack) >= 2:
                px, py = _pop_nums(stack, 2)
                self._path_point(gs, px, py, op_index)
            return

        if op in ("c", "v", "y"):
            cnt = 6 if op == "c" else 4
            if len(stack) >= cnt:
                vals = _pop_nums(stack, cnt)
                for k in range(0, cnt, 2):
                    self._path_point(gs, vals[k], vals[k + 1], op_index)
            return

        if op == "re":
            if len(stack) >= 4:
                rx, ry, rw, rh = _pop_nums(stack, 4)
                for px, py in ((rx, ry), (rx + rw, ry),
                               (rx, ry + rh), (rx + rw, ry + rh)):
                    self._path_point(gs, px, py, op_index)
            return

        if op in ("S", "s", "f", "F", "f*", "B", "B*", "b", "b*"):
            self._close_path(op_index, painted=True)
            return

        if op == "n":
            self._close_path(op_index, painted=False)
            return

    def _do_xobject(self, gs, alias, op_index):
        if self.depth >= _MAX_XOBJ_DEPTH:
            return

        xobjs = self.resources.get("XObject") if isinstance(self.resources, dict) else None
        if not isinstance(xobjs, dict):
            return
        ref = xobjs.get(alias)
        if ref is None:
            return

        raw = self.doc.resolve(ref)
        if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[0], dict):
            xd = raw[0]
        elif isinstance(raw, dict):
            xd = raw
        else:
            return
        if str(xd.get("Subtype")) != "Form":
            return

        data = b""
        if isinstance(ref, Ref):
            try:
                data = self.doc.stream_data(ref) or b""
            except Exception:
                data = b""
        if not data and isinstance(raw, tuple):
            data = raw[1]
        if not data:
            return

        sub_gs = _GraphState()
        sub_gs.ctm = gs.ctm
        sub_gs.font_size = gs.font_size
        mat = self.doc.resolve(xd.get("Matrix"))
        if isinstance(mat, list) and len(mat) == 6:
            try:
                m = tuple(float(self.doc.resolve(v)) for v in mat)
                sub_gs.ctm = mat_mul(m, gs.ctm)
            except (TypeError, ValueError):
                pass

        xres = self.doc.resolve(xd.get("Resources"))
        if not isinstance(xres, dict):
            xres = self.resources

        tag = tuple(ref) if isinstance(ref, Ref) else None
        sub = ContentStreamInterpreter(
            self.doc, xres, tag=tag, depth=self.depth + 1)
        sub.run(data, sub_gs)
        self.glyphs.extend(sub.glyphs)
        self.xobjs[tag] = {"ref": ref, "data": data, "resources": xres}
        self.xobjs.update(sub.xobjs)

    def _path_point(self, gs, x, y, op_index):
        px, py = mat_apply(gs.ctm, x, y)
        if self._path_box is None:
            self._path_start = op_index
            self._path_box = [px, py, px, py]
        else:
            b = self._path_box
            b[0] = min(b[0], px)
            b[1] = min(b[1], py)
            b[2] = max(b[2], px)
            b[3] = max(b[3], py)

    def _close_path(self, op_index, painted):
        box = self._path_box
        if painted and box is not None:
            self.objects.append({
                "kind": "path",
                "op_index": op_index,
                "start": self._path_start,
                "q_index": self._q_open[-1] if self._q_open else None,
                "bbox": tuple(round(v, 2) for v in box),
                "name": "",
            })
        self._path_start = None
        self._path_box = None

    def _note_xobject(self, gs, name, op_index):
        xobjs = self.doc.resolve(self.resources.get("XObject"))
        ref = xobjs.get(name) if isinstance(xobjs, dict) else None
        obj = self.doc.resolve(ref) if ref is not None else None
        if isinstance(obj, (list, tuple)) and len(obj) == 2 and \
                isinstance(obj[0], dict):
            obj = obj[0]
        sub = ""
        if isinstance(obj, dict):
            got = obj.get("Subtype")
            if isinstance(got, bytes):
                got = got.decode("latin-1")
            sub = str(self.doc.resolve(got) or "")
        if sub not in ("Image", "Form"):
            return

        if sub == "Image":
            corners = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0))
        else:
            bb = self.doc.resolve(obj.get("BBox"))
            if isinstance(bb, (list, tuple)) and len(bb) == 4:
                vals = []
                for v in bb:
                    v = self.doc.resolve(v)
                    try:
                        vals.append(float(v))
                    except (TypeError, ValueError):
                        vals.append(0.0)
                x0, y0, x1, y1 = vals
            else:
                x0, y0, x1, y1 = 0.0, 0.0, 1.0, 1.0
            corners = ((x0, y0), (x1, y0), (x0, y1), (x1, y1))

        pts = [mat_apply(gs.ctm, x, y) for x, y in corners]
        self.objects.append({
            "kind": "image" if sub == "Image" else "form",
            "op_index": op_index,
            "start": self._q_open[-1] if self._q_open else op_index,
            "q_index": self._q_open[-1] if self._q_open else None,
            "bbox": (round(min(p[0] for p in pts), 2),
                     round(min(p[1] for p in pts), 2),
                     round(max(p[0] for p in pts), 2),
                     round(max(p[1] for p in pts), 2)),
            "name": name,
        })

    def _show_text(self, gs, operand, op_index):
        info = self.font(gs.font_alias) if gs.font_alias else FontInfo(
            self.doc, None)

        nb = info.code_bytes
        parts = []
        if isinstance(operand, list):
            for item in operand:
                if isinstance(item, (int, float)):
                    parts.append((float(item), False))
                else:
                    parts.extend((c, True) for c in _string_codes(item, nb))
        else:
            parts.extend((c, True) for c in _string_codes(operand, nb))

        size = gs.font_size or 12.0
        hscale = gs.h_scale if gs.h_scale else 1.0
        trm = mat_mul((size * hscale, 0, 0, size, 0, gs.rise), gs.tm)
        full = mat_mul(trm, gs.ctm)

        char_index = 0
        for code, is_text in parts:
            if not is_text:
                tx = -code / 1000.0 * size * hscale
                gs.tm = mat_mul((1, 0, 0, 1, tx, 0), gs.tm)
                full = mat_mul(
                    mat_mul((size * hscale, 0, 0, size, 0, gs.rise), gs.tm),
                    gs.ctm)
                continue

            w1000 = info.width_of(code)

            gx0, gy0 = 0.0, 0.0
            gx1, gy1 = w1000 / 1000.0, 1.0

            corners = [
                mat_apply(full, gx0, gy0),
                mat_apply(full, gx1, gy0),
                mat_apply(full, gx0, gy1),
                mat_apply(full, gx1, gy1),
            ]
            xs = [c[0] for c in corners]
            ys = [c[1] for c in corners]
            mc_tag, mc_id = "", -1
            pmark = None
            cright = None
            for _ent in reversed(self.mcid_stack):
                if mc_id < 0 and _ent[1] >= 0:
                    mc_tag, mc_id = _ent[0], _ent[1]
                if pmark is None and len(_ent) > 2 and _ent[2] is not None:
                    pmark = _ent[2]
                if cright is None and len(_ent) > 3 and _ent[3] is not None:
                    cright = _ent[3]
                if mc_id >= 0 and pmark is not None and cright is not None:
                    break
            adv = (w1000 / 1000.0 * size) + gs.char_space
            if gs.word_space and code == 32:
                adv += gs.word_space
            self.glyphs.append(GlyphBox(
                min(xs), min(ys), max(xs), max(ys), op_index, char_index,
                code, gs.font_alias or "", gs.font_size or 12.0,
                tag=self.tag, mc_id=mc_id, mc_tag=mc_tag,
                tm=tuple(gs.tm), adv=adv * hscale,
                base=mat_apply(full, 0.0, 0.0), em=size * hscale,
                para_mark=pmark, cell_right=cright))
            char_index += 1

            gs.tm = mat_mul((1, 0, 0, 1, adv * hscale, 0), gs.tm)
            full = mat_mul(
                mat_mul((size * hscale, 0, 0, size, 0, gs.rise), gs.tm),
                gs.ctm)

class _GraphState:

    __slots__ = ("ctm", "tm", "tlm", "font_alias", "font_size",
                 "char_space", "word_space", "h_scale", "leading",
                 "rise", "in_text", "_stack")

    def __init__(self):
        self.ctm = IDENTITY
        self.tm = IDENTITY
        self.tlm = IDENTITY
        self.font_alias = None
        self.font_size = 12.0
        self.char_space = 0.0
        self.word_space = 0.0
        self.h_scale = 1.0
        self.leading = 0.0
        self.rise = 0.0
        self.in_text = False
        self._stack = []

    def push(self):
        self._stack.append((
            self.ctm, self.tm, self.tlm, self.font_alias, self.font_size,
            self.char_space, self.word_space, self.h_scale, self.leading,
            self.rise,
        ))

    def pop(self):
        if not self._stack:
            return
        (self.ctm, self.tm, self.tlm, self.font_alias, self.font_size,
         self.char_space, self.word_space, self.h_scale, self.leading,
         self.rise) = self._stack.pop()

def _read_array(tokens, i):
    out = []
    i += 1
    depth = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok == b"[":
            sub, i = _read_array(tokens, i)
            out.append(sub)
            continue
        if tok == b"]":
            return out, i + 1
        if tok == b"<<":
            d, i = _read_dict(tokens, i)
            out.append(d)
            continue
        if tok.startswith(b"/"):
            out.append(Name(tok[1:].decode("latin-1")))
        elif tok.startswith(b"(") or tok.startswith(b"<"):
            out.append(tok)
        elif _is_number(tok):
            out.append(_to_number(tok))
        else:
            out.append(tok)
        i += 1
    return out, i

def _read_dict(tokens, i):
    out = {}
    i += 1
    while i < len(tokens):
        tok = tokens[i]
        if tok == b">>":
            return out, i + 1
        if tok.startswith(b"/"):
            key = tok[1:].decode("latin-1")
            i += 1
            if i < len(tokens) and tokens[i] == b"<<":
                val, i = _read_dict(tokens, i)
            elif i < len(tokens) and tokens[i] == b"[":
                val, i = _read_array(tokens, i)
            elif i < len(tokens):
                t = tokens[i]
                if t.startswith(b"/"):
                    val = Name(t[1:].decode("latin-1"))
                elif t.startswith(b"(") or t.startswith(b"<"):
                    val = t
                elif _is_number(t):
                    val = _to_number(t)
                else:
                    val = t
                i += 1
            else:
                val = None
            out[key] = val
            continue
        i += 1
    return out, i

def _pop_nums(stack, count):
    vals = []
    for _ in range(count):
        v = stack.pop() if stack else 0
        vals.append(float(v) if isinstance(v, (int, float)) else 0.0)
    vals.reverse()
    return vals

def _last_num(stack):
    for v in reversed(stack):
        if isinstance(v, (int, float)):
            return float(v)
    return None

def _string_bytes(tok):
    if isinstance(tok, bytes) and tok.startswith(b"("):
        return _decode_literal(tok[1:-1])
    if isinstance(tok, bytes) and tok.startswith(b"<") and \
            not tok.startswith(b"<<"):
        hx = re.sub(rb"[^0-9A-Fa-f]", b"", tok[1:-1])
        if len(hx) % 2:
            hx += b"0"
        try:
            return bytes.fromhex(hx.decode("ascii"))
        except ValueError:
            return b""
    if isinstance(tok, bytes):
        return tok
    return b""

def _string_codes(tok, nbytes=1):
    raw = _string_bytes(tok)
    if not raw:
        return []
    if nbytes != 2:
        return list(raw)
    if len(raw) % 2:
        raw += b"\x00"
    return [int.from_bytes(raw[i:i + 2], "big")
            for i in range(0, len(raw), 2)]

def _codes_to_bytes(codes, nbytes=1):
    if nbytes == 2:
        return b"".join((int(c) & 0xFFFF).to_bytes(2, "big") for c in codes)
    return bytes(int(c) & 0xFF for c in codes)

def _decode_literal(raw):
    out = bytearray()
    i = 0
    n = len(raw)
    simple = {b"n": 10, b"r": 13, b"t": 9, b"b": 8, b"f": 12,
              b"(": 40, b")": 41, b"\\": 92}
    while i < n:
        c = raw[i:i + 1]
        if c != b"\\":
            out += c
            i += 1
            continue
        nxt = raw[i + 1:i + 2]
        if not nxt:
            break
        if nxt in simple:
            out.append(simple[nxt])
            i += 2
        elif nxt.isdigit():
            j = i + 1
            oct_digits = b""
            while j < n and len(oct_digits) < 3 and raw[j:j + 1].isdigit():
                oct_digits += raw[j:j + 1]
                j += 1
            out.append(int(oct_digits, 8) & 0xFF)
            i = j
        elif nxt in (b"\n", b"\r"):
            i += 2
        else:
            out += nxt
            i += 2
    return bytes(out)

def _font_info_of(doc, resources, alias):
    if isinstance(resources, dict):
        fonts = doc.resolve(resources.get("Font"))
        if isinstance(fonts, dict) and alias in fonts:
            try:
                return FontInfo(doc, doc.resolve(fonts[alias]))
            except Exception:
                pass
    return FontInfo(doc, None)

def _code_bytes_of(doc, resources):
    out = {}
    if isinstance(resources, dict):
        fonts = doc.resolve(resources.get("Font"))
        if isinstance(fonts, dict):
            for alias, fref in fonts.items():
                try:
                    out[str(alias)] = FontInfo(doc, doc.resolve(fref)).code_bytes
                except Exception:
                    out[str(alias)] = 1
    return out

def read_page_content(doc, page_ref):
    page = doc.resolve(page_ref)
    if not isinstance(page, dict):
        return b""
    contents = page.get("Contents")
    parts = []

    def collect(node):
        if isinstance(node, list):
            for x in node:
                collect(x)
            return
        if isinstance(node, Ref):
            val = doc.resolve(node)
            if doc.is_stream(val):
                data = doc.stream_data(node)
                if data:
                    parts.append(data)
            elif isinstance(val, list):
                collect(val)
            return
        if doc.is_stream(node):
            parts.append(node[1])

    collect(contents)
    return b"\n".join(parts)

def redact_page_content(doc, page_ref, rects):
    if not rects:
        return None

    data = read_page_content(doc, page_ref)
    resources = doc.resolve(doc.inherited(page_ref, "Resources"))

    font_bytes = _code_bytes_of(doc, resources)

    if data.strip():
        interp = ContentStreamInterpreter(doc, resources)
        interp.run(data)
        glyphs = interp.glyphs
    else:
        glyphs = []

    killed = set()
    killed_by_tag = {}
    for g in glyphs:
        hit = False
        for r in rects:
            if g.intersects(r):
                hit = True
                break
        if not hit:
            continue
        if g.tag:
            killed_by_tag.setdefault(g.tag, set()).add((g.op_index, g.char_index))
        else:
            killed.add((g.op_index, g.char_index))

    out = []
    if data.strip():
        out.append(_rewrite_text(data, killed, font_bytes))
    else:
        out.append(b"")

    xobj_out = {}
    for tag, kk in killed_by_tag.items():
        info = interp.xobjs.get(tag) if data.strip() else None
        if not info or not kk:
            continue
        xdata = info.get("data") or b""
        if not xdata:
            continue
        xobj_out[tag] = _rewrite_text(
            xdata, kk, _code_bytes_of(doc, info.get("resources")))

    black = [b"\nq"]
    black.append(b"0 0 0 rg")
    for (x0, y0, x1, y1) in rects:
        black.append(b"%.3f %.3f %.3f %.3f re f" %
                     (x0, y0 - 2.0, x1 - x0, (y1 - y0) + 4.0))
    black.append(b"Q")
    out.append(b"\n".join(black))

    return b"\n".join(out), xobj_out

def _rewrite_text(data, killed, font_bytes=None, killed_ops=None, inserts=None,
                  advs=None):
    tokens = tokenize(data)
    out = bytearray()
    operand_start = None
    i = 0
    n = len(tokens)
    op_index = 0
    cur_nb = 1

    while i < n:
        tok = tokens[i]

        if tok == b"[":
            start = i
            arr, ni = _read_array(tokens, i)
            operand_start = start if operand_start is None else operand_start
            i = ni
            continue

        if tok == b"<<":
            d, ni = _read_dict(tokens, i)
            i = ni
            continue

        if tok.startswith(b"/") or tok.startswith(b"(") or \
                tok.startswith(b"<") or _is_number(tok):
            if operand_start is None:
                operand_start = i
            i += 1
            continue

        op = tok.decode("latin-1")
        ops_start = operand_start if operand_start is not None else i

        if killed_ops and op_index in killed_ops:
            operand_start = None
            op_index += 1
            i += 1
            continue

        if inserts and op_index in inserts:
            _emit_range(out, tokens, ops_start, i + 1)
            out += inserts[op_index] + b"\n"
            operand_start = None
            op_index += 1
            i += 1
            continue

        if op in ("Tj", "TJ", "'", '"'):
            has_kill = any(k[0] == op_index for k in killed)
            if not has_kill:
                _emit_range(out, tokens, ops_start, i + 1)
            else:
                rebuilt = None
                if advs:
                    rebuilt = _rebuild_text_op_adv(
                        tokens, ops_start, i, op_index, killed, cur_nb, advs)
                if rebuilt is None:
                    rebuilt = _rebuild_text_op(
                        tokens, ops_start, i, op_index, killed, cur_nb)
                if rebuilt is not None:
                    out += rebuilt + b" "
            operand_start = None
            op_index += 1
            i += 1
            continue

        if op == "Tf":
            cur_nb = _font_bytes_of(tokens, ops_start, i, font_bytes)
        _emit_range(out, tokens, ops_start, i + 1)
        operand_start = None
        op_index += 1
        i += 1

    if operand_start is not None:
        _emit_range(out, tokens, operand_start, n)

    return bytes(out)

def _font_bytes_of(tokens, i0, i1, font_bytes):
    if not font_bytes:
        return 1
    for k in range(i0, i1):
        t = tokens[k]
        if isinstance(t, bytes) and t.startswith(b"/"):
            return font_bytes.get(t[1:].decode("latin-1"), 1)
    return 1

def _emit_range(out, tokens, i0, i1):
    for t in tokens[i0:i1]:
        out += t if isinstance(t, bytes) else str(t).encode("latin-1")
        out += b" "

def _rebuild_text_op_adv(tokens, ops_start, op_i, op_index, killed, nbytes,
                         advs):
    op = tokens[op_i].decode("latin-1")
    if op not in ("Tj", "TJ"):
        return None

    if op == "TJ":
        arr, _ni = _read_array(tokens, _index_of(tokens, ops_start, op_i))
        parts = []
        for item in arr:
            if isinstance(item, list):
                parts.extend((c, True) for c in item)
            elif isinstance(item, (int, float)):
                parts.append((item, False))
            else:
                parts.extend((c, True) for c in _string_codes(item, nbytes))
    else:
        str_tok = None
        for k in range(op_i - 1, ops_start - 1, -1):
            t = tokens[k]
            if t.startswith(b"(") or (t.startswith(b"<") and
                                      not t.startswith(b"<<")):
                str_tok = t
                break
        if str_tok is None:
            return None
        parts = [(c, True) for c in _string_codes(str_tok, nbytes)]

    items = []
    buf = []
    pending = 0.0
    ci = 0
    any_kill = False
    for val, is_text in parts:
        if not is_text:
            pending += float(val)
            continue
        idx = ci
        ci += 1
        if (op_index, idx) in killed:
            any_kill = True
            info = advs.get((op_index, idx))
            if info is None or not info[1]:
                return None
            pending -= 1000.0 * info[0] / info[1]
            continue
        if pending:
            if buf:
                items.append(buf)
                buf = []
            items.append(pending)
            pending = 0.0
        buf.append(val)
    if buf:
        items.append(buf)
    if pending:
        items.append(pending)

    if not any_kill or not items:
        return None
    return _serialize_tj_array(items, nbytes) + b" TJ"

def _rebuild_text_op(tokens, ops_start, op_i, op_index, killed, nbytes=1):
    op = tokens[op_i].decode("latin-1")

    if op == "TJ":
        arr = None
        for t in tokens[ops_start:op_i]:
            if t == b"[":
                arr, _ = _read_array(tokens, _index_of(tokens, ops_start, op_i))
                break
        if arr is None:
            return None
        new_items, any_text = _filter_tj_array(arr, op_index, killed, nbytes)
        if not any_text:
            return None
        prefix = b" ".join(
            t if isinstance(t, bytes) else str(t).encode("latin-1")
            for t in tokens[ops_start:_array_start(tokens, ops_start, op_i)])
        body = _serialize_tj_array(new_items, nbytes)
        head = prefix + (b" " if prefix else b"")
        return head + body + b" TJ"

    str_tok = None
    str_pos = -1
    for k in range(op_i - 1, ops_start - 1, -1):
        t = tokens[k]
        if t.startswith(b"(") or (t.startswith(b"<") and
                                  not t.startswith(b"<<")):
            str_tok = t
            str_pos = k
            break
    if str_tok is None:
        return None

    codes = _string_codes(str_tok, nbytes)
    kept = []
    for idx, code in enumerate(codes):
        if (op_index, idx) not in killed:
            kept.append(code)

    if not kept:
        return None

    prefix = b" ".join(
        t if isinstance(t, bytes) else str(t).encode("latin-1")
        for t in tokens[ops_start:str_pos])
    head = prefix + (b" " if prefix else b"")
    return head + _encode_pdf_string(_codes_to_bytes(kept, nbytes)) + \
        b" " + op.encode("latin-1")

def _array_start(tokens, i0, i1):
    for k in range(i0, i1):
        if tokens[k] == b"[":
            return k
    return i1

def _index_of(tokens, i0, i1):
    for k in range(i0, i1):
        if tokens[k] == b"[":
            return k
    return i0

def _filter_tj_array(arr, op_index, killed, nbytes=1):
    out = []
    char_idx = 0
    for item in arr:
        if isinstance(item, list):
            sub = []
            for c in item:
                if (op_index, char_idx) not in killed:
                    sub.append(c)
                char_idx += 1
            out.append(sub)
        elif isinstance(item, (int, float)):
            out.append(item)
        else:
            codes = _string_codes(item, nbytes)
            sub = []
            for c in codes:
                if (op_index, char_idx) not in killed:
                    sub.append(c)
                char_idx += 1
            out.append(sub)

    cleaned = []
    for item in out:
        if isinstance(item, list):
            if item:
                cleaned.append(item)
        else:
            cleaned.append(item)
    if not cleaned:
        return [], False
    if all(isinstance(x, (int, float)) for x in cleaned):
        return [], False
    return cleaned, True

def _serialize_tj_array(items, nbytes=1):
    parts = []
    for item in items:
        if isinstance(item, list):
            parts.append(_encode_pdf_string(_codes_to_bytes(item, nbytes)))
        elif isinstance(item, (int, float)):
            if item == int(item):
                parts.append(b"%d" % int(item))
            else:
                parts.append(b"%.4f" % item)
        else:
            parts.append(_encode_pdf_string(item))
    return b"[ " + b" ".join(parts) + b" ]"

def _encode_pdf_string(raw):
    printable = sum(1 for c in raw if 32 <= c < 127)
    if raw and printable / len(raw) < 0.6:
        return b"<" + raw.hex().encode("ascii") + b">"
    esc = bytearray()
    for c in raw:
        if c in (0x28, 0x29, 0x5C):
            esc.append(0x5C)
            esc.append(c)
        elif c < 32 or c > 126:
            esc.append(0x5C)
            esc += b"%03o" % c
        else:
            esc.append(c)
    return b"(" + bytes(esc) + b")"

def clean_metadata(doc):
    removed = []
    trailer = doc.trailer if isinstance(doc.trailer, dict) else {}

    info_ref = trailer.get("Info")
    if isinstance(info_ref, Ref):
        info = doc.objects.get(tuple(info_ref))
        if isinstance(info, dict):
            for key in list(info.keys()):
                info.pop(key, None)
            info["Producer"] = "PDF Viewer (redacted)"
            removed.append("Info")

    cat = doc.resolve(doc.root_ref) if getattr(doc, "root_ref", None) else None
    if isinstance(cat, dict):
        if "Metadata" in cat:
            cat.pop("Metadata", None)
            removed.append("XMP Metadata")

    return removed

def clean_outline_titles(doc, killed_texts):
    changed = 0
    if not killed_texts:
        return changed

    for key, val in list(doc.objects.items()):
        if not isinstance(val, dict):
            continue
        title = val.get("Title")
        if not isinstance(title, (bytes, str)):
            continue
        if "Dest" not in val and "Parent" not in val and "A" not in val:
            continue

        text = _bytes_to_text(title)
        norm = _normalize(text)
        for kt in killed_texts:
            if kt and (kt in norm or norm in kt):
                val["Title"] = b"[redacted]"
                changed += 1
                break

    return changed

def collect_outline_titles(doc):
    out = []
    for key, val in list(doc.objects.items()):
        if not isinstance(val, dict):
            continue
        title = val.get("Title")
        if not isinstance(title, (bytes, str)):
            continue
        if "Dest" not in val and "Parent" not in val and "A" not in val:
            continue
        out.append(_normalize(_bytes_to_text(title)))
    return out

def _bytes_to_text(raw):
    if isinstance(raw, str):
        raw = raw.encode("latin-1", "replace")
    if raw.startswith(b"("):
        return _decode_literal(raw[1:-1]).decode("latin-1", "replace")
    if raw.startswith(b"<") and not raw.startswith(b"<<"):
        hx = re.sub(rb"[^0-9A-Fa-f]", b"", raw[1:-1])
        if len(hx) % 2:
            hx += b"0"
        try:
            return bytes.fromhex(hx.decode("ascii")).decode("latin-1")
        except ValueError:
            return ""
    return raw.decode("latin-1", "replace")

def _normalize(s):
    return re.sub(r"\s+", " ", (s or "").strip()).lower()

def apply_redactions(src_path, out_path, redactions, clean_meta=True):
    from pdfedit import build_pdf, count_signatures

    with open(src_path, "rb") as fp:
        data = fp.read()

    doc = PDFDocument.load(data)
    if doc.encrypted and not doc.password_ok:
        raise NeedPassword("这份文档有口令保护，请先输入口令再操作")
    if not doc.pages_ref:
        raise ValueError("无法定位页面树，文件可能不是标准 PDF")

    refs = doc.page_refs()

    per_page = {}
    for r in redactions:
        try:
            pno = int(r.get("page", 1))
            x = float(r.get("x", 0))
            y = float(r.get("y", 0))
            w = float(r.get("w", 0))
            h = float(r.get("h", 0))
        except (TypeError, ValueError):
            continue
        if w <= 0 or h <= 0:
            continue
        if not (1 <= pno <= len(refs)):
            continue
        per_page.setdefault(pno - 1, []).append(
            (x, y, x + w, y + h))

    if not per_page:
        raise ValueError("没有有效的涂黑区域")

    total_glyphs = 0
    stats = []
    orphans = set()
    killed_texts = set()
    for pidx, rects in per_page.items():
        pref = refs[pidx]

        content = read_page_content(doc, pref)
        n_killed = 0
        if content.strip():
            resources = doc.resolve(doc.inherited(pref, "Resources"))
            interp = ContentStreamInterpreter(doc, resources)
            interp.run(content)
            by_font = {}
            for g in interp.glyphs:
                if any(g.intersects(r) for r in rects):
                    n_killed += 1
                    by_font.setdefault((g.tag, g.font_alias), []).append(g.code)
            for (gtag, alias), codes in by_font.items():
                if gtag is None:
                    info = interp.font(alias)
                else:
                    xo = interp.xobjs.get(gtag) or {}
                    info = _font_info_of(doc, xo.get("resources"), alias)
                txt = info.text_of(codes)
                if txt:
                    killed_texts.add(_normalize(txt))
        total_glyphs += n_killed

        result = redact_page_content(doc, pref, rects)
        if result is None:
            continue
        new_content, xobj_edits = result

        old_streams = _collect_content_refs(doc, pref)
        sdict = {"Length": len(new_content)}
        new_ref = doc.new_obj((sdict, new_content))
        page = doc.resolve(pref)
        if isinstance(page, dict):
            page["Contents"] = new_ref
        orphans.update(old_streams)

        for tag, new_xo in xobj_edits.items():
            real_tag = _isolate_xobject(doc, pref, tag)
            old = doc.objects.get(real_tag)
            if not isinstance(old, tuple):
                continue
            d = dict(old[0])
            d["Length"] = len(new_xo)
            doc.objects[real_tag] = (d, new_xo)

        stats.append({"page": pidx + 1, "removed_glyphs": n_killed,
                      "boxes": len(rects),
                      "xobjects": len(xobj_edits)})

    removed_meta = clean_metadata(doc) if clean_meta else []
    n_outline = clean_outline_titles(doc, killed_texts) if clean_meta else 0

    dropped_objs = _drop_objects(doc, orphans)
    bypass = clean_text_bypasses(doc)
    dropped_objs += _gc_unreachable(doc)

    n_sig = count_signatures(doc)

    size = build_pdf(doc, {}, out_path)
    return {
        "ok": True,
        "size": size,
        "strippedSignatures": n_sig,
        "pages": len(refs),
        "pages_redacted": len(stats),
        "removed_glyphs": total_glyphs,
        "metadata_cleaned": removed_meta,
        "outline_titles_cleaned": n_outline,
        "dropped_objects": dropped_objs,
        "bypass_cleaned": {k: v for k, v in bypass},
        "details": stats,
    }

def apply_text_replace(src_path, out_path, replacements, clean_meta=True):
    from pdfedit import (ContentBuilder, build_cjk_font, build_pdf,
                         has_non_latin, _attach_font_resource)

    with open(src_path, "rb") as fp:
        data = fp.read()
    doc = PDFDocument.load(data)
    if doc.encrypted and not doc.password_ok:
        raise NeedPassword("这份文档有口令保护，请先输入口令再操作")
    if not doc.pages_ref:
        raise ValueError("无法定位页面树，文件可能不是标准 PDF")
    refs = doc.page_refs()

    per_page = {}
    for r in replacements:
        try:
            pno = int(r.get("page", 1))
            x = float(r.get("x", 0)); y = float(r.get("y", 0))
            w = float(r.get("w", 0)); h = float(r.get("h", 0))
            txt = str(r.get("text") or "")
        except (TypeError, ValueError):
            continue
        if w <= 0 or h <= 0 or not txt:
            continue
        if not (1 <= pno <= len(refs)):
            continue
        per_page.setdefault(pno - 1, []).append(
            ((x, y, x + w, y + h), txt))

    if not per_page:
        raise ValueError("没有有效的替换区域")

    stats = []
    total_replaced = 0
    total_reused = 0
    for pidx, items in per_page.items():
        pref = refs[pidx]
        content = read_page_content(doc, pref)
        resources = doc.resolve(doc.inherited(pref, "Resources"))

        font_bytes = {}
        if isinstance(resources, dict):
            fonts = doc.resolve(resources.get("Font"))
            if isinstance(fonts, dict):
                for alias, fref in fonts.items():
                    try:
                        info = FontInfo(doc, doc.resolve(fref))
                        font_bytes[str(alias)] = info.code_bytes
                    except Exception:
                        font_bytes[str(alias)] = 1

        glyphs = []
        interp = None
        if content.strip():
            interp = ContentStreamInterpreter(doc, resources)
            interp.run(content)
            glyphs = interp.glyphs

        all_killed = set()
        advs = {}
        anchors = []
        for rect, txt in items:
            hit = [g for g in glyphs
                   if g.tag is None and g.intersects(rect)]
            if not hit:
                raise ValueError("第 %d 页的替换区域没有框到任何文字"
                                 % (pidx + 1))
            all_killed |= {(g.op_index, g.char_index) for g in hit}
            for g in hit:
                advs[(g.op_index, g.char_index)] = (g.adv, g.em)
            anchor = min(hit, key=lambda g: (g.op_index, g.char_index))
            anchors.append((anchor, txt))

        del_content = _rewrite_text(content, all_killed, font_bytes, advs=advs)

        page_fonts = {}
        if isinstance(resources, dict):
            fs = resources.get("Font")
            if isinstance(fs, Ref):
                fs = doc.resolve(fs)
            if isinstance(fs, dict):
                page_fonts = fs

        def _reuse(anchor, txt):
            alias = str(getattr(anchor, "font_alias", "") or "")
            fi = interp.fonts.get(alias) if interp is not None else None
            if fi is None or not fi.to_unicode or alias not in page_fonts:
                return None
            rev = {}
            for code, ch in fi.to_unicode.items():
                if len(ch) == 1:
                    rev.setdefault(ch, code)
            try:
                codes = [rev[c] for c in txt]
            except KeyError:
                return None
            nb = fi.code_bytes
            return alias, b"".join(int(c).to_bytes(nb, "big") for c in codes)

        reused = []
        fallback = []
        for anchor, txt in anchors:
            got = _reuse(anchor, txt)
            if got:
                reused.append((anchor, got[0], got[1]))
            else:
                fallback.append((anchor, txt))

        all_text = "".join(txt for _, txt in fallback)
        cjk_ref = cjk_subset = None
        if has_non_latin(all_text):
            cjk_ref, cjk_subset = build_cjk_font(
                doc, {ord(c) for c in all_text})

        new_builder = ContentBuilder()
        if cjk_subset is not None:
            new_builder.set_cid_font(cjk_ref, cjk_subset)
        for anchor, alias, raw in reused:
            bx, by = anchor.base
            new_builder.raw_text(bx, by, raw,
                                 anchor.font_size or 12.0, alias)
            new_builder.fonts[alias] = page_fonts[alias]
        for anchor, txt in fallback:
            anchor_baseline = anchor.base
            new_builder.text(anchor_baseline[0], anchor_baseline[1], txt,
                            anchor.font_size or 12.0, (0, 0, 0))
        new_stream_bytes = new_builder.to_bytes()

        old_streams = _collect_content_refs(doc, pref)
        page = doc.resolve(pref)
        new_refs = [
            doc.new_obj(({"Length": len(del_content)}, del_content)),
            doc.new_obj(({"Length": len(new_stream_bytes)}, new_stream_bytes)),
        ]
        if isinstance(page, dict):
            page["Contents"] = new_refs
        fr = new_builder.font_resources()
        if fr:
            _attach_font_resource(doc, pref, fr)
        _drop_objects(doc, old_streams)

        replaced = len(all_killed)
        total_replaced += replaced
        total_reused += len(reused)
        stats.append({"page": pidx + 1, "replaced_glyphs": replaced,
                      "items": len(anchors), "reused_font": len(reused)})

    size = build_pdf(doc, {}, out_path)
    return {"ok": True, "size": size, "pages": len(refs),
            "pages_replaced": len(stats),
            "replaced_glyphs": total_replaced,
            "reused_font": total_reused, "details": stats}

def _collect_content_refs(doc, page_ref):
    page = doc.resolve(page_ref)
    if not isinstance(page, dict):
        return set()
    out = set()

    def walk(node):
        if isinstance(node, Ref):
            out.add(tuple(node))
            val = doc.objects.get(tuple(node))
            if isinstance(val, list):
                for x in val:
                    walk(x)
        elif isinstance(node, list):
            for x in node:
                walk(x)

    walk(page.get("Contents"))
    return out

def clean_text_bypasses(doc):
    out = []

    n_annot = 0
    for pref in doc.page_refs():
        page = doc.resolve(pref)
        if not isinstance(page, dict):
            continue
        annots = doc.resolve(page.get("Annots"))
        if not isinstance(annots, list):
            continue
        for aref in annots:
            ad = doc.resolve(aref)
            if not isinstance(ad, dict):
                continue
            for key in ("Contents", "RC"):
                if key in ad:
                    ad.pop(key, None)
                    n_annot += 1
    if n_annot:
        out.append(("annotations", n_annot))

    cat = doc.resolve(doc.root_ref) if getattr(doc, "root_ref", None) else None

    n_field = 0
    if isinstance(cat, dict):
        acro = doc.resolve(cat.get("AcroForm"))
        if isinstance(acro, dict):
            def walk_field(ref, depth=0):
                nonlocal n_field
                if depth > 20:
                    return
                fd = doc.resolve(ref)
                if not isinstance(fd, dict):
                    return
                for key in ("V", "DV"):
                    if key in fd:
                        fd.pop(key, None)
                        n_field += 1
                kids = doc.resolve(fd.get("Kids"))
                if isinstance(kids, list):
                    for k in kids:
                        walk_field(k, depth + 1)

            fields = doc.resolve(acro.get("Fields"))
            if isinstance(fields, list):
                for f in fields:
                    walk_field(f)
    if n_field:
        out.append(("formValues", n_field))

    if isinstance(cat, dict):
        names = doc.resolve(cat.get("Names"))
        if isinstance(names, dict) and "EmbeddedFiles" in names:
            names.pop("EmbeddedFiles", None)
            out.append(("embeddedFiles", 1))
        if "AF" in cat:
            cat.pop("AF", None)
            out.append(("associatedFiles", 1))

    return out

def _gc_unreachable(doc):
    tr = doc.trailer if isinstance(doc.trailer, dict) else {}
    roots = []
    for key in ("Root", "Info", "Encrypt"):
        v = tr.get(key)
        if isinstance(v, Ref):
            roots.append(tuple(v))
    rr = getattr(doc, "root_ref", None)
    if isinstance(rr, Ref) and tuple(rr) not in roots:
        roots.append(tuple(rr))

    seen = set()
    stack = list(roots)
    while stack:
        key = stack.pop()
        if key in seen:
            continue
        seen.add(key)
        val = doc.objects.get(key)
        if val is None:
            continue
        found = set()
        _refs_in(val, found)
        for r in found:
            if r not in seen:
                stack.append(r)

    dead = [k for k in list(doc.objects.keys()) if tuple(k) not in seen]
    for k in dead:
        del doc.objects[k]
    return len(dead)

def _page_xobjects(doc, page_ref):
    page = doc.resolve(page_ref)
    if not isinstance(page, dict):
        return None
    res = doc.resolve(doc.inherited(page_ref, "Resources"))
    if not isinstance(res, dict):
        return None
    xo = doc.resolve(res.get("XObject"))
    return xo if isinstance(xo, dict) else None

def _xobject_shared_with(doc, tag, page_ref):
    n = 0
    for other in doc.page_refs():
        if tuple(other) == tuple(page_ref):
            continue
        xo = _page_xobjects(doc, other)
        if not xo:
            continue
        for v in xo.values():
            if isinstance(v, Ref) and tuple(v) == tag:
                n += 1
                break
    return n

def _isolate_xobject(doc, page_ref, tag):
    if not _xobject_shared_with(doc, tag, page_ref):
        return tag

    xo = _page_xobjects(doc, page_ref)
    if not xo:
        return tag
    alias = None
    for k, v in xo.items():
        if isinstance(v, Ref) and tuple(v) == tag:
            alias = k
            break
    if alias is None:
        return tag

    old = doc.objects.get(tag)
    if not isinstance(old, tuple):
        return tag
    d = dict(old[0])
    d["Length"] = len(old[1])
    new_ref = doc.new_obj((d, old[1]))

    page = doc.resolve(page_ref)
    res = doc.resolve(doc.inherited(page_ref, "Resources"))
    new_res = dict(res) if isinstance(res, dict) else {}
    new_xo = dict(xo)
    new_xo[alias] = new_ref
    new_res["XObject"] = new_xo
    page["Resources"] = new_res
    return tuple(new_ref)

def _refs_in(val, out):
    if isinstance(val, Ref):
        out.add(tuple(val))
    elif isinstance(val, list):
        for v in val:
            _refs_in(v, out)
    elif isinstance(val, dict):
        for v in val.values():
            _refs_in(v, out)
    elif isinstance(val, tuple) and len(val) == 2 and isinstance(val[0], dict):
        _refs_in(val[0], out)

def _drop_objects(doc, refs):
    if not refs:
        return 0

    keys = set(refs)
    still_used = set()
    for key, val in doc.objects.items():
        if key in keys:
            continue
        found = set()
        _refs_in(val, found)
        still_used |= (found & keys)

    dropped = 0
    for key in keys - still_used:
        if key in doc.objects:
            del doc.objects[key]
            dropped += 1
    return dropped
