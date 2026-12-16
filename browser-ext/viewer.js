import * as pdfjs from "./lib/pdf.min.mjs";
import { takeHandoff } from "./store.js";
import { installAnnotationUX, createLinkService } from "./annot.js";
import { patchTextStyles } from "./textfont.js";
import { createMarkup, docKeyOf } from "./markup.js";

pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "./lib/pdf.worker.min.mjs", import.meta.url).href;

const $ = (id) => document.getElementById(id);
const stage = $("stage"), pagesEl = $("pages");
const state = {
  pdf: null,
  bytes: null,
  name: "",
  key: "",
  scale: 1,
  rotation: 0,
  numPages: 0,
  current: 1,
  pages: [],
  hits: [],
  hitIndex: -1,
  term: "",
  fit: "",
};

const linkService = createLinkService({
  goDest: (dest) => gotoDest(dest),
  namedAction: (name) => {
    switch (String(name || "").toLowerCase()) {
      case "nextpage": goToPage(state.current + 1); break;
      case "prevpage": goToPage(state.current - 1); break;
      case "firstpage": goToPage(1); break;
      case "lastpage": goToPage(state.numPages); break;
      case "print": $("print").click(); break;
    }
  },
});

function toast(msg, ms = 2600) {
  const t = $("toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, ms);
}

function debounce(fn, ms) {
  let t = 0;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

async function storeGet(key) {
  try {
    if (globalThis.chrome?.storage?.local) {
      const r = await chrome.storage.local.get(key);
      return r[key];
    }
  } catch (e) {  }
  try { return JSON.parse(localStorage.getItem(key) || "null"); } catch (e) { return null; }
}

async function storeSet(key, val) {
  try {
    if (globalThis.chrome?.storage?.local) {
      await chrome.storage.local.set({ [key]: val });
      return;
    }
  } catch (e) {  }
  try { localStorage.setItem(key, JSON.stringify(val)); } catch (e) {  }
}

const markup = createMarkup({ stage, state, storeGet, storeSet, toast });

async function openBytes(bytes, name, key) {
  closeDoc();

  state.bytes = bytes;
  state.name = name || "文档.pdf";
  state.key = key || ("local:" + state.name);

  state.annotKey = "annot:" + docKeyOf(bytes, key);
  document.title = state.name + " — PDF 查看器";

  try {
    state.pdf = await pdfjs.getDocument({
      data: bytes.slice ? bytes.slice(0) : bytes,

      isEvalSupported: false,
    }).promise;
  } catch (err) {
    toast("打不开这个 PDF：" + (err?.message || err));
    return;
  }

  state.numPages = state.pdf.numPages;
  state.current = 1;
  $("pageCount").textContent = "/ " + state.numPages;
  $("pageNo").max = String(state.numPages);
  document.body.classList.add("has-doc");
  document.body.classList.toggle("with-side", !$("side").hidden);

  await buildPages();
  await applySaved();
  await markup.load(state.annotKey);

  const saved = await storeGet("view:" + state.key);
  if (saved?.page > 1) goToPage(saved.page, false);
  renderVisible();
  drawThumbs();
  if (!$("outline").hidden) drawOutline();
  $("hits").textContent = "";
}

function closeDoc() {
  markup.reset();
  for (const rec of state.pages) invalidateRender(rec);
  state.pdf?.destroy?.();
  state.pdf = null;
  state.pages = [];
  pagesEl.textContent = "";
  $("outline").textContent = "";
  $("thumbs").textContent = "";
  state.hits = [];
  state.hitIndex = -1;
  state.term = "";
}

async function buildPages() {
  markup.invalidate();

  for (const rec of state.pages) invalidateRender(rec);
  const first = await state.pdf.getPage(1);
  const base = first.getViewport({ scale: 1, rotation: state.rotation });
  const size = fitScale(base);

  state.pages = [];
  const frag = document.createDocumentFragment();
  for (let n = 1; n <= state.numPages; n++) {
    const el = document.createElement("div");
    el.className = "page";
    el.dataset.page = String(n);
    el.style.width = Math.round(base.width * size) + "px";
    el.style.height = Math.round(base.height * size) + "px";
    el.style.setProperty("--scale-factor", String(size));
    const canvas = document.createElement("canvas");
    el.appendChild(canvas);
    const textLayer = document.createElement("div");
    textLayer.className = "textLayer";
    el.appendChild(textLayer);
    const annLayer = document.createElement("div");
    annLayer.className = "annotationLayer";
    el.appendChild(annLayer);
    frag.appendChild(el);
    state.pages.push({
      el, canvas, textLayer, annLayer,
      rendered: false, rendering: false, w: base.width, h: base.height,
      textCache: null,
    });
  }
  pagesEl.appendChild(frag);
  state.scale = size;
  updateZoomLabel();
}

function fitScale(baseViewport) {
  const pad = 32;
  const availW = Math.max(200, stage.clientWidth - pad);
  const availH = Math.max(200, stage.clientHeight - pad);
  if (state.fit === "page") {
    return Math.min(availW / baseViewport.width, availH / baseViewport.height);
  }
  if (state.fit === "width") return availW / baseViewport.width;
  return state.scale || 1;
}

function invalidateRender(rec) {
  rec.gen = (rec.gen || 0) + 1;
  if (rec.task) {
    try { rec.task.cancel(); } catch (e) {  }
    rec.task = null;
  }
  rec.rendering = false;
}

async function renderPage(n) {
  const rec = state.pages[n - 1];
  if (!rec || rec.rendered || rec.rendering) return;
  rec.rendering = true;
  const gen = rec.gen = (rec.gen || 0) + 1;
  try {
    const page = await state.pdf.getPage(n);
    if (rec.gen !== gen) return;

    const dpr = Math.min(globalThis.devicePixelRatio || 1, 3);
    const vpCss = page.getViewport({ scale: state.scale, rotation: state.rotation });
    const vpDev = page.getViewport({ scale: state.scale * dpr, rotation: state.rotation });

    const c = rec.canvas;
    c.width = Math.floor(vpDev.width);
    c.height = Math.floor(vpDev.height);
    c.style.width = Math.round(vpCss.width) + "px";
    c.style.height = Math.round(vpCss.height) + "px";
    rec.el.style.width = Math.round(vpCss.width) + "px";
    rec.el.style.height = Math.round(vpCss.height) + "px";

    const ctx = c.getContext("2d", { alpha: false });
    ctx.save();
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, c.width, c.height);
    ctx.restore();

    const task = page.render({ canvasContext: ctx, viewport: vpDev });
    rec.task = task;
    await task.promise;
    if (rec.gen !== gen) return;

    try {

      const text = patchTextStyles(await page.getTextContent());
      rec.textCache = text;
      rec.textContent = text;
      if (rec.gen !== gen) return;
      rec.textLayer.textContent = "";
      rec.textLayer.style.width = Math.round(vpCss.width) + "px";
      rec.textLayer.style.height = Math.round(vpCss.height) + "px";
      rec.textLayer.style.setProperty("--scale-factor", String(state.scale));
      rec.el.style.setProperty("--scale-factor", String(state.scale));
      const tl = new pdfjs.TextLayer({
        textContentSource: text,
        container: rec.textLayer,
        viewport: vpCss,
      });
      await tl.render();
      if (rec.gen !== gen) return;
      if (state.term) highlightText(rec.textLayer, state.term);
    } catch (e) {

      console.warn("文本层渲染失败", e);
    }

    if (rec.gen === gen) {
      try { markup.paintPage(rec); } catch (e) { console.warn("标注层渲染失败", e); }
    }

    try {
      const anns = await page.getAnnotations({ intent: "display" });
      if (rec.gen !== gen) return;
      rec.annLayer.textContent = "";
      rec.annLayer.style.width = Math.round(vpCss.width) + "px";
      rec.annLayer.style.height = Math.round(vpCss.height) + "px";
      if (anns.length) {
        const layer = new pdfjs.AnnotationLayer({
          div: rec.annLayer, page, viewport: vpCss,
        });

        await layer.render({ annotations: anns, renderForms: false, linkService });
      }
    } catch (e) {
      console.warn("注释层渲染失败，退回只画链接", e);
      drawLinksFallback(rec, page, vpCss);
    }

    if (rec.gen !== gen) return;
    rec.rendered = true;
    rec.el.querySelector(".busy")?.remove();
    if (n === 1) document.documentElement.dataset.ready = "1";
  } catch (e) {
    if (e?.name !== "RenderingCancelledException") {
      console.warn("第 " + n + " 页渲染失败", e);
    }
  } finally {

    if (rec.gen === gen) {
      rec.rendering = false;
      rec.task = null;
    }
  }
}

async function drawLinksFallback(rec, page, vpCss) {
  try {
    const anns = await page.getAnnotations();
    for (const a of anns) {
      if (a.subtype !== "Link" || !a.url) continue;
      const r = pdfjs.Util.normalizeRect(
        vpCss.convertToViewportRectangle(a.rect));
      const link = document.createElement("a");
      link.href = a.url;
      link.target = "_blank";
      link.rel = "noreferrer";
      link.style.cssText = `position:absolute;left:${Math.min(r[0], r[2])}px;` +
        `top:${Math.min(r[1], r[3])}px;width:${Math.abs(r[2] - r[0])}px;` +
        `height:${Math.abs(r[3] - r[1])}px;`;
      rec.annLayer.appendChild(link);
    }
  } catch (e) {  }
}

function renderVisible() {
  const top = stage.scrollTop, bottom = top + stage.clientHeight;
  for (let n = 1; n <= state.numPages; n++) {
    const el = state.pages[n - 1].el;
    const t = el.offsetTop, b = t + el.offsetHeight;

    if (b > top - stage.clientHeight && t < bottom + stage.clientHeight) {
      renderPage(n);
    }
  }
}

const onScroll = debounce(() => {
  renderVisible();
  trackCurrent();
  scheduleSave();
}, 60);

function trackCurrent() {
  const y = stage.scrollTop + 4;
  let cur = 1;
  for (let n = 1; n <= state.numPages; n++) {
    if (state.pages[n - 1].el.offsetTop <= y) cur = n; else break;
  }
  if (cur !== state.current) {
    state.current = cur;
    if (document.activeElement !== $("pageNo")) $("pageNo").value = String(cur);
  }
}

const scheduleSave = debounce(() => {
  if (!state.pdf) return;
  storeSet("view:" + state.key, { page: state.current, scale: state.scale });
}, 800);

async function setScale(next, { keepFit = false } = {}) {
  if (!state.pdf) return;
  markup.invalidate();
  state.scale = Math.min(8, Math.max(0.1, next));
  if (!keepFit) state.fit = "";
  for (const rec of state.pages) {

    invalidateRender(rec);
    rec.el.style.width = Math.round(rec.w * state.scale) + "px";
    rec.el.style.height = Math.round(rec.h * state.scale) + "px";
    rec.el.style.setProperty("--scale-factor", String(state.scale));
    rec.rendered = false;
  }
  updateZoomLabel();
  renderVisible();
  scheduleSave();
}

function applyFit(mode) {
  state.fit = mode;
  $("fitWidth").classList.toggle("on", mode === "width");
  $("fitPage").classList.toggle("on", mode === "page");
  if (!state.pdf) return;
  const first = state.pages[0];
  const base = { width: first.w, height: first.h };
  setScale(fitScale(base), { keepFit: true });
}

function updateZoomLabel() {
  $("zoomLabel").textContent = Math.round(state.scale * 100) + "%";
}

function zoomAt(factor, clientY) {
  if (!state.pdf) return;
  const old = state.scale;
  const next = Math.min(8, Math.max(0.1, old * factor));
  if (Math.abs(next - old) < 1e-4) return;

  const y = clientY ?? stage.clientHeight / 2;
  const anchorY = stage.scrollTop + y;
  const frac = anchorY / Math.max(1, stage.scrollHeight);

  state.fit = "";
  setScale(next);
  stage.scrollTop = frac * stage.scrollHeight - y;
}

function goToPage(n, smooth = true) {
  if (!state.pdf) return;
  n = Math.min(state.numPages, Math.max(1, n | 0));
  const el = state.pages[n - 1]?.el;
  if (!el) return;
  state.current = n;
  $("pageNo").value = String(n);
  stage.scrollTo({ top: el.offsetTop - 8, behavior: smooth ? "smooth" : "auto" });
  renderVisible();
  scheduleSave();
  markThumb(n);
}

async function search(term) {
  state.term = term;
  state.hits = [];
  state.hitIndex = -1;
  $("hits").textContent = "";
  if (!state.pdf || !term) {
    for (const rec of state.pages) {
      if (rec.rendered) {
        rec.textLayer.querySelectorAll(".highlight")
          .forEach((s) => s.classList.remove("highlight"));
      }
    }
    return;
  }
  const q = term.toLowerCase();
  for (let n = 1; n <= state.numPages; n++) {
    const rec = state.pages[n - 1];
    let text = rec.textCache;
    if (!text) {
      try { text = await state.pdf.getPage(n).then((p) => p.getTextContent()); }
      catch (e) { continue; }
      rec.textCache = text;
    }
    let count = 0;
    for (const it of text.items) {
      if (!it.str) continue;
      let i = it.str.toLowerCase().indexOf(q);
      while (i >= 0) { count++; i = it.str.toLowerCase().indexOf(q, i + q.length); }
    }
    if (count) state.hits.push({ page: n, count });
    if (rec.rendered) highlightText(rec.textLayer, term);
  }
  const total = state.hits.reduce((a, h) => a + h.count, 0);
  $("hits").textContent = total ? `${total} 处 / ${state.hits.length} 页` : "无匹配";
  if (state.hits.length) nextHit(1);
}

function highlightText(layer, term) {
  const q = term.toLowerCase();
  for (const span of layer.querySelectorAll("span")) {
    const s = span.textContent.toLowerCase();
    span.classList.toggle("highlight", !!q && s.includes(q));
  }
}

function nextHit(dir = 1) {
  if (!state.hits.length) return;
  state.hitIndex = (state.hitIndex + dir + state.hits.length) % state.hits.length;
  const h = state.hits[state.hitIndex];
  goToPage(h.page);
  $("hits").textContent =
    `${state.hitIndex + 1}/${state.hits.length} 页 · 共 ` +
    `${state.hits.reduce((a, x) => a + x.count, 0)} 处`;
}

const thumbState = new Map();

async function drawThumbs() {
  const box = $("thumbs");
  box.textContent = "";
  thumbState.clear();
  for (let n = 1; n <= state.numPages; n++) {
    const b = document.createElement("button");
    b.className = "thumb" + (n === state.current ? " on" : "");
    b.dataset.page = String(n);
    b.style.width = "150px";
    const cv = document.createElement("canvas");
    b.appendChild(cv);
    const no = document.createElement("span");
    no.className = "no";
    no.textContent = String(n);
    b.appendChild(no);
    b.addEventListener("click", () => goToPage(n));
    box.appendChild(b);
    thumbState.set(n, { btn: b, canvas: cv, done: false, busy: false });
  }
  markThumb(state.current);

  const io = new IntersectionObserver((ents) => {
    for (const e of ents) {
      if (!e.isIntersecting) continue;
      const n = Number(e.target.dataset.page);
      drawOneThumb(n);
      io.unobserve(e.target);
    }
  }, { root: box, rootMargin: "200px" });
  for (const { btn } of thumbState.values()) io.observe(btn);
}

async function drawOneThumb(n) {
  const rec = thumbState.get(n);
  if (!rec || rec.done || rec.busy) return;
  rec.busy = true;
  try {
    const page = await state.pdf.getPage(n);
    const vp1 = page.getViewport({ scale: 1, rotation: state.rotation });
    const w = 150, s = w / vp1.width;
    const vp = page.getViewport({ scale: s, rotation: state.rotation });
    const dpr = Math.min(globalThis.devicePixelRatio || 1, 2);
    rec.canvas.width = Math.floor(vp.width * dpr);
    rec.canvas.height = Math.floor(vp.height * dpr);
    rec.canvas.style.height = Math.round(vp.height) + "px";
    const ctx = rec.canvas.getContext("2d", { alpha: false });
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, rec.canvas.width, rec.canvas.height);
    await page.render({
      canvasContext: ctx,
      viewport: page.getViewport({ scale: s * dpr, rotation: state.rotation }),
    }).promise;
    rec.done = true;
  } catch (e) {  } finally {
    rec.busy = false;
  }
}

