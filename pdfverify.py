import datetime as _dt
import hashlib
import os

import pdfbatch
import pdfts
import pdfsign
from pdfsign import read_seq, read_tlv, split_items, _tlv, _trim_der

OID_SIGNING_TIME = "1.2.840.113549.1.9.5"
OID_MESSAGE_DIGEST = "1.2.840.113549.1.9.4"
OID_TS_TOKEN = "1.2.840.113549.1.9.16.2.14"

_DIGESTS = {
    "1.3.14.3.2.26": ("SHA-1", hashlib.sha1,
                      bytes.fromhex("3021300906052b0e03021a05000414")),
    "2.16.840.1.101.3.4.2.1": ("SHA-256", hashlib.sha256,
                               bytes.fromhex("3031300d060960864801650304020105000420")),
    "2.16.840.1.101.3.4.2.2": ("SHA-384", hashlib.sha384,
                               bytes.fromhex("3041300d060960864801650304020205000430")),
    "2.16.840.1.101.3.4.2.3": ("SHA-512", hashlib.sha512,
                               bytes.fromhex("3051300d060960864801650304020305000440")),
    "2.16.840.1.101.3.4.2.4": ("SHA-224", hashlib.sha224,
                               bytes.fromhex("302d300d06096086480165030402040500041c")),
}

_NAME_ATTRS = {
    "2.5.4.3": "CN",
    "2.5.4.6": "C",
    "2.5.4.7": "L",
    "2.5.4.8": "ST",
    "2.5.4.10": "O",
    "2.5.4.11": "OU",
    "1.2.840.113549.1.9.1": "E",
}

def _as_time(tag, body):
    try:
        s = body.decode("ascii", "replace").strip()
    except Exception:
        return None

    sign_min = 0
    core = s
    if s.endswith("Z"):
        core = s[:-1]
    elif len(s) >= 5 and s[-5] in "+-" and s[-4:].isdigit():
        sign_min = (1 if s[-5] == "+" else -1) * (
            int(s[-4:-2]) * 60 + int(s[-2:]))
        core = s[:-5]
    elif len(s) >= 6 and s[-6] in "+-" and s[-5:].replace("'", "").isdigit():
        t = s[-5:].replace("'", "")
        sign_min = (1 if s[-6] == "+" else -1) * (int(t[:2]) * 60 + int(t[2:]))
        core = s[:-6]

    try:
        if tag == 0x17:
            if len(core) < 12:
                return None
            yy = int(core[0:2])
            year = 2000 + yy if yy < 50 else 1900 + yy
            dt = _dt.datetime(year, int(core[2:4]), int(core[4:6]),
                              int(core[6:8]), int(core[8:10]), int(core[10:12]))
        else:
            if len(core) < 14:
                return None
            dt = _dt.datetime(int(core[0:4]), int(core[4:6]), int(core[6:8]),
                              int(core[8:10]), int(core[10:12]), int(core[12:14]))
    except ValueError:
        return None
    return (dt - _dt.timedelta(minutes=sign_min)).replace(tzinfo=_dt.timezone.utc)

def _local(dt):
    if dt is None:
        return ""
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")

def _pdf_date(raw):
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        s = raw.decode("latin-1", "replace")
    else:
        s = str(raw)
    s = s.strip()
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1]
    if s.startswith("D:"):
        s = s[2:]
    digits = "".join(c for c in s[:14] if c.isdigit())
    if len(digits) < 4:
        return s
    try:
        parts = [int(digits[0:4]), 1, 1, 0, 0, 0]
        for i, (a, b) in enumerate(((4, 6), (6, 8), (8, 10), (10, 12), (12, 14))):
            if len(digits) >= b:
                parts[i + 1] = int(digits[a:b])
        dt = _dt.datetime(*parts)
    except ValueError:
        return s

    off = 0
    tail = s[len(digits):]
    if tail[:1] in ("+", "-"):
        t = "".join(c for c in tail[1:] if c.isdigit())[:4]
        if len(t) == 4:
            off = (int(t[:2]) * 60 + int(t[2:])) * (1 if tail[0] == "+" else -1)

    aware = dt.replace(tzinfo=_dt.timezone(_dt.timedelta(minutes=off)))
    return aware.astimezone().strftime("%Y-%m-%d %H:%M:%S")

def _decode_str(tag, body):
    try:
        if tag == 0x1E:
            return body.decode("utf-16-be", "replace")
        if tag == 0x1C:
            return body.decode("utf-32-be", "replace")
        if tag == 0x0C:
            return body.decode("utf-8", "replace")
        if tag == 0x14:
            return body.decode("latin-1", "replace")
        return body.decode("latin-1", "replace")
    except Exception:
        return body.decode("latin-1", "replace")

