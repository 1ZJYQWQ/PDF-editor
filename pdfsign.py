import base64
import hashlib
import os
import re
import time
from datetime import datetime, timezone

from pdfedit import Name, Ref, build_pdf
import pdfbatch

OID_DATA = "1.2.840.113549.1.7.1"
OID_SIGNED_DATA = "1.2.840.113549.1.7.2"
OID_SHA256 = "2.16.840.1.101.3.4.2.1"
OID_RSA = "1.2.840.113549.1.1.1"
OID_ATTR_CONTENT_TYPE = "1.2.840.113549.1.9.3"
OID_ATTR_MESSAGE_DIGEST = "1.2.840.113549.1.9.4"
OID_ATTR_SIGNING_TIME = "1.2.840.113549.1.9.5"
OID_ATTR_SIGNING_CERT_V2 = "1.2.840.113549.1.9.16.2.47"
OID_TS_TOKEN = "1.2.840.113549.1.9.16.2.14"

SHA256_DIGEST_INFO_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")

DEFAULT_HOLE = 16384
MAX_HOLE = 65536

def _der_len(n):
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body

def _tlv(tag, body):
    return bytes([tag]) + _der_len(len(body)) + body

def der_seq(*items):
    return _tlv(0x30, b"".join(items))

def der_set(*items):
    return _tlv(0x31, b"".join(items))