function markThumb(n) {
  for (const [k, v] of thumbState) v.btn.classList.toggle("on", k === n);
  const on = document.querySelector(".thumb.on");
  if (on) on.scrollIntoView({ block: "nearest" });
}

async function drawOutline() {
  const box = $("outline");
  box.textContent = "";
  if (!state.pdf) return;
  let items = [];
  try { items = await state.pdf.getOutline() || []; } catch (e) { items = []; }
  if (!items.length) {
    box.innerHTML = '<p class="empty">这份 PDF 没有书签目录</p>';
    return;
  }

  const build = (list) => {
    const ol = document.createElement("ol");
    for (const it of list) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.textContent = it.title || "(无标题)";
      a.addEventListener("click", () => gotoDest(it.dest));
      li.appendChild(a);
      if (it.items?.length) li.appendChild(build(it.items));
      ol.appendChild(li);
    }
    return ol;
  };
  box.appendChild(build(items));
}

async function gotoDest(dest) {
  try {
    let d = dest;
    if (typeof d === "string") d = await state.pdf.getDestination(d);
    if (!Array.isArray(d) || !d.length) return;
    const idx = typeof d[0] === "number" ? d[0] : await state.pdf.getPageIndex(d[0]);
    goToPage(idx + 1);
  } catch (e) {  }
}