def _parse_name(raw):
    out = {}
    if not raw:
        return out
    try:
        _tag, body, _ = read_tlv(raw, 0)
    except Exception:
        return out
    for _rdn_tag, rbody in split_items(body):
        for atv in split_items(rbody):
            try:
                items = split_items(atv[1])
                if len(items) < 2:
                    continue
                oid = pdfsign._oid_str(items[0][1])
                val = _decode_str(items[1][0], items[1][1])
            except Exception:
                continue
            key = _NAME_ATTRS.get(oid, oid)
            if key not in out:
                out[key] = val
    return out

def _parse_cert(der):
    items, _ = read_seq(der)
    if not items:
        raise ValueError("证书结构为空")
    tbs = split_items(items[0][1])

    i = 1 if tbs and tbs[0][0] == 0xA0 else 0
    serial = pdfsign._int_value(tbs[i][1])
    i += 2
    issuer_raw = _tlv(tbs[i][0], tbs[i][1])
    i += 1
    not_before = not_after = None
    if i < len(tbs) and tbs[i][0] == 0x30:
        vt = split_items(tbs[i][1])
        if len(vt) >= 2:
            not_before = _as_time(vt[0][0], vt[0][1])
            not_after = _as_time(vt[1][0], vt[1][1])
        i += 1
    subject_raw = b""
    if i < len(tbs) and tbs[i][0] in (0x30, 0x31):
        subject_raw = _tlv(tbs[i][0], tbs[i][1])
        i += 1
    n = e = None
    while i < len(tbs):
        if tbs[i][0] == 0x30:
            try:
                n, e = pdfsign._spki_n_e(b"\x30" + _tlv(0x30, tbs[i][1])[1:])
            except Exception:
                pass
            break
        i += 1

    return {
        "subject": _parse_name(subject_raw),
        "issuer": _parse_name(issuer_raw),
        "subjectRaw": subject_raw,
        "issuerRaw": issuer_raw,
        "selfSigned": bool(subject_raw) and subject_raw == issuer_raw,
        "serial": serial,
        "notBefore": _local(not_before),
        "notAfter": _local(not_after),
        "_notBefore": not_before,
        "_notAfter": not_after,
        "n": n,
        "e": e,
    }

def _attrs(raw_implicit):
    out = {}
    for one in split_items(raw_implicit):
        try:
            items = split_items(one[1])
            if len(items) < 2:
                continue
            oid = pdfsign._oid_str(items[0][1])
            out[oid] = split_items(items[1][1])
        except Exception:
            continue
    return out

def _hex_der(contents):
    if isinstance(contents, str):
        raw = contents.encode("latin-1", "replace")
    else:
        raw = contents
    s = raw.strip()
    if s[:1] == b"<":
        s = s[1:]
    if s[-1:] == b">":
        s = s[:-1]
    s = bytes(c for c in s if c not in b" \r\n\t")
    if not s:
        raise ValueError("/Contents 是空的")
    return _trim_der(bytes.fromhex(s.decode("ascii", "strict")))

