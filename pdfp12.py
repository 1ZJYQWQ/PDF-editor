import hashlib
import hmac

import pdfcrypt
import pdfsign
from pdfsign import _int_value, _oid_str, read_seq, read_tlv, split_items

OID_DATA = "1.2.840.113549.1.7.1"
OID_ENCRYPTED_DATA = "1.2.840.113549.1.7.6"
OID_KEY_BAG = "1.2.840.113549.1.12.10.1.1"
OID_SHROUDED_KEY = "1.2.840.113549.1.12.10.1.2"
OID_CERT_BAG = "1.2.840.113549.1.12.10.1.3"
OID_X509_CERT = "1.2.840.113549.1.9.22.1"
OID_PBES2 = "1.2.840.113549.1.5.13"
OID_PBKDF2 = "1.2.840.113549.1.5.12"
OID_PBE_3DES = "1.2.840.113549.1.12.1.3"
OID_PBE_RC2 = "1.2.840.113549.1.12.1.6"

AES_CBC = {
    "2.16.840.1.101.3.4.1.2": 16,
    "2.16.840.1.101.3.4.1.22": 24,
    "2.16.840.1.101.3.4.1.42": 32,
}

PRF = {
    "1.2.840.113549.2.7": "sha1",
    "1.2.840.113549.2.8": "sha224",
    "1.2.840.113549.2.9": "sha256",
    "1.2.840.113549.2.10": "sha384",
    "1.2.840.113549.2.11": "sha512",
}

MAC_HASH = {"1.3.14.3.2.26": "sha1", "2.16.840.1.101.3.4.2.1": "sha256"}

_OLD_PBE_HINT = (
    "这份 .pfx 用了旧式加密（PBE-SHA1-%s），本工具只支持 AES 加密的 .pfx。\n"
    "转一下就行：\n"
    "openssl pkcs12 -in 原文件.pfx -out 新文件.pfx -aes256\n"
    "（3DES/RC2 没有实现：自己写错会解出乱码却报「口令错误」，没法自查，"
    "所以宁可说不支持。）"
)

def _need(cond, msg):
    if not cond:
        raise ValueError(msg)

def _bmp_password(password):
    if isinstance(password, bytes):
        password = password.decode("utf-8", "replace")
    return password.encode("utf-16-be") + b"\x00\x00"