def der_int(v):
    v = int(v)
    if v < 0:
        raise ValueError("only positive integers here")
    if v == 0:
        return _tlv(0x02, b"\x00")
    body = v.to_bytes((v.bit_length() + 7) // 8, "big")
    if body[0] & 0x80:
        body = b"\x00" + body
    return _tlv(0x02, body)

def der_oid(dotted):
    parts = [int(x) for x in dotted.split(".")]
    if len(parts) < 2:
        raise ValueError("bad oid")
    body = bytearray([parts[0] * 40 + parts[1]])
    for p in parts[2:]:
        chunk = [p & 0x7F]
        p >>= 7
        while p:
            chunk.append((p & 0x7F) | 0x80)
            p >>= 7
        body += bytes(reversed(chunk))
    return _tlv(0x06, bytes(body))

def der_octets(raw):
    return _tlv(0x04, raw)

def der_null():
    return b"\x05\x00"

def der_bool(v):
    return _tlv(0x01, b"\xff" if v else b"\x00")

def der_utctime(dt):
    return _tlv(0x17, dt.strftime("%y%m%d%H%M%SZ").encode("ascii"))

def der_gentime(dt):
    return _tlv(0x18, dt.strftime("%Y%m%d%H%M%SZ").encode("ascii"))

def _algid(oid, with_null=True):
    body = der_oid(oid)
    if with_null:
        body += der_null()
    return der_seq(body)

def read_tlv(buf, pos=0):
    if pos + 2 > len(buf):
        raise ValueError("truncated DER")
    tag = buf[pos]
    p = pos + 1
    first = buf[p]
    p += 1
    if first & 0x80:
        n = first & 0x7F
        if n == 0 or n > 4:
            raise ValueError("bad DER length")
        length = int.from_bytes(buf[p:p + n], "big")
        p += n
    else:
        length = first
    end = p + length
    if end > len(buf):
        raise ValueError("truncated DER body")
    return tag, buf[p:end], end

def read_seq(buf, pos=0):
    tag, body, nxt = read_tlv(buf, pos)
    if tag != 0x30:
        raise ValueError("expected SEQUENCE, got 0x%02x" % tag)
    out = []
    p = 0
    while p < len(body):
        t, b, p = read_tlv(body, p)
        out.append((t, b))
    return out, nxt

def split_items(body):
    out = []
    p = 0
    while p < len(body):
        t, b, p = read_tlv(body, p)
        out.append((t, b))
    return out

def _int_value(body):
    return int.from_bytes(body, "big", signed=False) if body else 0

_PEM_RE = re.compile(
    rb"-----BEGIN ([A-Z0-9 ]+)-----\s*(.*?)-----END \1-----", re.S)

def pem_blocks(text):
    raw = text.encode("ascii", "ignore") if isinstance(text, str) else text
    out = []
    for m in _PEM_RE.finditer(raw):
        label = m.group(1).decode("ascii").strip()
        body = re.sub(rb"\s+", b"", m.group(2))
        try:
            out.append((label, base64.b64decode(body)))
        except Exception:
            continue
    return out

def rsa_key_from_pem(text):
    blocks = pem_blocks(text)
    der = None
    for label, body in blocks:
        if label == "RSA PRIVATE KEY":
            der = body
            break
        if label == "PRIVATE KEY":
            der = body
            break
    if der is None:
        if "ENCRYPTED PRIVATE KEY" in text or "Proc-Type: 4,ENCRYPTED" in text:
            raise ValueError(
                "这份私钥带口令，而这个工具不会向你索要口令。先用 "
                "openssl rsa -in 原私钥.pem -out key.pem 去掉口令（会问一次旧口令），"
                "或者生成时加 -nodes。")
        if "PRIVATE KEY" in text:
            raise ValueError(
                "私钥的 PEM 头在，但内容解不开 —— 文件可能被截断或复制时缺了几行。"
                "用 openssl rsa -in 这份文件 -check 验一下，或者重新导出一份。")
        raise ValueError("没找到私钥。需要 PEM：BEGIN PRIVATE KEY 或 BEGIN RSA PRIVATE KEY")

    return rsa_from_der(der)

def rsa_from_der(der):
    items, _ = read_seq(der)
    if len(items) >= 3 and items[1][0] == 0x30:
        inner = items[2][1]
        if items[2][0] == 0x04:
            items, _ = read_seq(inner)

    if len(items) < 9:
        raise ValueError("私钥结构不认识（不是 RSA 的 PKCS#1/PKCS#8）")
    version = _int_value(items[0][1])
    if version not in (0, 1):
        raise ValueError("只支持 RSA 私钥")
    n = _int_value(items[1][1])
    e = _int_value(items[2][1])
    d = _int_value(items[3][1])
    if n <= 0 or e <= 0 or d <= 0:
        raise ValueError("私钥参数为空")
    bits = n.bit_length()
    if bits < 1024:
        raise ValueError("密钥太短（%d 位）。至少 2048 位，否则 Acrobat 警告弱加密" % bits)
    return {"n": n, "e": e, "d": d, "bits": bits}

def cert_from_pem(text):
    blocks = [b for label, b in pem_blocks(text) if label == "CERTIFICATE"]
    if not blocks:
        raw = text.encode("latin-1", "ignore") if isinstance(text, str) else text
        if raw[:1] == b"\x30":
            blocks = [raw]
        else:
            if "CERTIFICATE" in raw.decode("latin-1", "ignore"):
                raise ValueError(
                    "证书的 PEM 头在，但内容解不开 —— 文件可能被截断或复制时缺了几行。"
                    "用 openssl x509 -in 这份文件 -noout -subject 验一下。")
            raise ValueError("没找到证书。需要 PEM（BEGIN CERTIFICATE）或裸 DER")
    return cert_from_der(blocks[0])

def cert_from_der(der):
    items, _ = read_seq(der)
    if not items:
        raise ValueError("证书结构为空")
    if items[0][0] != 0x30:
        raise ValueError("证书里没有 tbsCertificate")
    tbs_body = items[0][1]
    tbs_items = split_items(tbs_body)

    i = 0
    if tbs_items and tbs_items[0][0] == 0xA0:
        i = 1
    serial = _int_value(tbs_items[i][1])
    i += 1
    i += 1
    issuer_tag, issuer_body = tbs_items[i]
    issuer_raw = _tlv(issuer_tag, issuer_body)
    i += 1
    if i < len(tbs_items) and tbs_items[i][0] == 0x30:
        i += 1
    subject_raw = b""
    if i < len(tbs_items) and tbs_items[i][0] in (0x30, 0x31):
        subject_raw = _tlv(tbs_items[i][0], tbs_items[i][1])

    n = e = 0
    try:
        n, e = _spki_n_e(tbs_body)
    except Exception:
        pass

    return {
        "der": der,
        "issuer": issuer_raw,
        "subject_raw": subject_raw,
        "serial": serial,
        "n": n,
        "e": e,
    }

_CN_OID = bytes([0x55, 0x04, 0x03])

def subject_cn(subject_raw):
    try:
        _tag, body, _nxt = read_tlv(subject_raw, 0)
        for _tag2, rdn in split_items(body):
            for _itag, attr in split_items(rdn):
                parts = split_items(attr)
                if len(parts) < 2:
                    continue
                if parts[0][1] != _CN_OID:
                    continue
                vtag, vbody = parts[1]
                if vtag == 0x1E:
                    return vbody.decode("utf-16-be", "replace").strip()
                return vbody.decode("utf-8", "replace").strip()
    except Exception:
        return ""
    return ""

def _emsa_pkcs1_v15(digest, k):
    di = SHA256_DIGEST_INFO_PREFIX + digest
    if k < len(di) + 11:
        raise ValueError("密钥长度不够放 DigestInfo")
    ps = b"\xff" * (k - len(di) - 3)
    return b"\x00\x01" + ps + b"\x00" + di

def rsa_sign(key, data):
    k = (key["n"].bit_length() + 7) // 8
    digest = hashlib.sha256(data).digest()
    em = _emsa_pkcs1_v15(digest, k)
    m = int.from_bytes(em, "big")
    if m >= key["n"]:
        raise ValueError("编码后的消息不小于模数（密钥有问题）")
    s = pow(m, key["d"], key["n"])
    return s.to_bytes(k, "big"), digest

def rsa_verify(key_or_cert_n_e, data, signature):
    n, e = key_or_cert_n_e
    k = (n.bit_length() + 7) // 8
    if len(signature) != k:
        return False
    m = pow(int.from_bytes(signature, "big"), e, n)
    em = m.to_bytes(k, "big")
    expect = _emsa_pkcs1_v15(hashlib.sha256(data).digest(), k)
    return em == expect

def _attr(oid, *values):
    return der_seq(der_oid(oid), der_set(*values))

def _ess_cert_v2(cert):
    cert_hash = hashlib.sha256(cert["der"]).digest()
    name = _tlv(0xA4, cert["issuer"])
    general_names = der_seq(name)
    issuer_serial = der_seq(general_names, der_int(cert["serial"]))
    ess = der_seq(der_octets(cert_hash), issuer_serial)
    return der_seq(der_seq(ess))

def build_cms(data_digest, key, cert, *, signing_time=None, ts_fetch=None,
              extra_certs=None):
    attrs = [
        _attr(OID_ATTR_CONTENT_TYPE, der_oid(OID_DATA)),
        _attr(OID_ATTR_MESSAGE_DIGEST, der_octets(data_digest)),
        _attr(OID_ATTR_SIGNING_CERT_V2, _ess_cert_v2(cert)),
    ]
    if signing_time is not None:
        attrs.append(_attr(OID_ATTR_SIGNING_TIME, der_utctime(signing_time)))

    attrs.sort()
    signed_attrs = der_set(*attrs)

    signature, _ = rsa_sign(key, signed_attrs)

    attrs_implicit = b"\xa0" + signed_attrs[1:]

    ts_info = None
    unsigned = b""
    if ts_fetch is not None:
        ts_info = ts_fetch(hashlib.sha256(signature).digest())
    if ts_info:
        attr = der_seq(der_oid(OID_TS_TOKEN), der_set(ts_info["token"]))
        unsigned_set = der_set(attr)
        unsigned = b"\xa1" + unsigned_set[1:]

    signer_info = der_seq(
        der_int(1),
        der_seq(cert["issuer"], der_int(cert["serial"])),
        _algid(OID_SHA256),
        attrs_implicit,
        _algid(OID_RSA),
        der_octets(signature),
        *( [unsigned] if unsigned else [] ),
    )

    signed_data = der_seq(
        der_int(1),
        der_set(_algid(OID_SHA256)),
        der_seq(der_oid(OID_DATA)),
        _tlv(0xA0, cert["der"] + b"".join(c["der"] for c in (extra_certs or []))),
        der_set(signer_info),
    )
    return der_seq(der_oid(OID_SIGNED_DATA), _tlv(0xA0, signed_data)), ts_info

def _pdf_date(dt=None):
    dt = dt or datetime.now().astimezone()
    off = dt.utcoffset() or timezone.utc.utcoffset(None)
    minutes = int(off.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(minutes)
    return "D:%s%s%02d'%02d'" % (dt.strftime("%Y%m%d%H%M%S"),
                                 sign, minutes // 60, minutes % 60)

def _set_docmdp(doc, sig_ref, level):
    cat = doc.resolve(doc.root_ref)
    if not isinstance(cat, dict):
        raise ValueError("找不到文档目录（Catalog），没法声明认证权限")

    perms = doc.resolve(cat.get("Perms"))
    if not isinstance(perms, dict):
        perms = {}
    if isinstance(doc.resolve(perms.get("DocMDP")), dict):
        raise ValueError("这份文档已经有一个认证签名，不能再加第二个"
                         "（要多人会签，请把级别降到 2 或 3）")
    perms["DocMDP"] = sig_ref
    cat["Perms"] = perms
    return int(level)

def _sig_appearance(doc, w, h, lines):
    from pdfedit import ContentBuilder, build_cjk_font

    rows = []
    for item in lines or []:
        label = str(item.get("label") or "").strip()
        value = str(item.get("value") or "").strip()
        if not value:
            continue
        rows.append((label + "：" if label else "") + value)
    if not rows:
        return None

    joined = "".join(rows)
    cid_ref = subset = None
    if any(ord(c) > 255 for c in joined):
        cid_ref, subset = build_cjk_font(doc, {ord(c) for c in joined})

    cb = ContentBuilder()
    if cid_ref is not None:
        cb.set_cid_font(cid_ref, subset)

    cb.rect(0, 0, w, h, (0.45, 0.45, 0.45),
            fill=False, stroke=True, line_width=0.6)

    n = len(rows)
    pad = max(2.0, min(5.0, h * 0.07))
    inner_w = max(8.0, w - 2 * pad)

    size = max(3.5, min((h - 2 * pad) / (n * 1.35), 11.0))
    lh = size * 1.35

    fitted = []
    for s in rows:
        while s and cb.measure_text(s, size) > inner_w:
            s = s[:-1]
        fitted.append(s)

    top_pad = (h - lh * n) / 2
    y_first = h - top_pad - size
    for i, s in enumerate(fitted):
        cb.text(pad, y_first - i * lh, s, size, (0, 0, 0),
                base_font="Helvetica")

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

def _add_sig_field(doc, page_no, rect, field_name, sig_ref, ap_ref=None):
    import pdf_form

    pages = doc.page_refs()
    if not pages:
        raise ValueError("文档没有页面")
    if page_no < 1 or page_no > len(pages):
        raise ValueError("页码超出范围")
    page_ref = pages[page_no - 1]
    page = pdf_form._as_dict(doc, page_ref)

    x0, y0, x1, y1 = [float(v) for v in rect]
    widget = {
        "Type": Name("Annot"),
        "Subtype": Name("Widget"),
        "FT": Name("Sig"),
        "Rect": [x0, y0, x1, y1],
        "T": field_name,
        "F": 132,
        "P": page_ref,
        "V": sig_ref,
    }
    if ap_ref is not None:
        widget["AP"] = {"N": ap_ref}
    wref = doc.new_obj(widget)

    annots = doc.resolve(page.get("Annots"))
    if isinstance(annots, list):
        annots.append(wref)
    else:
        page["Annots"] = [wref]

    acro = pdf_form._ensure_acroform(doc)
    fields = doc.resolve(acro.get("Fields"))
    if isinstance(fields, list):
        fields.append(wref)
    acro["SigFlags"] = 3
    return wref

def _resolve_tsa(tsa):
    if not tsa:
        return None
    if callable(tsa):
        return tsa
    import pdfts
    if isinstance(tsa, str):
        urls = [tsa]
    elif isinstance(tsa, (list, tuple)):
        urls = list(tsa)
    else:
        urls = None
    return lambda digest: pdfts.request_token(digest, urls=urls)

def sign_pdf(src, dst, key_pem, cert_pem, *, page=1, rect=(0, 0, 0, 0),
             field_name="Signature1", reason="", name="", location="",
             contact="", hole=DEFAULT_HOLE, signing_time=None, tsa=None,
             certify=False, mdp=1, chain=None, key_obj=None, cert_obj=None,
             appearance=None):
    key = key_obj or rsa_key_from_pem(key_pem)
    cert = cert_obj or cert_from_pem(cert_pem)
    _check_key_cert(key, cert)

    if int(mdp) not in (1, 2, 3):
        raise ValueError("认证签名级别只能是 1 / 2 / 3")

    try:
        doc = pdfbatch.open_doc(src)
    except Exception as exc:
        raise ValueError("加密文档暂不支持签名（先导出一份不加密的再签）：%s" % exc)
    if getattr(doc, "encrypted", False):
        raise ValueError("加密文档暂不支持签名（先导出一份不加密的再签）")

    t = signing_time or datetime.now(timezone.utc).replace(microsecond=0)

    sig_dict = {
        "Type": Name("Sig"),
        "Filter": Name("Adobe.PPKLite"),
        "SubFilter": Name("adbe.pkcs7.detached"),
        "M": _pdf_date(t.astimezone()),
        "ByteRange": [0, 9999999999, 9999999999, 9999999999],
        "Contents": b"<" + b"0" * (hole * 2) + b">",
    }

    if certify:
        sig_dict["Reference"] = [{
            "Type": Name("SigRef"),
            "TransformMethod": Name("DocMDP"),
            "TransformParams": {
                "Type": Name("TransformParams"),
                "V": Name("1.2"),
                "P": int(mdp),
            },
        }]
    if reason:
        sig_dict["Reason"] = reason
    if name:
        sig_dict["Name"] = name
    if location:
        sig_dict["Location"] = location
    if contact:
        sig_dict["ContactInfo"] = contact

    sig_ref = doc.new_obj(sig_dict)

    ap_ref = None
    if appearance:
        try:
            bx0, by0, bx1, by1 = [float(v) for v in rect]
        except (TypeError, ValueError):
            bx0 = by0 = bx1 = by1 = 0.0
        if (bx1 - bx0) > 1 and (by1 - by0) > 1:
            ap_ref = _sig_appearance(doc, bx1 - bx0, by1 - by0, appearance)

    _add_sig_field(doc, page, rect, field_name, sig_ref, ap_ref)
    if certify:
        _set_docmdp(doc, sig_ref, mdp)

    tmp = dst + ".unsigned.pdf"

    def render(hole_size):
        sig_dict["Contents"] = b"<" + b"0" * (hole_size * 2) + b">"
        build_pdf(doc, {}, tmp, keep_signatures=True)
        with open(tmp, "rb") as fp:
            data = bytearray(fp.read())

        probe = b"/ByteRange [0 9999999999 9999999999 9999999999]"
        at = bytes(data).find(probe)
        if at < 0:
            raise RuntimeError("找不到 /ByteRange 占位（序列化器行为变了？）")

        ctag = b"/Contents <" + b"0" * 64
        ct = bytes(data).find(ctag)
        if ct < 0:
            raise RuntimeError("找不到 /Contents 占位")
        lt = ct + len(b"/Contents ")
        gt = lt + 1 + hole_size * 2

        ranges = [0, lt, gt + 1, len(data) - (gt + 1)]
        if any(v >= 10 ** 10 for v in ranges):
            raise RuntimeError("文件太大，超过 10 位偏移的占位（>10GB）")
        tail = b"0 " + b" ".join(b"%10d" % v for v in ranges[1:]) + b"]"
        head_at = at + len(b"/ByteRange [")
        assert len(tail) == len(probe) - len(b"/ByteRange [")
        data[head_at:head_at + len(tail)] = tail
        return data, ranges, lt, gt

    fetch = _resolve_tsa(tsa)
    ts_warn = ""

    def _ts(digest):
        nonlocal ts_warn
        try:
            return fetch(digest)
        except Exception as exc:
            ts_warn = str(exc)
            return None

    holes = [hole]
    while holes[-1] < MAX_HOLE:
        holes.append(min(holes[-1] * 2, MAX_HOLE))

    cms = b""
    ts = None
    used = holes[-1]
    data = ranges = None
    lt = gt = 0
    for hs in holes:
        data, ranges, lt, gt = render(hs)
        digest = hashlib.sha256(bytes(data[:lt]) + bytes(data[gt + 1:])).digest()
        cms, ts = build_cms(digest, key, cert, signing_time=t,
                            ts_fetch=_ts if fetch else None,
                            extra_certs=chain)
        if len(cms) * 2 <= hs * 2:
            used = hs
            break
    else:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise ValueError("签名装不进占位：CMS %d 字节 > 洞 %d 字节"
                         % (len(cms), holes[-1]))

    hex_cms = cms.hex().encode("ascii")
    data[lt + 1:lt + 1 + len(hex_cms)] = hex_cms

    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "wb") as fp:
        fp.write(bytes(data))
    try:
        os.remove(tmp)
    except OSError:
        pass

    return {
        "bytes": len(data),
        "cms": len(cms),
        "hole": used,
        "keyBits": key["bits"],
        "subject": "",
        "serial": cert["serial"],
        "signedAt": t.isoformat(),
        "byteRange": ranges,
        "certify": bool(certify),
        "mdp": int(mdp) if certify else 0,
        "timestamp": ({"tsa": ts.get("url"),
                       "time": ts.get("genTimeLocal") or ts.get("genTime"),
                       "timeUtc": ts.get("genTime"),
                       "serial": ts.get("serial"), "via": ts.get("via"),
                       "ms": ts.get("ms")} if ts else None),
        "tsWarn": ts_warn,
    }

def _trim_der(raw):
    if len(raw) < 2:
        return raw
    b = raw[1]
    if b < 0x80:
        total = 2 + b
    else:
        n = b & 0x7F
        if len(raw) < 2 + n:
            return raw
        total = 2 + n + int.from_bytes(raw[2:2 + n], "big")
    return raw[:total] if total <= len(raw) else raw

def verify_pdf(path):
    with open(path, "rb") as fp:
        data = fp.read()

    i = data.find(b"/ByteRange [")
    if i < 0:
        raise ValueError("没有 /ByteRange，这个文件没被签过")
    j = data.find(b"]", i)
    nums = data[i + len(b"/ByteRange ["):j].split()
    if len(nums) < 4:
        raise ValueError("ByteRange 不完整")
    rng = [int(x) for x in nums[:4]]
    if rng[0] != 0 or rng[2] + rng[3] != len(data):
        raise ValueError("ByteRange 与文件长度不一致")
    payload = data[rng[0]:rng[1]] + data[rng[2]:rng[2] + rng[3]]
    digest = hashlib.sha256(payload).digest()

    lt = rng[1]
    gt = rng[2] - 1
    if data[lt:lt + 1] != b"<" or data[gt:gt + 1] != b">":
        raise ValueError("ByteRange 指向的不是 /Contents 的尖括号")
    der = _trim_der(bytes.fromhex(bytes(data[lt + 1:gt]).decode("ascii")))

    n, e, signed_attrs, sig, msg_digest = _parse_signer(der)
    if msg_digest != digest:
        raise ValueError("messageDigest 与文件摘要不一致（文件被改过？）")
    if not rsa_verify((n, e), signed_attrs, sig):
        raise ValueError("签名值验不过")
    return {"ok": True, "bytes": len(data), "subject": ""}

def _parse_signer(cms):
    items, _ = read_seq(cms)
    if len(items) < 2:
        raise ValueError("不是 ContentInfo")
    sd_items, _ = read_seq(items[1][1])
    certs_body = None
    signer_set = None
    for tag, body in sd_items:
        if tag == 0xA0:
            certs_body = body
        elif tag == 0x31:
            signer_set = body
    if signer_set is None:
        raise ValueError("没有 signerInfos")

    si, _ = read_seq(signer_set)
    attrs_implicit = None
    sig = None
    for tag, body in si:
        if tag == 0xA0:
            attrs_implicit = body
        elif tag == 0x04 and sig is None:
            sig = body

    signed_attrs = b"\x31" + _tlv(0xA0, attrs_implicit)[1:]

    msg_digest = None
    for raw in _split_tlvs(attrs_implicit):
        a_items, _ = read_seq(raw)
        if len(a_items) < 2:
            continue
        oid_body = a_items[0][1]
        if _oid_str(oid_body) == OID_ATTR_MESSAGE_DIGEST:
            vals = split_items(a_items[1][1])
            if vals:
                msg_digest = vals[0][1]

    cert_der = None
    p = 0
    while p < len(certs_body):
        t, b, p = read_tlv(certs_body, p)
        if t == 0x30:
            cert_der = _tlv(0x30, b)
            break
    if cert_der is None:
        raise ValueError("CMS 里没有证书")
    cert_items, _ = read_seq(cert_der)
    n, e = _spki_n_e(cert_items[0][1])
    return n, e, signed_attrs, sig, msg_digest

def _split_tlvs(body):
    out = []
    p = 0
    while p < len(body):
        t, b, p = read_tlv(body, p)
        out.append(_tlv(t, b))
    return out

def _oid_str(body):
    if not body:
        return ""
    first = body[0]
    parts = [first // 40, first % 40]
    val = 0
    for byte in body[1:]:
        val = (val << 7) | (byte & 0x7F)
        if not byte & 0x80:
            parts.append(val)
            val = 0
    return ".".join(str(x) for x in parts)

def cert_public_key(cert_der):
    items, _ = read_seq(cert_der)
    if not items:
        raise ValueError("证书结构为空")
    return _spki_n_e(items[0][1])

def _check_key_cert(key, cert):
    try:
        n, _e = cert_public_key(cert["der"])
    except Exception:
        return
    if n is None or n == key["n"]:
        return
    raise ValueError(
        "私钥和证书不是一对：证书里的公钥和这把私钥对不上。\n"
        "用它签出来的文件在任何阅读器里都会显示「签名无效」—— 所以先拦下来。\n"
        "核对方法（两个指纹应当相同）：\n"
        "  openssl rsa -in 私钥.pem -pubout | openssl md5\n"
        "  openssl x509 -in 证书.pem -pubkey -noout | openssl md5")

def _spki_n_e(tbs_body):
    items = split_items(tbs_body)
    spki = None
    for tag, body in items:
        if tag != 0x30:
            continue
        sub = split_items(body)
        if len(sub) == 2 and sub[0][0] == 0x30 and sub[1][0] == 0x03:
            spki = sub
    if spki is None:
        raise ValueError("找不到公钥")
    bits = spki[1][1][1:]
    key_items, _ = read_seq(bits)
    return _int_value(key_items[0][1]), _int_value(key_items[1][1])