def _parse_cms(der):
    ci, _ = read_seq(der)
    if len(ci) < 2:
        raise ValueError("不是 ContentInfo")
    sd, _ = read_seq(ci[1][1])

    certs_body = None
    signer_set = None
    for tag, body in sd:
        if tag == 0xA0:
            certs_body = body
        elif tag == 0x31:
            signer_set = body
    if signer_set is None:
        raise ValueError("没有 signerInfos")

    si, _ = read_seq(signer_set)
    digest_oid = None
    sig_alg_oid = None
    sid_issuer = None
    sid_serial = None
    attrs_implicit = None
    signature = None
    unsigned = None
    for tag, body in si:
        if tag == 0x30:
            ai = split_items(body)
            first_is_oid = bool(ai) and ai[0][0] == 0x06
            if first_is_oid and digest_oid is None:
                digest_oid = pdfsign._oid_str(ai[0][1])
            elif first_is_oid and sig_alg_oid is None:
                sig_alg_oid = pdfsign._oid_str(ai[0][1])
            elif not first_is_oid and sid_issuer is None:
                for sub in ai:
                    if sub[0] == 0x30 and sid_issuer is None:
                        sid_issuer = _tlv(sub[0], sub[1])
                    elif sub[0] == 0x02 and sid_serial is None:
                        sid_serial = pdfsign._int_value(sub[1])
        elif tag == 0xA0:
            attrs_implicit = body
        elif tag == 0x04 and signature is None:
            signature = body
        elif tag == 0xA1 and unsigned is None:
            unsigned = body

    if digest_oid is None:
        raise ValueError("签名里没有 digestAlgorithm")
    algo = _DIGESTS.get(digest_oid)
    if algo is None:
        raise ValueError("不认识的摘要算法 %s" % digest_oid)

    certs = []
    cert_bad = 0
    if certs_body:
        p = 0
        while p < len(certs_body):
            t, b, p = read_tlv(certs_body, p)
            if t == 0x30:
                try:
                    certs.append(_parse_cert(_tlv(0x30, b)))
                except Exception:
                    cert_bad += 1
    if not certs:
        if cert_bad:
            raise ValueError(
                "CMS 里有 %d 张证书但都解不开 —— 证书数据本身损坏" % cert_bad)
        raise ValueError("CMS 里没有证书")
    cert = _pick_cert(certs, sid_issuer, sid_serial)
    algo_kind, algo_name = _sig_algo(sig_alg_oid)

    attrs = {}
    signed_der = b""
    if attrs_implicit:
        attrs = _attrs(attrs_implicit)
        signed_der = b"\x31" + _tlv(0xA0, attrs_implicit)[1:]

    msg_digest = None
    if OID_MESSAGE_DIGEST in attrs and attrs[OID_MESSAGE_DIGEST]:
        msg_digest = attrs[OID_MESSAGE_DIGEST][0][1]

    signing_time = None
    if OID_SIGNING_TIME in attrs and attrs[OID_SIGNING_TIME]:
        t, b = attrs[OID_SIGNING_TIME][0]
        signing_time = _as_time(t, b)

    ts_token = None
    if unsigned:
        for one in split_items(unsigned):
            try:
                items = split_items(one[1])
                if items and pdfsign._oid_str(items[0][1]) == OID_TS_TOKEN:
                    vals = split_items(items[1][1])
                    if vals:
                        ts_token = _tlv(vals[0][0], vals[0][1])
            except Exception:
                continue

    return {
        "digestName": algo[0],
        "digestFn": algo[1],
        "digestPrefix": algo[2],
        "certs": certs,
        "cert": cert,
        "sigAlgoKind": algo_kind,
        "sigAlgoName": algo_name,
        "signedDer": signed_der,
        "signature": signature,
        "messageDigest": msg_digest,
        "signingTime": signing_time,
        "tsToken": ts_token,
    }

def _pick_cert(certs, issuer_raw, serial):
    if issuer_raw and serial is not None:
        for c in certs:
            if c["issuerRaw"] == issuer_raw and c["serial"] == serial:
                return c
    return certs[0]

def _sig_algo(oid):
    if not oid:
        return "rsa", "RSA PKCS#1 v1.5"
    if oid == "1.2.840.113549.1.1.10":
        return "pss", "RSA-PSS"
    if oid.startswith("1.2.840.113549.1.1."):
        return "rsa", "RSA PKCS#1 v1.5"
    if oid.startswith("1.2.840.10045.4."):
        return "ecdsa", "ECDSA"
    if oid.startswith("1.3.101.11"):
        return "eddsa", "EdDSA"
    return "other", oid

def _rsa_verify(n, e, data, signature, prefix, fn):
    if not n or not e or not signature:
        return False
    k = (n.bit_length() + 7) // 8
    if len(signature) != k:
        return False
    m = pow(int.from_bytes(signature, "big"), e, n)
    em = m.to_bytes(k, "big")
    digest_info = prefix + fn(data).digest()
    if k < len(digest_info) + 11:
        return False
    ps = b"\xff" * (k - len(digest_info) - 3)
    return em == b"\x00\x01" + ps + b"\x00" + digest_info

def _document(doc, val):
    return val[0] if pdfbatch.PDFDocument.is_stream(val) else val

def _collect_sigs(doc):
    out = []
    for ref in sorted(doc.objects):
        d = _document(doc, doc.objects[ref])
        if isinstance(d, dict) and str(d.get("Type") or "") == "Sig":
            out.append((ref, d))
    return out

def _field_names(doc):
    out = {}
    try:
        cat = doc.resolve(doc.root_ref)
        if not isinstance(cat, dict):
            return out
        acro = doc.resolve(cat.get("AcroForm"))
        if not isinstance(acro, dict):
            return out
        fields = doc.resolve(acro.get("Fields")) or []
        if not isinstance(fields, list):
            return out
        for fref in fields:
            if not isinstance(fref, tuple):
                continue
            f = doc.resolve(fref)
            if not isinstance(f, dict):
                continue
            if str(f.get("FT") or "") != "Sig":
                continue
            title = _text(f.get("T"))
            if not title:
                continue
            v = f.get("V")
            if isinstance(v, tuple):
                out[v] = title
            out.setdefault(fref, title)
    except Exception:
        return out
    return out

