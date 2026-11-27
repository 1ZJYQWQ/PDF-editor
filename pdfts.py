import hashlib
import random
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

import pdfsign as ps

OID_SHA256 = "2.16.840.1.101.3.4.2.1"

DEFAULT_TSA = (
    "http://timestamp.digicert.com",
    "https://timestamp.sectigo.com",
    "http://timestamp.identrust.com",
    "http://rfc3161.ai.moda",
    "https://freetsa.org/tsr",
    "http://tsa.wotrus.com",
)

TIMEOUT = 10.0

def new_nonce():
    return random.SystemRandom().getrandbits(64) | 1

def build_request(digest, nonce, cert_req=True):
    imprint = ps.der_seq(ps._algid(OID_SHA256), ps.der_octets(digest))
    items = [ps.der_int(1), imprint, ps.der_int(nonce)]
    if cert_req:
        items.append(ps.der_bool(True))
    return ps.der_seq(*items)

def _oid_str(body):
    return ps._oid_str(body)

def _gen_time(tag, body):
    if tag != 0x18:
        return None
    text = body.decode("ascii", "replace").rstrip("Z")
    frac = ""
    if "." in text:
        text, frac = text.split(".", 1)
    try:
        dt = datetime.strptime(text[:14], "%Y%m%d%H%M%S")
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc)

def _parse_tstinfo(token):
    ci, _ = ps.read_seq(token)
    if len(ci) < 2 or ci[0][0] != 0x06:
        raise ValueError("时间戳令牌不是 ContentInfo")
    sd, _ = ps.read_seq(ci[1][1])

    encap = None
    for tag, body in sd:
        if tag != 0x30:
            continue
        sub = ps.split_items(body)
        if len(sub) >= 2 and sub[0][0] == 0x06 and sub[1][0] == 0xA0:
            encap = sub
            break
    if encap is None:
        raise ValueError("令牌里找不到 eContentInfo（不是 encapsulated 的？）")

    tag, body, _ = ps.read_tlv(encap[1][1], 0)
    octets = body if tag == 0x04 else encap[1][1]
    tst, _ = ps.read_seq(octets)

    if len(tst) < 5:
        raise ValueError("TSTInfo 太短")

    imprint_seq = ps.split_items(tst[2][1])
    imprint = imprint_seq[-1][1] if imprint_seq else b""

    nonce = None
    gen_time = None
    for tag, body in tst[4:]:
        if tag == 0x18 and gen_time is None:
            gen_time = _gen_time(tag, body)
        elif tag == 0x02 and nonce is None:
            nonce = ps._int_value(body)

    return {
        "policy": _oid_str(tst[1][1]),
        "serial": ps._int_value(tst[3][1]),
        "genTime": gen_time.isoformat() if gen_time else "",
        "genTimeLocal": _local_text(gen_time),
        "nonce": nonce,
        "imprint": imprint,
    }

def _local_text(dt):
    if dt is None:
        return ""
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")

def parse_response(data, digest=None, nonce=None):
    items, _ = ps.read_seq(data)
    if not items:
        raise ValueError("TSA 回了空响应")

    status = -1
    if items[0][0] == 0x30:
        st = ps.split_items(items[0][1])
        if st:
            status = ps._int_value(st[0][1])
    if status not in (0, 1):
        raise ValueError("TSA 拒绝签发（status=%s）" % status)
    if len(items) < 2:
        raise ValueError("TSA 说成功，却没给令牌")

    tag, body = items[1]
    token = ps._tlv(tag, body)
    info = _parse_tstinfo(token)
    info["token"] = token

    if digest is not None and info["imprint"] != digest:
        raise ValueError("messageImprint 对不上：这个令牌不是盖在这枚签名上的")
    if nonce is not None and info["nonce"] != nonce:
        raise ValueError("nonce 对不上：可能不是回应这次请求的令牌")
    return info

def _post(url, body, timeout, use_proxy):
    opener = (urllib.request.build_opener()
              if use_proxy else urllib.request.build_opener(
                  urllib.request.ProxyHandler({})))
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/timestamp-query",
        "Accept": "application/timestamp-reply",
        "User-Agent": "PDFViewer/1.3 (RFC3161)",
    })
    with opener.open(req, timeout=timeout) as resp:
        return resp.read()

def request_token(digest, urls=None, timeout=TIMEOUT):
    urls = tuple(urls or DEFAULT_TSA)
    nonce = new_nonce()
    body = build_request(digest, nonce)
    errors = []

    for url in urls:
        for via, use_proxy in (("直连", False), ("代理", True)):
            t0 = time.time()
            try:
                data = _post(url, body, timeout, use_proxy)
                info = parse_response(data, digest, nonce)
                info["url"] = url
                info["via"] = via
                info["ms"] = int((time.time() - t0) * 1000)
                return info
            except Exception as exc:
                errors.append("%s/%s: %s" % (url, via, exc))
                if isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403):
                    continue
    raise RuntimeError("没有可用的时间戳服务；" + " | ".join(errors[-3:]))