function bind() {
  $("openBtn").addEventListener("click", () => $("filePicker").click());
  $("filePicker").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    openBytes(await f.arrayBuffer(), f.name);
    e.target.value = "";
  });

  $("prev").addEventListener("click", () => goToPage(state.current - 1));
  $("next").addEventListener("click", () => goToPage(state.current + 1));
  $("pageNo").addEventListener("change", (e) => goToPage(Number(e.target.value)));

  $("zoomIn").addEventListener("click", () => zoomAt(1.15));
  $("zoomOut").addEventListener("click", () => zoomAt(1 / 1.15));
  $("zoomLabel").addEventListener("click", () => setScale(1));
  $("fitWidth").addEventListener("click", () => applyFit("width"));
  $("fitPage").addEventListener("click", () => applyFit("page"));

  $("rotate").addEventListener("click", async () => {
    if (!state.pdf) return;
    state.rotation = (state.rotation + 90) % 360;

    const scale = state.scale, fit = state.fit;
    await buildPages();
    state.scale = scale;
    state.fit = fit;
    await setScale(fit ? fitScale({ width: state.pages[0].w, height: state.pages[0].h })
                       : scale, { keepFit: !!fit });
    drawThumbs();
  });

  const doSearch = debounce((v) => search(v.trim()), 260);
  $("search").addEventListener("input", (e) => doSearch(e.target.value));
  $("search").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); nextHit(e.shiftKey ? -1 : 1); }
    if (e.key === "Escape") { $("search").value = ""; search(""); $("search").blur(); }
  });

  $("toggleSide").addEventListener("click", () => {
    const side = $("side");
    side.hidden = !side.hidden;
    $("toggleSide").classList.toggle("on", !side.hidden);
    document.body.classList.toggle("with-side", !side.hidden);
    if (!side.hidden) {
      drawThumbs();
      drawOutline();
    }
    renderVisible();
  });

  for (const b of document.querySelectorAll(".tabs button")) {
    b.addEventListener("click", () => {
      for (const o of document.querySelectorAll(".tabs button")) {
        o.classList.toggle("on", o === b);
      }
      $("thumbs").hidden = b.dataset.tab !== "thumbs";
      $("outline").hidden = b.dataset.tab !== "outline";
      if (b.dataset.tab === "outline") drawOutline();
    });
  }

  $("invert").addEventListener("click", () => {
    const on = !document.body.classList.contains("invert");
    document.body.classList.toggle("invert", on);
    $("invert").classList.toggle("on", on);
    storeSet("invert", on);
  });

  $("print").addEventListener("click", () => {
    if (!state.pdf) return;

    Promise.all(state.pages.slice(0, 40).map((_, i) => renderPage(i + 1)))
      .finally(() => window.print());
  });

  $("download").addEventListener("click", () => {
    if (!state.bytes) return;
    const blob = new Blob([state.bytes], { type: "application/pdf" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = state.name || "document.pdf";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  });

  document.addEventListener("dragover", (e) => { e.preventDefault(); });
  document.addEventListener("drop", async (e) => {
    e.preventDefault();
    const f = e.dataTransfer?.files?.[0];
    if (f) openBytes(await f.arrayBuffer(), f.name);
  });

  document.addEventListener("keydown", (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") {
      e.preventDefault(); $("search").focus(); $("search").select(); return;
    }
    if (typing) return;
    switch (e.key) {
      case "ArrowLeft": case "PageUp": goToPage(state.current - 1); e.preventDefault(); break;
      case "ArrowRight": case "PageDown": case " ": goToPage(state.current + 1); e.preventDefault(); break;
      case "Home": goToPage(1); e.preventDefault(); break;
      case "End": goToPage(state.numPages); e.preventDefault(); break;
      case "+": case "=": zoomAt(1.15); break;
      case "-": zoomAt(1 / 1.15); break;
      case "0": setScale(1); break;
      case "Escape": if (!$("side").hidden) $("toggleSide").click(); break;
    }
  });

  stage.addEventListener("wheel", (e) => {
    if (!(e.ctrlKey || e.metaKey)) return;
    e.preventDefault();
    const factor = Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0022));
    zoomAt(factor, e.clientY - stage.getBoundingClientRect().top);
  }, { passive: false });

  stage.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", debounce(() => {
    if (state.fit) applyFit(state.fit);
    renderVisible();
  }, 180));
}