def _doc_mdp(sig):
    refs = sig.get("Reference")
    if not isinstance(refs, list):
        return None
    for one in refs:
        try:
            r = one
            if not isinstance(r, dict):
                continue
            if str(r.get("TransformMethod") or "") != "DocMDP":
                continue
            tp = r.get("TransformParams")
            if isinstance(tp, dict):
                p = tp.get("P")
                if isinstance(p, int):
                    return p
        except Exception:
            continue
    return None

def inspect(path, password=b""):
    with open(path, "rb") as fp:
        data = fp.read()

    report = {
        "file": {
            "name": os.path.basename(path),
            "bytes": len(data),
            "revisions": max(1, data.count(b"startxref")),
            "encrypted": False,
        },
        "signatures": [],
        "notes": [],
    }

    try:
        doc = pdfbatch.open_doc(path, password)
    except Exception as exc:
        report["notes"].append("打不开：%s" % exc)
        return report

    report["file"]["encrypted"] = bool(getattr(doc, "encrypted", False))
    if report["file"]["encrypted"]:
        report["notes"].append(
            "加密文档的签名内容在解密后才有意义，这里不做判断。")

    sigs = _collect_sigs(doc)
    names = _field_names(doc)

    certifying_ref = None
    try:
        cat = doc.resolve(doc.root_ref)
        if isinstance(cat, dict):
            perms = doc.resolve(cat.get("Perms"))
            if isinstance(perms, dict):
                certifying_ref = perms.get("DocMDP")
    except Exception:
        certifying_ref = None

    for ref, sig in sigs:
        item = {
            "field": names.get(ref, ""),
            "subFilter": str(sig.get("SubFilter") or ""),
            "filter": str(sig.get("Filter") or ""),
            "signedAt": "",
            "modifiedAt": _pdf_date(sig.get("M")),
            "reason": _text(sig.get("Reason")),
            "location": _text(sig.get("Location")),
            "signer": {},
            "digestName": "",
            "coversWholeFile": False,
            "gapBytes": 0,
            "appendedBytes": 0,
            "digestOk": None,
            "signatureOk": None,
            "timestamp": {"present": False},
            "docMdp": None,
            "isCertifying": certifying_ref == ref,
            "problems": [],
        }

        rng = sig.get("ByteRange")
        if not isinstance(rng, list) or len(rng) < 4:
            item["problems"].append("没有 /ByteRange，这个签名不可核验")
            report["signatures"].append(item)
            continue
        try:
            rng = [int(v) for v in rng[:4]]
        except (TypeError, ValueError):
            item["problems"].append("/ByteRange 不是四个整数")
            report["signatures"].append(item)
            continue

        end = rng[2] + rng[3]
        item["coversWholeFile"] = (rng[0] == 0 and end == len(data))
        item["appendedBytes"] = max(0, len(data) - end)
        item["gapBytes"] = max(0, rng[2] - rng[1])
        if rng[0] != 0:
            item["problems"].append("第一段不是从文件开头算起")
        if end > len(data):
            item["problems"].append("/ByteRange 超出文件长度（文件被截断过？）")

        try:
            der = _hex_der(sig.get("Contents"))
            cms = _parse_cms(der)
        except Exception as exc:
            item["problems"].append(
                "签名数据解不开（%s）—— 文件内容有没有被改，"
                "从这份文件里判断不了" % exc)
            report["signatures"].append(item)
            continue

        item["digestName"] = cms["digestName"]
        item["signedAt"] = _local(cms["signingTime"])

        cert = cms["cert"]
        subj = cert["subject"]
        item["signer"] = {
            "cn": subj.get("CN", ""),
            "org": subj.get("O", ""),
            "country": subj.get("C", ""),
            "unit": subj.get("OU", ""),
            "email": subj.get("E", ""),
            "issuer": cert["issuer"].get("CN", "").strip() or _name_text(cert["issuer"]),
            "serial": "%X" % cert["serial"] if cert["serial"] else "",
            "notBefore": cert["notBefore"],
            "notAfter": cert["notAfter"],
            "selfSigned": cert["selfSigned"],
            "expired": bool(cert["_notAfter"] and
                            cert["_notAfter"] < _dt.datetime.now(_dt.timezone.utc)),
        }

        payload = data[rng[0]:rng[1]] + data[rng[2]:rng[2] + rng[3]]
        file_digest = cms["digestFn"](payload).digest()
        if cms["messageDigest"] is None:
            item["problems"].append("signedAttrs 里没有 messageDigest")
            item["digestOk"] = None
        else:
            item["digestOk"] = (file_digest == cms["messageDigest"])

        if cms["sigAlgoKind"] != "rsa":
            item["signatureOk"] = None
            item.setdefault("notes", []).append(
                "签名算法是 %s，这个工具目前只验 RSA PKCS#1 v1.5 —— "
                "签名值这一项没有核对" % cms["sigAlgoName"])
        else:
            item["signatureOk"] = _rsa_verify(
                cert["n"], cert["e"], cms["signedDer"], cms["signature"],
                cms["digestPrefix"], cms["digestFn"])
            if not item["signatureOk"]:
                item["problems"].append(
                    "签名值验不过 —— signedAttrs 被改过，或证书里的公钥损坏/"
                    "与签名不匹配")

        if item["digestOk"] is False:
            if item["signatureOk"] is True:
                item["problems"].append(
                    "文件正文在签名之后被改过 —— 签名值本身完好，"
                    "被改的是签名覆盖的那部分字节")
            elif item["signatureOk"] is False:
                item["problems"].append(
                    "签名数据（/Contents）本身验不过，文件摘要也对不上 —— "
                    "分不清是正文被改还是签名字段损坏")
            else:
                item["problems"].append(
                    "文件摘要与签名里记录的不一致；签名值这一项没有核对"
                    "（算法不支持），无法判断改的是正文还是签名数据")

        if cms["tsToken"]:
            try:
                tst = pdfts._parse_tstinfo(cms["tsToken"])
                tsa = ""
                try:
                    tsinfo = _parse_cms(cms["tsToken"])
                    tsa = tsinfo["cert"]["subject"].get("CN", "")
                    if not tsa:
                        tsa = _name_text(tsinfo["cert"]["subject"])
                except Exception:
                    tsa = ""
                stamp = {
                    "present": True,
                    "tsa": tsa,
                    "time": tst.get("genTimeLocal", ""),
                    "policy": tst.get("policy", ""),
                    "serial": tst.get("serial", ""),
                    "imprintOk": _ts_imprint_ok(tst, cms["signature"]),
                }
                item["timestamp"] = stamp
                if not stamp["imprintOk"]:
                    item["problems"].append("时间戳里的 messageImprint 与签名值对不上")
            except Exception as exc:
                item["timestamp"] = {"present": True, "tsa": "", "time": "",
                                     "policy": "", "serial": "",
                                     "imprintOk": None}
                item["problems"].append("有时间戳但解不开：%s" % exc)

        item["docMdp"] = _doc_mdp(sig)
        if item["docMdp"] is not None and not item["isCertifying"]:
            item["problems"].append(
                "标了 DocMDP 但目录 /Perms 没指向它（Acrobat 不认这种）")

        if cert["selfSigned"]:
            item.setdefault("notes", []).append(
                "自签证书：没有任何第三方为这个身份背书")
        if item["signer"]["expired"]:
            item["problems"].append("签名证书已过期（签名当时是否在有效期内另说）")

        report["signatures"].append(item)

    if not sigs:
        try:
            page_count = len(doc.page_refs())
        except Exception:
            page_count = 0
        if page_count == 0:
            report["notes"].append(
                "读不到任何页面 —— 这份文件可能已损坏，不是「没有签名」。")
        elif b"%%EOF" not in data:
            report["notes"].append(
                "文件结尾没有 {eof}，可能被截断过（还读得到 {n} 页）".format(
                    eof="%%EOF", n=page_count))
        else:
            report["notes"].append("这份文档没有数字签名。")

    return report

def _ts_imprint_ok(tst, signature):
    imprint = tst.get("imprint")
    if not imprint:
        return None
    for fn in (hashlib.sha256, hashlib.sha1, hashlib.sha512, hashlib.sha384):
        if len(fn().digest()) == len(imprint):
            return fn(signature).digest() == imprint
    return None

def _text(v):
    if v is None:
        return ""
    if isinstance(v, bytes):
        return v.decode("latin-1", "replace").strip("()")
    return str(v)

def _name_text(name):
    if not name:
        return ""
    order = ("CN", "O", "OU", "C", "L", "ST", "E")
    parts = ["%s=%s" % (k, name[k]) for k in order if name.get(k)]
    if not parts:
        parts = ["%s=%s" % (k, v) for k, v in list(name.items())[:3]]
    return ", ".join(parts)
