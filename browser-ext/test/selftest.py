import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CDP = os.path.join(HERE, "cdp.mjs")
SAMPLE = os.path.join(HERE, "sample.pdf")
ANNOT = os.path.join(HERE, "annot.pdf")
DENSE = os.path.join(HERE, "dense.pdf")

SERVER = r"""
import functools, http.server, os, sys
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".pdf": "application/pdf", ".png": "image/png"}
class H(http.server.SimpleHTTPRequestHandler):
    # ★ http.server 的 guess_type 必须返回**字符串**（不是 mimetypes 的二元组），
    #   返回元组会让响应头残缺、模块 MIME 变空，页面一片空白。
    def guess_type(self, path):
        return MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream")
    def log_message(self, fmt, *a):
        sys.stderr.write("REQ %s\n" % (fmt % a))
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[2])),
    functools.partial(H, directory=sys.argv[1])).serve_forever()
"""

def make_annot_pdf(path):
    content = b"BT /F1 16 Tf 60 250 Td (Annotation popup test) Tj ET"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] "
         b"/Resources << /Font << /F1 5 0 R >> >> "
         b"/Contents 4 0 R /Annots [6 0 R 7 0 R] >>"),
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        (b"<< /Type /Annot /Subtype /Square /Rect [60 170 240 220] "
         b"/C [1 0.82 0.2] /Border [0 0 2] "
         b"/Contents (This is the annotation popup content.) /T (Reviewer) /F 4 >>"),
        (b"<< /Type /Annot /Subtype /Link /Rect [60 100 220 122] /Border [0 0 0] "
         b"/A << /S /URI /URI (https://example.com/pdf-link) >> >>"),
    ]
    out = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, xref))
    with open(path, "wb") as f:
        f.write(out)

def make_dense_pdf(path):
    content = (b"BT /F1 10 Tf 1 0 0 1 60 240 Tm "
               b"(Kyunghyun Cho, Bart van Merrienboer, Caglar Gulcehre, "
               b"Fethi Bougares, Holger Schwenk,) Tj "
               b"0 -11.5 Td (and Yoshua Bengio. Learning phrase representations "
               b"using rnn encoder-decoder for statistical) Tj "
               b"0 -11.5 Td (machine translation. CoRR, abs/1406.1078, 2014.) Tj ET")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 500 320] "
         b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"),
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman >>",
    ]
    out = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, xref))
    with open(path, "wb") as f:
        f.write(out)

def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p

def run_cdp(url, expr, shot, timeout="30000"):
    r = subprocess.run(["node", CDP, url, expr, shot, timeout],
                       capture_output=True, text=True, timeout=200)
    if not r.stdout.strip():
        raise RuntimeError("CDP 没输出：" + r.stderr[-400:])
    return json.loads(r.stdout)

EXPR_SEL = r"""
(async () => {
  const R = document.documentElement;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  if (R.dataset.ready !== '1') return 'PENDING';
  if (R.dataset.sel) return R.dataset.sel;
  await sleep(300);

  const spans = [...document.querySelectorAll('.textLayer span')];
  const rows = spans.map((sp) => {
    const cs = getComputedStyle(sp);
    const fs = parseFloat(cs.fontSize);
    const range = document.createRange();
    range.selectNodeContents(sp);
    const rects = [...range.getClientRects()];
    const r = rects[0] || { y: 0, height: 0 };
    return {
      ff: cs.fontFamily,
      fs,
      h: r.height,
      ratio: +(r.height / fs).toFixed(3),
      top: r.y, bottom: r.y + r.height,
    };
  });
  // 相邻两行的选区框有没有上下重叠
  let overlap = 0;
  for (let i = 1; i < rows.length; i++) {
    overlap = Math.max(overlap, rows[i - 1].bottom - rows[i].top);
  }
  R.dataset.sel = JSON.stringify({ rows, overlap: +overlap.toFixed(1) });
  return R.dataset.sel;
})()
"""

