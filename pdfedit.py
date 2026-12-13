import bisect
import hashlib
import math
import os
import re
import zlib

import pdfcrypt
import pdfimage
import pdffont

_SEC_CACHE = {}
_SEC_CACHE_MAX = 8

_PW_BY_SIG = {}

def remember_password(path_or_data, password):
    data = path_or_data
    if isinstance(data, str):
        try:
            with open(data, "rb") as fp:
                data = fp.read()
        except OSError:
            return False
    try:
        sig = hashlib.sha1(data).hexdigest()[:20]
    except TypeError:
        return False
    _PW_BY_SIG[sig] = bytes(password or b"")
    return True

def forget_password(path_or_data):
    data = path_or_data
    if isinstance(data, str):
        try:
            with open(data, "rb") as fp:
                data = fp.read()
        except OSError:
            return False
    try:
        sig = hashlib.sha1(data).hexdigest()[:20]
    except TypeError:
        return False
    _PW_BY_SIG.pop(sig, None)
    return True

WHITESPACE = b"\x00\t\n\x0c\r "
DELIMITERS = b"()<>[]{}/%,;"
SKIP_CHARS = b",;"

def tokenize(data):
    tokens = []
    i = 0
    n = len(data)
    while i < n:
        ch = data[i:i + 1]

        if ch in WHITESPACE:
            i += 1
            continue

        if ch in SKIP_CHARS:
            i += 1
            continue

        if ch == b"%":
            j = data.find(b"\n", i)
            i = n if j < 0 else j + 1
            continue

        if ch in b"[]{}":
            tokens.append(ch)
            i += 1
            continue

        if ch == b"/":
            j = i + 1
            while j < n and data[j:j + 1] not in WHITESPACE and \
                    data[j:j + 1] not in DELIMITERS:
                j += 1
            tokens.append(data[i:j])
            i = j
            continue

        if ch == b"(":
            depth = 1
            j = i + 1
            while j < n and depth > 0:
                c = data[j:j + 1]
                if c == b"\\":
                    j += 2
                    continue
                if c == b"(":
                    depth += 1
                elif c == b")":
                    depth -= 1
                j += 1
            tokens.append(data[i:j])
            i = j
            continue

        if ch == b"<" and data[i:i + 2] != b"<<":
            j = data.find(b">", i)
            j = n if j < 0 else j + 1
            tokens.append(data[i:j])
            i = j
            continue

        if data[i:i + 2] == b"<<":
            tokens.append(b"<<")
            i += 2
            continue
        if data[i:i + 2] == b">>":
            tokens.append(b">>")
            i += 2
            continue

        j = i
        while j < n and data[j:j + 1] not in WHITESPACE and \
                data[j:j + 1] not in DELIMITERS:
            j += 1
        if j == i:
            j = i + 1
        tokens.append(data[i:j])
        i = j
    return tokens

def parse_object(tokens, pos):
    if pos >= len(tokens):
        return None, pos

    tok = tokens[pos]

    if tok == b"<<":
        pos += 1
        out = {}
        while pos < len(tokens) and tokens[pos] != b">>":
            key = tokens[pos]
            if not key.startswith(b"/"):
                pos += 1
                continue
            key = decode_name(key)
            val, pos = parse_object(tokens, pos + 1)
            out[key] = val
        return out, pos + 1

    if tok == b"[":
        pos += 1
        out = []
        while pos < len(tokens) and tokens[pos] != b"]":
            val, pos = parse_object(tokens, pos)
            out.append(val)
        return out, pos + 1

    if tok.startswith(b"/"):
        return Name(decode_name(tok)), pos + 1

    if tok.startswith(b"(") or tok.startswith(b"<"):
        return tok, pos + 1

    if tok == b"true":
        return True, pos + 1
    if tok == b"false":
        return False, pos + 1
    if tok == b"null":
        return None, pos + 1

    if _is_number(tok) and pos + 2 < len(tokens):
        if _is_int(tok) and _is_int(tokens[pos + 1]) and tokens[pos + 2] == b"R":
            return Ref(int(tok), int(tokens[pos + 1])), pos + 3

    if _is_number(tok):
        return _to_number(tok), pos + 1

    return tok, pos + 1

def _is_number(b):
    try:
        float(b)
        return True
    except (ValueError, TypeError):
        return False

def _is_int(b):
    return bool(re.fullmatch(rb"[+-]?\d+", b or b""))

def _to_number(b):
    return int(b) if _is_int(b) else float(b)

MAX_INFLATE = 256 * 1024 * 1024