def _p12_kdf(hash_name, password, salt, iterations, purpose, size):
    u = hashlib.new(hash_name).digest_size
    v = 64
    d = bytes([purpose]) * v
    pw = _bmp_password(password)

    def expand(s):
        if not s:
            return b""
        n = v * ((len(s) + v - 1) // v)
        return (s * (n // len(s) + 1))[:n]

    buf = expand(salt) + expand(pw)
    out = b""
    while len(out) < size:
        a = hashlib.new(hash_name, d + buf).digest()
        for _ in range(iterations - 1):
            a = hashlib.new(hash_name, a).digest()
        out += a
        if len(out) >= size:
            break
        b = (a * (v // len(a) + 1))[:v]
        nxt = bytearray()
        for j in range(0, len(buf), v):
            val = (int.from_bytes(buf[j:j + v], "big")
                   + int.from_bytes(b, "big") + 1) % (1 << (v * 8))
            nxt += val.to_bytes(v, "big")
        buf = bytes(nxt)
    return out[:size]

def _struct_problem(der):
    if not der:
        return "文件是空的"
    try:
        tag, body, end = read_tlv(der, 0)
    except Exception as e:
        return "最外层读不出来（%s）" % e
    if tag != 0x30:
        return "开头不是 SEQUENCE"
    if end != len(der):
        return "外层声明 %d 字节，文件实际 %d 字节" % (end, len(der))
    try:
        items = split_items(body)
    except Exception as e:
        return "内部结构断了（%s）" % e
    if len(items) < 2:
        return "内部只有 %d 个字段" % len(items)
    return None

def _verify_mac(authsafe, mac_body, password):
    md = split_items(mac_body)
    _need(len(md) >= 2, "MacData 结构不完整")
    di = split_items(md[0][1])
    _need(len(di) >= 2, "DigestInfo 结构不完整")
    alg = split_items(di[0][1])
    hash_name = MAC_HASH.get(_oid_str(alg[0][1]))
    _need(hash_name, "MAC 用了不认识的摘要算法 %s" % _oid_str(alg[0][1]))
    expected = di[1][1]
    salt = md[1][1]
    iterations = _int_value(md[2][1]) if len(md) > 2 else 1

    key = _p12_kdf(hash_name, password, salt, iterations, 3,
                   hashlib.new(hash_name).digest_size)
    calc = hmac.new(key, authsafe, hash_name).digest()
    if not hmac.compare_digest(calc, expected):
        raise ValueError(
            "口令不对。\n"
            "口令区分大小写；从别处复制粘贴时注意首尾有没有多余空格。\n"
            "（文件结构是完整的，所以不是截断或拷坏。如果确认口令无误，"
            "那这个文件的 MAC 部分可能被改过 —— 重新导出一份。）")

def _unpad(raw):
    if not raw:
        return raw
    n = raw[-1]
    if 1 <= n <= 16 and raw[-n:] == bytes([n]) * n:
        return raw[:-n]
    return raw

def _decrypt_pbes2(params, ciphertext, password):
    ps = split_items(params)
    _need(len(ps) >= 2, "PBES2 参数不完整")
    kdf = split_items(ps[0][1])
    _need(_oid_str(kdf[0][1]) == OID_PBKDF2,
          "密钥派生算法不是 PBKDF2（%s）" % _oid_str(kdf[0][1]))
    kp = split_items(kdf[1][1])
    _need(len(kp) >= 2, "PBKDF2 参数不完整")
    salt = kp[0][1]
    iterations = _int_value(kp[1][1])

    key_len = None
    prf = "sha1"
    for tag, body in kp[2:]:
        if tag == 0x02:
            key_len = _int_value(body)
        elif tag == 0x30:
            prf = PRF.get(_oid_str(split_items(body)[0][1]), "sha1")

    scheme = split_items(ps[1][1])
    alg_oid = _oid_str(scheme[0][1])
    _need(alg_oid in AES_CBC,
          "私钥用了 %s 加密，这个工具只支持 AES 的 .pfx" % alg_oid)
    _need(len(scheme) >= 2, "AES 参数里没有 IV")
    iv = scheme[1][1]

    size = key_len or AES_CBC[alg_oid]
    key = hashlib.pbkdf2_hmac(prf, password.encode("utf-8"), salt,
                              iterations, size)
    return _unpad(pdfcrypt.aes_cbc_decrypt_raw(key, ciphertext, iv))

def _decrypt_shrouded(body, password):
    items = split_items(body)
    _need(len(items) >= 2, "加密私钥块结构不完整")
    alg = split_items(items[0][1])
    alg_oid = _oid_str(alg[0][1])
    if alg_oid in (OID_PBE_3DES, OID_PBE_RC2):
        raise ValueError(_OLD_PBE_HINT % ("3DES" if alg_oid == OID_PBE_3DES else "RC2"))
    if alg_oid == OID_PBES2:
        _need(len(alg) >= 2, "PBES2 缺少参数")
        return _decrypt_pbes2(alg[1][1], items[1][1], password)
    raise ValueError(
        "加密私钥用了不认识的算法 %s。目前只支持 PBES2 + AES 的 .pfx。" % alg_oid)

def _read_safe_contents(der, password):
    bags, _ = read_seq(der)
    key = None
    certs = []
    for tag, body in bags:
        if tag != 0x30:
            continue
        items = split_items(body)
        if len(items) < 2:
            continue
        bag_id = _oid_str(items[0][1])
        _, inner, _ = read_tlv(items[1][1], 0)
        if bag_id == OID_SHROUDED_KEY:
            key = _decrypt_shrouded(inner, password)
        elif bag_id == OID_KEY_BAG:
            key = inner
        elif bag_id == OID_CERT_BAG:
            cb = split_items(inner)
            if len(cb) >= 2 and _oid_str(cb[0][1]) == OID_X509_CERT:
                _, cert_der, _ = read_tlv(cb[1][1], 0)
                certs.append(cert_der)
    return key, certs

def _pick_leaf(key, certs):
    for i, c in enumerate(certs):
        if c["n"] and c["n"] == key["n"]:
            return c, certs[:i] + certs[i + 1:]
    return certs[0], certs[1:]

def load(data, password=""):
    _need(isinstance(data, (bytes, bytearray)) and len(data) > 32,
          "这个文件不像 PKCS#12（太小）")
    data = bytes(data)
    _need(data[:1] == b"\x30", "这个文件不像 PKCS#12（开头不是 ASN.1 SEQUENCE）")

    bad = _struct_problem(data)
    _need(bad is None,
          "这个 .pfx 文件不完整：%s。\n"
          "这不是口令问题 —— 文件在复制、下载或传输时被截断了，"
          "重新拷一份原文件再试。" % bad)

    items, _ = read_seq(data)
    _need(len(items) >= 2, "PKCS#12 结构不完整")
    _need(_int_value(items[0][1]) == 3, "PKCS#12 版本不是 3（可能不是 pfx）")

    ci = split_items(items[1][1])
    _need(len(ci) >= 2 and _oid_str(ci[0][1]) == OID_DATA,
          "authSafe 不是 data 类型")
    _, authsafe, _ = read_tlv(ci[1][1], 0)

    mac_body = items[2][1] if len(items) > 2 and items[2][0] == 0x30 else None
    _need(mac_body is not None,
          "这份 .pfx 没有 MAC 校验段，无法判断口令是否正确 —— 请重新导出一份")
    _verify_mac(authsafe, mac_body, password)

    safe_items, _ = read_seq(authsafe)
    key_der = None
    cert_ders = []
    for tag, body in safe_items:
        if tag != 0x30:
            continue
        one = split_items(body)
        if len(one) < 2:
            continue
        oid = _oid_str(one[0][1])
        if oid == OID_DATA:
            _, plain, _ = read_tlv(one[1][1], 0)
            k, cs = _read_safe_contents(plain, password)
        elif oid == OID_ENCRYPTED_DATA:
            _, ed, _ = read_tlv(one[1][1], 0)
            k, cs = _read_safe_contents(_decrypt_encrypted_data(ed, password),
                                        password)
        else:
            continue
        if k and key_der is None:
            key_der = k
        cert_ders.extend(cs)

    _need(key_der is not None,
          "这个 .pfx 里没有私钥（只有证书？）。签名需要带私钥的那一份")
    _need(cert_ders, "这个 .pfx 里没有证书")

    key = pdfsign.rsa_from_der(key_der)
    certs = []
    for der in cert_ders:
        try:
            certs.append(pdfsign.cert_from_der(der))
        except Exception:
            continue
    _need(certs, "证书都解不开 —— 文件可能已损坏")

    cert, chain = _pick_leaf(key, certs)
    if cert["n"] and cert["n"] != key["n"]:
        raise ValueError(
            "这个 .pfx 里的私钥和证书不是一对（公钥模数对不上）。"
            "文件可能被拼接或导出时出错，重新导出一份再试。")
    return {"key": key, "cert": cert, "chain": chain, "count": len(certs)}

def _decrypt_encrypted_data(body, password):
    items = split_items(body)
    _need(len(items) >= 2, "EncryptedData 结构不完整")
    eci = split_items(items[1][1])
    _need(len(eci) >= 3, "EncryptedContentInfo 结构不完整")
    alg = split_items(eci[1][1])
    alg_oid = _oid_str(alg[0][1])
    if alg_oid in (OID_PBE_3DES, OID_PBE_RC2):
        raise ValueError(_OLD_PBE_HINT % ("3DES" if alg_oid == OID_PBE_3DES else "RC2"))
    _need(alg_oid == OID_PBES2,
          "整袋证书用了 %s 加密，目前只支持 PBES2（AES）" % alg_oid)
    _need(len(alg) >= 2, "PBES2 缺少参数")
    tag, body_ec = eci[2]
    if tag == 0x80:
        cipher = body_ec
    else:
        _, cipher, _ = read_tlv(body_ec, 0)
    return _decrypt_pbes2(alg[1][1], cipher, password)