EXPR_VIEWER = r"""
(async () => {
  const R = document.documentElement;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  if (R.dataset.ready !== '1') return 'PENDING';
  if (R.dataset.probe) return R.dataset.probe;

  const out = {};
  const st = __pdfviewer.state;
  out.pages = st.numPages;
  const c = document.querySelector('.page canvas');
  out.canvas = c ? [c.width, c.height] : null;
  out.spans = document.querySelectorAll('.textLayer span').length;
  out.thumbs = document.querySelectorAll('.thumb').length;
  // pdf.js 会把缓冲区 transfer 给 worker；留给自己的必须是完整副本，
  // 否则"下载"会得到一个 0 字节的文件（踩过）
  out.bytes = __pdfviewer.state.bytes?.byteLength || 0;

  // Ctrl+滚轮：应当被页面接管（defaultPrevented=true）且缩放值变大
  const before = st.scale;
  const ev = new WheelEvent('wheel',
    { deltaY: -240, ctrlKey: true, bubbles: true, cancelable: true });
  document.getElementById('stage').dispatchEvent(ev);
  await sleep(150);
  out.ctrlWheel = {
    prevented: ev.defaultPrevented,
    before: +before.toFixed(3),
    after: +st.scale.toFixed(3),
  };
  R.dataset.probe = JSON.stringify(out);
  return R.dataset.probe;
})()
"""

EXPR_ANNOT = r"""
(async () => {
  const R = document.documentElement;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  if (R.dataset.ready !== '1') {
    if (R.dataset.stage !== 'opened') {
      if (R.dataset.stage !== 'opening') {
        R.dataset.stage = 'opening';
        const buf = await fetch('/test/annot.pdf').then((r) => r.arrayBuffer());
        await __pdfpopup.openBytes(buf, 'annot.pdf');
        R.dataset.stage = 'opened';
      }
    }
    return 'PENDING';
  }
  if (R.dataset.probe) return R.dataset.probe;

  const out = {};
  const sec = document.querySelector('.popupAnnotation');
  out.section = !!sec;
  out.bytes = __pdfpopup.state.bytes?.byteLength || 0;
  // ★ 必须是 section.linkAnnotation 里的 a（AnnotationLayer 正常渲染的产物）；
  //   兜底 drawLinksFallback 直接往层里塞 <a>，没有 section —— 用它分辨真假
  const linkA = document.querySelector('.annotationLayer section.linkAnnotation a[href*="example.com"]');
  out.link = !!linkA;
  out.linkTarget = linkA ? linkA.target : null;
  const trigger = document.querySelector('.annotationLayer .popupTriggerArea')
    || document.querySelector('.annotationLayer section[data-annotation-id]');
  out.trigger = !!trigger;
  if (!sec || !trigger) { R.dataset.probe = JSON.stringify(out); return R.dataset.probe; }

  const click = () => trigger.dispatchEvent(new MouseEvent('click', { bubbles: true }));

  // 1) 点注释 → 弹窗出现
  click();
  await sleep(150);
  const pop = sec.querySelector('.popup');
  out.openByClick = !!(pop && !sec.hidden);
  if (pop) {
    const page = document.querySelector('.page');
    const pr = page.getBoundingClientRect();
    const r = pop.getBoundingClientRect();
    const cs = getComputedStyle(pop);
    out.popupBox = [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)];
    out.pageBox = [Math.round(pr.left), Math.round(pr.top), Math.round(pr.width), Math.round(pr.height)];
    out.insidePage = r.left >= pr.left - 1 && r.right <= pr.right + 1
      && r.top >= pr.top - 1 && r.bottom <= pr.bottom + 1;
    out.sized = r.width > 60 && r.height > 24;
    out.radius = cs.borderRadius;
    out.shadow = cs.boxShadow !== 'none';
    out.hasClose = !!pop.querySelector('.popupClose');
    out.text = ((pop.querySelector('.popupContent') || {}).textContent || '').trim().slice(0, 60);
  }

  // 2) 点页面空白 → 关闭
  document.querySelector('.page').dispatchEvent(
    new PointerEvent('pointerdown', { bubbles: true, clientX: 3, clientY: 3 }));
  await sleep(150);
  out.closeByOutside = sec.hidden === true;

  // 3) 再打开 → Esc 关闭
  click();
  await sleep(150);
  out.reopened = sec.hidden === false;
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  await sleep(150);
  out.closeByEsc = sec.hidden === true;

  // 4) 关了还能再开（"钉住"的内部状态没被打坏）
  click();
  await sleep(150);
  out.reopenAgain = sec.hidden === false;

  R.dataset.probe = JSON.stringify(out);
  return R.dataset.probe;
})()
"""

