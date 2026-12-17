import * as pdfjsLib from '/static/vendor/pdf.min.mjs';

pdfjsLib.GlobalWorkerOptions.workerSrc = '/static/vendor/pdf.worker.min.mjs';

export function pickPrintDpi(numPages) {
  if (numPages <= 8) return 300;
  if (numPages <= 30) return 250;
  return 200;
}

export function printScale(pageW, pageH, dpi) {
  const longest = Math.max(pageW || 1, pageH || 1);
  const s = Math.min(dpi / 72, 5000 / longest);
  return Math.max(0.5, s);
}

function imgReady(img) {
  if (img.complete && img.naturalWidth > 0) return Promise.resolve();
  return new Promise((resolve) => {
    img.onload = () => resolve();
    img.onerror = () => resolve();
  });
}

async function main() {
  const bridge = window.pdfDesktop;
  const status = document.getElementById('status');
  const sheets = document.getElementById('sheets');
  const setStatus = (text) => { if (status) status.textContent = text; };

  try {
    const raw = await bridge.printFetchPdf();
    const bytes = raw instanceof Uint8Array ? raw : new Uint8Array(raw || []);
    if (!bytes.length) throw new Error('没有收到 PDF 数据');

    const doc = await pdfjsLib.getDocument({ data: bytes }).promise;
    const total = doc.numPages;
    if (!total) throw new Error('文档没有页面');

    const sizes = [];
    let landscapePages = 0;
    for (let i = 1; i <= total; i++) {
      const p = await doc.getPage(i);
      const vp = p.getViewport({ scale: 1 });
      sizes.push({ w: vp.width, h: vp.height });
      if (vp.width > vp.height) landscapePages++;
      p.cleanup();
    }
    const isLandscape = landscapePages * 2 > total;

    const dpi = pickPrintDpi(total);
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d', { alpha: false });

    for (let i = 1; i <= total; i++) {
      setStatus(`正在准备打印 ${i} / ${total}…`);
      const page = await doc.getPage(i);
      const scale = printScale(sizes[i - 1].w, sizes[i - 1].h, dpi);
      const vp = page.getViewport({ scale });
      const w = Math.max(1, Math.floor(vp.width));
      const h = Math.max(1, Math.floor(vp.height));
      canvas.width = w;
      canvas.height = h;

      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, w, h);
      await page.render({ canvasContext: ctx, viewport: vp }).promise;

      const blob = await new Promise((resolve, reject) => {
        canvas.toBlob((b) => {
          if (b) resolve(b);
          else reject(new Error(`第 ${i} 页生成图像失败`));
        }, 'image/jpeg', 0.94);
      });
      const img = new Image();
      img.alt = '';
      img.src = URL.createObjectURL(blob);
      await imgReady(img);

      const sheet = document.createElement('div');
      sheet.className = 'sheet';
      sheet.appendChild(img);
      sheets.appendChild(sheet);
      page.cleanup();
    }

    try { await doc.destroy(); } catch (e) {  }
    if (status) status.remove();

    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));

    const res = await bridge.printReady({ landscape: isLandscape });
    if (res && res.ok === false && !res.cancelled) {
      setStatus('打印失败：' + (res.error || '未知错误'));
    }
  } catch (e) {
    const msg = (e && e.message) ? e.message : String(e);
    setStatus('打印准备失败：' + msg);
    try { await bridge.printFailed(msg); } catch (_) {  }
  }
}

if (window.pdfDesktop && typeof window.pdfDesktop.printFetchPdf === 'function') {
  main();
} else {
  const st = document.getElementById('status');
  if (st) st.textContent = '此页只能在桌面版应用内使用。';
}
