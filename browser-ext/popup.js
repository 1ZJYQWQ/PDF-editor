import * as pdfjs from "./lib/pdf.min.mjs";
import { putHandoff } from "./store.js";
import { installAnnotationUX, createLinkService } from "./annot.js";
import { patchTextStyles } from "./textfont.js";

pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "./lib/pdf.worker.min.mjs", import.meta.url).href;

const $ = (id) => document.getElementById(id);
const stage = $("stage"), pagesEl = $("pages");

const state = {
  pdf: null,
  bytes: null,
  name: "",
  numPages: 0,
  current: 1,
  scale: 1,
  fit: "width",
  pages: [],
};

async function goDest(dest) {
  try {
    let d = dest;
    if (typeof d === "string") d = await state.pdf.getDestination(d);
    if (!Array.isArray(d) || !d.length) return;
    const idx = typeof d[0] === "number" ? d[0] : await state.pdf.getPageIndex(d[0]);
    goToPage(idx + 1);
  } catch (e) {  }
}

function namedAction(name) {
  switch (String(name || "").toLowerCase()) {
    case "nextpage": goToPage(state.current + 1); break;
    case "prevpage": goToPage(state.current - 1); break;
    case "firstpage": goToPage(1); break;
    case "lastpage": goToPage(state.numPages); break;
  }
}

const linkService = createLinkService({ goDest, namedAction });