EXPR_HANDOFF = r"""
(async () => {
  const R = document.documentElement;
  if (R.dataset.ho) return R.dataset.ho;

  const m = await import('/store.js');

  // 1) 存一份真 PDF 到 IndexedDB，再取回来 —— 这是「在标签页打开」的实际路径
  const buf = await fetch('/test/sample.pdf').then((r) => r.arrayBuffer());
  const key = await m.putHandoff(buf, 'sample.pdf');
  const rec = await m.takeHandoff(key);
  const again = await m.takeHandoff(key);      // 一次性：第二次必须取不到

  const out = {
    size: rec?.bytes?.byteLength || 0,
    same: buf.byteLength,
    name: rec?.name || '',
    once: again === null,
  };

  // 2) 取回来的字节能被查看器直接吃下（viewer 的 ?from=idb 就是这两行）
  if (rec) {
    await __pdfpopup.openBytes(rec.bytes, rec.name, 'local:' + rec.name);
    out.pages = __pdfpopup.state.numPages;
  }

  R.dataset.ho = JSON.stringify(out);
  return R.dataset.ho;
})()
"""

EXPR_VIEWER_ANNOT = r"""
(async () => {
  const R = document.documentElement;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  if (R.dataset.ready !== '1') return 'PENDING';
  if (R.dataset.va) return R.dataset.va;
  await sleep(400);

  const link = document.querySelector('.annotationLayer section.linkAnnotation a[href*="example.com"]');
  const sq = document.querySelector('.annotationLayer .squareAnnotation');
  const trig = document.querySelector('.annotationLayer .popupTriggerArea');
  const out = {
    link: !!link,
    href: link ? link.getAttribute('href') : null,
    target: link ? link.target : null,
    square: !!sq,
    trigger: !!trig,
  };
  if (trig) {
    trig.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await sleep(150);
    const sec = document.querySelector('.popupAnnotation');
    out.popup = !!(sec && !sec.hidden);
    document.querySelector('.page').dispatchEvent(
      new PointerEvent('pointerdown', { bubbles: true, clientX: 2, clientY: 2 }));
    await sleep(80);
  }
  // 鼠标穿透：页面空白处 elementFromPoint 不能落在 annotationLayer 上（否则选不了字）
  const pr = document.querySelector('.page').getBoundingClientRect();
  const blank = document.elementFromPoint(pr.left + pr.width * 0.5, pr.top + pr.height * 0.82);
  out.blankHit = blank ? (blank.tagName + (blank.className ? '.' + String(blank.className).split(' ')[0] : '')) : null;
  out.blankBlocked = !!(blank && blank.closest && blank.closest('.annotationLayer'));
  // 而注释区必须还能点到（可交互元素要 pointer-events:auto）
  const sqr = document.querySelector('.annotationLayer .squareAnnotation');
  if (sqr) {
    const r = sqr.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    out.annHit = !!(hit && hit.closest && hit.closest('.annotationLayer'));
  }
  R.dataset.va = JSON.stringify(out);
  return R.dataset.va;
})()
"""

EXPR_RACE = r"""
(async () => {
  const R = document.documentElement;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  if (R.dataset.ready !== '1') return 'PENDING';
  if (R.dataset.race) return R.dataset.race;

  // 连续快速缩放 6 次（等价于 Ctrl+滚轮连滚 6 格）
  const warns = [];
  const ow = console.warn;
  console.warn = (...a) => {
    warns.push(a.map((x) => x?.message || String(x)).join(' '));
    ow(...a);
  };
  const st = __pdfviewer.state;
  const base = st.scale;
  for (let i = 0; i < 6; i++) __pdfviewer.setScale(base * (1 + 0.08 * (i + 1)));
  await sleep(1500);
  console.warn = ow;

  R.dataset.race = JSON.stringify({
    warns,
    rendered: __pdfviewer.state.pages[0].rendered === true,
    scale: +__pdfviewer.state.scale.toFixed(3),
  });
  return R.dataset.race;
})()
"""