async function applySaved() {
  const inv = await storeGet("invert");
  if (inv) {
    document.body.classList.add("invert");
    $("invert").classList.add("on");
  }
}

async function main() {
  bind();
  installAnnotationUX(pagesEl);
  markup.install();
  applyFit("width");

  const q = new URLSearchParams(location.search);

  if (q.get("from") === "idb") {
    const key = q.get("key");
    try {
      const rec = key ? await takeHandoff(key) : null;
      if (!rec) {
        toast("交接的文件已失效，请在浮窗里重新打开一次", 5000);
        return;
      }
      await openBytes(rec.bytes, rec.name, "local:" + rec.name);
      return;
    } catch (e) {
      toast("读取交接文件失败：" + (e?.message || e), 5000);
      return;
    }
  }

  const fm = location.search.match(/[?&]file=([\s\S]*)$/);
  if (fm) {
    let url = fm[1];
    try { url = decodeURIComponent(url); } catch (e) {  }
    try {
      const res = await fetch(url, { credentials: "include" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const buf = await res.arrayBuffer();
      const name = decodeURIComponent(url.split(/[/?#]/).pop() || "document.pdf");
      await openBytes(buf, name, url);
      return;
    } catch (e) {
      toast("取不到这个 PDF（" + e.message + "）。可能是登录态或跨域限制，可以下载后用「打开文件」。", 6000);
      return;
    }
  }

  const data = q.get("data");
  if (data) {
    try {

      const b64 = data.replace(/ /g, "+");
      const bin = atob(b64);
      const buf = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
      await openBytes(buf.buffer, "selftest.pdf", "selftest");
    } catch (e) { toast("data 参数解析失败：" + e.message); }
  }
}

main();

globalThis.__pdfviewer = {
  state,
  openBytes,
  setScale,
  goToPage,
  search,
  renderPage,
  markup,
};