def inflate_stream(raw, limit=MAX_INFLATE):
    d = zlib.decompressobj()
    out = d.decompress(raw, limit + 1)
    if len(out) > limit:
        raise ValueError(
            "这段内容流解压后超过 %d MB，已中止（文件可能异常）"
            % (limit // 1048576))
    if not d.eof:
        out += d.flush()
        if len(out) > limit:
            raise ValueError(
                "这段内容流解压后超过 %d MB，已中止（文件可能异常）"
                % (limit // 1048576))
    return out

class Name(str):
    __slots__ = ()

PV_EDIT_KEY = "PVEdit"
PV_FONT_KEY = "PVFont"
PV_FIELD_KEY = "PVField"

class Ref(tuple):
    __slots__ = ()

    def __new__(cls, num, gen):
        return super().__new__(cls, (num, gen))

    @property
    def num(self):
        return self[0]

    @property
    def gen(self):
        return self[1]

def decode_name(raw):
    if not raw.startswith(b"/"):
        return raw.decode("latin-1")
    body = raw[1:]
    out = bytearray()
    i = 0
    while i < len(body):
        if body[i:i + 1] == b"#" and i + 2 < len(body):
            try:
                out.append(int(body[i + 1:i + 3], 16))
                i += 3
                continue
            except ValueError:
                pass
        out.append(body[i])
        i += 1
    return bytes(out).decode("latin-1")

def encode_name(s):
    out = bytearray(b"/")
    for byte in s.encode("latin-1", "replace"):
        if byte < 0x21 or byte > 0x7E or byte in b"()<>[]{}/%#":
            out += b"#%02X" % byte
        else:
            out.append(byte)
    return bytes(out)

_WS = b"\x00\t\n\x0c\r "

_VALUE_HEADS = b"<[/0123456789(ntf"

def _trim_eol(raw):
    if raw.endswith(b"\r\n"):
        return raw[:-2]
    if raw.endswith(b"\n"):
        return raw[:-1]
    return raw

def scan_obj_heads(data):
    out = []
    n = len(data)
    pos = 0
    while True:
        k = data.find(b"obj", pos)
        if k < 0:
            break
        pos = k + 3
        if k < 1 or data[k - 1] not in _WS:
            continue
        j = k + 3
        while j < n and data[j] in _WS:
            j += 1
        if j >= n or data[j] not in _VALUE_HEADS:
            continue
        i = k - 1
        while i >= 0 and data[i] in _WS:
            i -= 1
        ge = i + 1
        while i >= 0 and 48 <= data[i] <= 57:
            i -= 1
        if i + 1 == ge:
            continue
        gen = int(data[i + 1:ge])
        if i < 0 or data[i] not in _WS:
            continue
        while i >= 0 and data[i] in _WS:
            i -= 1
        ne = i + 1
        while i >= 0 and 48 <= data[i] <= 57:
            i -= 1
        if i + 1 == ne:
            continue
        out.append((i + 1, int(data[i + 1:ne]), gen, k + 3))
    return out

class PDFDocument:

    def __init__(self):
        self.objects = {}
        self.trailer = {}
        self.root_ref = None
        self.pages_ref = None
        self.max_obj = 0
        self.security = None
        self._decryptor = None
        self._encrypt_ref = None
        self._pending = set()
        self.encrypted = False
        self.password_ok = True
        self._open_password = b""
        self._raw_streams = {}

    @staticmethod
    def is_stream(val):
        return (isinstance(val, tuple) and len(val) == 2
                and isinstance(val[0], dict) and isinstance(val[1], bytes))

    def stream_data(self, ref):
        if not isinstance(ref, Ref):
            return None
        key = (ref.num, ref.gen)
        val = self.objects.get(key)
        if not self.is_stream(val):
            return None
        if key in self._pending:
            dic, raw = val
            data, decoded = self._apply_filter(
                dic, raw, self._decryptor, ref.num, ref.gen)
            dic = dict(dic)
            if decoded:
                dic.pop("Filter", None)
                dic.pop("DecodeParms", None)
            dic["Length"] = len(data)
            self.objects[key] = (dic, data)
            self._pending.discard(key)
            return data
        return val[1]

    def reencrypt_encoder(self):
        if not self.encrypted or not self.password_ok or not self._open_password:
            return None
        sec = self.security
        if sec is None:
            return None
        try:
            return pdfcrypt.SecurityEncoder(
                self._open_password, b"",
                perms=getattr(sec, "p", pdfcrypt.PERM_ALL),
                algorithm="aes128" if getattr(sec, "r", 6) == 4 else "aes256")
        except Exception:
            return None

    def flush_pending(self):
        n = 0
        for key in list(self._pending):
            num, gen = key
            self.stream_data(Ref(num, gen))
            n += 1
        return n

    @classmethod
    def load(cls, data, password=b""):
        if b"%PDF-" not in data[:1024]:
            raise ValueError("这不是 PDF 文件（缺少 %PDF- 文件头）")
        doc = cls()
        doc._parse_objects(data)
        doc._find_root(data)
        if doc._setup_security(password, data) and doc._decryptor is not None:
            doc.objects.clear()
            doc.trailer = {}
            doc.max_obj = 0
            doc._parse_objects(data)
        doc._expand_objstm()
        doc._find_root(data)
        return doc

    def _setup_security(self, password, data=b""):
        ref = self.trailer.get("Encrypt")
        if not isinstance(ref, Ref):
            return False
        self.encrypted = True
        self._encrypt_ref = (ref.num, ref.gen)
        enc = self.objects.get((ref.num, ref.gen))
        if self.is_stream(enc):
            enc = enc[0]
        if not isinstance(enc, dict):
            self.password_ok = False
            return True

        sig = hashlib.sha1(data).hexdigest()[:20] if data else ""
        if not password and sig:
            password = _PW_BY_SIG.get(sig, b"")
        ck = (sig, bytes(password or b""))
        hit = _SEC_CACHE.get(ck) if sig else None
        if hit is not None:
            self.security = hit
            self.password_ok = hit.ok
            self._decryptor = hit if hit.ok else None
            self._open_password = bytes(password or b"")
            return True

        ids = self.trailer.get("ID")
        id0 = pdfcrypt.string_bytes(ids[0]) if isinstance(ids, list) and ids else b""
        try:
            sec = pdfcrypt.StandardSecurity(enc, id0, password or b"")
        except Exception:
            self.password_ok = False
            return True
        if sig:
            if len(_SEC_CACHE) >= _SEC_CACHE_MAX:
                _SEC_CACHE.clear()
            _SEC_CACHE[ck] = sec
        self.security = sec
        self.password_ok = sec.ok
        self._open_password = bytes(password or b"")
        self._decryptor = sec if sec.ok else None
        return True

    def _decrypt_value(self, num, gen, val):
        sec = self._decryptor
        if sec is None:
            return val
        if isinstance(val, bytes):
            if pdfcrypt.looks_like_token(val):
                raw = pdfcrypt.string_bytes(val)
                if not raw:
                    return val
                return sec.decrypt(num, gen, raw, False)
            return val
        if isinstance(val, dict):
            return {k: self._decrypt_value(num, gen, v) for k, v in val.items()}
        if isinstance(val, list):
            return [self._decrypt_value(num, gen, v) for v in val]
        return val

    def _expand_objstm(self):
        for val in list(self.objects.values()):
            if not self.is_stream(val):
                continue
            dic, data = val
            if dic.get("Type") != "ObjStm":
                continue
            n = dic.get("N")
            first = dic.get("First")
            if not (isinstance(n, int) and isinstance(first, int)):
                continue
            if n <= 0 or first <= 0 or first > len(data):
                continue
            head = data[:first].split()
            pairs = []
            for i in range(0, min(len(head) - 1, n * 2), 2):
                try:
                    pairs.append((int(head[i]), int(head[i + 1])))
                except ValueError:
                    pairs = []
                    break
            for i, (onum, off) in enumerate(pairs):
                start = first + off
                if i + 1 < len(pairs):
                    end = first + pairs[i + 1][1]
                else:
                    end = len(data)
                if not (0 <= start < end <= len(data)):
                    continue
                try:
                    obj, _ = parse_object(tokenize(data[start:end]), 0)
                except Exception:
                    continue
                if (onum, 0) in self.objects:
                    continue
                self.objects[(onum, 0)] = obj
                self.max_obj = max(self.max_obj, onum)

    def _parse_objects(self, data):
        self._raw_streams.clear()
        spans = []
        starts = []

        for num_start, num, gen, body_start in scan_obj_heads(data):
            if starts:
                i = bisect.bisect_right(starts, num_start) - 1
                if i >= 0 and num_start < spans[i][1]:
                    continue

            end = data.find(b"endobj", body_start)
            if end < 0:
                end = len(data)
            body = data[body_start:end]

            sm = re.search(rb"\bstream\r?\n?", body)
            head = body[:sm.start()] if sm else body
            tokens = tokenize(head)
            value, _ = parse_object(tokens, 0)
            if self._decryptor is not None and (num, gen) != self._encrypt_ref:
                value = self._decrypt_value(num, gen, value)

            if sm:
                raw, abs_start, abs_end = self._locate_stream(
                    data, body_start + sm.end(), value)
                if abs_end is not None:
                    spans.append((abs_start, abs_end))
                    starts.append(abs_start)
                if isinstance(value, dict):
                    lazy = (self._decryptor is not None
                            and (num, gen) != self._encrypt_ref
                            and value.get("Type") != "ObjStm"
                            and value.get("Type") != "XRef")
                    if lazy:
                        value = dict(value)
                        value["Length"] = len(raw)
                        self.objects[(num, gen)] = (value, raw)
                        self._pending.add((num, gen))
                        self.max_obj = max(self.max_obj, num)
                        continue

                    sdata, decoded = self._apply_filter(
                        value, raw, self._decryptor, num, gen)
                    value = dict(value)
                    if decoded:
                        if self._decryptor is None:
                            self._raw_streams[(num, gen)] = (
                                dict(value), raw, id(sdata))
                        value.pop("Filter", None)
                        value.pop("DecodeParms", None)
                    value["Length"] = len(sdata)
                    self.objects[(num, gen)] = (value, sdata)
                    self.max_obj = max(self.max_obj, num)
                    continue

            self.objects[(num, gen)] = value
            self.max_obj = max(self.max_obj, num)

    @staticmethod
    def _locate_stream(data, raw_start, value):
        n = len(data)
        if raw_start < n and data[raw_start:raw_start + 1] == b"\r":
            raw_start += 1
        if raw_start < n and data[raw_start:raw_start + 1] == b"\n":
            raw_start += 1

        length = None
        if isinstance(value, dict):
            length = value.get("Length")
            if isinstance(length, Ref):
                length = None

        if isinstance(length, int) and length >= 0 and raw_start + length <= n:
            p = raw_start + length
            e = data.find(b"endstream", max(raw_start, p - 4), min(n, p + 13))
            if e >= 0:
                if e >= p:
                    return data[raw_start:p], raw_start, p
                return _trim_eol(data[raw_start:e]), raw_start, e

        first_blank = None
        p = raw_start
        while True:
            e = data.find(b"endstream", p)
            if e < 0:
                break
            after = e + 9
            if after >= n or data[after] in _WS:
                j = after
                while j < n and data[j] in _WS:
                    j += 1
                if data[j:j + 6] == b"endobj":
                    return _trim_eol(data[raw_start:e]), raw_start, e
                if first_blank is None:
                    first_blank = e
            p = e + 9

        if first_blank is not None:
            return _trim_eol(data[raw_start:first_blank]), raw_start, first_blank
        return data[raw_start:], raw_start, None

    @staticmethod
    def _png_parms(value):
        parms = value.get("DecodeParms") if isinstance(value, dict) else None
        if isinstance(parms, list) and parms:
            parms = parms[0]
        if not isinstance(parms, dict):
            return None
        try:
            return parms if int(parms.get("Predictor") or 1) >= 10 else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _apply_filter(value, raw, sec=None, num=0, gen=0):
        if sec is not None:
            raw = sec.decrypt(num, gen, raw, True)

        filters = value.get("Filter") if isinstance(value, dict) else None
        fname = None
        if isinstance(filters, Name):
            fname = filters
        elif isinstance(filters, list) and filters:
            first = filters[0]
            fname = first if isinstance(first, Name) else None

        if fname in ("FlateDecode", "Fl"):
            if PDFDocument._png_parms(value):
                return raw, False
            try:
                return inflate_stream(raw), True
            except ValueError:
                raise
            except zlib.error:
                return raw, False
        return raw, False

    def _find_root(self, data):
        idx = data.rfind(b"trailer")
        while idx >= 0:
            end = data.find(b"startxref", idx)
            chunk = data[idx:end if end > 0 else idx + 4096]
            tm = re.search(rb"trailer\s*", chunk)
            if tm:
                tokens = tokenize(chunk[tm.end():])
                obj, _ = parse_object(tokens, 0)
                if isinstance(obj, dict):
                    self.trailer.update(obj)
                    if "Root" in obj:
                        break
            idx = data.rfind(b"trailer", 0, idx)

        if not isinstance(self.trailer.get("Root"), Ref):
            last = None
            for val in self.objects.values():
                if self.is_stream(val):
                    dic = val[0]
                    if dic.get("Type") == "XRef" and isinstance(dic.get("Root"), Ref):
                        last = dic
            if last is not None:
                for k in ("Root", "Info", "ID", "Size"):
                    if k in last:
                        self.trailer.setdefault(k, last[k])
                if not isinstance(self.trailer.get("Root"), Ref):
                    self.trailer["Root"] = last["Root"]

        root = self.trailer.get("Root")
        if isinstance(root, Ref):
            self.root_ref = root
        else:
            self.root_ref = self._find_catalog()

        if self.root_ref and self.root_ref in self.objects:
            cat = self.objects[self.root_ref]
            if isinstance(cat, dict) and isinstance(cat.get("Pages"), Ref):
                self.pages_ref = cat["Pages"]
            else:
                self.pages_ref = self._find_pages()
        else:
            self.pages_ref = self._find_pages()

    def _find_catalog(self):
        for (num, gen), val in self.objects.items():
            if isinstance(val, dict) and val.get("Type") == "Catalog":
                return Ref(num, gen)
        return None

    def _find_pages(self):
        for (num, gen), val in self.objects.items():
            if isinstance(val, dict) and val.get("Type") == "Pages" \
                    and "Parent" not in val:
                return Ref(num, gen)
        for (num, gen), val in self.objects.items():
            if isinstance(val, dict) and val.get("Type") == "Pages":
                return Ref(num, gen)
        return None

    def get(self, ref):
        if isinstance(ref, Ref):
            return self.objects.get(tuple(ref))
        return ref

    def resolve(self, ref):
        seen = 0
        while isinstance(ref, Ref) and seen < 32:
            ref = self.objects.get(tuple(ref))
            seen += 1
        return ref

    def new_obj(self, value):
        self.max_obj += 1
        self.objects[(self.max_obj, 0)] = value
        return Ref(self.max_obj, 0)

    def page_refs(self):
        out = []
        self._walk_pages(self.pages_ref, out, set())
        return out

    def _walk_pages(self, ref, out, visited):
        key = tuple(ref) if isinstance(ref, Ref) else None
        if key and key in visited:
            return
        if key:
            visited.add(key)

        node = self.resolve(ref)
        if not isinstance(node, dict):
            return
        ntype = node.get("Type")
        if ntype == "Page":
            out.append(ref if isinstance(ref, Ref) else None)
            return
        kids = self.resolve(node.get("Kids"))
        if isinstance(kids, list):
            for kid in kids:
                if isinstance(kid, Ref):
                    self._walk_pages(kid, out, visited)

    def page_dict(self, ref):
        return self.resolve(ref)

    def inherited(self, ref, key, default=None):
        seen = 0
        node = self.resolve(ref)
        while isinstance(node, dict) and seen < 32:
            if key in node:
                return node[key]
            parent = node.get("Parent")
            if not parent:
                break
            node = self.resolve(parent)
            seen += 1
        return default

class NeedPassword(ValueError):

    pass

class Encrypted(bytes):
    __slots__ = ()

def _hex_string(raw):
    return b"<" + bytes(raw).hex().encode("ascii") + b">"

def serialize_value(val, out):
    if isinstance(val, Encrypted):
        out += b"<" + bytes(val).hex().encode("ascii") + b">"
    elif val is None:
        out += b"null"
    elif val is True:
        out += b"true"
    elif val is False:
        out += b"false"
    elif isinstance(val, Name):
        out += encode_name(str(val))
    elif isinstance(val, Ref):
        out += b"%d %d R" % (val.num, val.gen)
    elif isinstance(val, (int, float)):
        if isinstance(val, float):
            if val == int(val) and abs(val) < 1e15:
                out += b"%d" % int(val)
            else:
                out += (b"%.6f" % val).rstrip(b"0").rstrip(b".")
        else:
            out += b"%d" % val
    elif isinstance(val, bytes):
        if pdfcrypt.looks_like_token(val):
            out += val
        else:
            out += _escape_literal(val)
    elif isinstance(val, str):
        out += _escape_literal(val.encode("latin-1", "replace"))
    elif isinstance(val, list):
        out += b"["
        for i, item in enumerate(val):
            if i:
                out += b" "
            serialize_value(item, out)
        out += b"]"
    elif isinstance(val, dict):
        out += b"<<"
        for k, v in val.items():
            out += encode_name(k) + b" "
            serialize_value(v, out)
            out += b" "
        out += b">>"
    else:
        out += b"null"

def _escape_literal(raw):
    out = bytearray(b"(")
    for byte in raw:
        if byte in (0x28, 0x29, 0x5C):
            out += b"\\" + bytes([byte])
        elif byte == 0x0A:
            out += b"\\n"
        elif byte == 0x0D:
            out += b"\\r"
        elif byte == 0x09:
            out += b"\\t"
        elif byte < 0x20 or byte > 0x7E:
            out += b"\\%03o" % byte
        else:
            out.append(byte)
    out += b")"
    return bytes(out)

def _encrypt_dict(sec):
    d = {
        "Filter": Name("Standard"),
        "V": sec.v,
        "R": sec.r,
        "Length": 128 if sec.r == 4 else 256,
        "O": _hex_string(sec.o),
        "U": _hex_string(sec.u),
        "P": sec.p,
        "CF": {"StdCF": {"CFM": Name(sec.cfm),
                         "AuthEvent": Name("DocOpen"),
                         "Length": 16 if sec.r == 4 else 32}},
        "StmF": Name("StdCF"),
        "StrF": Name("StdCF"),
        "EncryptMetadata": sec.encrypt_metadata,
    }
    if sec.r >= 5:
        d["OE"] = _hex_string(sec.oe)
        d["UE"] = _hex_string(sec.ue)
        d["Perms"] = _hex_string(sec.perms)
    return d

def _encrypt_value(val, sec, num, gen):
    if isinstance(val, Name):
        return val
    if isinstance(val, bytes):
        return Encrypted(sec.encrypt(num, gen, val, False))
    if isinstance(val, str):
        return Encrypted(sec.encrypt(num, gen,
                                     val.encode("latin-1", "replace"), False))
    if isinstance(val, dict):
        return {k: _encrypt_value(v, sec, num, gen) for k, v in val.items()}
    if isinstance(val, list):
        return [_encrypt_value(v, sec, num, gen) for v in val]
    return val

def _encrypt_stream(sdict, sdata, sec, num, gen):
    stype = str(sdict.get("Type") or "")
    if stype == "XRef" or (stype == "Metadata" and not sec.encrypt_metadata):
        return dict(sdict), sdata
    body = sec.encrypt(num, gen, sdata, True)
    nd = _encrypt_value(dict(sdict), sec, num, gen)
    nd["Length"] = len(body)
    return nd, body

def count_signatures(doc):
    return sum(1 for o in doc.objects.values()
               if isinstance(o, dict) and str(o.get("Type") or "") == "Sig")

def strip_signature_fields(doc):
    sigs = {ref for ref, o in doc.objects.items()
            if isinstance(o, dict) and str(o.get("Type") or "") == "Sig"}
    if not sigs:
        return 0

    fields = set()
    for ref, o in list(doc.objects.items()):
        if not isinstance(o, dict):
            continue
        if str(o.get("FT") or "") == "Sig":
            fields.add(ref)
        elif isinstance(o.get("V"), Ref) and tuple(o["V"]) in sigs:
            fields.add(ref)
    for ref in list(fields):
        o = doc.objects.get(ref)
        if isinstance(o, dict):
            for k in (o.get("Kids") or []):
                if isinstance(k, Ref):
                    fields.add(tuple(k))

    dead = sigs | fields

    for p_ref in doc.page_refs():
        page = doc.objects.get(tuple(p_ref))
        if not isinstance(page, dict):
            continue
        annots = page.get("Annots")
        if not isinstance(annots, list):
            continue
        kept = [a for a in annots
                if not (isinstance(a, Ref) and tuple(a) in dead)]
        if len(kept) != len(annots):
            page["Annots"] = kept

    root = doc.objects.get(tuple(doc.root_ref)) if doc.root_ref else None
    if isinstance(root, dict):
        acro = doc.resolve(root.get("AcroForm"))
        if isinstance(acro, dict):
            fl = acro.get("Fields")
            if isinstance(fl, list):
                kept = [f for f in fl
                        if not (isinstance(f, Ref) and tuple(f) in dead)]
                if kept:
                    acro["Fields"] = kept
                else:
                    acro.pop("Fields", None)
                    root.pop("AcroForm", None)

        perms = doc.resolve(root.get("Perms"))
        if isinstance(perms, dict):
            for k in ("DocMDP", "UR3"):
                v = perms.get(k)
                if isinstance(v, Ref) and tuple(v) in dead:
                    perms.pop(k, None)
            if not perms:
                root.pop("Perms", None)

    for ref in dead:
        doc.objects.pop(ref, None)

    return len(sigs)

_FLATE_GAIN = 0.8

def _flate_if_worth(sdict, sdata):
    if sdict.get("Filter") is not None or sdict.get("DecodeParms") is not None:
        return sdict, sdata
    if len(sdata) < 1024:
        return sdict, sdata
    try:
        comp = zlib.compress(sdata, 6)
    except Exception:
        return sdict, sdata
    if len(comp) >= len(sdata) * _FLATE_GAIN:
        return sdict, sdata
    out = dict(sdict)
    out["Filter"] = Name("FlateDecode")
    out["Length"] = len(comp)
    return out, comp

_OBJSTM_CHUNK = 200

def _is_index_stream(val):
    if not (isinstance(val, tuple) and len(val) == 2 and isinstance(val[0], dict)):
        return False
    return val[0].get("Type") in ("ObjStm", "XRef")

def _ref_pair(v):
    if not isinstance(v, Ref):
        return None
    try:
        return (int(v[0]), int(v[1]))
    except (TypeError, ValueError, IndexError):
        return None

def _stream_dict(val):
    if isinstance(val, tuple) and len(val) == 2 and isinstance(val[0], dict):
        return val[0]
    if isinstance(val, dict):
        return val
    return None

def strip_own_edit_content(doc):
    stats = {"streams": 0, "fonts": 0, "duplicates": 0}
    pages = []
    for pref in doc.page_refs():
        page = doc.resolve(pref)
        if isinstance(page, dict):
            pages.append(page)

    for page in pages:
        cur = page.get("Contents")
        if isinstance(cur, list):
            kept = []
            for x in cur:
                sd = _stream_dict(doc.resolve(x))
                if sd is not None and sd.get(PV_EDIT_KEY):
                    k = _ref_pair(x)
                    if k:
                        doc.objects.pop(k, None)
                    stats["streams"] += 1
                    continue
                kept.append(x)
            if len(kept) != len(cur):
                page["Contents"] = kept
        elif cur is not None:
            sd = _stream_dict(doc.resolve(cur))
            if sd is not None and sd.get(PV_EDIT_KEY):
                k = _ref_pair(cur)
                if k:
                    doc.objects.pop(k, None)
                page["Contents"] = []
                stats["streams"] += 1

    for page in pages:
        cur = page.get("Contents")
        if not isinstance(cur, list) or len(cur) < 2:
            continue
        prev = None
        cut = len(cur)
        for i in range(len(cur) - 1, -1, -1):
            v = doc.resolve(cur[i])
            if not isinstance(v, tuple):
                break
            if prev is None:
                prev = v[1]
                continue
            if v[1] != prev:
                break
            cut = i
        if cut < len(cur) - 1:
            for i in range(cut, len(cur) - 1):
                k = _ref_pair(cur[i])
                if k:
                    doc.objects.pop(k, None)
            page["Contents"] = cur[:cut] + [cur[-1]]
            stats["duplicates"] += len(cur) - 1 - cut

    font_keys = {k for k, v in doc.objects.items()
                 if isinstance(v, dict) and v.get(PV_FONT_KEY)}
    if not font_keys:
        return stats

    for page in pages:
        res = page.get("Resources")
        if isinstance(res, Ref):
            res = doc.resolve(res)
        if not isinstance(res, dict):
            continue
        fonts = res.get("Font")
        if isinstance(fonts, Ref):
            fonts = doc.resolve(fonts)
        if not isinstance(fonts, dict):
            continue
        for alias in list(fonts.keys()):
            if _ref_pair(fonts[alias]) in font_keys:
                del fonts[alias]

    for k in font_keys:
        f = doc.objects.get(k)
        if not isinstance(f, dict):
            continue
        victims = [k]
        desc_arr = doc.resolve(f.get("DescendantFonts"))
        for d in (desc_arr if isinstance(desc_arr, list) else []):
            dk = _ref_pair(d)
            if dk is None:
                continue
            victims.append(dk)
            ddict = doc.resolve(d)
            if isinstance(ddict, dict):
                fdesc = doc.resolve(ddict.get("FontDescriptor"))
                fdk = _ref_pair(ddict.get("FontDescriptor"))
                if fdk:
                    victims.append(fdk)
                    if isinstance(fdesc, dict):
                        ffk = _ref_pair(fdesc.get("FontFile2"))
                        if ffk:
                            victims.append(ffk)
        tuk = _ref_pair(f.get("ToUnicode"))
        if tuk:
            victims.append(tuk)
        for vt in victims:
            doc.objects.pop(vt, None)
        stats["fonts"] += 1
    return stats

def _objstm_eligible(val):
    if isinstance(val, tuple):
        return False
    if isinstance(val, dict):
        if val.get("Type") in ("ObjStm", "XRef"):
            return False
    return True

def build_pdf(doc, extra_streams, out_path, security=None,
              keep_signatures=False, use_objstm=None, mark_edit=False):
    if not keep_signatures:
        strip_signature_fields(doc)
    out = bytearray()
    out += b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"

    if hasattr(doc, "flush_pending"):
        doc.flush_pending()

    for (pnum, pgen), content in extra_streams.items():
        if not content:
            continue
        sdict = {
            "Length": len(content),
        }
        if mark_edit:
            sdict[PV_EDIT_KEY] = True
        stream_ref = doc.new_obj((sdict, content))

        page = doc.objects.get((pnum, pgen))
        if not isinstance(page, dict):
            continue
        old = page.get("Contents")
        if old is None:
            page["Contents"] = stream_ref
        elif isinstance(old, list):
            page["Contents"] = list(old) + [stream_ref]
        else:
            page["Contents"] = [old, stream_ref]

    enc_ref = None
    old_enc = None
    enc_key = None
    if security is not None:
        enc_ref = doc.new_obj(_encrypt_dict(security))
        enc_key = (enc_ref.num, enc_ref.gen)
        old_enc = getattr(doc, "_encrypt_ref", None)
        old_enc = tuple(old_enc) if old_enc else None

    objs = [(k, v) for k, v in sorted(doc.objects.items())
            if not (old_enc is not None and k == old_enc)
            and not _is_index_stream(v)]

    if use_objstm is None:
        use_objstm = (security is None and not keep_signatures
                      and not getattr(doc, "encrypted", False)
                      and isinstance(doc.root_ref, Ref))

    storable = []
    direct = []
    for key, val in objs:
        if use_objstm and key[1] == 0 and _objstm_eligible(val):
            storable.append((key, val))
        else:
            direct.append((key, val))

    offsets = {}
    for (num, gen), val in direct:
        offsets[(num, gen)] = len(out)
        out += b"%d %d obj\n" % (num, gen)
        seal = security is not None and (num, gen) != enc_key
        if isinstance(val, tuple) and len(val) == 2 and isinstance(val[0], dict):
            sdict, sdata = val
            raw_back = None
            if not seal:
                raws = getattr(doc, "_raw_streams", None)
                rb = raws.get((num, gen)) if raws else None
                if rb is not None and rb[2] == id(sdata):
                    raw_back = rb
            if raw_back is not None:
                odict, oraw, _ = raw_back
                sdict = dict(odict)
                sdict["Length"] = len(oraw)
                sdata = oraw
            elif seal:
                sdict, sdata = _encrypt_stream(sdict, sdata, security, num, gen)
            else:
                sdict, sdata = _flate_if_worth(sdict, sdata)
            serialize_value(sdict, out)
            out += b"\nstream\n"
            out += sdata
            out += b"\nendstream"
        else:
            if seal:
                val = _encrypt_value(val, security, num, gen)
            serialize_value(val, out)
        out += b"\nendobj\n"

    in_stm = {}
    next_num = doc.max_obj + 1
    if use_objstm:
        for i in range(0, len(storable), _OBJSTM_CHUNK):
            batch = storable[i:i + _OBJSTM_CHUNK]
            parts = []
            pairs = []
            pos = 0
            for (onum, _gen), val in batch:
                buf = bytearray()
                serialize_value(val, buf)
                body = bytes(buf)
                pairs.append((onum, pos))
                parts.append(body)
                pos += len(body) + 1
            head = (" ".join("%d %d" % p for p in pairs) + "\n").encode()
            raw = head + b"\n".join(parts) + b"\n"
            comp = zlib.compress(raw, 9)
            stm_num = next_num
            next_num += 1
            offsets[(stm_num, 0)] = len(out)
            out += b"%d 0 obj\n" % stm_num
            sdict = {
                "Type": Name("ObjStm"),
                "N": len(batch),
                "First": len(head),
                "Filter": Name("FlateDecode"),
                "Length": len(comp),
            }
            serialize_value(sdict, out)
            out += b"\nstream\n"
            out += comp
            out += b"\nendstream\nendobj\n"
            for idx, ((onum, _gen), _v) in enumerate(batch):
                in_stm[onum] = (stm_num, idx)

    if not use_objstm:
        xref_pos = len(out)
        count = doc.max_obj + 1
        out += b"xref\n"
        out += b"0 %d\n" % count
        out += b"0000000000 65535 f \n"
        for i in range(1, count):
            off = offsets.get((i, 0))
            if off is None:
                out += b"0000000000 65535 f \n"
            else:
                out += b"%010d 00000 n \n" % off
    else:
        xref_num = next_num
        next_num += 1
        count = next_num
        xref_pos = len(out)
        offsets[(xref_num, 0)] = xref_pos
        ent = bytearray()
        ent += b"\x00" + (0).to_bytes(4, "big") + (65535).to_bytes(2, "big")
        for i in range(1, count):
            if i in in_stm:
                sn, idx = in_stm[i]
                ent += b"\x02" + sn.to_bytes(4, "big") + idx.to_bytes(2, "big")
            elif (i, 0) in offsets:
                ent += b"\x01" + offsets[(i, 0)].to_bytes(4, "big") + b"\x00\x00"
            else:
                ent += b"\x00" + (0).to_bytes(4, "big") + (0).to_bytes(2, "big")
        comp = zlib.compress(bytes(ent), 9)
        out += b"%d 0 obj\n" % xref_num
        xdict = {
            "Type": Name("XRef"),
            "Size": count,
            "W": [1, 4, 2],
            "Filter": Name("FlateDecode"),
            "Length": len(comp),
            "Root": doc.root_ref,
        }
        if isinstance(doc.trailer.get("Info"), Ref):
            xdict["Info"] = doc.trailer["Info"]
        serialize_value(xdict, out)
        out += b"\nstream\n"
        out += comp
        out += b"\nendstream\nendobj\n"
        out += b"\nstartxref\n%d\n%%%%EOF\n" % xref_pos
        with open(out_path, "wb") as fp:
            fp.write(out)
        return len(out)

    trailer = {
        "Size": count,
        "Root": doc.root_ref,
    }
    if isinstance(doc.trailer.get("Info"), Ref):
        trailer["Info"] = doc.trailer["Info"]
    if enc_ref is not None:
        trailer["Encrypt"] = enc_ref
        trailer["ID"] = [_hex_string(security.id0),
                         _hex_string(security.id0)]
    out += b"trailer\n"
    serialize_value(trailer, out)
    out += b"\nstartxref\n%d\n%%%%EOF\n" % xref_pos

    with open(out_path, "wb") as fp:
        fp.write(out)
    return len(out)

class ContentBuilder:

    CID_ALIAS = "CJK"

    def __init__(self):
        self.ops = []
        self.fonts = {}
        self.cid_ref = None
        self.cid_subset = None
        self.cid_used = False
        self.missing_chars = set()
        self.xobjects = {}
        self.alpha = 1.0
        self.alpha_alias = "GSA"

    def set_cid_font(self, font_ref, subset):
        self.cid_ref = font_ref
        self.cid_subset = subset

    def _font_alias(self, base_font):
        for alias, val in self.fonts.items():
            if isinstance(val, dict) and str(val.get("BaseFont")) == base_font:
                return alias
        n = sum(1 for v in self.fonts.values() if isinstance(v, dict)) + 1
        alias = "F%d" % n
        self.fonts[alias] = {
            "Type": Name("Font"),
            "Subtype": Name("Type1"),
            "BaseFont": Name(base_font),
            "Encoding": Name("WinAnsiEncoding"),
        }
        return alias

    def rect(self, x, y, w, h, rgb, fill=True, stroke=False, line_width=1.0):
        r, g, b = rgb
        if fill:
            self.ops.append(f"{r:.4f} {g:.4f} {b:.4f} rg")
        if stroke:
            self.ops.append(f"{r:.4f} {g:.4f} {b:.4f} RG")
            self.ops.append(f"{line_width:.4f} w")
        self.ops.append(f"{x:.3f} {y:.3f} {w:.3f} {h:.3f} re")
        if fill and stroke:
            self.ops.append("B")
        elif fill:
            self.ops.append("f")
        else:
            self.ops.append("S")

    def ellipse(self, x, y, w, h, rgb, fill=True, stroke=False, line_width=1.0):
        k = 0.5523
        rx, ry = w / 2.0, h / 2.0
        cx, cy = x + rx, y + ry
        r, g, b = rgb
        if fill:
            self.ops.append(f"{r:.4f} {g:.4f} {b:.4f} rg")
        if stroke:
            self.ops.append(f"{r:.4f} {g:.4f} {b:.4f} RG")
            self.ops.append(f"{line_width:.4f} w")
        p = []
        p.append(f"{cx + rx:.3f} {cy:.3f} m")
        p.append(f"{cx + rx:.3f} {cy + ry * k:.3f} {cx + rx * k:.3f} "
                 f"{cy + ry:.3f} {cx:.3f} {cy + ry:.3f} c")
        p.append(f"{cx - rx * k:.3f} {cy + ry:.3f} {cx - rx:.3f} "
                 f"{cy + ry * k:.3f} {cx - rx:.3f} {cy:.3f} c")
        p.append(f"{cx - rx:.3f} {cy - ry * k:.3f} {cx - rx * k:.3f} "
                 f"{cy - ry:.3f} {cx:.3f} {cy - ry:.3f} c")
        p.append(f"{cx + rx * k:.3f} {cy - ry:.3f} {cx + rx:.3f} "
                 f"{cy - ry * k:.3f} {cx + rx:.3f} {cy:.3f} c")
        p.append("h")
        self.ops.extend(p)
        if fill and stroke:
            self.ops.append("B")
        elif fill:
            self.ops.append("f")
        else:
            self.ops.append("S")

    def line(self, x1, y1, x2, y2, rgb, line_width=1.0):
        r, g, b = rgb
        self.ops.append(
            f"{r:.4f} {g:.4f} {b:.4f} RG {line_width:.4f} w "
            f"{x1:.3f} {y1:.3f} m {x2:.3f} {y2:.3f} l S"
        )

    def image(self, alias, x, y, w, h, ref):
        self.xobjects[alias] = ref
        self.ops.append("q")
        self.ops.append(f"{w:.3f} 0 0 {h:.3f} {x:.3f} {y:.3f} cm")
        self.ops.append(f"/{alias} Do")
        self.ops.append("Q")

    def raw_text(self, x, y, raw, size, alias, rgb=(0, 0, 0)):
        r, g, b = rgb
        self.ops.append("BT")
        self.ops.append("%.4f %.4f %.4f rg" % (r, g, b))
        self.ops.append("/%s %.3f Tf" % (alias, size))
        self.ops.append("1 0 0 1 %.3f %.3f Tm" % (x, y))
        self.ops.append("<%s> Tj" % raw.hex().upper())
        self.ops.append("ET")

    def text(self, x, y, s, size, rgb, base_font="Helvetica", max_width=None):
        if max_width and max_width > 0:
            s = "\n".join(self.wrap_text(s, size, base_font, max_width))
        if s and self.cid_subset is not None and has_non_latin(s):
            self._text_cid(x, y, s, size, rgb)
            return

        alias = self._font_alias(base_font)
        r, g, b = rgb
        leading = line_leading(size)
        self.ops.append("BT")
        self.ops.append(f"{r:.4f} {g:.4f} {b:.4f} rg")
        self.ops.append(f"/{alias} {size:.3f} Tf")
        for i, ln in enumerate(split_lines(s)):
            self.ops.append(f"{x:.3f} {y:.3f} Td" if i == 0
                            else f"0 -{leading:.3f} Td")
            self.ops.append(f"({_pdf_text_encode(ln, base_font)}) Tj")
        self.ops.append("ET")

    def _text_cid(self, x, y, s, size, rgb):
        encs = []
        for ln in split_lines(s):
            enc, missing = self.cid_subset.encode(ln)
            if missing:
                self.missing_chars.update(missing)
            encs.append(enc)
        if not any(encs):
            return
        self.cid_used = True
        r, g, b = rgb
        leading = line_leading(size)
        self.ops.append("BT")
        self.ops.append(f"{r:.4f} {g:.4f} {b:.4f} rg")
        self.ops.append(f"/{self.CID_ALIAS} {size:.3f} Tf")
        for i, enc in enumerate(encs):
            self.ops.append(f"{x:.3f} {y:.3f} Td" if i == 0
                            else f"0 -{leading:.3f} Td")
            if enc:
                self.ops.append("<%s> Tj" % enc.hex().upper())
        self.ops.append("ET")

    def set_alpha(self, alpha, alias="GSA"):
        try:
            self.alpha = max(0.0, min(1.0, float(alpha)))
        except (TypeError, ValueError):
            self.alpha = 1.0
        self.alpha_alias = alias

    def text_rotated(self, x, y, s, angle_deg, size, rgb, base_font="Helvetica"):
        if not s:
            return
        rad = math.radians(float(angle_deg or 0))
        cos, sin = math.cos(rad), math.sin(rad)

        if self.cid_subset is not None and has_non_latin(s):
            enc, missing = self.cid_subset.encode(s)
            self.missing_chars.update(missing)
            if not enc:
                return
            self.cid_used = True
            alias = self.CID_ALIAS
            body = "<%s> Tj" % enc.hex().upper()
        else:
            alias = self._font_alias(base_font)
            body = "(%s) Tj" % _pdf_text_encode(s, base_font)

        r, g, b = rgb
        self.ops.append("q")
        self.ops.append("BT")
        self.ops.append(f"{r:.4f} {g:.4f} {b:.4f} rg")
        self.ops.append(f"/{alias} {size:.3f} Tf")
        self.ops.append(
            f"{cos:.5f} {sin:.5f} {-sin:.5f} {cos:.5f} {x:.3f} {y:.3f} Tm")
        self.ops.append(body)
        self.ops.append("ET")
        self.ops.append("Q")

    def wrap_text(self, s, size, base_font, max_width):
        out = []
        for line in split_lines(s):
            cur = ""
            for ch in line:
                if not cur or self.measure_text(cur + ch, size,
                                                base_font) <= max_width:
                    cur += ch
                    continue
                if not _is_wide(ch) and ch != " ":
                    k = cur.rfind(" ")
                    if k > 0:
                        out.append(cur[:k])
                        cur = cur[k + 1:] + ch
                        continue
                out.append(cur)
                cur = ch
            out.append(cur)
        return out

    def measure_text(self, s, size, base_font="Helvetica"):
        widths = STANDARD_WIDTHS.get(base_font) or STANDARD_WIDTHS["Helvetica"]
        total = 0.0
        for ch in s:
            if ch in widths:
                total += widths[ch]
            elif _is_wide(ch):
                total += 1000.0
            else:
                total += 556.0
        return total / 1000.0 * size

    def to_bytes(self):
        ops = self.ops
        if 0.0 < self.alpha < 1.0:
            ops = ["q", f"/{self.alpha_alias} gs"] + ops + ["Q"]
        return ("\n".join(ops) + "\n").encode("latin-1", "replace")

    def font_resources(self):
        out = dict(self.fonts)
        if self.cid_used and self.cid_ref is not None:
            out[self.CID_ALIAS] = self.cid_ref
        return out or None

    def xobject_resources(self):
        return dict(self.xobjects) or None

STANDARD_WIDTHS = {
    "Helvetica": {
        " ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667,
        "'": 191, "(": 333, ")": 333, "*": 389, "+": 584, ",": 278, "-": 333,
        ".": 278, "/": 278, "0": 556, "1": 556, "2": 556, "3": 556, "4": 556,
        "5": 556, "6": 556, "7": 556, "8": 556, "9": 556, ":": 278, ";": 278,
        "<": 584, "=": 584, ">": 584, "?": 556, "@": 1015,
        "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778,
        "H": 722, "I": 278, "J": 500, "K": 667, "L": 556, "M": 833, "N": 722,
        "O": 778, "P": 667, "Q": 778, "R": 722, "S": 667, "T": 611, "U": 722,
        "V": 667, "W": 944, "X": 667, "Y": 667, "Z": 611,
        "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556, "`": 333,
        "a": 556, "b": 556, "c": 500, "d": 556, "e": 556, "f": 278, "g": 556,
        "h": 556, "i": 222, "j": 222, "k": 500, "l": 222, "m": 833, "n": 556,
        "o": 556, "p": 556, "q": 556, "r": 333, "s": 500, "t": 278, "u": 556,
        "v": 500, "w": 722, "x": 500, "y": 500, "z": 500,
        "{": 334, "|": 260, "}": 334, "~": 584,
    },
}
STANDARD_WIDTHS["Helvetica-Bold"] = STANDARD_WIDTHS["Helvetica"]
STANDARD_WIDTHS["Helvetica-Oblique"] = STANDARD_WIDTHS["Helvetica"]
STANDARD_WIDTHS["Times-Roman"] = STANDARD_WIDTHS["Helvetica"]
STANDARD_WIDTHS["Courier"] = {}

def split_lines(s):
    return s.replace("\r\n", "\n").replace("\r", "\n").split("\n")

def _is_wide(ch):
    o = ord(ch)
    return (0x1100 <= o <= 0x115F or 0x2E80 <= o <= 0xA4CF
            or 0xAC00 <= o <= 0xD7A3 or 0xF900 <= o <= 0xFAFF
            or 0xFE30 <= o <= 0xFE6F or 0xFF00 <= o <= 0xFF60
            or 0xFFE0 <= o <= 0xFFE6 or 0x1F300 <= o <= 0x1FAFF)

def line_leading(size):
    return (size or 12.0) * 1.25

def _pdf_text_encode(s, base_font="Helvetica"):
    out = []
    for ch in s:
        code = ord(ch)
        if code > 255:
            out.append("?")
            continue
        if ch in ("(", ")", "\\"):
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif code < 32:
            out.append("\\%03o" % code)
        else:
            out.append(ch)
    return "".join(out)

def has_non_latin(s):
    return any(ord(ch) > 255 for ch in s)

def reorder_pages(doc, order):
    refs = doc.page_refs()
    kids = [refs[i] for i in order if 0 <= i < len(refs)]
    pages_node = doc.resolve(doc.pages_ref)
    if isinstance(pages_node, dict):
        pages_node["Kids"] = kids
        pages_node["Count"] = len(kids)
    for ref in kids:
        p = doc.resolve(ref)
        if isinstance(p, dict):
            p["Parent"] = doc.pages_ref
    return len(kids)

def rotate_page(doc, index, delta):
    refs = doc.page_refs()
    if not (0 <= index < len(refs)):
        return False
    page = doc.resolve(refs[index])
    if not isinstance(page, dict):
        return False
    cur = doc.inherited(refs[index], "Rotate", 0) or 0
    try:
        cur = int(cur)
    except (TypeError, ValueError):
        cur = 0
    page["Rotate"] = (cur + delta) % 360
    return True

def insert_blank_page(doc, index, width, height):
    refs = doc.page_refs()
    if refs:
        mb = doc.inherited(refs[0], "MediaBox")
        if isinstance(mb, list) and len(mb) == 4:
            width, height = _num(mb[2]) - _num(mb[0]), _num(mb[3]) - _num(mb[1])

    content_ref = doc.new_obj(({"Length": 0}, b""))

    page = {
        "Type": Name("Page"),
        "Parent": doc.pages_ref,
        "MediaBox": [0, 0, float(width), float(height)],
        "Resources": {},
        "Contents": content_ref,
    }
    ref = doc.new_obj(page)

    pages_node = doc.resolve(doc.pages_ref)
    if not isinstance(pages_node, dict):
        return None
    kids = pages_node.get("Kids")
    if not isinstance(kids, list):
        kids = []
    index = max(0, min(index, len(kids)))
    kids.insert(index, ref)
    pages_node["Kids"] = kids
    pages_node["Count"] = len(kids)
    return ref

def delete_pages(doc, indices):
    refs = doc.page_refs()
    drop = {i for i in indices if 0 <= i < len(refs)}
    keep = [r for i, r in enumerate(refs) if i not in drop]
    pages_node = doc.resolve(doc.pages_ref)
    if isinstance(pages_node, dict):
        pages_node["Kids"] = keep
        pages_node["Count"] = len(keep)
    return len(keep)

def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default

def _to_rgb(color, default=(0.0, 0.0, 0.0)):
    if isinstance(color, (list, tuple)) and len(color) >= 3:
        vals = []
        for c in color[:3]:
            c = _num(c, 0.0)
            vals.append(c / 255.0 if c > 1.0 else c)
        return tuple(vals)
    if not isinstance(color, str):
        return default
    s = color.strip().lstrip("#")
    if len(s) in (3, 6) and re.fullmatch(r"[0-9a-fA-F]+", s):
        if len(s) == 3:
            s = "".join(ch * 2 for ch in s)
        return (int(s[0:2], 16) / 255.0,
                int(s[2:4], 16) / 255.0,
                int(s[4:6], 16) / 255.0)
    return default

def _width_array(widths):
    if not widths:
        return []
    out = []
    gids = sorted(widths)
    n = len(gids)
    i = 0
    while i < n:
        j = i
        w = widths[gids[i]]
        while (j + 1 < n and gids[j + 1] == gids[j] + 1
               and widths[gids[j + 1]] == w):
            j += 1
        if j - i >= 2:
            out += [gids[i], gids[j], w]
        else:
            for k in range(i, j + 1):
                out += [gids[k], [widths[gids[k]]]]
        i = j + 1
    return out

def _utf16be_hex(ch):
    return ch.encode("utf-16-be").hex().upper()

def _unicode_pref(u):
    if 0x20 <= u <= 0x7E:
        return 0
    if 0x4E00 <= u <= 0x9FFF:
        return 1
    if 0x3000 <= u <= 0x30FF or 0xFF00 <= u <= 0xFFEF:
        return 1
    if 0x3400 <= u <= 0x4DBF or 0x20000 <= u <= 0x3FFFF:
        return 2
    if 0xF900 <= u <= 0xFAFF:
        return 8
    if 0x2E80 <= u <= 0x2FDF:
        return 9
    return 5

def to_unicode_cmap(gid_of):
    best = {}
    for u, g in gid_of.items():
        prev = best.get(g)
        if prev is None or (_unicode_pref(u), u) < (_unicode_pref(prev), prev):
            best[g] = u
    pairs = sorted(best.items())

    lines = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS)"
        " /Supplement 0 >> def",
        "/CMapName /Adobe-Identity-UCS def",
        "/CMapType 2 def",
        "1 begincodespacerange",
        "<0000> <FFFF>",
        "endcodespacerange",
    ]
    for i in range(0, len(pairs), 100):
        chunk = pairs[i:i + 100]
        lines.append("%d beginbfchar" % len(chunk))
        for g, u in chunk:
            lines.append("<%04X> <%s>" % (g, _utf16be_hex(chr(u))))
        lines.append("endbfchar")
    lines += [
        "endcmap",
        "CMapName currentdict /CMap defineresource pop",
        "end",
        "end",
    ]
    return "\n".join(lines).encode("ascii")

def embed_cid_font(doc, subset, ps_name="CJK-Subset", unicode_map=None):
    upem = subset.upem or 1000
    scale = 1000.0 / upem

    def s(v):
        return int(round(v * scale))

    font_data = subset.data
    fontfile = doc.new_obj((
        {"Length": len(font_data), "Length1": len(font_data)},
        font_data,
    ))

    bbox = [s(v) for v in (subset.bbox or (0, -200, 1000, 800))]
    ascent = s(subset.ascent) or 880
    descent = s(subset.descent) or -120

    descriptor = doc.new_obj({
        "Type": Name("FontDescriptor"),
        "FontName": Name(ps_name),
        "Flags": 4,
        "FontBBox": bbox,
        "ItalicAngle": 0,
        "Ascent": ascent,
        "Descent": descent,
        "CapHeight": ascent,
        "StemV": 80,
        "FontFile2": fontfile,
    })

    cid_font = doc.new_obj({
        "Type": Name("Font"),
        "Subtype": Name("CIDFontType2"),
        "BaseFont": Name(ps_name),
        "CIDSystemInfo": {"Registry": "Adobe",
                          "Ordering": "Identity",
                          "Supplement": 0},
        "FontDescriptor": descriptor,
        "DW": 1000,
        "W": _width_array(subset.widths),
        "CIDToGIDMap": Name("Identity"),
    })

    cmap_data = to_unicode_cmap(
        unicode_map if unicode_map is not None else subset.gid_of)
    tounicode = doc.new_obj(({"Length": len(cmap_data)}, cmap_data))

    return doc.new_obj({
        "Type": Name("Font"),
        "Subtype": Name("Type0"),
        "BaseFont": Name(ps_name),
        "Encoding": Name("Identity-H"),
        "DescendantFonts": [cid_font],
        "ToUnicode": tounicode,
        PV_FONT_KEY: True,
    })

def build_cjk_font(doc, chars, base_name="NotoSansSC"):
    font = pdffont.load_default()
    subset = font.subset(chars)

    tag = hashlib.sha1(
        (",".join(str(c) for c in sorted(chars))).encode("ascii")
    ).hexdigest()[:6].upper()
    ps_name = "%s+%s-Subset" % (tag, base_name)

    used = {}
    for c in chars:
        g = subset.gid_of.get(c)
        if g is not None:
            used[c] = g
    ref = embed_cid_font(doc, subset, ps_name=ps_name, unicode_map=used)
    return ref, subset

def _page_width_pt(doc, page_ref):
    mb = doc.inherited(page_ref, "MediaBox")
    try:
        w = float(mb[2]) - float(mb[0])
    except (TypeError, ValueError, IndexError):
        return 595.0
    return w if w > 0 else 595.0

def optimize_images(doc, max_dpi=150, budget=200_000_000, max_pixels=60_000_000):
    pages = doc.page_refs()
    show_w = {}
    for pref in pages:
        res = doc.resolve(doc.inherited(pref, "Resources"))
        if not isinstance(res, dict):
            continue
        xo = doc.resolve(res.get("XObject"))
        if not isinstance(xo, dict):
            continue
        pw = _page_width_pt(doc, pref)
        for v in xo.values():
            if isinstance(v, Ref):
                k = tuple(v)
                if pw > show_w.get(k, 0.0):
                    show_w[k] = pw

    stat = {"resampled": 0, "before": 0, "after": 0,
            "skipped": [], "budget_hit": False}

    for (num, gen), val in list(doc.objects.items()):
        if not (isinstance(val, tuple) and len(val) == 2
                and isinstance(val[0], dict)):
            continue
        d, data = val
        if d.get("Subtype") != "Image":
            continue
        if d.get("ImageMask") is True or d.get("SMask") is not None:
            continue
        if d.get("BitsPerComponent") != 8:
            continue
        cs = d.get("ColorSpace")
        comps = 1 if cs == "DeviceGray" else 3 if cs == "DeviceRGB" else 0
        if not comps:
            continue
        try:
            w, h = int(d.get("Width")), int(d.get("Height"))
        except (TypeError, ValueError):
            continue
        if w <= 0 or h <= 0:
            continue

        if d.get("DecodeParms") is not None:
            continue
        filt = d.get("Filter")
        if filt is None:
            raw = data
        elif filt == "FlateDecode":
            try:
                raw = zlib.decompress(data)
            except zlib.error:
                continue
        else:
            continue
        if len(raw) < w * h * comps:
            continue

        pw = show_w.get((num, gen))
        if not pw:
            continue
        dpi = w / (pw / 72.0)
        if dpi <= max_dpi * 1.05:
            continue
        factor = int(round(dpi / max_dpi))
        if factor < 2:
            continue
        nw, nh = max(1, w // factor), max(1, h // factor)
        if nw * nh * comps > max_pixels:
            continue

        if stat["before"] + w * h > budget:
            stat["budget_hit"] = True
            break

        new_raw, nw, nh = pdfimage.resample(raw, w, h, comps, factor)
        comp = zlib.compress(new_raw, 6)
        nd = dict(d)
        nd["Width"] = nw
        nd["Height"] = nh
        nd["Filter"] = Name("FlateDecode")
        nd.pop("DecodeParms", None)
        nd["Length"] = len(comp)
        doc.objects[(num, gen)] = (nd, comp)
        getattr(doc, "_raw_streams", {}).pop((num, gen), None)

        stat["resampled"] += 1
        stat["before"] += len(raw)
        stat["after"] += len(comp)

    return stat

def apply_edits(src_path, out_path, edits, image_dir=None, security=None):
    with open(src_path, "rb") as fp:
        data = fp.read()

    doc = PDFDocument.load(data)
    if doc.encrypted and not doc.password_ok:
        raise NeedPassword("这份文档有口令保护，请先输入口令再导出")
    if not doc.pages_ref:
        raise ValueError("无法定位页面树，文件可能不是标准 PDF")

    pages_cfg = edits.get("pages") or {}

    dels = pages_cfg.get("delete") or []
    if dels:
        delete_pages(doc, [int(i) for i in dels])
        refs_after = doc.page_refs()
        old_refs = []
        doc2_pages = doc.resolve(doc.pages_ref)
        remap = {}
        kept = 0
        original_order = _original_indices(len(doc.page_refs()) + len(dels), dels)
        for old_i in original_order:
            remap[old_i] = kept
            kept += 1
    else:
        remap = None
        refs_after = doc.page_refs()

    order = pages_cfg.get("order")
    if order:
        order = [int(i) for i in order]
        if remap:
            order = [remap.get(i, i) for i in order]
        reorder_pages(doc, order)

    rots = pages_cfg.get("rotate") or {}
    if rots:
        for k, v in rots.items():
            idx = int(k)
            if remap:
                idx = remap.get(idx, idx)
            try:
                rotate_page(doc, idx, int(v))
            except (TypeError, ValueError):
                continue

    for spec in pages_cfg.get("insert") or []:
        try:
            at = int(spec.get("at", 0))
            w = _num(spec.get("width"), 595)
            h = _num(spec.get("height"), 842)
            insert_blank_page(doc, at, w, h)
        except (TypeError, ValueError):
            continue

    refs = doc.page_refs()
    obj_specs = [x for x in (edits.get("objects") or [])
                 if (x.get("kind") or "").lower() == "object"]
    object_stat = {"deleted": 0, "moved": 0, "replaced": 0, "skipped": []}
    if obj_specs:
        import pdfobjs
        del_queue = {}
        for spec in obj_specs:
            try:
                pno = int(spec.get("page", 1))
            except (TypeError, ValueError):
                continue
            if not (1 <= pno <= len(refs)):
                continue
            pref = refs[pno - 1]
            act = (spec.get("action") or "delete").lower()
            try:
                if act == "delete":
                    dl = spec.get("indices") or [spec.get("index")]
                    del_queue.setdefault(pno, []).extend(
                        int(i) for i in dl if i is not None)
                elif act == "move":
                    pdfobjs.move_in(doc, pref, spec.get("index"),
                                    _num(spec.get("dx")), _num(spec.get("dy")))
                    object_stat["moved"] += 1
                elif act == "replace":
                    ref_img = _resolve_image(doc, spec, image_dir, {}, [])
                    if ref_img is not None:
                        pdfobjs.replace_in(doc, pref, spec.get("index"), ref_img)
                        object_stat["replaced"] += 1
            except (TypeError, ValueError) as exc:
                object_stat["skipped"].append(str(exc)[:80].replace("\n", " "))
        for pno, dl in del_queue.items():
            try:
                st = pdfobjs.delete_in(doc, refs[pno - 1], dl)
                object_stat["deleted"] += st["deleted"]
                object_stat["skipped"].extend(st["skipped"])
            except (TypeError, ValueError) as exc:
                object_stat["skipped"].append(str(exc)[:80].replace("\n", " "))

        if del_queue and object_stat["deleted"] == 0 and object_stat["skipped"]:
            raise ValueError("图形对象没有删掉：%s"
                             % object_stat["skipped"][0])

    refs = doc.page_refs()

    edit_stripped = strip_own_edit_content(doc)
    per_page = {}
    for obj in edits.get("objects") or []:
        try:
            pno = int(obj.get("page", 1))
        except (TypeError, ValueError):
            continue
        if not (1 <= pno <= len(refs)):
            continue
        per_page.setdefault(pno - 1, []).append(obj)

    all_text = "".join(
        str(o.get("text") or "")
        for o in (edits.get("objects") or [])
        if (o.get("kind") or "").lower() == "text"
    )
    cjk_chars = {ord(ch) for ch in all_text}
    cjk_ref = None
    cjk_subset = None
    if has_non_latin(all_text):
        cjk_ref, cjk_subset = build_cjk_font(doc, cjk_chars)

    extra_streams = {}
    missing_cjk = set()
    image_cache = {}
    image_failed = []
    image_count = 0
    for pidx, objs in per_page.items():
        builder = ContentBuilder()
        mb = doc.inherited(refs[pidx], "MediaBox")
        if isinstance(mb, list) and len(mb) == 4:
            page_w = _num(mb[2]) - _num(mb[0])
            page_h = _num(mb[3]) - _num(mb[1])
        else:
            page_w, page_h = 595.0, 842.0
        if cjk_subset is not None:
            builder.set_cid_font(cjk_ref, cjk_subset)
        for obj in objs:
            if (obj.get("kind") or "").lower() == "image":
                ref = _resolve_image(doc, obj, image_dir, image_cache,
                                     image_failed)
                if ref is None:
                    continue
                x = _num(obj.get("x"))
                y = _num(obj.get("y"))
                w = _num(obj.get("w"))
                h = _num(obj.get("h"))
                if w <= 0 or h <= 0:
                    continue
                alias = "Im%d" % (len(builder.xobjects) + 1)
                builder.image(alias, x, y, w, h, ref)
                image_count += 1
                continue
            _emit_object(builder, obj, page_w, page_h)
        content = builder.to_bytes()
        if not content.strip():
            continue
        pref = refs[pidx]
        extra_streams[tuple(pref)] = content
        fr = builder.font_resources()
        if fr:
            _attach_font_resource(doc, refs[pidx], fr)
        xr = builder.xobject_resources()
        if xr:
            _attach_xobject_resource(doc, refs[pidx], xr)
        missing_cjk |= builder.missing_chars

    annot_stat = {"written": 0, "pages": 0, "skipped": 0}
    anns = edits.get("annotations") or []
    if anns:
        from pdfannot import apply_annotations
        annot_stat = apply_annotations(doc, refs, anns)

    create_stat = {"created": 0, "names": [], "skipped": []}
    form_stat = {"filled": 0, "skipped": []}
    delete_stat = {"deleted": 0, "names": [], "missing": []}
    new_fields = edits.get("createFields") or []
    forms = edits.get("forms") or {}
    del_fields = edits.get("deleteFields") or []
    if new_fields or forms or del_fields:
        import pdf_form
        strip_names = [f.get("name") for f in new_fields
                       if isinstance(f, dict)] + list(del_fields)
        strip_stat = pdf_form.strip_own_fields(doc, strip_names)
        if del_fields:
            delete_stat = pdf_form.delete_fields(doc, del_fields)
            done = set(strip_stat.get("names") or [])
            if done:
                hit = [n for n in del_fields if n in done]
                delete_stat["deleted"] = (delete_stat.get("deleted") or 0) + len(hit)
                delete_stat["missing"] = [n for n in (delete_stat.get("missing") or [])
                                          if n not in done]
        if new_fields:
            create_stat = pdf_form.create_fields(doc, new_fields)
            remap = {}
            for item in create_stat.get("names") or []:
                was, now = item.get("was"), item.get("name")
                if was and now and was != now:
                    remap[was] = now
            if remap and forms:
                forms = {remap.get(k, k): v for k, v in forms.items()}
        if forms:
            form_stat = pdf_form.fill_form(doc, forms)

    n_sig = count_signatures(doc)

    opt_stat = None
    opt_opt = edits.get("optimize") if isinstance(edits, dict) else None
    if isinstance(opt_opt, dict) and opt_opt.get("enabled"):
        try:
            opt_dpi = int(opt_opt.get("dpi") or 150)
        except (TypeError, ValueError):
            opt_dpi = 150
        opt_dpi = max(72, min(600, opt_dpi))
        try:
            opt_stat = optimize_images(doc, max_dpi=opt_dpi)
        except Exception as exc:
            opt_stat = {"error": "图片优化跳过：%s" % exc}

    size = build_pdf(doc, extra_streams, out_path, security=security,
                     mark_edit=True)
    return {
        "ok": True,
        "size": size,
        "optimize": opt_stat,
        "editStripped": edit_stripped,
        "strippedSignatures": n_sig,
        "encrypted": bool(security),
        "forms": form_stat,
        "formCreate": create_stat,
        "formDelete": delete_stat,
        "source_encrypted": bool(doc.encrypted),
        "algorithm": ("aes-256" if security is not None and security.r >= 5
                      else "aes-128" if security is not None else ""),
        "permissions": security.p if security is not None else 0,
        "pages": len(doc.page_refs()),
        "objects": sum(len(v) for v in per_page.values()),
        "images": image_count,
        "images_failed": image_failed,
        "annotations": annot_stat,
        "cjk_glyphs": cjk_subset.num_glyphs if cjk_subset else 0,
        "cjk_chars": len(cjk_chars) if cjk_subset else 0,
        "cjk_missing": "".join(sorted(missing_cjk)),
        "objects_deleted": object_stat["deleted"],
        "objects_moved": object_stat["moved"],
        "objects_replaced": object_stat["replaced"],
        "objects_skipped": object_stat["skipped"],
    }

def _original_indices(total, deleted):
    return [i for i in range(total) if i not in set(deleted)]

def _emit_object(b, obj, page_w=0.0, page_h=0.0):
    kind = (obj.get("kind") or "").lower()
    x = _num(obj.get("x"))
    y = _num(obj.get("y"))
    w = _num(obj.get("w"))
    h = _num(obj.get("h"))

    if kind == "whiteout":
        b.rect(x, y, w, h, _to_rgb(obj.get("color"), (1.0, 1.0, 1.0)),
               fill=True, stroke=False)

    elif kind == "rect":
        b.rect(x, y, w, h, _to_rgb(obj.get("color"), (0.0, 0.0, 0.0)),
               fill=bool(obj.get("fill")),
               stroke=bool(obj.get("stroke", True)),
               line_width=_num(obj.get("lineWidth"), 1.0))

    elif kind == "ellipse":
        b.ellipse(x, y, w, h, _to_rgb(obj.get("color"), (0.0, 0.0, 0.0)),
                  fill=bool(obj.get("fill")),
                  stroke=bool(obj.get("stroke", True)),
                  line_width=_num(obj.get("lineWidth"), 1.0))

    elif kind == "line":
        b.line(x, y, _num(obj.get("x2")), _num(obj.get("y2")),
               _to_rgb(obj.get("color"), (0.0, 0.0, 0.0)),
               line_width=_num(obj.get("lineWidth"), 1.0))

    elif kind == "text":
        size = _num(obj.get("size"), 12.0)
        font = obj.get("font") or "Helvetica"
        txt = str(obj.get("text") or "")
        max_w = None
        if page_w > 0:
            avail = page_w - 18.0 - x
            if avail >= size * 4:
                max_w = avail
        if max_w and page_h > 0:
            n = len(b.wrap_text(txt, size, font, max_w))
            bottom = y - (n - 1) * line_leading(size)
            if bottom < 12.0:
                y = min(y + (12.0 - bottom), max(page_h - 12.0, y))
        b.text(x, y, txt, size,
               _to_rgb(obj.get("color"), (0.0, 0.0, 0.0)),
               base_font=font, max_width=max_w)

def _attach_font_resource(doc, page_ref, font_map, overwrite=False):
    page = doc.resolve(page_ref)
    if not isinstance(page, dict):
        return
    res = page.get("Resources")
    if isinstance(res, Ref):
        res = doc.resolve(res)
    if not isinstance(res, dict):
        res = {}
        page["Resources"] = res

    fonts = res.get("Font")
    if isinstance(fonts, Ref):
        fonts = doc.resolve(fonts)
    if not isinstance(fonts, dict):
        fonts = {}
        res["Font"] = fonts

    for alias, val in (font_map or {}).items():
        if alias in fonts and not overwrite:
            continue
        fonts[alias] = val

def _attach_xobject_resource(doc, page_ref, xobj_map):
    page = doc.resolve(page_ref)
    if not isinstance(page, dict):
        return
    res = page.get("Resources")
    if isinstance(res, Ref):
        shared = doc.resolve(res)
        res = dict(shared) if isinstance(shared, dict) else {}
        page["Resources"] = res
    elif not isinstance(res, dict):
        res = {}
        page["Resources"] = res

    xobjs = res.get("XObject")
    if isinstance(xobjs, Ref):
        shared = doc.resolve(xobjs)
        xobjs = dict(shared) if isinstance(shared, dict) else {}
        res["XObject"] = xobjs
    elif not isinstance(xobjs, dict):
        xobjs = {}
        res["XObject"] = xobjs

    for alias, ref in (xobj_map or {}).items():
        xobjs[alias] = ref

def _image_dict(spec, stream, smask=None):
    d = {
        "Type": Name("XObject"),
        "Subtype": Name("Image"),
        "Width": int(spec["width"]),
        "Height": int(spec["height"]),
        "ColorSpace": Name(spec["colorSpace"]),
        "BitsPerComponent": 8,
        "Filter": Name(spec["filter"]),
        "Length": len(stream),
    }
    parms = spec.get("parms")
    if parms:
        d["DecodeParms"] = dict(parms)
    if smask is not None:
        d["SMask"] = smask
    return d

def _embed_image(doc, data):
    spec = pdfimage.decode(data)
    smask_ref = None
    alpha = spec.get("alpha")
    if alpha:
        adict = _image_dict({
            "width": spec["width"], "height": spec["height"],
            "colorSpace": alpha["colorSpace"],
            "filter": alpha["filter"],
            "parms": alpha.get("parms"),
        }, alpha["stream"])
        smask_ref = doc.new_obj((adict, alpha["stream"]))
    d = _image_dict(spec, spec["stream"], smask=smask_ref)
    return doc.new_obj((d, spec["stream"]))

IMG_NAME = re.compile(r"^[0-9a-f]{40}\.(?:png|jpg)$")

def _resolve_image(doc, obj, image_dir, cache, failed):
    name = str(obj.get("img") or "")
    if not IMG_NAME.match(name):
        failed.append(name or "（无文件名）")
        return None
    if name in cache:
        return cache[name]
    if not image_dir:
        failed.append(name)
        return None
    path = os.path.join(image_dir, name)
    if not os.path.isfile(path):
        failed.append(name)
        return None
    try:
        with open(path, "rb") as fp:
            ref = _embed_image(doc, fp.read())
    except Exception:
        failed.append(name)
        return None
    cache[name] = ref
    return ref

_STAMP_POS = {
    "bottom-center": ("center", "bottom"),
    "bottom-right": ("right", "bottom"),
    "bottom-left": ("left", "bottom"),
    "top-center": ("center", "top"),
    "top-right": ("right", "top"),
    "top-left": ("left", "top"),
}

def _attach_extgstate_resource(doc, page_ref, alias, gs_ref):
    page = doc.resolve(page_ref)
    if not isinstance(page, dict):
        return
    res = page.get("Resources")
    if isinstance(res, Ref):
        res = doc.resolve(res)
    if not isinstance(res, dict):
        res = {}
        page["Resources"] = res
    gs = res.get("ExtGState")
    if isinstance(gs, Ref):
        gs = doc.resolve(gs)
    if not isinstance(gs, dict):
        gs = {}
        res["ExtGState"] = gs
    gs[alias] = gs_ref

def _stamp_page_box(doc, page_ref):
    mb = doc.inherited(page_ref, "MediaBox")
    if isinstance(mb, list) and len(mb) == 4:
        w = _num(mb[2]) - _num(mb[0])
        h = _num(mb[3]) - _num(mb[1])
        if w > 0 and h > 0:
            return w, h
    return 595.0, 842.0

def _watermark_at_center(b, text, size, rgb, angle, w, h, tw):
    rad = math.radians(angle)
    cos, sin = math.cos(rad), math.sin(rad)
    u, v = tw / 2.0, size * 0.35
    b.text_rotated(w / 2.0 - (u * cos - v * sin),
                   h / 2.0 - (u * sin + v * cos),
                   text, angle, size, rgb)

def _watermark_tiled(b, text, size, rgb, angle, w, h, tw, gap):
    rad = math.radians(angle)
    cos, sin = math.cos(rad), math.sin(rad)
    step_x = max(tw + max(gap, size * 1.2), size * 2.0)
    step_y = max(size * 4.0, 24.0)
    cx, cy = w / 2.0, h / 2.0
    reach = math.hypot(w, h) / 2.0 + max(step_x, step_y)
    nx = int(reach // step_x) + 1
    ny = int(reach // step_y) + 1
    for j in range(-ny, ny + 1):
        for i in range(-nx, nx + 1):
            u = i * step_x
            v = j * step_y
            b.text_rotated(cx + u * cos - v * sin - tw / 2.0,
                           cy + u * sin + v * cos - size * 0.35,
                           text, angle, size, rgb)

TEMPLATE_VARS = ("n", "total", "roman", "ROMAN", "cn",
                 "roman_total", "ROMAN_total", "cn_total")

_CN_DIGITS = "零一二三四五六七八九"
_CN_UNITS = ("", "十", "百", "千")

_ROMAN_TABLE = (
    (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
    (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
    (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
)

def _cn_number(n):
    if n <= 0 or n > 9999:
        return str(n)
    digits = str(n)
    length = len(digits)
    out = ""
    pending_zero = False
    for i, ch in enumerate(digits):
        d = int(ch)
        if d == 0:
            pending_zero = True
            continue
        if pending_zero and out:
            out += "零"
        pending_zero = False
        out += _CN_DIGITS[d] + _CN_UNITS[length - 1 - i]
    if out.startswith("一十"):
        out = out[1:]
    return out

def _roman_number(n, upper=False):
    if n <= 0 or n > 3999:
        return str(n)
    out = []
    rest = n
    for value, sym in _ROMAN_TABLE:
        while rest >= value:
            out.append(sym)
            rest -= value
    s = "".join(out)
    return s if upper else s.lower()

def unknown_template_vars(fmt):
    bad = []
    for m in re.finditer(r"(?<!\{)\{([A-Za-z_]+)\}(?!\})", str(fmt or "")):
        name = m.group(1)
        if name not in TEMPLATE_VARS and name not in bad:
            bad.append(name)
    return bad

def _page_number_text(fmt, n, total):
    s = str(fmt if fmt is not None else "{n} / {total}")

    def one(m):
        tok = m.group(0)
        if tok == "{{":
            return "{"
        if tok == "}}":
            return "}"
        name = tok[1:-1]
        if name == "n":
            return str(n)
        if name == "total":
            return str(total)
        if name == "roman":
            return _roman_number(n, False)
        if name == "ROMAN":
            return _roman_number(n, True)
        if name == "cn":
            return _cn_number(n)
        if name == "roman_total":
            return _roman_number(total, False)
        if name == "ROMAN_total":
            return _roman_number(total, True)
        if name == "cn_total":
            return _cn_number(total)
        return tok

    return re.sub(r"\{\{|\}\}|\{[A-Za-z_]+\}", one, s)

def apply_stamp(src_path, out_path, spec=None, password=b"", security=None):
    spec = spec or {}
    wm = spec.get("watermark") or {}
    pn = spec.get("pagenum") or {}
    wm_text = str(wm.get("text") or "").strip()
    pn_fmt = str(pn.get("format") or "")
    if not wm_text and not pn_fmt.strip():
        raise ValueError("没有要添加的内容：水印文字和页码都是空的")
    if len(wm_text) > 200:
        raise ValueError("水印文字太长了（上限 200 字）")
    if len(pn_fmt) > 200:
        raise ValueError("页码模板太长了（上限 200 字）")
    if pn_fmt.strip():
        bad = unknown_template_vars(pn_fmt)
        if bad:
            raise ValueError("页码格式里有不认识的变量：%s（可用 %s）" % (
                "、".join("{%s}" % v for v in bad),
                " ".join("{%s}" % v for v in TEMPLATE_VARS)))

    import pdfbatch
    doc = pdfbatch.open_doc(src_path, password)
    refs = doc.page_refs()
    total = len(refs)
    if not total:
        raise ValueError("这份文档没有页面")

    def _scope(sub):
        try:
            return set(pdfbatch.parse_pages(sub, total))
        except Exception:
            raise ValueError("页码范围写法不对：%s" % sub)

    wm_pages = _scope(wm.get("pages")) if wm_text else set()
    pn_pages = _scope(pn.get("pages")) if pn_fmt.strip() else set()
    if pn.get("skip_first") and pn_fmt.strip():
        pn_pages.discard(1)
    if not wm_pages and not pn_pages:
        raise ValueError("页码范围选空：没有一页需要处理")

    try:
        wm_size = float(wm.get("size") or 0)
    except (TypeError, ValueError):
        raise ValueError("水印字号必须是数字")
    if wm_size and not (4 <= wm_size <= 400):
        raise ValueError("水印字号要在 4~400 之间")
    try:
        opacity = float(wm.get("opacity", 0.25))
    except (TypeError, ValueError):
        raise ValueError("透明度必须是数字")
    opacity = max(0.02, min(1.0, opacity))
    try:
        angle = float(wm.get("angle", 45))
    except (TypeError, ValueError):
        raise ValueError("角度必须是数字")
    angle = max(-180.0, min(180.0, angle))
    try:
        gap = float(wm.get("gap") or 0)
    except (TypeError, ValueError):
        gap = 0.0
    gap = max(0.0, min(400.0, gap))
    wm_rgb = _to_rgb(wm.get("color"), (0.55, 0.55, 0.55))

    try:
        pn_size = float(pn.get("size") or 10)
    except (TypeError, ValueError):
        raise ValueError("页码字号必须是数字")
    pn_size = max(5.0, min(72.0, pn_size))
    pn_rgb = _to_rgb(pn.get("color"), (0.2, 0.2, 0.2))
    try:
        start = int(pn.get("start") or 1)
    except (TypeError, ValueError):
        raise ValueError("起始页码必须是整数")
    try:
        margin = float(pn.get("margin") if pn.get("margin") is not None else 24)
    except (TypeError, ValueError):
        raise ValueError("边距必须是数字")
    margin = max(0.0, min(200.0, margin))
    halign, valign = _STAMP_POS.get(str(pn.get("pos") or "bottom-center"),
                                    ("center", "bottom"))

    boxes = [_stamp_page_box(doc, r) for r in refs]
    pn_texts = {}
    for idx in range(total):
        if idx + 1 in pn_pages:
            pn_texts[idx] = _page_number_text(pn_fmt, start + idx,
                                              start + total - 1)

    all_text = wm_text + "".join(pn_texts.values())
    cjk_ref = cjk_subset = None
    if has_non_latin(all_text):
        cjk_ref, cjk_subset = build_cjk_font(doc, {ord(c) for c in all_text})

    extra = {}
    missing = set()
    touched = 0
    for idx, ref in enumerate(refs):
        w, h = boxes[idx]
        b = ContentBuilder()
        if cjk_subset is not None:
            b.set_cid_font(cjk_ref, cjk_subset)

        if idx + 1 in wm_pages:
            size = wm_size or max(18.0, min(w, h) * 0.10)
            tw = b.measure_text(wm_text, size)
            if wm.get("tile"):
                _watermark_tiled(b, wm_text, size, wm_rgb, angle, w, h, tw, gap)
            else:
                _watermark_at_center(b, wm_text, size, wm_rgb, angle, w, h, tw)
            if opacity < 1.0:
                b.set_alpha(opacity)

        if idx in pn_texts:
            txt = pn_texts[idx]
            tw = b.measure_text(txt, pn_size)
            if halign == "left":
                x = margin
            elif halign == "right":
                x = max(margin, w - margin - tw)
            else:
                x = max(margin, (w - tw) / 2.0)
            y = margin if valign == "bottom" else max(margin, h - margin - pn_size)
            b.text(x, y, txt, pn_size, pn_rgb)

        content = b.to_bytes()
        if not content.strip():
            continue
        extra[tuple(ref)] = content
        touched += 1
        fr = b.font_resources()
        if fr:
            _attach_font_resource(doc, ref, fr)
        if 0.0 < b.alpha < 1.0:
            gs_ref = doc.new_obj({
                "Type": Name("ExtGState"),
                "ca": b.alpha,
                "CA": b.alpha,
            })
            _attach_extgstate_resource(doc, ref, b.alpha_alias, gs_ref)
        missing |= b.missing_chars

    if not extra:
        raise ValueError("没有一页需要处理")

    if security is None:
        security = pdfbatch.doc_security(doc)
    build_pdf(doc, extra, out_path, security=security)
    return {"pages": touched, "missing": sorted(missing)}

_MM_PT = 72.0 / 25.4

def _mm_value(v):
    if v is None or v == "":
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        raise ValueError("边距必须是数字")

def _page_box(doc, page_ref, key, fallback):
    box = doc.inherited(page_ref, key)
    if isinstance(box, Ref):
        box = doc.resolve(box)
    if isinstance(box, list) and len(box) == 4:
        v = [_num(x) for x in box]
        return [min(v[0], v[2]), min(v[1], v[3]),
                max(v[0], v[2]), max(v[1], v[3])]
    return list(fallback)

def crop_pages(src_path, out_path, spec=None, password=b"", security=None):
    spec = spec or {}
    margins = [_mm_value(spec.get(k)) for k in ("top", "right", "bottom", "left")]
    if any(m < 0 or m > 500 for m in margins):
        raise ValueError("边距要在 0 ~ 500 mm 之间")
    if all(m <= 0 for m in margins):
        raise ValueError("四个边距都是 0，没有要裁的部分")
    top, right, bottom, left = [m * _MM_PT for m in margins]

    import pdfbatch
    doc = pdfbatch.open_doc(src_path, password)
    refs = doc.page_refs()
    total = len(refs)
    if not total:
        raise ValueError("这份文档没有页面")

    try:
        pages = set(pdfbatch.parse_pages(spec.get("pages"), total))
    except Exception:
        raise ValueError("页码范围写法不对：%s" % spec.get("pages"))

    touched = 0
    skipped = []
    for idx, ref in enumerate(refs):
        if (idx + 1) not in pages:
            continue
        page = doc.resolve(ref)
        if not isinstance(page, dict):
            skipped.append(idx + 1)
            continue

        rotate = doc.inherited(ref, "Rotate")
        if isinstance(rotate, Ref):
            rotate = doc.resolve(rotate)
        try:
            rot = int(rotate or 0) % 360
        except (TypeError, ValueError):
            rot = 0
        if rot:
            skipped.append(idx + 1)
            continue

        media = _page_box(doc, ref, "MediaBox", [0.0, 0.0, 595.0, 842.0])
        box = _page_box(doc, ref, "CropBox", media)
        x0 = max(media[0], box[0] + left)
        y0 = max(media[1], box[1] + bottom)
        x1 = min(media[2], box[2] - right)
        y1 = min(media[3], box[3] - top)
        if x1 - x0 < 20 or y1 - y0 < 20:
            raise ValueError(
                "第 %d 页裁完只剩 %.0f × %.0f pt，太小了（边距填多了）"
                % (idx + 1, max(0.0, x1 - x0), max(0.0, y1 - y0)))
        page["CropBox"] = [x0, y0, x1, y1]
        touched += 1

    if not touched:
        if skipped:
            raise ValueError("选中的 %d 页都有旋转，未裁剪" % len(skipped))
        raise ValueError("没有一页需要处理")

    if security is None:
        security = pdfbatch.doc_security(doc)
    build_pdf(doc, {}, out_path, security=security)
    return {"pages": touched, "skipped": skipped}

PAPER_SIZES = {
    "a5": (419.53, 595.28),
    "a4": (595.28, 841.89),
    "a3": (841.89, 1190.55),
    "letter": (612.0, 792.0),
}

def _paper_list():
    out = []
    for name, (w, h) in PAPER_SIZES.items():
        out.append((name, "portrait", w, h))
        out.append((name, "landscape", h, w))
    return out

def _pick_paper(ow, oh):
    import math
    ratio = (ow / oh) if oh else 1.0
    best = None
    for name, orient, w, h in _paper_list():
        score = abs(math.log(ratio / (w / h))) * 2.0
        score += abs(math.log((ow * oh) / (w * h))) * 0.125
        if best is None or score < best[0]:
            best = (score, name, orient, w, h)
    return best[1], best[2], best[3], best[4]

def normalize_pages(src_path, out_path, spec=None, password=b"", security=None):
    spec = spec or {}
    want = str(spec.get("size") or "auto").strip().lower()
    orient = str(spec.get("orient") or "auto").strip().lower()
    if want != "auto" and want not in PAPER_SIZES:
        raise ValueError("不认识的纸型：%s（可选 a4 / a3 / a5 / letter / auto）"
                         % want)
    if orient not in ("auto", "portrait", "landscape"):
        raise ValueError("方向只能是 auto / portrait / landscape")

    import pdfbatch
    import pdfredact
    doc = pdfbatch.open_doc(src_path, password)
    refs = doc.page_refs()
    total = len(refs)
    if not total:
        raise ValueError("这份文档没有页面")

    try:
        pages = set(pdfbatch.parse_pages(spec.get("pages"), total))
    except Exception:
        raise ValueError("页码范围写法不对：%s" % spec.get("pages"))

    touched = 0
    skipped = []
    used = ""
    for idx, ref in enumerate(refs):
        if (idx + 1) not in pages:
            continue
        page = doc.resolve(ref)
        if not isinstance(page, dict):
            skipped.append(idx + 1)
            continue

        rotate = doc.inherited(ref, "Rotate")
        if isinstance(rotate, Ref):
            rotate = doc.resolve(rotate)
        try:
            rot = int(rotate or 0) % 360
        except (TypeError, ValueError):
            rot = 0
        if rot:
            skipped.append(idx + 1)
            continue

        media = _page_box(doc, ref, "MediaBox", [0.0, 0.0, 595.0, 842.0])
        box = _page_box(doc, ref, "CropBox", media)
        ow, oh = box[2] - box[0], box[3] - box[1]
        if ow < 20 or oh < 20:
            skipped.append(idx + 1)
            continue

        if want == "auto":
            name, auto_orient, tw, th = _pick_paper(ow, oh)
        else:
            name = want
            long_side, short_side = PAPER_SIZES[want][1], PAPER_SIZES[want][0]
            horizontal = (orient == "landscape"
                          or (orient == "auto" and ow > oh))
            tw, th = (long_side, short_side) if horizontal else (short_side, long_side)
        used = used or name

        k = min(tw / ow, th / oh)
        dx = (tw - ow * k) / 2.0
        dy = (th - oh * k) / 2.0

        bx, by = box[0], box[1]
        data = pdfredact.read_page_content(doc, ref)
        new = (b"q\n" + ("%.6f %.6f %.6f %.6f re W n\n"
                         % (bx, by, ow, oh)).encode("ascii")
               + ("%.6f 0 0 %.6f %.6f %.6f cm\n"
                  % (k, k, dx - bx * k, dy - by * k)).encode("ascii")
               + data + b"\nQ\n")
        page["Contents"] = [doc.new_obj(({"Length": len(new)}, new))]
        page["MediaBox"] = [0.0, 0.0, tw, th]
        page["CropBox"] = [0.0, 0.0, tw, th]

        annots = doc.inherited(ref, "Annots")
        if isinstance(annots, Ref):
            annots = doc.resolve(annots)
        for a in annots or []:
            ad = doc.resolve(a)
            if not isinstance(ad, dict):
                continue
            r = doc.resolve(ad.get("Rect"))
            if isinstance(r, list) and len(r) == 4:
                v = [_num(x) for x in r]
                ax0, ay0 = min(v[0], v[2]), min(v[1], v[3])
                ax1, ay1 = max(v[0], v[2]), max(v[1], v[3])
                ad["Rect"] = [(ax0 - bx) * k + dx, (ay0 - by) * k + dy,
                              (ax1 - bx) * k + dx, (ay1 - by) * k + dy]
        touched += 1

    if not touched:
        if skipped:
            raise ValueError("选中的 %d 页都有旋转，未处理" % len(skipped))
        raise ValueError("没有一页需要处理")

    if security is None:
        security = pdfbatch.doc_security(doc)
    build_pdf(doc, {}, out_path, security=security)
    return {"pages": touched, "skipped": skipped, "size": used}