EXPR_MARKUP = r"""
(async () => {
  const R = document.documentElement;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  if (R.dataset.ready !== '1') return 'PENDING';
  if (R.dataset.mk) return R.dataset.mk;
  await sleep(350);

  const span = document.querySelector('.textLayer span');
  const tn = span && span.firstChild;
  if (!tn) return JSON.stringify({ err: 'no span' });
  const range = document.createRange();
  range.setStart(tn, 0);
  range.setEnd(tn, Math.min(8, tn.textContent.length));
  const sel = getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
  document.dispatchEvent(new Event('selectionchange'));
  await sleep(320);

  const menu = document.getElementById('selMenu');
  const out = {
    menu: !!menu && !menu.hidden,
    acts: menu ? [...menu.querySelectorAll('.sm-btn')].map((b) => b.dataset.act) : [],
  };
  const click = (el) => {
    el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
    el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true }));
    el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
  };
  const btn = menu && menu.querySelector('.sm-btn[data-act="highlight"]');
  if (!btn) { R.dataset.mk = JSON.stringify(out); return R.dataset.mk; }
  click(btn);
  await sleep(420);

  const marks = [...document.querySelectorAll('.markupLayer .mk')];
  out.marks = marks.length;
  out.markClass = marks[0] ? marks[0].className : '';
  const key = Object.keys(localStorage).find((k) => k.startsWith('annot:'));
  out.key = key || null;
  out.stored1 = key ? localStorage.getItem(key) : null;

  if (marks[0]) {
    click(marks[0]);
    await sleep(180);
    const pop = document.getElementById('mkPop');
    out.pop = !!pop && !pop.hidden;
    out.tag = document.getElementById('mkTag').textContent;
    out.text = document.getElementById('mkText').textContent;
    document.getElementById('mkNote').value = '笔记内容测试';
    click(document.getElementById('mkSave'));
    await sleep(320);
    out.hasNote = document.querySelectorAll('.markupLayer .mk.has-note').length;
    out.popClosed = !!pop && pop.hidden;
    out.stored2 = key ? localStorage.getItem(key) : null;

    // 删除
    click(document.querySelector('.markupLayer .mk'));
    await sleep(150);
    click(document.getElementById('mkDel'));
    await sleep(280);
    out.marksAfterDel = document.querySelectorAll('.markupLayer .mk').length;
    out.stored3 = key ? localStorage.getItem(key) : null;
  }
  R.dataset.mk = JSON.stringify(out);
  return R.dataset.mk;
})()
"""