function toast(msg, ms = 3000) {
  const t = $("toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, ms);
}

function progress(pct) {
  const p = $("progress");
  if (pct == null) { p.hidden = true; p.style.width = "0"; return; }
  p.hidden = false;
  p.style.width = Math.max(2, Math.min(100, pct)) + "%";
}

function debounce(fn, ms) {
  let t = 0;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

function humanSize(n) {
  if (n > 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " MB";
  return Math.max(1, Math.round(n / 1024)) + " KB";
}

async function openFile(file) {
  if (!file) return;
  if (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") {
    toast("这个不是 PDF 文件");
    return;
  }
  progress(15);
  try {
    const buf = await file.arrayBuffer();
    await openBytes(buf, file.name);
  } catch (e) {
    progress(null);
    toast("读不了这个文件：" + (e?.message || e));
  }
}

async function openBytes(bytes, name) {
  closeDoc();
  state.bytes = bytes;
  state.name = name || "文档.pdf";
  $("name").textContent = state.name;
  $("name").title = state.name + " · " + sizeText(bytes);
  $("name").classList.add("has-file");
  document.title = state.name + " — PDF 查看器";
  progress(45);

  try {

    state.pdf = await pdfjs.getDocument({
      data: bytes.slice ? bytes.slice(0) : bytes,
      isEvalSupported: false,
    }).promise;
  } catch (err) {
    progress(null);
    toast("打不开这个 PDF：" + (err?.message || err));
    return;
  }

  state.numPages = state.pdf.numPages;
  state.current = 1;
  $("pageCount").textContent = "/ " + state.numPages;
  $("pageNo").max = String(state.numPages);
  $("pageNo").value = "1";
  document.body.classList.add("has-doc");
  $("expand").disabled = false;
  setControls(true);
  progress(75);

  await buildPages();
  renderVisible();
  progress(null);
}

function sizeText(bytes) {
  const n = bytes?.byteLength ?? bytes?.length ?? 0;
  return humanSize(n);
}

function closeDoc() {
  for (const rec of state.pages) invalidateRender(rec);
  state.pdf?.destroy?.();
  state.pdf = null;
  state.pages = [];
  pagesEl.textContent = "";
  document.body.classList.remove("has-doc");
  $("expand").disabled = true;
  setControls(false);
  $("name").textContent = "没有打开文件";
  $("name").title = "";
  $("name").classList.remove("has-file");
  $("pageCount").textContent = "";
  $("pageNo").value = "1";
  document.documentElement.removeAttribute("data-ready");
}

function setControls(on) {
  for (const id of ["prev", "next", "zoomIn", "zoomOut", "zoomLabel", "fit", "pageNo"]) {
    $(id).disabled = !on;
  }
}

function fitWidth(natural) {
  const pad = 20;
  const avail = Math.max(120, stage.clientWidth - pad);
  return avail / natural;
}

async function buildPages() {
  for (const rec of state.pages) invalidateRender(rec);
  const first = await state.pdf.getPage(1);
  const base = first.getViewport({ scale: 1 });
  const scale = fitWidth(base.width);
  state.fit = "width";

  state.pages = [];
  const frag = document.createDocumentFragment();
  for (let n = 1; n <= state.numPages; n++) {
    const el = document.createElement("div");
    el.className = "page";
    el.dataset.page = String(n);
    el.style.width = Math.round(base.width * scale) + "px";
    el.style.height = Math.round(base.height * scale) + "px";
    const canvas = document.createElement("canvas");
    el.appendChild(canvas);
    const sk = document.createElement("div");
    sk.className = "skeleton";
    sk.textContent = String(n);
    el.appendChild(sk);
    const textLayer = document.createElement("div");
    textLayer.className = "textLayer";
    el.appendChild(textLayer);
    const annLayer = document.createElement("div");
    annLayer.className = "annotationLayer";
    el.appendChild(annLayer);
    frag.appendChild(el);
    state.pages.push({
      el, canvas, textLayer, annLayer, w: base.width, h: base.height,
      rendered: false, rendering: false,
    });
  }
  pagesEl.appendChild(frag);
  state.scale = scale;
  updateZoom();
}

function applyScale(next) {
  state.scale = Math.min(5, Math.max(0.15, next));
  for (const rec of state.pages) {

    invalidateRender(rec);
    rec.el.style.width = Math.round(rec.w * state.scale) + "px";
    rec.el.style.height = Math.round(rec.h * state.scale) + "px";
    rec.rendered = false;
  }
  updateZoom();
  renderVisible();
}

function invalidateRender(rec) {
  rec.gen = (rec.gen || 0) + 1;
  if (rec.task) {
    try { rec.task.cancel(); } catch (e) {  }
    rec.task = null;
  }
  rec.rendering = false;
}

function updateZoom() {
  $("zoomLabel").textContent = Math.round(state.scale * 100) + "%";
  $("fit").classList.toggle("on", state.fit === "width");
}

async function renderPage(n) {
  const rec = state.pages[n - 1];
  if (!rec || rec.rendered || rec.rendering) return;
  rec.rendering = true;
  const gen = rec.gen = (rec.gen || 0) + 1;
  try {
    const page = await state.pdf.getPage(n);
    if (rec.gen !== gen) return;

    const dpr = Math.min(globalThis.devicePixelRatio || 1, 2);
    const vp = page.getViewport({ scale: state.scale });
    const vpDev = page.getViewport({ scale: state.scale * dpr });

    const c = rec.canvas;
    c.width = Math.floor(vpDev.width);
    c.height = Math.floor(vpDev.height);
    c.style.width = Math.round(vp.width) + "px";
    c.style.height = Math.round(vp.height) + "px";
    rec.el.style.width = Math.round(vp.width) + "px";
    rec.el.style.height = Math.round(vp.height) + "px";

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
      if (rec.gen !== gen) return;
      rec.textLayer.textContent = "";
      rec.textLayer.style.width = Math.round(vp.width) + "px";
      rec.textLayer.style.height = Math.round(vp.height) + "px";
      rec.textLayer.style.setProperty("--scale-factor", String(state.scale));
      const tl = new pdfjs.TextLayer({
        textContentSource: text,
        container: rec.textLayer,
        viewport: vp,
      });
      await tl.render();
      if (rec.gen !== gen) return;
    } catch (e) {
      console.warn("文本层渲染失败", e);
    }

    try {
      const anns = await page.getAnnotations({ intent: "display" });
      if (rec.gen !== gen) return;
      rec.annLayer.textContent = "";
      rec.annLayer.style.width = Math.round(vp.width) + "px";
      rec.annLayer.style.height = Math.round(vp.height) + "px";
      if (anns.length) {
        const layer = new pdfjs.AnnotationLayer({
          div: rec.annLayer, page, viewport: vp,
        });
        await layer.render({ annotations: anns, renderForms: false, linkService });
      }
    } catch (e) {
      console.warn("注释层渲染失败", e);
    }

    if (rec.gen !== gen) return;
    rec.el.querySelector(".skeleton")?.remove();
    rec.rendered = true;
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

function renderVisible() {
  if (!state.pdf) return;
  const top = stage.scrollTop, bottom = top + stage.clientHeight;
  for (let n = 1; n <= state.numPages; n++) {
    const el = state.pages[n - 1].el;
    const t = el.offsetTop, b = t + el.offsetHeight;
    if (b > top - stage.clientHeight * 0.6 && t < bottom + stage.clientHeight * 0.6) {
      renderPage(n);
    }
  }
}

const onScroll = debounce(() => {
  renderVisible();
  trackCurrent();
}, 50);

function trackCurrent() {
  const y = stage.scrollTop + 6;
  let cur = 1;
  for (let n = 1; n <= state.numPages; n++) {
    if (state.pages[n - 1].el.offsetTop <= y) cur = n; else break;
  }
  if (cur !== state.current) {
    state.current = cur;
    if (document.activeElement !== $("pageNo")) $("pageNo").value = String(cur);
  }
}

function goToPage(n, smooth = true) {
  if (!state.pdf) return;
  n = Math.min(state.numPages, Math.max(1, n | 0));
  const el = state.pages[n - 1]?.el;
  if (!el) return;
  state.current = n;
  $("pageNo").value = String(n);
  stage.scrollTo({ top: el.offsetTop - 12, behavior: smooth ? "smooth" : "auto" });
  renderVisible();
}

function zoomAt(factor, clientY) {
  if (!state.pdf) return;
  const old = state.scale;
  const next = Math.min(5, Math.max(0.15, old * factor));
  if (Math.abs(next - old) < 1e-4) return;

  const anchorY = stage.scrollTop + (clientY ?? stage.clientHeight / 2);
  const frac = anchorY / Math.max(1, stage.scrollHeight);

  state.fit = "";
  applyScale(next);
  stage.scrollTop = frac * stage.scrollHeight - (clientY ?? stage.clientHeight / 2);
}

function fitAgain() {
  if (!state.pdf) return;
  state.fit = "width";
  applyScale(fitWidth(state.pages[0].w));
}

async function expandToTab() {
  if (!state.pdf || !state.bytes) return;
  const api = globalThis.chrome;
  if (!api?.tabs?.create) {
    toast("这个环境没有扩展 API，打不开标签页");
    return;
  }
  try {
    progress(30);
    const key = await putHandoff(state.bytes, state.name);
    await api.tabs.create({
      url: api.runtime.getURL("viewer.html?from=idb&key=" + encodeURIComponent(key)),
    });
    progress(null);
    window.close();
  } catch (e) {
    progress(null);
    toast("交接失败：" + (e?.message || e));
  }
}

function bind() {
  $("open").addEventListener("click", () => $("picker").click());
  $("pick").addEventListener("click", () => $("picker").click());
  $("picker").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (f) await openFile(f);
  });

  $("prev").addEventListener("click", () => goToPage(state.current - 1));
  $("next").addEventListener("click", () => goToPage(state.current + 1));
  $("pageNo").addEventListener("change", (e) => goToPage(Number(e.target.value)));

  $("zoomIn").addEventListener("click", () => zoomAt(1.15));
  $("zoomOut").addEventListener("click", () => zoomAt(1 / 1.15));
  $("zoomLabel").addEventListener("click", () => { state.fit = ""; applyScale(1); });
  $("fit").addEventListener("click", fitAgain);

  $("expand").addEventListener("click", expandToTab);

  stage.addEventListener("scroll", onScroll, { passive: true });

  stage.addEventListener("wheel", (e) => {
    if (!(e.ctrlKey || e.metaKey)) return;
    e.preventDefault();

    const factor = Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0022));
    zoomAt(factor, e.clientY - stage.getBoundingClientRect().top);
  }, { passive: false });

  let dragDepth = 0;
  document.addEventListener("dragenter", (e) => {
    e.preventDefault();
    dragDepth++;
    document.body.classList.add("dragging");
  });
  document.addEventListener("dragover", (e) => { e.preventDefault(); });
  document.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) document.body.classList.remove("dragging");
  });
  document.addEventListener("drop", async (e) => {
    e.preventDefault();
    dragDepth = 0;
    document.body.classList.remove("dragging");
    const f = e.dataTransfer?.files?.[0];
    if (f) await openFile(f);
  });

  document.addEventListener("keydown", (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName);
    if (typing) return;
    switch (e.key) {
      case "ArrowLeft": case "PageUp": goToPage(state.current - 1); e.preventDefault(); break;
      case "ArrowRight": case "PageDown": case " ": goToPage(state.current + 1); e.preventDefault(); break;
      case "Home": goToPage(1); e.preventDefault(); break;
      case "End": goToPage(state.numPages); e.preventDefault(); break;
      case "+": case "=": zoomAt(1.15); e.preventDefault(); break;
      case "-": zoomAt(1 / 1.15); e.preventDefault(); break;
      case "0": state.fit = ""; applyScale(1); e.preventDefault(); break;
    }
  });

  window.addEventListener("resize", debounce(() => {
    if (state.fit === "width") fitAgain(); else renderVisible();
  }, 160));
}

bind();
installAnnotationUX(pagesEl);
setControls(false);

globalThis.__pdfpopup = { state, openBytes, applyScale, goToPage, renderPage };