def main():
    if not os.path.exists(SAMPLE):
        print("缺少样本：", SAMPLE)
        return 1
    make_annot_pdf(ANNOT)
    make_dense_pdf(DENSE)

    port = free_port()
    log = open(os.path.join(HERE, "_server.log"), "w")
    srv = subprocess.Popen([sys.executable, "-c", SERVER, ROOT, str(port)],
                           stdout=log, stderr=log)
    base = "http://127.0.0.1:%d" % port
    results = {}
    ok_all = True
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(base + "/viewer.html", timeout=1)
                break
            except Exception:
                time.sleep(0.2)

        j = run_cdp(base + "/viewer.html?file=/test/sample.pdf",
                    EXPR_VIEWER, os.path.join(HERE, "selftest-viewer.png"))
        st = json.loads(j["value"]) if j.get("value") not in (None, "PENDING") else None
        ok = bool(st and st["pages"] >= 1 and st["canvas"] and st["canvas"][0] > 100
                  and st["spans"] > 0 and st.get("bytes", 0) > 500
                  and st["ctrlWheel"]["prevented"]
                  and st["ctrlWheel"]["after"] > st["ctrlWheel"]["before"])
        results["A 完整查看器"] = (ok, st or j)
        ok_all &= ok

        run_cdp(base + "/popup.html", "'ok'",
                os.path.join(HERE, "selftest-popup-empty.png"), "4000")

        j = run_cdp(base + "/popup.html", EXPR_ANNOT,
                    os.path.join(HERE, "selftest-popup.png"))
        st = json.loads(j["value"]) if j.get("value") not in (None, "PENDING") else None
        ok = bool(st and st.get("section") and st.get("trigger")
                  and st.get("link") and st.get("linkTarget") == "_blank"
                  and st.get("bytes", 0) > 500
                  and st.get("openByClick") and st.get("sized")
                  and st.get("insidePage") and st.get("hasClose")
                  and st.get("closeByOutside") and st.get("reopened")
                  and st.get("closeByEsc") and st.get("reopenAgain"))
        results["B 浮窗 + 注释弹窗"] = (ok, st or j)
        ok_all &= ok

        j = run_cdp(base + "/popup.html", EXPR_HANDOFF, "", "25000")
        st = json.loads(j["value"]) if j.get("value") not in (None, "PENDING") else None
        ok = bool(st and st.get("size") == st.get("same") and st.get("size", 0) > 500
                  and st.get("name") == "sample.pdf" and st.get("once")
                  and st.get("pages", 0) >= 1)
        results["C 浮窗→标签页交接"] = (ok, st or j)
        ok_all &= ok

        j = run_cdp(base + "/viewer.html?file=/test/annot.pdf",
                    EXPR_VIEWER_ANNOT, "", "25000")
        st = json.loads(j["value"]) if j.get("value") not in (None, "PENDING") else None
        ok = bool(st and st.get("link") and "example.com" in (st.get("href") or "")
                  and st.get("target") == "_blank" and st.get("square")
                  and st.get("popup")
                  and st.get("blankBlocked") is False
                  and st.get("annHit") is True)
        results["E 标签页注释层"] = (ok, st or j)
        ok_all &= ok

        j = run_cdp(base + "/viewer.html?file=/test/sample.pdf",
                    EXPR_RACE, "", "25000")
        st = json.loads(j["value"]) if j.get("value") not in (None, "PENDING") else None
        bad = [w for w in (st or {}).get("warns", [])
               if "渲染失败" in w or "same canvas" in w]
        ok = bool(st and st.get("rendered") and not bad)
        results["D 连续缩放不冲突"] = (ok, dict(st or j, badWarns=bad))
        ok_all &= ok

        j = run_cdp(base + "/viewer.html?file=/test/dense.pdf",
                    EXPR_SEL, os.path.join(HERE, "selftest-select.png"), "25000")
        st = json.loads(j["value"]) if j.get("value") not in (None, "PENDING") else None
        rows = (st or {}).get("rows") or []
        ok = bool(st and len(rows) >= 3
                  and all("PDFText" in r.get("ff", "") for r in rows)
                  and all(1.02 <= r.get("ratio", 0) <= 1.08 for r in rows)
                  and st.get("overlap", 99) <= 0)
        results["F 选区蓝底贴字"] = (ok, st or j)
        ok_all &= ok

        j = run_cdp(base + "/viewer.html?file=/test/sample.pdf",
                    EXPR_MARKUP, os.path.join(HERE, "selftest-markup.png"), "30000")
        st = json.loads(j["value"]) if j.get("value") not in (None, "PENDING") else None
        s1 = (st or {}).get("stored1") or ""
        s2 = (st or {}).get("stored2") or ""
        ok = bool(st and st.get("menu") and "highlight" in st.get("acts", [])
                  and "copy" in st.get("acts", [])
                  and st.get("marks", 0) >= 1
                  and "mk-highlight" in (st.get("markClass") or "")
                  and st.get("key") and '"type":"highlight"' in s1
                  and st.get("pop") and st.get("tag") == "高亮"
                  and st.get("hasNote") == 1 and st.get("popClosed")
                  and "笔记内容测试" in s2
                  and st.get("marksAfterDel") == 0
                  and st.get("stored3") == "[]")
        results["G 划词注释"] = (ok, st or j)
        ok_all &= ok

        for name, (ok, data) in results.items():
            print("\n== %s：%s" % (name, "通过" if ok else "不通过"))
            print(json.dumps(data, ensure_ascii=False, indent=1))

        print("\n截图：", os.path.join(HERE, "selftest-viewer.png"),
              "/", os.path.join(HERE, "selftest-popup.png"))
        return 0 if ok_all else 1
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()
        log.close()

if __name__ == "__main__":
    sys.exit(main())
