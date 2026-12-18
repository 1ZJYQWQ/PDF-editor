import { t, initI18n, currentLang, nextLang, setLang, LANG_SHORT } from '/static/i18n.js';
import {
  pdfjsLib, state, els, cacheEls, $, uid, escapeHtml, debounce,
  toast, showLoading, hideLoading, api,
  errText,
} from '/static/core.js';

import {
  annState, loadAnnotations, scheduleSave, doSave,
  selectionToAnchors, addAnnotation, updateAnnotation, removeAnnotation,
  repaintAnnotations, paintPageAnnotations, renderAnnotList, focusAnnotation,
  updateProgressMarkers, bindNavHelpers, loadPagePdfAnnots,
  annotationsToPdfItems,
} from '/static/annot.js';

import {
  editState, bindEditHelpers, bindEditUI, loadEdits, doSave as saveEdits,
  scheduleSave as scheduleEditSave,
  repaintEdits, paintPageEdits, setEditMode, setTool, currentColor,
  makeRectObject, makeLineObject, hitTest, removeObject, addObject,
  updateObject, pageSize, screenToNorm, refreshPagePanel, insertBlank,
  exportPdf, buildExportPayload, pdfToNorm, reflowParagraph, discardStage,
  undoEdit, redoEdit, copySelected, pasteObject, duplicateSelected,
  setStageUndoHandler, setStagePresent, redactCount, dropTableRow,
  insertTableRow, mergeTableCell, insertImageFile, currentPdfBytes, replaceCount,
  isSelected, setSelection, toggleSelection, clearSelection, selectedObjects,
  objectBox, alignDeltas, distributeDeltas, applyDeltas, getLastEditTick,
  commitEditHistory, pageOrder, movePageTo, downloadServerFile, normToScreen,
} from '/static/edit.js';
import { beginInlineEdit, closeInlineEdit, isInlineEditing }
  from '/static/textedit.js';

import {
  natState, ensurePageObjects, paintPageNative, hitTestNative,
  selectNative, clearNativeSelection, commitMove, previewMove,
  resetNative, opFor, hideBar,
} from '/static/natobj.js';

import { dragDeltaToPdf, movedPosition, resizedRect, resizedTextBox,
         movedLineEndpoint, wrapText, paginateText } from '/static/geom.js';

import { initBatchUI } from '/static/batch.js';

import { applySmartDarkCanvas } from '/static/darkmode.js';

import { paintFormLayer, resetFormState, setCreatedProvider,
         getSeenNames } from '/static/formlayer.js';

import { initFormCreate, onFieldMouseDown, isFieldPlacing,
         stopFieldPlacing, resetCreated, createdForPage, closeFieldCfg,
         selectField, clearFieldSelection, getSelectedField,
         deleteSelectedField, undoFormAction, getLastFormTick,
         restoreRemovedFields, onFieldSelectMouseDown
       } from '/static/formcreate.js';

import { initBoxAnnot, onViewerMouseDown, isBoxAnnotActive,
         deactivateBoxAnnot, closeBoxCfg } from '/static/boxannot.js';

import * as tabs from '/static/tabs.js';

import { bindWelcomeUpdate } from '/static/update.js';

import { isTypingTarget, topModal, topPopup, dblclickMode } from '/static/input.js';

import { placePop } from '/static/batch.js';

import { initSignUI } from '/static/sign.js';

import { initVerifyUI } from '/static/verify.js';

import { renderSwatches } from '/static/swatches.js';

import {
  setPayloadProvider, setWeldHandler, bindAutosaveUI, resetAutosaveUI,
  cancelFlush, refreshChip,
} from '/static/autosave.js';

const MAX_CANVAS_PIXELS = 16 * 1024 * 1024;
const BUFFER_PAGES = 1;
const LS_PREFIX = 'pdfviewer:';

let welcomeReady = false;

function pageSizeAt(page, scale) {
  const vp = page.getViewport({ scale, rotation: state.rotation });
  return { width: vp.width, height: vp.height };
}

async function computeScale(mode) {
  if (!state.pdf) return 1;
  const page = await state.pdf.getPage(1);
  const base = page.getViewport({ scale: 1, rotation: state.rotation });

  const sideW = state.viewMode === 'double' ? els.viewer.clientWidth / 2 : els.viewer.clientWidth;
  const viewerW = sideW - 40;
  const viewerH = els.viewer.clientHeight - 40;

  if (mode === 'page') {
    return Math.min(viewerW / base.width, viewerH / base.height);
  }
  if (mode === 'width') {
    return viewerW / base.width;
  }
  if (mode === 'auto') {
    const fitPage = Math.min(viewerW / base.width, viewerH / base.height);
    if (fitPage >= 1) return 1;
    return Math.max(fitPage, viewerW / base.width > 1 ? 1 : viewerW / base.width);
  }
  return parseFloat(mode) || 1;
}

function posKey() {
  return LS_PREFIX + 'pos:' + (state.docId || state.fileName);
}

function savePosition() {
  if (!state.docId && !state.fileName) return;
  try {
    localStorage.setItem(posKey(), JSON.stringify({
      page: state.currentPage,
      scale: state.scale,
      scaleMode: state.scaleMode,
      rotation: state.rotation,
      viewMode: state.viewMode,
      t: Date.now(),
    }));
  } catch (e) {  }
}

function readPosition() {
  try {
    const raw = localStorage.getItem(posKey());
    return raw ? JSON.parse(raw) : null;
  } catch (e) { return null; }
}

function bookmarkKey() {
  return LS_PREFIX + 'bm:' + (state.docId || state.fileName);
}

const BM_SORT_KEY = LS_PREFIX + 'bmSort';

function loadBookmarks() {
  state.bookmarks = new Map();
  try {
    const raw = localStorage.getItem(bookmarkKey());
    const data = raw ? JSON.parse(raw) : null;
    if (Array.isArray(data)) {
      for (const p of data) {
        const n = Number(p);
        if (n > 0) state.bookmarks.set(n, '');
      }
    } else if (data && Array.isArray(data.items)) {
      for (const it of data.items) {
        if (!Array.isArray(it)) continue;
        const n = Number(it[0]);
        if (n > 0) state.bookmarks.set(n, String(it[1] == null ? '' : it[1]));
      }
    }
  } catch (e) { state.bookmarks = new Map(); }
  try {
    const s = localStorage.getItem(BM_SORT_KEY);
    if (s === 'page' || s === 'added') state.bmSort = s;
  } catch (e) {  }
}

function saveBookmarks() {
  try {
    localStorage.setItem(bookmarkKey(), JSON.stringify({
      v: 2,
      items: [...state.bookmarks].map(([p, name]) => [p, name]),
    }));
  } catch (e) {  }
}

function saveBmSort() {
  try { localStorage.setItem(BM_SORT_KEY, state.bmSort); } catch (e) {  }
}

function bookmarkLabel(p) {
  return state.bookmarks.get(p) || t('第 {p} 页', { p });
}

function toggleBookmark() {
  if (!state.pdf) return;
  const p = state.currentPage;
  if (state.bookmarks.has(p)) { state.bookmarks.delete(p); toast(t('已取消书签')); }
  else { state.bookmarks.set(p, ''); toast(t('第 {p} 页已加书签', { p })); }
  saveBookmarks();
  updateProgressMarkers();
  updateBookmarkBtn();

  buildOutline();
}

function renameBookmark(p, name) {
  if (!state.bookmarks.has(p)) return;
  state.bookmarks.set(p, String(name || '').trim());
  saveBookmarks();
  buildOutline();
}

function removeBookmark(p) {
  if (!state.bookmarks.delete(p)) return;
  saveBookmarks();
  updateProgressMarkers();
  updateBookmarkBtn();
  buildOutline();
  toast(t('已取消书签'));
}

function clearBookmarks() {
  const n = state.bookmarks.size;
  if (!n) return;
  if (!confirm(t('删除全部 {n} 个书签？', { n }))) return;
  state.bookmarks.clear();
  saveBookmarks();
  updateProgressMarkers();
  updateBookmarkBtn();
  buildOutline();
  toast(t('已清空 {n} 个书签', { n }));
}

function updateBookmarkBtn() {
  if (els.btnBookmark) {
    els.btnBookmark.classList.toggle('on', state.bookmarks.has(state.currentPage));
  }
}

const SHORTCUT_GROUPS = [
  {
    title: '文件',
    items: [
      ['Ctrl + O', '打开文件'],
      ['Ctrl + S', '导出 PDF'],
      ['优化导出…', '压缩大图，画质有损'],
      ['Ctrl + P', '打印'],
    ],
  },
  {
    title: '翻页与搜索',
    items: [
      ['J / Page Down', '下一页'],
      ['K / Page Up', '上一页'],
      ['Home / End', '第一页 / 最后一页'],
      ['空格', '自动滚动'],
      ['Ctrl + F', '搜索'],
    ],
  },

  {
    title: '页面管理（缩略图）',
    items: [
      ['拖动缩略图', '调整页面顺序，导出时生效'],
      ['Ctrl + 点击', '加选 / 取消选一页'],
      ['Shift + 点击', '从上次点到当前，选一段'],
      ['选中后', '顶部出现「提取」按钮'],
      ['选中 1 页后', '可换成另一份文件的页'],
    ],
  },
  {
    title: '缩放与视图',
    items: [
      ['Ctrl + = / Ctrl + -', '放大 / 缩小'],
      ['Ctrl + 0', '自适应窗口'],
      ['W', '适合宽度'],
      ['2', '单页 / 双页'],
      ['R', '旋转页面'],
      ['D', '深色模式'],
      ['S', '侧栏'],
      ['H', '回到主页'],
    ],
  },
  {
    title: '标注与编辑',
    items: [
      ['E', '编辑模式'],
      ['B', '本页加书签'],
      ['Esc', '关闭浮层 / 退出模式'],
      ['Ctrl + Z / Ctrl + Shift + Z', '撤销 / 重做'],
      ['Ctrl + C / V / D', '复制 / 粘贴 / 原地复制'],
      ['?', '打开这个面板'],
    ],
  },

  {
    title: '标签页',
    items: [
      ['Ctrl + Tab / Ctrl + Shift + Tab', '下一个 / 上一个标签'],
      ['Ctrl + 1 ~ 9', '跳到第 N 个标签'],
      ['Ctrl + W', '关闭当前标签'],
    ],
  },
];

let scLastFocus = null;

function buildShortcuts() {
  const box = els.scBody;
  if (!box) return;
  box.innerHTML = '';
  for (const g of SHORTCUT_GROUPS) {
    const sec = document.createElement('section');
    sec.className = 'sc-group';

    const h = document.createElement('div');
    h.className = 'sc-group-title';
    h.textContent = t(g.title);
    sec.appendChild(h);

    const table = document.createElement('div');
    table.className = 'sc-table';
    for (const [keys, desc] of g.items) {
      const row = document.createElement('div');
      row.className = 'sc-row';

      const k = document.createElement('span');
      k.className = 'sc-keys';
      const parts = keys.split(' / ');
      parts.forEach((part, i) => {
        if (i > 0) k.append('/');
        const kbd = document.createElement('kbd');
        kbd.textContent = part;
        k.append(kbd);
      });

      const d = document.createElement('span');
      d.className = 'sc-desc';
      d.textContent = t(desc);

      row.append(k, d);
      table.appendChild(row);
    }
    sec.appendChild(table);
    box.appendChild(sec);
  }

  const foot = document.createElement('div');
  foot.className = 'sc-foot';
  const link = document.createElement('a');
  link.href = 'https://github.com/1ZJYQWQ/PDF-editor/wiki/Shortcuts';
  link.target = '_blank';
  link.rel = 'noopener';
  link.textContent = t('在线文档');
  foot.appendChild(link);
  box.appendChild(foot);
}

function openShortcuts() {
  if (!els.scModal) return;
  buildShortcuts();
  scLastFocus = document.activeElement;
  els.scModal.hidden = false;
  document.body.classList.add('sc-open');
  if (els.scClose) els.scClose.focus();
}

function closeShortcuts() {
  if (!els.scModal || els.scModal.hidden) return;
  els.scModal.hidden = true;
  document.body.classList.remove('sc-open');

  if (scLastFocus && typeof scLastFocus.focus === 'function') scLastFocus.focus();
  scLastFocus = null;
}

function bindShortcutsUI() {
  if (els.btnHelp) els.btnHelp.addEventListener('click', openShortcuts);
  if (els.scClose) els.scClose.addEventListener('click', closeShortcuts);
  if (els.scModal) {

    els.scModal.addEventListener('click', (e) => {
      if (e.target === els.scModal) closeShortcuts();
    });
  }
}

async function loadPdfFromPath(path, name, docId, noSource) {

  const dup = tabs.findByPath(path);
  if (dup) { hideLoading(); tabs.activate(dup.id); return; }
  showLoading(t('正在打开文档…'));
  try {

    if (!docId) {
      try {
        const info = await api('/api/pdfinfo?path=' + encodeURIComponent(path));
        if (info && info.docId) docId = info.docId;
      } catch (e) {  }
    }
    const url = '/api/file?path=' + encodeURIComponent(path);
    const task = pdfjsLib.getDocument({
      url,
      rangeChunkSize: 262144,
      disableAutoFetch: false,
      disableStream: false,
    });
    await openDocument(task, name, docId || null, path, noSource);
  } catch (err) {
    hideLoading();
    console.error(err);
    if (String(err).includes('password') || err?.name === 'PasswordException') {
      return handlePassword(path, name, docId, noSource);
    }
    toast(t('打开失败：') + (err?.message || err));
  }
}

function askPassword(errMsg) {
  return new Promise((resolve) => {
    if (!els.pwMask) {
      resolve(prompt(t('该 PDF 已加密，请输入密码：')));
      return;
    }
    const inp = els.pwInput;
    const err = els.pwErr;
    inp.value = '';
    err.hidden = !errMsg;
    err.textContent = errMsg || '';
    els.pwMask.hidden = false;
    setTimeout(() => inp.focus(), 30);

    const done = (val) => {
      els.pwMask.hidden = true;
      inp.onkeydown = null;
      inp.oninput = null;
      els.pwOk.onclick = null;
      els.pwCancel.onclick = null;
      els.pwMask.onclick = null;
      resolve(val);
    };
    inp.oninput = () => { if (!err.hidden) err.hidden = true; };
    els.pwOk.onclick = () => done(inp.value);
    els.pwCancel.onclick = () => done(null);
    els.pwMask.onclick = (e) => { if (e.target === els.pwMask) done(null); };
    inp.onkeydown = (e) => {

      e.stopPropagation();
      if (e.key === 'Enter') { e.preventDefault(); done(inp.value); }
      else if (e.key === 'Escape') { e.preventDefault(); done(null); }
    };
  });
}

async function handlePassword(path, name, docId, noSource) {
  let msg = '';
  for (let i = 0; i < 5; i++) {
    const pwd = await askPassword(msg);
    if (pwd === null) { hideLoading(); return; }
    if (!pwd) { msg = t('口令不能为空'); continue; }

    try {
      await api('/api/unlock', { method: 'POST', body: { path, password: pwd } });
    } catch (e) {
      msg = t('口令不正确，请重试');
      continue;
    }

    try {
      const task = pdfjsLib.getDocument({
        url: '/api/file?path=' + encodeURIComponent(path),
        password: pwd,
      });
      await openDocument(task, name, docId || null, path, noSource);
      return;
    } catch (err) {
      console.error(err);
      hideLoading();
      msg = t('口令不正确，请重试');
    }
  }
  hideLoading();
  toast(t('多次口令错误，已放弃打开'));
}

async function unlockWithPassword(path, pwd) {
  try {
    const r = await api('/api/unlock', { method: 'POST', body: { path, password: pwd } });
    return !!(r && r.ok);
  } catch (e) {
    return false;
  }
}

async function stageLocalPdf(buf) {
  try {
    const r = await fetch('/api/upload', {
      method: 'POST',
      headers: { 'Content-Type': 'application/pdf' },
      body: new Blob([buf], { type: 'application/pdf' }),
    });
    let j = null;
    try { j = await r.json(); } catch (e) {  }
    if (r.ok && j && j.path) return j.path;
    console.warn('落盘失败：', (j && (j.error || j.msg)) || r.status);
  } catch (e) {
    console.warn('落盘失败：', e);
  }
  return null;
}

function bindDocxImport() {
  if (!els.btnImportDocx || !els.docxPicker) return;
  els.btnImportDocx.addEventListener('click', () => {

    els.docxPicker.value = '';
    els.docxPicker.click();
  });
  els.docxPicker.addEventListener('change', () => {
    const f = els.docxPicker.files && els.docxPicker.files[0];
    els.docxPicker.value = '';
    if (f) importDocxFile(f);
  });
}

async function importDocxFile(file) {
  if (!/\.docx$/i.test(file.name)) {
    toast(t('请选择 .docx 文件'), 2200);
    return;
  }
  showLoading(t('正在把 Word 转成 PDF…'));
  try {
    const buf = await file.arrayBuffer();
    const r = await fetch('/api/import-docx', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        'X-Filename': encodeURIComponent(file.name),
      },
      body: buf,
    });
    let j = null;
    try { j = await r.json(); } catch (e) {  }
    if (!r.ok || !j || !j.ok || !j.path) {
      hideLoading();
      toast((j && (j.error || j.msg)) || t('Word 转 PDF 失败'), 3200);
      return;
    }
    hideLoading();
    const name = file.name.replace(/\.docx$/i, '');

    await loadPdfFromPath(j.path, name, null, true);
    let msg = t('已转换：{n} 页', { n: j.pages || '?' });
    if (j.missing) {
      msg += t('（{n} 个字符缺字体）', { n: String(j.missing).length });
    }
    toast(msg, 2600);
  } catch (e) {
    hideLoading();
    console.error(e);
    toast(t('Word 转 PDF 失败：') + (e && e.message ? e.message : e), 3200);
  }
}

async function loadPdfFromFile(file) {
  showLoading(t('正在读取本地文件…'));
  try {

    const id = await localDocId(file);
    const dup = tabs.findByDoc(id);
    if (dup) { hideLoading(); tabs.activate(dup.id); return; }
    const buf = await file.arrayBuffer();
    const path = await stageLocalPdf(buf);
    const title = file.name.replace(/\.pdf$/i, '');

    const backup = path ? null : buf.slice(0);

    let pwd;
    for (let i = 0; i < 5; i++) {
      try {

        const task = path
          ? pdfjsLib.getDocument({
              url: '/api/file?path=' + encodeURIComponent(path),
              password: pwd,
            })
          : pdfjsLib.getDocument({
              data: i === 0 ? buf : backup.slice(0),
              password: pwd,
            });

        await openDocument(task, title, id, path, true);
        return;
      } catch (err) {
        const needPw = String(err).includes('password')
          || err?.name === 'PasswordException';
        if (!needPw) throw err;
        const p = await askPassword(i ? t('口令不正确，请重试') : '');
        if (p === null) { hideLoading(); return; }

        if (path && p) {
          try {
            await api('/api/unlock', { method: 'POST', body: { path, password: p } });
          } catch (e) {  }
        }
        pwd = p;
      }
    }
    hideLoading();
    toast(t('多次口令错误，已放弃打开'));
  } catch (err) {
    hideLoading();
    console.error(err);
    toast(t('打开失败：') + (err?.message || err));
  }
}

function openNewPop(anchor) {
  const pop = els.newPop;
  if (!pop) return;
  if (els.newPages) els.newPages.value = '1';
  if (els.newLandscape) els.newLandscape.checked = false;
  if (els.newSize) els.newSize.value = 'a4';

  pop.hidden = false;
  placeNewPop(pop, anchor);
}

function placeNewPop(pop, anchor) {
  const pad = 12;
  const w = pop.offsetWidth || 320;
  const h = pop.offsetHeight || 240;
  let left, top;
  if (anchor && anchor.getBoundingClientRect) {
    const r = anchor.getBoundingClientRect();
    left = r.left;
    top = r.bottom + 8;
    if (top + h > window.innerHeight - pad) top = Math.max(pad, r.top - h - 8);
  } else {
    left = (window.innerWidth - w) / 2;
    top = Math.max(pad, (window.innerHeight - h) / 3);
  }
  if (left + w > window.innerWidth - pad) left = window.innerWidth - w - pad;
  pop.style.left = Math.max(pad, left) + 'px';
  pop.style.top = Math.max(pad, top) + 'px';
}

function closeNewPop() {
  if (els.newPop) els.newPop.hidden = true;
}

async function createNewPdf() {
  const size = (els.newSize && els.newSize.value) || 'a4';
  const pages = parseInt((els.newPages && els.newPages.value) || '1', 10) || 1;
  const landscape = !!(els.newLandscape && els.newLandscape.checked);
  const btn = els.newOk;
  if (btn) { btn.disabled = true; btn.textContent = t('正在生成…'); }
  try {
    const r = await fetch('/api/new', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ size, pages, landscape }),
    });
    if (!r.ok) {
      let msg = t('新建失败 ({status})', { status: r.status });
      try { const j = await r.json(); const m2 = errText(j); if (m2) msg = m2; } catch (e) {}
      throw new Error(msg);
    }
    const sid = r.headers.get('X-Stage-Id') || '';
    const raw = r.headers.get('X-Stage-Path') || '';
    let spath = raw;
    if (raw) { try { spath = decodeURIComponent(raw); } catch (e) { spath = raw; } }
    try { await r.arrayBuffer(); } catch (e) {  }
    if (!sid || !spath) throw new Error(t('服务端没有返回新文件位置'));
    closeNewPop();

    await loadPdfFromPath(spath, t('未命名'), sid || null, true);

    state.stage = { id: sid, path: spath };
    state.contentPath = spath;
    state.savedPath = spath;
    updateStageBar();
    setEditMode(true);

    toast(t('已新建空白文档：用左侧工具加文字 / 图形。改动会自动存成工作副本，要成品点「导出」。'),
      6500);
  } catch (e) {
    toast(e.message || t('新建失败'), 5000);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = t('新建'); }
  }
}

async function localDocId(file) {
  const raw = `${file.name}|${file.size}`;
  const buf = new TextEncoder().encode(raw);
  const digest = await crypto.subtle.digest('SHA-1', buf);
  return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0'))
    .join('').slice(0, 16);
}

async function openDocument(task, name, docId, path, noSource) {
  const pdf = await task.promise;

  const clean = String(name || '').replace(/\.pdf$/i, '') || t('未命名文档');
  const tab = tabs.begin({ name: clean, path, docId });
  try {
    await fillTab(pdf, clean, docId, path, noSource);
  } catch (err) {
    tabs.close(tab.id);
    throw err;
  }
}

async function fillTab(pdf, name, docId, path, noSource) {
  state.pdf = pdf;
  state.fileName = name || t('未命名文档');
  state.docId = docId;
  state.filePath = path || null;
  state.noSource = !!noSource;

  state.contentPath = path || null;
  state.savedPath = path || null;

  state.exportPassword = null;

  try {
    const vp1 = (await pdf.getPage(1)).getViewport({ scale: 1, rotation: 0 });
    state.pageSize = { w: vp1.width, h: vp1.height };
  } catch (e) {
    state.pageSize = null;
  }
  const ps = state.pageSize;

  if (ps && Math.max(ps.w, ps.h) / 72 > 36) {
    toast(t('这份 PDF 的页面是 {w}×{h} 英寸（比 A4 大得多），百分比看起来会偏大',
            { w: (ps.w / 72).toFixed(1), h: (ps.h / 72).toFixed(1) }),
          6000, 'warn');
  }
  updateStageBar(false);

  paraCache.clear();
  closeParaPop();

  resetNative();
  state.pageCount = pdf.numPages;
  state.rotation = 0;
  state.searchHits = [];
  state.searchHitsByPage = new Map();
  state.hitIndex = -1;
  state.currentPage = 1;

  document.title = state.fileName + t(' - PDF 查看器');

  els.pageTotal.textContent = '/ ' + pdf.numPages;
  els.pageInput.max = pdf.numPages;
  els.pageInput.value = 1;

  const saved = readPosition();
  state.rotation = (saved && saved.rotation) || 0;
  state.viewMode = (saved && saved.viewMode) || 'single';
  applyViewMode(state.viewMode, true);
  state.scaleMode = (saved && saved.scaleMode) || 'auto';
  state.scale = await computeScale(state.scaleMode);
  els.zoomSelect.value = state.scaleMode;

  setDocChrome(true);

  if (editState.on) setEditMode(false);
  loadBookmarks();

  resetFormState(state.docId || state.filePath || '');
  resetCreated();
  await buildPages();
  syncBlankPages();
  setupObserver();

  clearThumbSel();
  buildThumbs();
  buildOutline();

  await loadAnnotations(state.docId);

  await loadEdits(state.docId);

  applyPageOrder(true);
  buildThumbs();

  resetAutosaveUI();

  await checkDraftRecovery();
  if (state.filePath) {
    try {
      const info = await api('/api/pdfinfo?path=' +
        encodeURIComponent(state.filePath));
      editState.pageInfo = info.pages || [];
    } catch (e) {
      console.warn(t('读取页面尺寸失败：'), e.message);
      editState.pageInfo = [];
    }
  } else {

    editState.pageInfo = [];
  }
  repaintEdits();
  if (editState.on) refreshPagePanel();

  updateProgressMarkers();
  hideLoading();

  if (saved && saved.page > 1 && saved.page <= pdf.numPages) {
    goToPage(saved.page);
    toast(t('已回到第 {page} 页', { page: saved.page }), 1800);
  } else {
    els.viewer.focus();
    toast(t('已打开：{fileName}（共 {numPages} 页）', { fileName: state.fileName, numPages: pdf.numPages }), 2200);
  }
  updateBookmarkBtn();
  updateProgress();
}

async function checkDraftRecovery() {
  const did = state.docId;
  if (!did) return;
  let d = null;
  try {
    d = await api('/api/draft?doc=' + encodeURIComponent(did));
  } catch (e) { return; }
  if (!d || !d.exists) return;

  const annNew = !!(d.annot && (d.annot.savedAt || 0) > (d.annotSaved || 0) + 1);
  const editNew = !!(d.edits && (d.edits.savedAt || 0) > (d.editsSaved || 0) + 1);

  if (!annNew && !editNew) {

    try {
      await api('/api/draft/clear', { method: 'POST', body: { docId: did } });
    } catch (e) {  }
    return;
  }

  const data = (k) => (d[k] && d[k].data) || {};
  const nA = annNew && Array.isArray(data('annot').items) ? data('annot').items.length : 0;
  const nE = editNew && Array.isArray(data('edits').objects) ? data('edits').objects.length : 0;
  const when = new Date((d.updated || 0) * 1000).toLocaleString();

  const ok = confirm(t(
    '发现 {when} 未保存的改动（{a} 条标注、{b} 个编辑对象）。\n\n这通常意味着上次程序被强行关闭了。\n恢复：用这份草稿覆盖当前内容。\n放弃：保持磁盘上已保存的版本。',
    { when, a: nA, b: nE }));

  if (!ok) {
    try {
      await api('/api/draft/clear', { method: 'POST', body: { docId: did } });
    } catch (e) {  }
    toast(t('已放弃这次未保存的改动'), 2400);
    return;
  }

  if (annNew) {
    annState.items = (data('annot').items || []).slice();
    annState.ext = [];
    renderAnnotList();
    repaintAnnotations();
    scheduleSave();
  }
  if (editNew) {
    const p = data('edits').pages || {};

    restoreRemovedFields(data('edits').formDelete || []);
    editState.objects = (data('edits').objects || []).slice();
    editState.pages = {
      order: p.order || null,
      delete: Array.isArray(p.delete) ? p.delete : [],
      rotate: p.rotate || {},
      insert: Array.isArray(p.insert) ? p.insert : [],
    };
    repaintEdits();
    saveEdits();
  }
  try {
    await api('/api/draft/clear', { method: 'POST', body: { docId: did } });
  } catch (e) {  }
  toast(t('已恢复未保存的改动'), 2800);
}

function goHome() {
  const hid = tabs.homeId();
  if (hid) tabs.activate(hid);
}

function closeDocument() {
  const cur = tabs.active();
  if (!cur || cur.home) return;
  tabs.close(cur.id);
}

function confirmCloseTab(tab) {
  const cur = tabs.active();
  const st = (cur && tab.id === cur.id)
    ? state
    : ((tab.snap && tab.snap.state) || {});
  if (st.stage && st.stage.id) {
    return confirm(t('这份文档还有未保存的预览，关闭标签页会丢弃它。仍要关闭？'));
  }
  return true;
}

function cycleTab(dir) {
  const list = tabs.list();
  if (!list.length) return;
  const cur = tabs.active();
  const i = cur ? list.findIndex(x => x.id === cur.id) : -1;
  const n = (i + dir + list.length) % list.length;
  tabs.activate(list[n].id);
}

function beforeCloseTab(tab, wasActive) {
  if (wasActive) {

    doSave();
    saveEdits();

    cancelFlush();
    stopAutoScroll();
  }
  const st = wasActive ? state : ((tab.snap && tab.snap.state) || {});

  const sid = st.stage && st.stage.id;
  if (sid) {
    fetch('/api/stage', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: sid }),
    }).catch(() => {});
  }
  if (st.observer) { try { st.observer.disconnect(); } catch (e) {  } }
  if (st.pdf) { try { st.pdf.destroy(); } catch (e) {  } }
}

const DOC_CHROME_IDS = [
  'navGroup', 'navSep', 'zoomGroup', 'zoomSep', 'toolGroup', 'toolGroupSep',
  'editGroup', 'editSep',
  'boxSep', 'boxGroup', 'fieldSep', 'fieldGroup',
  'viewGroup', 'searchSep', 'fileGroup', 'btnMore',
];

function setDocChrome(has) {
  DOC_CHROME_IDS.forEach(id => { if (els[id]) els[id].hidden = !has; });
  if (els.progressBar) els.progressBar.hidden = !has;

  if (!has && els.morePop) els.morePop.hidden = true;
}

function updateZoomSize() {
  const el = els.zoomSize;
  if (!el) return;
  const ps = state.pageSize;
  if (!ps) { el.hidden = true; return; }
  const w = ps.w / 72;
  const h = ps.h / 72;
  el.textContent = w.toFixed(1) + '×' + h.toFixed(1) + '″';
  el.title = t('页面实际尺寸：{w} × {h} 英寸',
               { w: w.toFixed(2), h: h.toFixed(2) });
  el.hidden = false;
}

function refreshChrome() {
  const has = !!state.pdf;

  cancelFlush();

  refreshChip();
  const total = state.pageCount + ((editState.pages && editState.pages.insert) || []).length;

  setDocChrome(has);

  if (els.pageInput) {
    els.pageInput.max = total || state.pageCount;
    els.pageInput.value = state.currentPage;
  }
  if (els.pageTotal) els.pageTotal.textContent = has ? '/ ' + total : '';
  if (els.zoomSelect) els.zoomSelect.value = state.scaleMode;
  updateZoomSize();
  if (els.searchNav) els.searchNav.hidden = !state.searchHits.length;
  if (els.searchCount) {
    els.searchCount.textContent = state.searchHits.length
      ? (state.hitIndex >= 0 ? (state.hitIndex + 1) + '/' + state.searchHits.length
                             : String(state.searchHits.length))
      : '';
  }

  document.body.classList.toggle('dark', state.invert);
  if (els.btnDark) els.btnDark.classList.toggle('on', state.invert);
  document.body.classList.toggle('view-double', state.viewMode === 'double');
  els.pages.classList.toggle('double', state.viewMode === 'double');
  if (els.btnViewSingle) els.btnViewSingle.classList.toggle('on', state.viewMode !== 'double');
  if (els.btnViewDouble) els.btnViewDouble.classList.toggle('on', state.viewMode === 'double');

  updateBookmarkBtn();
  updateStageBar(false);
  updateProgress();
  updateProgressMarkers();

  if (has) {
    buildThumbs();
    buildOutline();
    renderAnnotList();
  } else {

    if (els.stageBar) els.stageBar.hidden = true;
    els.thumbList.innerHTML = '';
    els.outlineList.innerHTML = '';
    if (els.annotList) els.annotList.innerHTML = '';
    if (els.annotCount) els.annotCount.textContent = '';
    if (els.annotActions) els.annotActions.hidden = true;
    if (els.pageTotal) els.pageTotal.textContent = '';
    if (els.pageInput) els.pageInput.value = '1';

    if (!welcomeReady) renderWelcome();
  }

  document.title = has ? state.fileName + t(' - PDF 查看器') : t('PDF 查看器');
}

function applyPageOrder(keepView) {
  const box = els.pages;
  if (!box) return;

  let anchor = null;
  if (keepView && els.viewer) {
    const rec = state.pages[state.currentPage - 1];
    if (rec && rec.wrap) {
      anchor = { rec, d: rec.wrap.getBoundingClientRect().top -
        els.viewer.getBoundingClientRect().top };
    }
  }

  const seq = pageOrder();
  const del = new Set(editState.pages.delete || []);

  for (const orig of seq) {
    const rec = state.pages[orig];
    if (rec) box.appendChild(rec.wrap);
  }

  for (const b of [...box.querySelectorAll('.page.blank')]) box.appendChild(b);

  for (const rec of state.pages) {
    if (!rec || !rec.wrap) continue;
    rec.wrap.classList.toggle('will-delete', del.has(rec.num - 1));
  }

  if (anchor) {
    const v = els.viewer.getBoundingClientRect();
    const d = anchor.rec.wrap.getBoundingClientRect().top - v.top;
    els.viewer.scrollTop += d - anchor.d;

    updateCurrentPage();
  }
}

async function buildPages() {
  const container = els.pages;
  container.innerHTML = '';
  container.classList.remove('empty');
  container.classList.toggle('double', state.viewMode === 'double');
  state.pages = [];

  const firstPage = await state.pdf.getPage(1);
  const baseVp = firstPage.getViewport({ scale: state.scale, rotation: state.rotation });

  const w = Math.floor(baseVp.width);
  const h = Math.floor(baseVp.height);

  const frag = document.createDocumentFragment();
  for (let i = 1; i <= state.pageCount; i++) {
    const wrap = document.createElement('div');
    wrap.className = 'page pending';
    wrap.dataset.page = i;
    wrap.dataset.ph = t('第 {i} 页', { i });
    wrap.style.width = w + 'px';
    wrap.style.height = h + 'px';

    const canvas = document.createElement('canvas');
    const textLayer = document.createElement('div');
    textLayer.className = 'text-layer';
    wrap.append(canvas, textLayer);
    frag.appendChild(wrap);

    state.pages.push({
      num: i, wrap, canvas, textLayer,
      rendered: false, rendering: false,
      viewport: null, textContent: null, task: null,
    });
  }
  container.appendChild(frag);
  applyPageOrder();
}

function syncBlankPages() {
  if (!els.pages) return;
  const inserts = (editState.pages && editState.pages.insert) || [];
  const need = inserts.length;

  const blanks = state.pages.filter(r => r.blank);

  for (let i = blanks.length - 1; i >= need; i--) {
    const rec = blanks[i];
    rec.wrap.remove();
    const idx = state.pages.indexOf(rec);
    if (idx >= 0) state.pages.splice(idx, 1);
  }

  const first = els.pages.querySelector(':scope > .page:not(.blank)');
  const w = (first && first.offsetWidth) || 595;
  const h = (first && first.offsetHeight) || 842;

  for (let i = blanks.length; i < need; i++) {
    const num = state.pageCount + i + 1;
    const wrap = document.createElement('div');
    wrap.className = 'page blank';
    wrap.dataset.page = num;
    wrap.dataset.blank = '1';
    wrap.dataset.ph = t('空白页（导出时写入）');
    wrap.style.width = w + 'px';
    wrap.style.height = h + 'px';
    const canvas = document.createElement('canvas');
    const textLayer = document.createElement('div');
    textLayer.className = 'text-layer';
    wrap.append(canvas, textLayer);
    els.pages.appendChild(wrap);
    state.pages.push({
      num, wrap, canvas, textLayer,
      rendered: true, rendering: false,
      viewport: { width: w, height: h }, textContent: null, task: null,
      blank: true,
    });
  }

  const total = state.pageCount + need;
  if (els.pageInput) els.pageInput.max = total;
  if (els.pageTotal) els.pageTotal.textContent = '/ ' + total;

  if (editState.on) repaintEdits();
}

document.addEventListener('pdf:pages-changed', () => {
  syncBlankPages();
  applyPageOrder(true);

  const box = els.sideBody;
  const top = box ? box.scrollTop : 0;
  buildThumbs().then(() => { if (box) box.scrollTop = top; });
});

function setupObserver() {
  if (state.observer) state.observer.disconnect();

  state.observer = new IntersectionObserver((entries) => {

    let mine = false;
    for (const entry of entries) {
      if (!els.pages || !els.pages.contains(entry.target)) continue;
      mine = true;
      const num = parseInt(entry.target.dataset.page, 10);
      const rec = state.pages[num - 1];
      if (!rec) continue;
      if (entry.isIntersecting) {
        renderPage(rec);
      }
    }
    if (mine) updateCurrentPage();
  }, {
    root: els.viewer,
    rootMargin: `${BUFFER_PAGES * 100}% 0px ${BUFFER_PAGES * 100}% 0px`,
    threshold: 0,
  });

  for (const rec of state.pages) state.observer.observe(rec.wrap);
}

async function renderPage(rec) {
  if (rec.rendered || rec.rendering) return;

  if (state.renderQueue.size >= 3) return;
  state.renderQueue.add(rec.num);
  rec.rendering = true;

  const pdf = state.pdf;
  const scale = state.scale;
  const rotation = state.rotation;
  const dark = !!state.invert;
  const queue = state.renderQueue;
  const stale = () => state.pdf !== pdf;
  const abort = () => { rec.rendering = false; queue.delete(rec.num); };

  try {
    const page = await pdf.getPage(rec.num);
    if (stale()) { abort(); return; }
    const viewport = page.getViewport({ scale, rotation });

    const outputScale = window.devicePixelRatio || 1;
    let cssW = viewport.width, cssH = viewport.height;
    let pxW = Math.floor(cssW * outputScale);
    let pxH = Math.floor(cssH * outputScale);
    let effScale = outputScale;

    if (pxW * pxH > MAX_CANVAS_PIXELS) {
      const ratio = Math.sqrt(MAX_CANVAS_PIXELS / (pxW * pxH));
      pxW = Math.floor(pxW * ratio);
      pxH = Math.floor(pxH * ratio);
      effScale = outputScale * ratio;
    }

    rec.wrap.style.width = Math.floor(cssW) + 'px';
    rec.wrap.style.height = Math.floor(cssH) + 'px';

    const canvas = rec.canvas;
    const ctx = canvas.getContext('2d', { alpha: false });
    canvas.width = pxW;
    canvas.height = pxH;
    canvas.style.width = Math.floor(cssW) + 'px';
    canvas.style.height = Math.floor(cssH) + 'px';

    rec.viewport = viewport;

    rec.pdfPage = page;

    const task = page.render({
      canvasContext: ctx,
      viewport,
      transform: effScale !== 1 ? [effScale, 0, 0, effScale, 0, 0] : null,
    });
    rec.task = task;
    await task.promise;
    rec.task = null;
    if (stale()) { abort(); return; }

    if (dark) applySmartDarkCanvas(canvas, ctx);

    const textContent = await page.getTextContent();
    if (stale()) { abort(); return; }
    rec.textContent = textContent;
    buildTextLayer(rec, textContent, viewport);

    loadPagePdfAnnots(rec);

    paintFormLayer(rec, page, state.docId || state.filePath || '');

    rec.wrap.classList.remove('pending');
    rec.wrap.removeAttribute('data-ph');
    rec.rendered = true;
    rec.rendering = false;
    queue.delete(rec.num);

    const hitOnPage = state.searchHitsByPage.get(rec.num - 1);
    if (hitOnPage) {
      for (const hit of hitOnPage) paintHitsOnPage(rec, hit);
      markCurrentHit();
    }

    paintPageAnnotations(rec);

    paintPageEdits(rec);

    syncNativeLayer(rec);

    if (objBarId) {
      const sel = editState.objects.find(o => o.id === objBarId);
      if (sel && sel.page === rec.num) showObjBar(rec, sel);
    }
  } catch (err) {
    rec.rendering = false;
    queue.delete(rec.num);

    if (err?.name !== 'RenderingCancelledException' && !String(err).includes('cancel')) {
      console.warn(t('第 {num} 页渲染失败：', { num: rec.num }), err);
      rec.wrap.classList.remove('pending');
      rec.wrap.setAttribute('data-ph', t('第 {num} 页渲染失败', { num: rec.num }));
    }
  }
}

function buildTextLayer(rec, textContent, viewport) {
  const layer = rec.textLayer;
  layer.innerHTML = '';

  textContent.items.forEach((it, i) => { it.__idx = i; });

  const measureCtx = (rec._measureCanvas ||= document.createElement('canvas')).getContext('2d');
  const frag = document.createDocumentFragment();

  const FAMILY = {
    'sans-serif': '"PDFTextSans", "Arial", "Helvetica", sans-serif',
    'serif': '"PDFTextSerif", "Times New Roman", "Nimbus Roman", serif',
    'monospace': '"PDFTextMono", "Courier New", "Nimbus Mono PS", monospace',
  };

  const TEXT_METRIC_ASC = 0.825;
  const styles = textContent.styles || {};

  for (const item of textContent.items) {
    if (!item.str) continue;

    const tx = pdfjsLib.Util.transform(viewport.transform, item.transform);
    const fontHeight = Math.hypot(tx[2], tx[3]);
    const angle = Math.atan2(tx[1], tx[0]);

    const span = document.createElement('span');
    span.textContent = item.str;

    span.dataset.itemIndex = String(item.__idx);

    const l = TEXT_METRIC_ASC * fontHeight;
    if (angle === 0) {
      span.style.left = tx[4] + 'px';
      span.style.top = (tx[5] - l) + 'px';
    } else {
      span.style.left = (tx[4] + l * Math.sin(angle)) + 'px';
      span.style.top = (tx[5] - l * Math.cos(angle)) + 'px';
    }
    span.style.fontSize = fontHeight + 'px';
    const st = styles[item.fontName];
    const family = FAMILY[st && st.fontFamily] || FAMILY['sans-serif'];
    span.style.fontFamily = family;

    const targetW = item.width * viewport.scale;

    const isBlank = !item.str.trim();
    if (fontHeight > 0 && targetW > 0 && !isBlank) {
      measureCtx.font = `${fontHeight}px ${family}`;
      const naturalW = measureCtx.measureText(item.str).width;
      if (naturalW > 0.01) {

        const diff = targetW - naturalW;
        let perSpace = 0;
        if (diff > 0.5) {
          const spaceW = measureCtx.measureText(' ').width || fontHeight * 0.25;
          const spaces = (item.str.match(/ /g) || []).length;
          const k = spaceW > 0.01 ? diff / spaceW : 0;
          if (spaces > 0 && k > 0.5 && Math.abs(k - Math.round(k)) < 0.34) {
            perSpace = diff / spaces;
          }
        }
        if (perSpace > 0.3) {
          span.style.wordSpacing = perSpace.toFixed(2) + 'px';
        } else {
          const ratio = targetW / naturalW;

          if (Math.abs(ratio - 1) > 0.01) {
            span.style.transformOrigin = '0 0';
            span.style.transform = `scaleX(${ratio.toFixed(4)})`;
          }
        }
      }
    }
    if (angle !== 0) {
      const base = span.style.transform ? span.style.transform + ' ' : '';
      span.style.transformOrigin = '0 0';
      span.style.transform = `${base}rotate(${angle}rad)`;
    }
    frag.appendChild(span);
  }
  layer.appendChild(frag);
}

function updateCurrentPage() {
  if (!state.pages.length) return;
  const viewerRect = els.viewer.getBoundingClientRect();
  const center = viewerRect.top + viewerRect.height / 2;

  let best = 1, bestDist = Infinity;
  for (const rec of state.pages) {
    const r = rec.wrap.getBoundingClientRect();
    if (r.bottom < viewerRect.top - 200 || r.top > viewerRect.bottom + 200) continue;
    const dist = Math.abs((r.top + r.height / 2) - center);
    if (dist < bestDist) { bestDist = dist; best = rec.num; }
  }
  if (best !== state.currentPage) {
    state.currentPage = best;
    els.pageInput.value = best;
    updateThumbActive();
    updateBookmarkBtn();
    updateProgress();
    savePosition();
  }
}

function updateProgress() {
  if (!els.progressFill || !state.pageCount) return;
  const v = els.viewer;
  const max = v.scrollHeight - v.clientHeight;
  const ratio = max > 0 ? Math.min(1, v.scrollTop / max) : 0;
  els.progressFill.style.width = (ratio * 100) + '%';
}

async function applyScale(mode, anchor) {
  if (!state.pdf) return;
  const oldScale = state.scale;
  state.scaleMode = mode;
  state.scale = await computeScale(mode);

  if (!anchor) {
    const viewerRect = els.viewer.getBoundingClientRect();
    anchor = {
      page: state.currentPage,
      ratio: (viewerRect.top + viewerRect.height / 2 -
              state.pages[state.currentPage - 1].wrap.getBoundingClientRect().top) /
             state.pages[state.currentPage - 1].wrap.getBoundingClientRect().height,
    };
  }

  await rebuildAtNewScale(anchor);
}

async function rebuildAtNewScale(anchor) {

  for (const rec of state.pages) {
    if (rec.task) { try { rec.task.cancel(); } catch (e) {  } rec.task = null; }
  }
  state.renderQueue.clear();

  const firstPage = await state.pdf.getPage(1);
  const baseVp = firstPage.getViewport({ scale: state.scale, rotation: state.rotation });

  for (const rec of state.pages) {
    rec.rendered = false;
    rec.rendering = false;
    rec.wrap.style.width = Math.floor(baseVp.width) + 'px';
    rec.wrap.style.height = Math.floor(baseVp.height) + 'px';
    rec.canvas.width = 0;
    rec.canvas.height = 0;
    rec.textLayer.innerHTML = '';
    if (!rec.wrap.classList.contains('pending')) {
      rec.wrap.classList.add('pending');
      rec.wrap.dataset.ph = t('第 {num} 页', { num: rec.num });
    }
  }

  if (anchor) {
    requestAnimationFrame(() => {
      const rec = state.pages[anchor.page - 1];
      if (!rec) return;
      const target = rec.wrap.offsetTop +
        rec.wrap.offsetHeight * Math.min(Math.max(anchor.ratio, 0), 1) -
        els.viewer.clientHeight / 2;
      els.viewer.scrollTop = Math.max(0, target);

      for (let d = -1; d <= 1; d++) {
        const r = state.pages[anchor.page - 1 + d];
        if (r) renderPage(r);
      }
      updateCurrentPage();
    });
  }
}

function rotate() {
  if (!state.pdf) return;
  state.rotation = (state.rotation + 90) % 360;
  applyScale(state.scaleMode === 'auto' ? 'auto' : state.scaleMode);

  buildThumbs();
  toast(t('旋转 {rotation}°', { rotation: state.rotation }), 1200);
}

async function refreshDarkPages() {
  const recs = state.pages.filter(r => r.rendered || r.rendering);
  for (const rec of recs) {
    if (rec.task) { try { rec.task.cancel(); } catch (e) {  } rec.task = null; }
    rec.rendered = false;
    rec.rendering = false;
  }
  for (const rec of recs) {

    while (state.renderQueue.size >= 3) {
      await new Promise(res => setTimeout(res, 40));
    }
    if (!state.pages.includes(rec)) continue;
    renderPage(rec);
  }
}

function toggleInvert() {
  state.invert = !state.invert;
  document.body.classList.toggle('dark', state.invert);
  els.btnDark.classList.toggle('on', state.invert);

  refreshDarkPages();
  buildThumbs();
}

async function applyViewMode(mode, silent = false) {
  state.viewMode = mode;
  document.body.classList.toggle('view-double', mode === 'double');
  if (els.btnViewSingle) els.btnViewSingle.classList.toggle('on', mode === 'single');
  if (els.btnViewDouble) els.btnViewDouble.classList.toggle('on', mode === 'double');
  els.pages.classList.toggle('double', mode === 'double');

  if (state.pdf && !silent) {

    state.scale = await computeScale(state.scaleMode);
    await buildPages();
    setupObserver();
    goToPage(state.currentPage);
    repaintAnnotations();
    savePosition();
  }
}

let autoScrollRAF = null;
let autoScrollSpeed = 0.55;

function startAutoScroll() {
  if (autoScrollRAF) { stopAutoScroll(); return; }
  if (!state.pdf) return;
  els.btnScrollPlay.classList.add('scrolling');
  toast(t('自动滚动已开启，按空格暂停'), 1600);

  const step = () => {
    if (!autoScrollRAF) return;
    const v = els.viewer;
    if (v.scrollTop + v.clientHeight >= v.scrollHeight - 2) {
      stopAutoScroll();
      toast(t('已滚动到文档末尾'));
      return;
    }
    v.scrollTop += autoScrollSpeed;
    autoScrollRAF = requestAnimationFrame(step);
  };
  autoScrollRAF = requestAnimationFrame(step);
}

function stopAutoScroll() {
  if (autoScrollRAF) {
    cancelAnimationFrame(autoScrollRAF);
    autoScrollRAF = null;
  }
  els.btnScrollPlay && els.btnScrollPlay.classList.remove('scrolling');
}

function goToPage(num, smooth = false) {
  if (!state.pdf) return;
  num = Math.min(Math.max(1, parseInt(num, 10) || 1), state.pageCount);
  const rec = state.pages[num - 1];
  if (!rec) return;

  const top = rec.wrap.offsetTop - 20;
  if (smooth) els.viewer.scrollTo({ top, behavior: 'smooth' });
  else els.viewer.scrollTop = top;

  state.currentPage = num;
  els.pageInput.value = num;
  renderPage(rec);
  if (state.pages[num]) renderPage(state.pages[num]);
  updateThumbActive();
}

let thumbObserver = null;

async function buildThumbs() {
  const box = els.thumbList;
  box.innerHTML = '';

  thumbCache.clear();
  if (!state.pdf) return;
  if (thumbObserver) thumbObserver.disconnect();

  const frag = document.createDocumentFragment();

  const seq = pageOrder();
  seq.forEach((orig, pos) => {
    const i = orig + 1;
    const btn = document.createElement('button');
    btn.className = 'thumb';
    btn.dataset.page = i;
    btn.draggable = true;
    btn.title = orig === pos
      ? t('第 {n} 页', { n: pos + 1 })
      : t('第 {n} 页（原第 {orig} 页）', { n: pos + 1, orig: i });
    btn.innerHTML = `<div class="thumb-img"><div class="thumb-ph"></div></div>
                     <div class="thumb-num">${pos + 1}</div>`;
    btn.addEventListener('click', (ev) => onThumbClick(ev, i, pos));
    bindThumbDrag(btn, i);
    frag.appendChild(btn);
  });
  box.appendChild(frag);

  thumbObserver = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      const n = parseInt(e.target.dataset.page, 10);

      renderThumb(n)
        .then(ok => { if (ok) thumbObserver.unobserve(e.target); })
        .catch(() => {  });
    }
  }, { root: els.sideBody, rootMargin: '200px 0px' });

  for (const b of box.children) thumbObserver.observe(b);

  syncThumbSel();
}

const thumbSel = new Set();
let thumbAnchor = 0;
let replaceCtx = null;

function syncThumbSel() {
  const bar = els.thumbSelBar;
  if (els.thumbList) {
    for (const b of els.thumbList.querySelectorAll('.thumb')) {
      b.classList.toggle('sel', thumbSel.has(+b.dataset.page));
    }
  }
  if (bar) bar.hidden = thumbSel.size === 0;

  if (thumbSel.size !== 1 && replaceCtx) resetReplace();
  if (els.thumbReplace) els.thumbReplace.hidden = thumbSel.size !== 1;
  if (els.thumbSelCount) {
    els.thumbSelCount.textContent = t('已选 {n} 页', { n: thumbSel.size });
  }
}

function clearThumbSel() {
  if (!thumbSel.size) return;
  thumbSel.clear();
  syncThumbSel();
}

function onThumbClick(ev, pageNum, pos) {
  if (ev.ctrlKey || ev.metaKey) {
    if (thumbSel.has(pageNum)) thumbSel.delete(pageNum);
    else thumbSel.add(pageNum);
    thumbAnchor = pos;
    syncThumbSel();
    return;
  }
  if (ev.shiftKey && thumbAnchor) {
    const seq = pageOrder();
    const a = Math.min(thumbAnchor, pos);
    const b = Math.max(thumbAnchor, pos);
    for (let k = a; k <= b; k += 1) {
      if (seq[k] !== undefined) thumbSel.add(seq[k] + 1);
    }
    syncThumbSel();
    return;
  }
  clearThumbSel();
  thumbAnchor = pos;
  goToPage(pageNum);
}

async function extractSelected() {
  if (!thumbSel.size) return;
  const seq = pageOrder();
  const picked = [...thumbSel]
    .map(orig => seq.indexOf(orig - 1) + 1)
    .filter(n => n > 0)
    .sort((a, b) => a - b);
  if (!picked.length) return;

  const r = await exportPdf({ range: picked.join(','), keepSource: true });
  if (r && r.ok) {
    clearThumbSel();
    toast(t('已提取 {n} 页：{name}', { n: picked.length, name: r.name }), 6000, 'ok');
  }
}

function resetReplace() {
  replaceCtx = null;
  if (els.thumbReplaceBox) els.thumbReplaceBox.hidden = true;
  if (els.thumbReplace) els.thumbReplace.hidden = false;
  if (els.thumbExtract) els.thumbExtract.hidden = false;
}

function startReplace() {
  if (thumbSel.size !== 1) {
    toast(t('替换页要先选中一页（不多不少）'), 2400, 'warn');
    return;
  }
  if (!state.filePath) {
    toast(t('请先打开一个文档'), 1600);
    return;
  }
  const inp = els.thumbReplaceFile;
  if (!inp) return;
  inp.value = '';
  inp.click();
}

async function onReplaceFilePicked() {
  const inp = els.thumbReplaceFile;
  const file = inp && inp.files && inp.files[0];
  if (!file) return;

  let total = 0;
  let buf = null;
  try {
    buf = await file.arrayBuffer();

    const task = pdfjsLib.getDocument({ data: buf.slice(0) });
    const doc = await task.promise;
    total = doc.numPages;
    doc.destroy();
  } catch (e) {
    toast(t('这份文件打不开：{msg}', { msg: e.message || String(e) }), 4000, 'err');
    return;
  }
  if (!total) {
    toast(t('这份文件里没有页面'), 2400, 'err');
    return;
  }

  const srcPath = await stageLocalPdf(buf);
  if (!srcPath) {
    toast(t('这份文件没能存到本地暂存区，替换做不了'), 3600, 'err');
    return;
  }

  replaceCtx = { srcPath, total };
  if (els.thumbReplaceHint) {

    els.thumbReplaceHint.textContent = total === 1
      ? t('这份文件只有 1 页')
      : t('这份文件共 {n} 页', { n: total });
  }
  if (els.thumbReplacePick) els.thumbReplacePick.hidden = total === 1;
  if (els.thumbReplacePage) {
    els.thumbReplacePage.value = '1';
    els.thumbReplacePage.max = String(total);
  }
  if (els.thumbReplaceBox) els.thumbReplaceBox.hidden = false;
  if (els.thumbReplace) els.thumbReplace.hidden = true;
  if (els.thumbExtract) els.thumbExtract.hidden = true;
  if (els.thumbReplacePage) els.thumbReplacePage.focus();
}

async function doReplace() {
  if (!replaceCtx || thumbSel.size !== 1) return;
  const target = [...thumbSel][0];
  const seq = pageOrder();
  const at = seq.indexOf(target - 1) + 1;

  const n = parseInt(els.thumbReplacePage && els.thumbReplacePage.value, 10);
  if (!(n >= 1 && n <= replaceCtx.total)) {
    toast(t('页码要在 1 到 {n} 之间', { n: replaceCtx.total }), 2400, 'warn');
    return;
  }

  if (els.thumbReplaceGo) {
    els.thumbReplaceGo.disabled = true;
    els.thumbReplaceGo.textContent = t('替换中…');
  }
  try {

    const out = await exportPdf({ keepSource: true, silent: true });
    if (!out || !out.ok) throw new Error(t('先导出一份带编辑的副本失败'));

    const r = await api('/api/replace_page', {
      method: 'POST',
      body: {
        path: out.outPath,
        page: at,
        srcPath: replaceCtx.srcPath,
        srcPage: n,
        name: state.fileName,
      },
    });
    if (!r || !r.ok) throw new Error((r && r.error) || t('替换失败'));

    resetReplace();
    clearThumbSel();
    toast(t('已替换第 {at} 页：{name}', { at, name: r.name }), 8000, 'ok');

    downloadServerFile(r.path, r.name);
  } catch (e) {
    toast(e.message || t('替换失败'), 4200, 'err');
  } finally {
    if (els.thumbReplaceGo) {
      els.thumbReplaceGo.disabled = false;
      els.thumbReplaceGo.textContent = t('替换');
    }
  }
}

let dragFromPage = 0;

function clearDropMarks() {
  for (const x of els.thumbList.querySelectorAll('.drop-target')) {
    x.classList.remove('drop-target');
  }
}

function bindThumbDrag(btn, pageNum) {
  btn.addEventListener('dragstart', (e) => {
    dragFromPage = pageNum;
    e.dataTransfer.effectAllowed = 'move';

    e.dataTransfer.setData('text/plain', String(pageNum));
    btn.classList.add('dragging');
  });

  btn.addEventListener('dragend', () => {
    dragFromPage = 0;
    btn.classList.remove('dragging');
    clearDropMarks();
  });

  btn.addEventListener('dragover', (e) => {
    if (!dragFromPage) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    if (!btn.classList.contains('drop-target')) {
      clearDropMarks();
      btn.classList.add('drop-target');
    }
  });

  btn.addEventListener('drop', (e) => {
    e.preventDefault();
    const from = dragFromPage;
    dragFromPage = 0;
    btn.classList.remove('drop-target');
    if (!from || from === pageNum) return;

    movePageTo(from - 1, pageNum - 1);
    toast(t('已调整页面顺序，导出时生效'), 1800);
  });
}

const thumbCache = new Map();

async function renderThumb(num) {

  if (!state.pdf || thumbCache.has(num)) return true;
  const btn = els.thumbList.querySelector(`.thumb[data-page="${num}"]`);
  if (!btn) return false;
  const holder = btn.querySelector('.thumb-img');

  try {
    const page = await state.pdf.getPage(num);
    const targetW = 170;
    const base = page.getViewport({ scale: 1, rotation: state.rotation });
    const scale = targetW / base.width;
    const vp = page.getViewport({ scale, rotation: state.rotation });

    const canvas = document.createElement('canvas');
    const os = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.floor(vp.width * os);
    canvas.height = Math.floor(vp.height * os);
    canvas.style.width = '100%';
    canvas.style.height = 'auto';

    const tctx = canvas.getContext('2d', { alpha: false });
    await page.render({
      canvasContext: tctx,
      viewport: vp,
      transform: os !== 1 ? [os, 0, 0, os, 0, 0] : null,
    }).promise;
    if (state.invert) applySmartDarkCanvas(canvas, tctx);

    thumbCache.set(num, true);
    if (!btn.isConnected) return true;
    const ph = holder.querySelector('.thumb-ph');
    if (ph) ph.remove();
    holder.appendChild(canvas);
    return true;
  } catch (err) {

    if (err && err.name !== 'RenderingCancelledException') {
      console.warn(t('缩略图渲染失败（下次可见时重试）'), num, err);
    }
    return false;
  }
}

function updateThumbActive() {
  const prev = els.thumbList.querySelector('.thumb.on');
  if (prev) prev.classList.remove('on');
  const cur = els.thumbList.querySelector(`.thumb[data-page="${state.currentPage}"]`);
  if (cur) {
    cur.classList.add('on');
    const sb = els.sideBody;
    const r = cur.getBoundingClientRect();
    const sr = sb.getBoundingClientRect();
    if (r.top < sr.top || r.bottom > sr.bottom) {
      cur.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  }
}

async function buildOutline() {
  const box = els.outlineList;
  box.innerHTML = '';
  state.outlinMap = new Map();
  if (!state.pdf) return;

  renderMyBookmarks(box);

  let outline = null;
  try { outline = await state.pdf.getOutline(); } catch (e) { outline = null; }

  if (!outline || !outline.length) {

    if (!state.bookmarks.size) {
      const div = document.createElement('div');
      div.className = 'outline-empty';
      div.innerHTML = t('此文档没有目录<br>') +
        t('<span style="font-size:12px">有些 PDF 未嵌入书签结构</span>');
      box.appendChild(div);
    }
    return;
  }

  const frag = document.createDocumentFragment();
  const rendered = await Promise.all(outline.map(item => buildOutlineNode(item, 0)));
  rendered.forEach(n => n && frag.appendChild(n));
  box.appendChild(frag);
}

function renderMyBookmarks(box) {
  if (!state.bookmarks.size) return;

  const head = document.createElement('div');
  head.className = 'outline-heading bm-head';

  const title = document.createElement('span');
  title.className = 'bm-title';
  title.textContent = t('我的书签');
  head.appendChild(title);

  const sortBtn = document.createElement('button');
  sortBtn.className = 'bm-tool';
  sortBtn.textContent = state.bmSort === 'page' ? t('页码') : t('添加');
  sortBtn.title = state.bmSort === 'page'
    ? t('当前按页码排序，点击改为按添加顺序')
    : t('当前按添加顺序排序，点击改为按页码');
  sortBtn.addEventListener('click', () => {
    state.bmSort = state.bmSort === 'page' ? 'added' : 'page';
    saveBmSort();
    buildOutline();
  });
  head.appendChild(sortBtn);

  const clearBtn = document.createElement('button');
  clearBtn.className = 'bm-tool';
  clearBtn.textContent = t('清空');
  clearBtn.title = t('删除全部书签');
  clearBtn.addEventListener('click', clearBookmarks);
  head.appendChild(clearBtn);

  box.appendChild(head);

  const entries = [...state.bookmarks];
  if (state.bmSort === 'page') entries.sort((a, b) => a[0] - b[0]);

  for (const [p, name] of entries) {
    const row = document.createElement('div');
    row.className = 'bm-row';

    const btn = document.createElement('button');
    btn.className = 'outline-item bm-item';
    btn.style.paddingLeft = '8px';
    btn.title = t('双击可重命名');

    const nameEl = document.createElement('span');
    nameEl.className = 'bm-name';
    nameEl.textContent = name || t('第 {p} 页', { p });
    const pageEl = document.createElement('span');
    pageEl.className = 'outline-page';
    pageEl.textContent = p;
    btn.append(nameEl, pageEl);

    btn.addEventListener('click', () => {
      goToPage(p, true);
      els.outlineList.querySelectorAll('.outline-item.on')
        .forEach(b => b.classList.remove('on'));
      btn.classList.add('on');
    });
    btn.addEventListener('dblclick', (e) => {
      e.preventDefault();
      startRenameBookmark(row, btn, p, name);
    });

    const del = document.createElement('button');
    del.className = 'bm-del';
    del.textContent = '×';
    del.title = t('删除这个书签');
    del.addEventListener('click', (e) => { e.stopPropagation(); removeBookmark(p); });

    row.append(btn, del);
    box.appendChild(row);
  }
}

function startRenameBookmark(row, btn, p, name) {
  if (row.querySelector('.bm-input')) return;
  const input = document.createElement('input');
  input.className = 'bm-input';
  input.value = name || '';
  input.placeholder = t('第 {p} 页', { p });
  input.maxLength = 40;

  let done = false;
  const finish = (commit) => {
    if (done) return;
    done = true;
    if (commit) renameBookmark(p, input.value);
    else buildOutline();
  };

  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); finish(true); }
    else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      finish(false);
    }
  });
  input.addEventListener('blur', () => finish(true));

  btn.replaceWith(input);
  input.focus();
  input.select();
}

async function resolveDestPage(dest) {
  try {
    let ref;
    if (typeof dest === 'string') {
      ref = await state.pdf.getDestination(dest);
    } else {
      ref = dest;
    }
    if (!ref) return null;
    if (ref[0] && typeof ref[0] === 'object') {

      const idx = await state.pdf.getPageIndex(ref[0]);
      return idx + 1;
    }
    const idx = await state.pdf.getPageIndex(ref[0]);
    return idx + 1;
  } catch (e) {
    return null;
  }
}

async function buildOutlineNode(item, depth) {
  const pageNum = await resolveDestPage(item.dest);
  const btn = document.createElement('button');
  btn.className = 'outline-item';
  btn.innerHTML = `<span>${escapeHtml(item.title)}</span>` +
    (pageNum ? `<span class="outline-page">${pageNum}</span>` : '');
  btn.style.paddingLeft = (8 + depth * 6) + 'px';
  if (pageNum) {
    btn.addEventListener('click', () => {
      goToPage(pageNum, true);
      els.outlineList.querySelectorAll('.outline-item.on').forEach(b => b.classList.remove('on'));
      btn.classList.add('on');
    });
  } else {
    btn.style.opacity = '0.65';
    btn.disabled = true;
  }

  if (item.items && item.items.length) {
    const wrap = document.createElement('div');
    wrap.appendChild(btn);
    const kids = document.createElement('div');
    kids.className = 'outline-kids';
    const sub = await Promise.all(item.items.map(c => buildOutlineNode(c, depth + 1)));
    sub.forEach(n => n && kids.appendChild(n));
    wrap.appendChild(kids);
    return wrap;
  }
  return btn;
}

async function runSearch(keyword) {
  clearSearchHighlights();
  state.searchHits = [];
  state.searchHitsByPage = new Map();
  state.hitIndex = -1;

  if (!state.pdf || !keyword.trim()) {
    els.searchCount.textContent = '';
    els.searchInput.classList.remove('no-result');
    els.searchNav.hidden = true;
    return;
  }

  const q = keyword.trim().toLowerCase();
  els.searchCount.textContent = t('搜索中…');
  els.searchNav.hidden = true;

  let seq = 0;
  for (let i = 1; i <= state.pageCount; i++) {
    const rec = state.pages[i - 1];
    if (!rec) continue;

    let textContent = rec.textContent;
    if (!textContent) {
      try {
        const page = await state.pdf.getPage(i);
        textContent = await page.getTextContent();
        rec.textContent = textContent;
      } catch (e) { continue; }
    }
    if (!textContent || !textContent.items.length) continue;

    const pieces = [];
    const charMap = [];
    for (let ii = 0; ii < textContent.items.length; ii++) {
      const s = textContent.items[ii].str;
      if (!s) continue;
      const start = pieces.reduce((a, x) => a + x.length, 0);
      pieces.push(s);
      for (let k = 0; k < s.length; k++) charMap.push([ii, k]);
    }
    const pageText = pieces.join('');
    const lower = pageText.toLowerCase();

    let at = lower.indexOf(q);
    while (at !== -1) {

      const parts = [];
      let cur = null;
      for (let c = at; c < at + q.length; c++) {
        const m = charMap[c];
        if (!m) continue;
        const [itemIndex, charInItem] = m;
        if (cur && cur.itemIndex === itemIndex && cur.end === charInItem) {
          cur.end = charInItem + 1;
        } else {
          cur = { itemIndex, start: charInItem, end: charInItem + 1 };
          parts.push(cur);
        }
      }
      if (parts.length) {
        seq += 1;
        state.searchHits.push({
          pageIndex: i - 1,
          pageNum: i,
          seq,
          parts,
        });
      }
      at = lower.indexOf(q, at + q.length);
    }
  }

  const total = state.searchHits.length;
  state.searchHitsByPage = new Map();
  for (const hit of state.searchHits) {
    if (!state.searchHitsByPage.has(hit.pageIndex)) {
      state.searchHitsByPage.set(hit.pageIndex, []);
    }
    state.searchHitsByPage.get(hit.pageIndex).push(hit);
  }

  els.searchCount.textContent = total ? t('{total} 处', { total }) : t('无结果');
  els.searchInput.classList.toggle('no-result', total === 0);
  els.searchNav.hidden = total === 0;

  if (total > 0) {
    applySearchHighlight();
    gotoHit(0);
  }
}

function restoreSpan(span) {
  if (span.dataset.orig !== undefined) {
    span.textContent = span.dataset.orig;
    delete span.dataset.orig;
  }
}

function clearSearchHighlights() {
  for (const rec of state.pages) {
    rec.textLayer.querySelectorAll('span[data-orig]').forEach(restoreSpan);

    rec.textLayer.querySelectorAll('mark.hl').forEach(m => {
      const sp = m.closest('span');
      if (sp) restoreSpan(sp);
    });
  }
  state.searchHits = [];
  state.searchHitsByPage = new Map();
  state.hitIndex = -1;
}

function findSpanForItem(rec, itemIndex) {
  if (!rec || !rec.textLayer) return null;
  return rec.textLayer.querySelector(`span[data-item-index="${itemIndex}"]`);
}

function paintHitsOnPage(rec, hit) {
  if (!rec || !rec.rendered) return;

  const byItem = new Map();
  hit.parts.forEach((p, idx) => {
    if (!byItem.has(p.itemIndex)) byItem.set(p.itemIndex, []);
    byItem.get(p.itemIndex).push({ ...p, isFirst: idx === 0 });
  });

  for (const [itemIndex, segs] of byItem) {
    const span = findSpanForItem(rec, itemIndex);
    if (!span) continue;
    const orig = span.dataset.orig !== undefined ? span.dataset.orig : span.textContent;
    span.dataset.orig = orig;

    let html = escapeHtml(orig);
    [...segs].sort((a, b) => b.start - a.start).forEach(seg => {
      const inner = escapeHtml(orig.slice(seg.start, seg.end));
      const cls = seg.isFirst ? 'hl start' : 'hl';
      html = html.slice(0, seg.start) +
             `<mark class="${cls}" data-seq="${hit.seq}">${inner}</mark>` +
             html.slice(seg.end);
    });
    span.innerHTML = html;
  }
}

function applySearchHighlight() {
  for (const rec of state.pages) {
    rec.textLayer.querySelectorAll('span[data-orig]').forEach(restoreSpan);
  }
  for (const hit of state.searchHits) {
    paintHitsOnPage(state.pages[hit.pageIndex], hit);
  }
  markCurrentHit();
}

function markCurrentHit() {
  document.querySelectorAll('.text-layer mark.cur').forEach(m => m.classList.remove('cur'));
  if (state.hitIndex < 0 || !state.searchHits.length) return;
  const hit = state.searchHits[state.hitIndex];
  const rec = state.pages[hit.pageIndex];
  if (!rec || !rec.rendered) return;
  const mark = rec.textLayer.querySelector(`mark.hl[data-seq="${hit.seq}"]`);
  if (mark) mark.classList.add('cur');
}

function gotoHit(index) {
  const n = state.searchHits.length;
  if (!n) return;
  state.hitIndex = ((index % n) + n) % n;
  const hit = state.searchHits[state.hitIndex];

  els.searchCount.textContent = `${state.hitIndex + 1} / ${n}`;

  const rec = state.pages[hit.pageIndex];
  if (!rec) return;

  if (!rec.rendered) renderPage(rec);

  let tries = 0;
  const locate = () => {
    const mark = rec.textLayer.querySelector(`mark.hl[data-seq="${hit.seq}"]`);
    if (mark) {
      markCurrentHit();
      const mr = mark.getBoundingClientRect();
      const vr = els.viewer.getBoundingClientRect();
      const outside = mr.top < vr.top + 50 || mr.bottom > vr.bottom - 50;
      if (outside) {
        els.viewer.scrollBy({
          top: mr.top - vr.top - vr.height / 2,
          behavior: 'smooth',
        });
      }
      return;
    }
    tries += 1;
    if (tries < 20) {
      setTimeout(locate, 100);
    } else {

      goToPage(hit.pageNum, true);
      markCurrentHit();
    }
  };
  locate();
}

let pendingSel = null;
let popAnnotId = null;
let currentAnnotColorHex = '#fbbf24';

let pickedAnnotColor = null;
let menuBusy = false;

let selMenuTimer = null;

function hideSelMenu() {
  if (selMenuTimer) { clearTimeout(selMenuTimer); selMenuTimer = null; }
  if (els.selMenu) els.selMenu.hidden = true;
}

function showSelMenu(rect) {
  const menu = els.selMenu;
  if (!menu) return;
  menu.hidden = false;

  const box = menu.getBoundingClientRect();
  const mw = box.width || menu.offsetWidth || 300;
  const mh = box.height || menu.offsetHeight || 34;

  const vr = els.viewer.getBoundingClientRect();

  const sx = els.viewer.scrollLeft;
  const sy = els.viewer.scrollTop;

  const selLeft = rect.left - vr.left + sx;
  const selTop = rect.top - vr.top + sy;
  const selBottom = rect.bottom - vr.top + sy;

  const viewTop = sy + 6;
  const viewBottom = sy + vr.height - 6;

  const GAP = 8;
  const EDGE = 6;

  const minLeft = sx + EDGE;
  const maxLeft = sx + Math.max(EDGE, vr.width - mw - EDGE);
  let left = selLeft + rect.width / 2 - mw / 2;
  left = Math.min(Math.max(left, minLeft), maxLeft);

  const above = selTop - mh - GAP;
  const below = selBottom + GAP;

  let top;
  if (above >= viewTop) {
    top = above;
  } else if (below + mh <= viewBottom) {
    top = below;
  } else {
    top = Math.min(Math.max(above, viewTop), viewBottom - mh);
  }
  top = Math.min(Math.max(top, viewTop), viewBottom - mh);

  menu.style.left = left + 'px';
  menu.style.top = top + 'px';

  if (selMenuTimer) clearTimeout(selMenuTimer);
  selMenuTimer = setTimeout(() => {
    if (menuBusy) return;
    hideSelMenu();
    pendingSel = null;
  }, 6000);
}

function onSelectionChange() {

  if (menuBusy) return;

  if (editState.on) return;

  const sel = window.getSelection();
  if (!sel || sel.isCollapsed || !sel.rangeCount) {

    if (!pendingSel) hideSelMenu();
    return;
  }
  const text = sel.toString().trim();
  if (!text) { hideSelMenu(); return; }

  const range = sel.getRangeAt(0);
  if (!els.viewer.contains(range.commonAncestorContainer)) { hideSelMenu(); return; }

  const anchors = selectionToAnchors();
  if (!anchors) { hideSelMenu(); return; }
  pendingSel = anchors;

  let anchorRect = null;
  try {
    const rects = range.getClientRects();
    if (rects && rects.length) {
      const first = rects[0];

      const whole = range.getBoundingClientRect();
      anchorRect = {
        left: whole.left, width: whole.width,
        top: first.top, bottom: first.bottom,
      };
    }
  } catch (e) {  }
  showSelMenu(anchorRect || range.getBoundingClientRect());
}

function finishMenuAction() {
  hideSelMenu();
  pendingSel = null;
  try { window.getSelection()?.removeAllRanges(); } catch (e) {  }
}

let dragState = null;
let moveState = null;
let resizeState = null;

let nativeMove = null;
let textPopInfo = null;
let objBarId = null;

const MOVE_THRESHOLD = 3;

let marquee = null;

function objectScreenRect(o, rec) {
  const b = objectBox(o);
  if (!b) return null;
  const r = rec.wrap.getBoundingClientRect();
  const ps = pageSize(o.page);
  if (!(ps.width > 0) || !(ps.height > 0)) return null;

  const nx = b.x0 / ps.width;
  const ny = 1 - b.y1 / ps.height;
  const nw = b.w / ps.width;
  const nh = b.h / ps.height;
  const s = normToScreen(rec, nx, ny, nw, nh);
  return {
    left: r.left + s.left,
    right: r.left + s.left + s.width,
    top: r.top + s.top,
    bottom: r.top + s.top + s.height,
  };
}

function finishMarquee(e) {
  const m = marquee;
  marquee = null;
  if (m && m.el) m.el.remove();
  if (!m || !m.moved) return;

  const x0 = Math.min(m.startX, e.clientX);
  const x1 = Math.max(m.startX, e.clientX);
  const y0 = Math.min(m.startY, e.clientY);
  const y1 = Math.max(m.startY, e.clientY);

  const hits = [];
  for (const o of editState.objects) {
    if (o.page !== m.rec.num) continue;
    const b = objectScreenRect(o, m.rec);
    if (!b) continue;
    if (b.right < x0 || b.left > x1 || b.bottom < y0 || b.top > y1) continue;
    hits.push(o.id);
  }
  setSelection(hits);
  repaintEdits();
  const first = hits.length
    ? editState.objects.find(o => o.id === hits[hits.length - 1]) : null;
  if (first) showObjBar(m.rec, first);
  else hideObjBar();
}

function updateMarquee(e) {
  const m = marquee;
  if (!m) return;
  const dx = Math.abs(e.clientX - m.startX);
  const dy = Math.abs(e.clientY - m.startY);
  if (!m.moved) {
    if (dx < 4 && dy < 4) return;
    m.moved = true;
    const el = document.createElement('div');
    el.className = 'marquee';
    document.body.appendChild(el);
    m.el = el;
    hideObjBar();
  }
  const left = Math.min(m.startX, e.clientX);
  const top = Math.min(m.startY, e.clientY);
  m.el.style.left = left + 'px';
  m.el.style.top = top + 'px';
  m.el.style.width = dx + 'px';
  m.el.style.height = dy + 'px';
}

function pageAt(clientX, clientY) {
  for (const rec of state.pages) {
    const r = rec.wrap.getBoundingClientRect();
    if (clientX >= r.left && clientX <= r.right &&
        clientY >= r.top && clientY <= r.bottom) {
      return rec;
    }
  }
  return null;
}

function showObjBar(rec, obj) {
  const bar = els.objBar;
  if (!bar) return;

  if (!obj) { hideObjBar(); return; }

  const names = { whiteout: t('涂白块'), text: t('文字'), rect: t('矩形'),
                  ellipse: t('椭圆'), line: t('直线'), replace: t('替换文字'),
                  image: t('图片') };

  const multi = editState.selectedIds.length > 1;
  if (els.objBarName) {
    els.objBarName.textContent = multi
      ? t('{n} 个对象', { n: editState.selectedIds.length })
      : (names[obj.kind] || t('对象'));
  }

  if (els.objBarAlign) els.objBarAlign.hidden = !multi;
  if (els.objBarFront) els.objBarFront.hidden = multi;
  if (els.objBarBack) els.objBarBack.hidden = multi;
  objBarId = obj.id;

  const r = rec.wrap.getBoundingClientRect();

  const boxes = (multi ? selectedObjects() : [obj])
    .filter(o => o.page === obj.page)
    .map(o => objectBox(o)).filter(Boolean);
  const ps = pageSize(obj.page);
  let anchorLeft = r.left, anchorTop = r.top;
  if (boxes.length && ps.width > 0 && ps.height > 0) {
    const x0 = Math.min(...boxes.map(b => b.x0));
    const x1 = Math.max(...boxes.map(b => b.x1));
    const y0 = Math.min(...boxes.map(b => b.y0));
    const y1 = Math.max(...boxes.map(b => b.y1));
    const sb = normToScreen(rec, x0 / ps.width, 1 - y1 / ps.height,
                            (x1 - x0) / ps.width, (y1 - y0) / ps.height);
    anchorLeft = r.left + sb.left + sb.width / 2;
    anchorTop = r.top + sb.top;
  }

  const vr = els.viewer.getBoundingClientRect();
  const sx = els.viewer.scrollLeft;
  const sy = els.viewer.scrollTop;

  bar.hidden = false;
  const bw = bar.offsetWidth || 180;
  const bh = bar.offsetHeight || 30;

  let left = anchorLeft - vr.left + sx - bw / 2;
  left = Math.min(Math.max(left, sx + 6),
                  sx + Math.max(6, vr.width - bw - 6));

  let top = anchorTop - vr.top + sy - bh - 8;
  const viewTop = sy + 6;
  if (top < viewTop) top = anchorTop - vr.top + sy + 8;
  top = Math.min(Math.max(top, viewTop),
                 sy + Math.max(6, vr.height - bh - 6));

  bar.style.left = left + 'px';
  bar.style.top = top + 'px';
}

function refreshObjBar() {
  const o = editState.objects.find(x => x.id === editState.selectedId);
  if (!o) { hideObjBar(); return; }
  const rec = state.pages.find(p => p.num === o.page);
  if (rec) showObjBar(rec, o);
  else hideObjBar();
}

function hideObjBar() {
  objBarId = null;
  if (els.objBar) els.objBar.hidden = true;
}

function onEditDoubleClick(e) {
  if (!editState.on || editState.tool !== 'select') return;
  if (!e.target.closest('.page')) return;
  const rec = pageAt(e.clientX, e.clientY);
  if (!rec) return;
  const obj = hitTest(rec, e.clientX, e.clientY);
  if (!obj) return;
  if (obj.kind === 'text') {
    e.preventDefault();
    openTextPop(rec, e.clientX, e.clientY, obj);
  } else if (obj.kind === 'replace') {

    e.preventDefault();
    openReplacePop(obj, e.clientX, e.clientY);
  }
}

function syncNativeLayer(rec) {
  const on = editState.on && editState.tool === 'select';
  natState.on = on;
  if (!on) { paintPageNative(rec); return; }
  ensurePageObjects(rec.num).then(() => {

    if (rec.rendered && editState.on && editState.tool === 'select') {
      paintPageNative(rec);
    }
  });
}

function repaintNativeLayers() {
  natState.on = editState.on && editState.tool === 'select';

  if (!natState.on && natState.sel) clearNativeSelection();
  for (const rec of state.pages) {
    if (!rec.rendered) continue;
    if (!natState.on) { paintPageNative(rec); continue; }

    ensurePageObjects(rec.num).then(() => paintPageNative(rec));
  }
}

function onEditMouseDown(e) {
  if (!editState.on || !editState.tool) return;
  if (e.button !== 0) return;

  const handle = e.target.closest('.ed-handle');
  if (handle) {
    if (editState.tool !== 'select') return;
    const obj = editState.objects.find(o => o.id === handle.dataset.id);
    const hrec = pageAt(e.clientX, e.clientY);
    if (!obj || !hrec) return;
    e.preventDefault();
    const hr = hrec.wrap.getBoundingClientRect();
    const hps = pageSize(hrec.num);
    let orig, box = null;
    if (obj.kind === 'line') {
      orig = { x: obj.x, y: obj.y, x2: obj.x2, y2: obj.y2 };
    } else if (obj.kind === 'text') {
      const b = obj._box;
      if (!b || !(b.w > 0) || !(b.h > 0)) return;
      box = { x: b.x * hps.width, y: hps.height * (1 - b.y - b.h),
              w: b.w * hps.width, h: b.h * hps.height };
      orig = { x: obj.x, y: obj.y, size: obj.size || 12 };
    } else {
      orig = { x: obj.x, y: obj.y, w: obj.w, h: obj.h };
    }
    resizeState = {
      id: obj.id,
      kind: obj.kind,
      rec: hrec,
      corner: handle.dataset.corner,
      startX: e.clientX,
      startY: e.clientY,
      orig,
      box,
      rw: hr.width,
      rh: hr.height,
      pw: hps.width,
      ph: hps.height,
      rot: state.rotation || 0,
    };
    hideObjBar();
    return;
  }

  if (!e.target.closest('.page')) return;

  closeTextPop();

  const rec = pageAt(e.clientX, e.clientY);
  if (!rec) return;

  const tool = editState.tool;

  if (tool === 'para') {
    e.preventDefault();
    openParaPop(rec, e.clientX, e.clientY);
    return;
  }

  if (tool === 'select') {
    const obj = hitTest(rec, e.clientX, e.clientY);

    if (obj) clearFieldSelection();

    if (obj && e.shiftKey) {
      toggleSelection(obj.id);
      repaintEdits();
      showObjBar(rec, obj);
      return;
    }

    if (!obj) {

      const nat = hitTestNative(rec, e.clientX, e.clientY);
      if (nat) {
        e.preventDefault();
        clearSelection();
        clearFieldSelection();
        hideObjBar();
        repaintEdits();
        selectNative(rec, nat);
        const op = opFor(rec.num, nat.index);
        nativeMove = {
          rec,
          obj: nat,
          startX: e.clientX,
          startY: e.clientY,
          moved: false,

          locked: !!(op && op.action === 'delete') || nat.movable === false,
        };
        return;
      }
      clearSelection();
      clearFieldSelection();
      repaintEdits();
      hideObjBar();
      marquee = {
        rec,
        startX: e.clientX,
        startY: e.clientY,
        box: rec.wrap.getBoundingClientRect(),
        el: null,
        moved: false,
      };
      return;
    }

    if (!isSelected(obj.id)) setSelection([obj.id]);
    else editState.selectedId = obj.id;

    repaintEdits();
    showObjBar(rec, obj);

    const r = rec.wrap.getBoundingClientRect();
    const ps = pageSize(rec.num);

    const group = selectedObjects().map(o => ({
      id: o.id, ox: o.x, oy: o.y, ox2: o.x2, oy2: o.y2,
    }));
    moveState = {
      id: obj.id,
      rec,
      startX: e.clientX,
      startY: e.clientY,
      group,
      rw: r.width,
      rh: r.height,
      pw: ps.width,
      ph: ps.height,
      moved: false,
    };
    return;
  }

  e.preventDefault();

  hideObjBar();

  if (tool === 'text') {
    openTextPop(rec, e.clientX, e.clientY);
    return;
  }

  dragState = {
    rec,
    page: rec.num,
    start: { x: e.clientX, y: e.clientY },
    tool,
    color: currentColor(),
  };
  document.body.classList.add('dragging-edit');
}

function dragMoveObject(e) {
  const st = moveState;
  const dxs = e.clientX - st.startX;
  const dys = e.clientY - st.startY;

  if (!st.moved) {
    if (Math.abs(dxs) < MOVE_THRESHOLD && Math.abs(dys) < MOVE_THRESHOLD) {
      return;
    }
    st.moved = true;
    hideObjBar();
  }

  const d = dragDeltaToPdf(dxs, dys, st.rw, st.rh, st.pw, st.ph, state.rotation || 0);

  for (const g of st.group) {
    updateObject(g.id, movedPosition(
      { x: g.ox, y: g.oy, x2: g.ox2, y2: g.oy2 }, d));
  }
}

function dragNativeObject(e) {
  const st = nativeMove;
  if (st.locked) return;
  const dx = e.clientX - st.startX;
  const dy = e.clientY - st.startY;
  if (!st.moved) {
    if (Math.abs(dx) < MOVE_THRESHOLD && Math.abs(dy) < MOVE_THRESHOLD) return;
    st.moved = true;
    hideBar();
    document.body.classList.add('dragging-edit');
  }
  previewMove(st.rec, st.obj.index, dx, dy);
}

function dragResizeObject(e) {
  const st = resizeState;
  const dxs = e.clientX - st.startX;
  const dys = e.clientY - st.startY;

  const d = dragDeltaToPdf(dxs, dys, st.rw, st.rh, st.pw, st.ph,
                           st.rot != null ? st.rot : (state.rotation || 0));

  if (st.kind === 'line') {

    updateObject(st.id, movedLineEndpoint(st.orig, st.corner, d));
    return;
  }
  if (st.kind === 'text') {

    const next = resizedTextBox(st.orig, st.box, st.corner, d);
    if (next) updateObject(st.id, next);
    return;
  }

  const lock = editState.keepRatio || e.shiftKey;
  updateObject(st.id, resizedRect(st.orig, st.corner, d, lock));
}

function onEditMouseMove(e) {
  if (nativeMove) { dragNativeObject(e); return; }
  if (marquee) { updateMarquee(e); return; }
  if (resizeState) { dragResizeObject(e); return; }
  if (moveState) { dragMoveObject(e); return; }
  if (!dragState) return;
  const { rec, page, start, tool, color } = dragState;

  const opts = { color, lineWidth: tool === 'line' ? 1.5 : 1, fill: false };

  const temp = tool === 'line'
    ? makeLineObject(rec, page, start, { x: e.clientX, y: e.clientY }, opts)
    : makeRectObject(rec, page, start, { x: e.clientX, y: e.clientY },
                     tool, opts);

  if (tool === 'line') {
    temp._norm = {
      x: temp.x / pageSize(page).width,
      y: 1 - temp.y / pageSize(page).height,
      x2: temp.x2 / pageSize(page).width,
      y2: 1 - temp.y2 / pageSize(page).height,
    };
  } else {
    const { width, height } = pageSize(page);
    temp._norm = {
      x: temp.x / width,
      y: 1 - (temp.y + temp.h) / height,
      w: temp.w / width,
      h: temp.h / height,
    };
  }

  editState.tempShape = temp;
  paintPageEdits(rec);
}

function onEditMouseUp(e) {

  if (nativeMove) {
    const st = nativeMove;
    nativeMove = null;
    document.body.classList.remove('dragging-edit');
    if (st.moved && !st.locked) {
      const op = commitMove(st.rec, st.obj, e.clientX - st.startX, e.clientY - st.startY);
      paintPageNative(st.rec);
      selectNative(st.rec, st.obj);
      if (op) toast(t('已移动'), 900);
    } else {
      selectNative(st.rec, st.obj);
    }
    return;
  }
  if (marquee) { finishMarquee(e); return; }

  if (resizeState) {
    const st = resizeState;
    resizeState = null;
    const obj = editState.objects.find(o => o.id === st.id);
    if (obj) showObjBar(st.rec, obj);
    toast(t('已缩放'), 900);
    return;
  }

  if (moveState) {
    const st = moveState;
    moveState = null;
    if (st.moved) {
      const obj = editState.objects.find(o => o.id === st.id);
      if (obj) showObjBar(st.rec, obj);
      toast(t('已移动'), 900);
    }
    return;
  }
  if (!dragState) return;
  const { rec, page, start, tool, color } = dragState;
  dragState = null;
  document.body.classList.remove('dragging-edit');

  const dx = Math.abs(e.clientX - start.x);
  const dy = Math.abs(e.clientY - start.y);

  if (tool !== 'line' && dx < 4 && dy < 4) {
    editState.tempShape = null;
    paintPageEdits(rec);
    return;
  }

  const opts = { color, lineWidth: tool === 'line' ? 1.5 : 1, fill: false };
  let obj;
  if (tool === 'line') {
    obj = makeLineObject(rec, page, start, { x: e.clientX, y: e.clientY }, opts);
    if (Math.hypot(e.clientX - start.x, e.clientY - start.y) < 5) {
      editState.tempShape = null;
      paintPageEdits(rec);
      return;
    }
  } else {
    obj = makeRectObject(rec, page, start, { x: e.clientX, y: e.clientY },
                         tool, opts);
  }

  editState.tempShape = null;
  const created = addObject(obj);

  setTool('select');

  setSelection([created.id]);
  showObjBar(rec, created);
  repaintEdits();

  if (tool === 'replace') {
    toast(t('已框选替换区域，请输入要替换成的新文字'), 2600);
    openReplacePop(created, e.clientX, e.clientY);
    return;
  }
  const label = { whiteout: t('涂白'), rect: t('矩形'), ellipse: t('椭圆'),
                  line: t('直线'), redact: t('涂黑区域') }[tool] || t('对象');

  if (tool === 'redact') {
    toast(t('已标记涂黑区域，点「涂黑并另存为…」才会真正删除文字'), 3200);
  } else {
    toast(t('已添加{label}', { label }), 1000);
  }
}

let paraPopInfo = null;
const paraCache = new Map();

async function fetchParagraphs(page) {

  const src = state.contentPath || state.filePath;
  const key = `${src}|${page}`;
  if (paraCache.has(key)) return paraCache.get(key);
  const q = new URLSearchParams({ path: src, page: String(page) });
  const r = await fetch('/api/paragraphs?' + q.toString());
  if (!r.ok) {
    let msg = t('取段落失败 ({status})', { status: r.status });
    try { const j = await r.json(); const m2 = errText(j); if (m2) msg = m2; } catch (e) {  }
    throw new Error(msg);
  }
  const data = await r.json();
  const list = data.paragraphs || [];
  paraCache.set(key, list);
  return list;
}

function itemRectPdf(item) {
  const tfm = item.transform || [1, 0, 0, 1, 0, 0];
  const h = Math.abs(Math.hypot(tfm[2], tfm[3])) || 10;
  const w = Math.abs(item.width || 0);
  return [tfm[4], tfm[5], tfm[4] + w, tfm[5] + h];
}

function joinItemsByLines(picked) {
  if (!picked.length) return '';
  picked.sort((a, b) => (b.y - a.y) || (a.x - b.x));
  const lines = [];
  for (const it of picked) {
    const cur = lines[lines.length - 1];
    if (cur && Math.abs(it.y - cur.y) <= 3) {
      cur.items.push(it);
    } else {
      lines.push({ y: it.y, items: [it] });
    }
  }
  return lines
    .map(l => l.items.sort((a, b) => a.x - b.x).map(i => i.str).join(''))
    .join('\n');
}

function pageTextFromDom(rec) {
  const tc = rec && rec.textContent;
  if (!tc || !tc.items) return '';
  const picked = [];
  for (const it of tc.items) {
    if (!it.str) continue;
    const r = itemRectPdf(it);
    picked.push({ y: r[1], x: r[0], str: it.str });
  }
  return joinItemsByLines(picked);
}

function paragraphTextFromDom(rec, box) {
  const tc = rec && rec.textContent;
  if (!tc || !tc.items) return '';
  const picked = [];
  for (const it of tc.items) {
    if (!it.str) continue;
    const r = itemRectPdf(it);
    const cx = (r[0] + r[2]) / 2;
    const cy = (r[1] + r[3]) / 2;
    if (cx >= box.x0 - 2 && cx <= box.x1 + 2 &&
        cy >= box.y0 - 2 && cy <= box.y1 + 2) {
      picked.push({ y: r[1], x: r[0], str: it.str });
    }
  }
  if (!picked.length) return '';

  return joinItemsByLines(picked);
}

function flashParaRange(rec, p, label) {
  const { width: pw, height: ph } = pageSize(rec.num);
  if (!pw || !ph || !rec.wrap) return;
  const topPct = (1 - p.y1 / ph) * 100;
  const el = document.createElement('div');
  el.className = 'para-flash';
  el.style.left = (p.x0 / pw * 100) + '%';
  el.style.width = (Math.max(0, p.x1 - p.x0) / pw * 100) + '%';
  el.style.top = topPct + '%';
  el.style.height = (Math.max(0, p.y1 - p.y0) / ph * 100) + '%';
  if (label) {
    const tag = document.createElement('span');
    tag.className = 'para-flash-tag' + (topPct < 6 ? ' inside' : '');
    tag.textContent = label;
    el.appendChild(tag);
  }
  rec.wrap.appendChild(el);
  setTimeout(() => el.remove(), 2300);
}

function flashBoxes(pageNum, boxes) {
  const rec = state.pages[pageNum - 1];
  if (!rec || !boxes || !boxes.length) return;
  boxes.slice(0, 40).forEach(b => flashParaRange(rec, b, null));
}

function noFilePath() {
  if (state.filePath) return false;
  toast(t(state.pdf ? '这份文件没有磁盘副本，暂时不能编辑'
                    : '请先打开一个文档'), 1600);
  return true;
}

async function openInlineEditAt(rec, clientX, clientY) {
  if (noFilePath()) return;

  const r = rec.wrap.getBoundingClientRect();
  if (!r.width || !r.height) return;
  const { width: pw, height: ph } = pageSize(rec.num);
  const px = ((clientX - r.left) / r.width) * pw;
  const py = ph * (1 - (clientY - r.top) / r.height);

  let list;
  try {
    list = await fetchParagraphs(rec.num);
  } catch (e) {
    toast(e.message || t('取段落失败'), 3200);
    return;
  }

  const hit = list.find(p => px >= p.x0 - 2 && px <= p.x1 + 2 &&
                             py >= p.y0 - 2 && py <= p.y1 + 2);
  if (!hit) {

    return;
  }

  if (hit.table_like) return openParaPop(rec, clientX, clientY);

  if (hit.needs_text || !Array.isArray(hit.rows) || !hit.rows.length) {
    return openParaPop(rec, clientX, clientY);
  }

  const ok = beginInlineEdit(rec.wrap, hit, {
    pw, ph,
    onCommit: async (text) => {

      try {
        const res = await reflowParagraph(rec.num, hit.index, text, null, null, null);
        if (res) await applyStagePreview(res);
      } catch (e) {
        toast(t('刷新预览失败：{v}', { v: (e && e.message) || e }), 6000);
      }
    },
    onCancel: () => toast(t('已放弃这次修改'), 1500),
  });
  if (!ok) return openParaPop(rec, clientX, clientY);
}

async function openParaPop(rec, clientX, clientY) {
  if (noFilePath()) return;

  const r = rec.wrap.getBoundingClientRect();
  if (!r.width || !r.height) return;
  const nx = (clientX - r.left) / r.width;
  const ny = (clientY - r.top) / r.height;
  const { width: pw, height: ph } = pageSize(rec.num);
  const px = nx * pw;
  const py = ph * (1 - ny);

  let list;
  try {
    list = await fetchParagraphs(rec.num);
  } catch (e) {
    toast(e.message || t('取段落失败'), 3200);
    return;
  }

  const hit = list.find(p => px >= p.x0 - 2 && px <= p.x1 + 2 &&
                             py >= p.y0 - 2 && py <= p.y1 + 2);
  if (!hit) {
    toast(t('这里没有可编辑的段落（点正文里的任意一行试试）'), 2800);
    return;
  }

  if (hit.table_like) {
    const cell = (hit.cells || []).find(c =>
      px >= c.x0 - 2 && px <= c.x1 + 2 && py >= c.y0 - 2 && py <= c.y1 + 2);
    if (!cell) {
      flashParaRange(rec, hit, t('表格区域（{cols} 列）· 请点具体的格子', { cols: hit.cols }));
      return;
    }
    flashParaRange(rec, cell,
                   t('第 {v} 行 第 {v2} 列', { v: cell.row + 1, v2: cell.col + 1 }));

    const rightCell = (hit.cells || [])
      .filter(c => c.row === cell.row && c.x0 > cell.x0 + 1.0)
      .sort((a, b) => a.x0 - b.x0)[0] || null;
    paraPopInfo = {
      page: rec.num,
      para: hit.index,
      cell: [cell.row, cell.col],

      gid: (cell.gid != null ? cell.gid : cell.row),

      col: cell.col,
      mergeRight: rightCell,

      orig: cell.text || null,
      pageText: null,
    };
    if (els.paraDropRow) {
      els.paraDropRow.hidden = false;
      els.paraDropRow.textContent = t('删掉第 {v} 行', { v: cell.row + 1 });
    }
    if (els.paraInsertBelow) els.paraInsertBelow.hidden = false;
    if (els.paraInsertAbove) {
      els.paraInsertAbove.hidden = false;

      els.paraInsertAbove.textContent = cell.row === 0 ? t('加表头') : t('上插一行');
    }
    if (els.paraMergeRight) {
      els.paraMergeRight.hidden = !rightCell;
      els.paraMergeRight.textContent = t('合并右格');
    }
    if (els.paraPage) els.paraPage.textContent = t('第 {num} 页', { num: rec.num });
    if (els.paraTip) {
      els.paraTip.textContent =
        t('表格 第 {v} 行 · 第 {v2} 列 · 字号 {size}', { v: cell.row + 1, v2: cell.col + 1, size: hit.size });
    }
    if (els.paraText) els.paraText.value = cell.text || '';
    updateParaCount();
    const cbox = els.paraEdit;
    if (!cbox) return;
    cbox.hidden = false;
    cbox.scrollIntoView({ block: 'nearest' });
    els.paraText && els.paraText.focus();
    return;
  }

  let paraText = hit.text || '';
  let usedDom = false;
  if (!paraText && rec.textContent) {
    paraText = paragraphTextFromDom(rec, hit);
    usedDom = !!paraText;
  }
  if (!paraText) {
    toast(t('这篇文档的字体没有 ToUnicode，且没能解出这一段文字，暂时无法编辑'), 4200);
    return;
  }

  paraPopInfo = {
    page: rec.num,
    para: hit.index,

    gid: null,

    orig: usedDom ? paraText : null,

    pageText: usedDom ? pageTextFromDom(rec) : null,
  };
  if (els.paraDropRow) els.paraDropRow.hidden = true;
  if (els.paraInsertBelow) els.paraInsertBelow.hidden = true;
  if (els.paraInsertAbove) els.paraInsertAbove.hidden = true;
  if (els.paraMergeRight) els.paraMergeRight.hidden = true;
  if (els.paraPage) els.paraPage.textContent = t('第 {num} 页', { num: rec.num });
  if (els.paraTip) {
    els.paraTip.textContent =
      t('第 {v} 段 · {lines} 行 · 字号 {size}', { v: hit.index + 1, lines: hit.lines, size: hit.size }) +
      (usedDom ? t('　原文由页面文字补全') : '');
  }
  if (els.paraText) els.paraText.value = paraText;
  updateParaCount();

  const box = els.paraEdit;
  if (!box) return;
  box.hidden = false;

  box.scrollIntoView({ block: 'nearest' });
  els.paraText && els.paraText.focus();
}

function updateParaCount() {
  if (!els.paraCount) return;

  const text = (els.paraText && els.paraText.value) || '';

  const n = [...text.replace(/\s/g, '')].length;
  els.paraCount.textContent = t('{n} 字', { n });
}

async function reloadContentFrom(path) {
  const keepPage = state.currentPage;
  const keepScroll = els.viewer.scrollTop;

  const task = pdfjsLib.getDocument({
    url: '/api/file?path=' + encodeURIComponent(path),
    rangeChunkSize: 262144,

    ...(state.exportPassword ? { password: state.exportPassword } : {}),
  });
  const pdf = await task.promise;

  if (state.observer) { state.observer.disconnect(); state.observer = null; }
  state.pdf = pdf;
  state.pageCount = pdf.numPages;
  els.pageTotal.textContent = '/ ' + pdf.numPages;
  els.pageInput.max = pdf.numPages;

  paraCache.clear();
  state.searchHits = [];
  state.searchHitsByPage = new Map();
  state.hitIndex = -1;

  await buildPages();
  syncBlankPages();
  setupObserver();
  repaintEdits();
  if (editState.on) refreshPagePanel();
  buildThumbs();
  buildOutline();

  await goToPage(Math.min(keepPage, pdf.numPages));
  els.viewer.scrollTop = keepScroll;

  if (state.contentPath) {
    try {
      const info = await api('/api/pdfinfo?path=' +
        encodeURIComponent(state.contentPath));
      editState.pageInfo = info.pages || [];
    } catch (e) {
      console.warn(t('刷新页面尺寸失败：'), e.message);
    }
  }
  updateProgressMarkers();
  return pdf;
}

async function applyStagePreview(res) {
  showLoading(t('正在刷新预览…'));
  try {
    await reloadContentFrom(res.stagePath);
    updateStageBar();
  } catch (e) {
    toast(t('刷新预览失败：') + ((e && e.message) || e), 6000);
    hideLoading();
    return;
  }
  hideLoading();

  const repaired = res.mode === 'repair';
  const merged = !!res.merged;
  let msg = repaired ? t('已替换文字（版面未动）')
    : (merged ? t('已合并单元格') : t('已更新预览'));
  if (res.linesBefore != null && res.linesAfter != null &&
      res.linesBefore !== res.linesAfter) {
    msg += t('（{linesBefore} 行 → {linesAfter} 行）', { linesBefore: res.linesBefore, linesAfter: res.linesAfter });
  }
  if (res.rowFlow) {

    msg += t('，整行（{rows} 行）已搬到第 {page} 页', { rows: res.rowFlow.rows || 1, page: res.rowFlow.toPage });
  } else {
    if (res.pages > 1) msg += t('，跨 {pages} 页续排', { pages: res.pages });
    if (res.newPages > 0) msg += t('，新增 {newPages} 页', { newPages: res.newPages });
  }
  if (res.shrunk) {

    msg += t('（这一格放不下，已自动缩小到 {pct}% 字号）', { pct: Math.round(res.shrunk * 100) });
  }
  if (!repaired && !merged) {

    msg += t('　（这段改动较大，已重排）');
  }

  const staleRedact = repaired ? 0 : redactCount();
  if (staleRedact > 0) {
    msg += t('　⚠ 版面已变，之前画的 {staleRedact} 处涂黑框请重画', { staleRedact });
  }

  if (res.fallback) {

    msg += t('　⚠ 这些字用了替代字体，字形会与原文不同：{fallback}', { fallback: res.fallback });
    toast(msg, 9000);
  } else if (repaired) {
    toast(msg + t('。满意就点顶部「保存为 PDF」'), 2400);
  } else {
    toast(msg + t('。满意就点顶部「保存为 PDF」'), 3600);
  }
}

async function undoStagePreview() {
  if (!state.stage || !state.stage.id) return false;
  let j = {};
  let r = null;
  try {
    r = await fetch('/api/stage/undo', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: state.stage.id }),
    });
    j = await r.json().catch(() => ({}));
  } catch (e) {
    toast(t('撤销失败：') + ((e && e.message) || e), 4000);
    return false;
  }
  if (!r.ok) {

    if (r.status === 400 && !errText(j)) return false;
    if (r.status === 400) { toast(errText(j), 2200); return true; }
    toast(errText(j) || t('撤销失败'), 4000);
    return false;
  }
  showLoading(t('正在退回上一版…'));
  try {
    state.stage.path = j.stagePath;
    await reloadContentFrom(j.stagePath);
    updateStageBar();
    toast(t('已退回上一版预览') + (j.remaining > 0 ? t('（还能退 {remaining} 步）', { remaining: j.remaining }) : ''), 2200);
  } catch (e) {
    toast(t('刷新预览失败：') + ((e && e.message) || e), 5000);
  } finally {
    hideLoading();
  }
  return true;
}

setStageUndoHandler(undoStagePreview);

function updateStageBar(saved = false) {
  const bar = els.stageBar;
  if (!bar) return;
  const has = !!state.stage.id;

  setStagePresent(has);
  bar.hidden = !has && !saved;
  bar.classList.toggle('is-saved', !!saved);
  if (els.stageText) {

    els.stageText.textContent = saved ? t('已保存')
      : state.noSource ? t('新文档 · 改动自动保存，要成品点「导出」')
        : t('预览中 · 改动尚未保存');
  }
  if (els.stageSave) els.stageSave.hidden = !!saved;
  if (els.stageDrop) els.stageDrop.hidden = !!saved;
  if (saved) {
    setTimeout(() => { if (!state.stage.id) bar.hidden = true; }, 4200);
  }
}

async function saveStagePreview() {
  const res = await exportPdf();
  if (res && res.ok) updateStageBar(true);
}

async function exitStagePreview() {
  await discardStage();

  const back = state.savedPath || state.filePath;
  state.contentPath = back;
  updateStageBar(false);
  showLoading(t('正在回到上次保存的版本…'));
  try {
    await reloadContentFrom(back);
    toast(t('已退出预览，画面回到上次保存的版本'), 2800);
  } catch (e) {
    toast(t('回到原文件失败：') + ((e && e.message) || e), 6000);
  } finally {
    hideLoading();
  }
}

function closeParaPop() {
  if (els.paraEdit) els.paraEdit.hidden = true;

  if (els.paraDropRow) els.paraDropRow.hidden = true;
  if (els.paraInsertBelow) els.paraInsertBelow.hidden = true;
  if (els.paraInsertAbove) els.paraInsertAbove.hidden = true;
  if (els.paraMergeRight) els.paraMergeRight.hidden = true;
  paraPopInfo = null;
}

async function confirmParaPop() {
  if (!paraPopInfo) return;
  const txt = (els.paraText && els.paraText.value) || '';
  if (!txt.trim()) {
    toast(t('文字不能为空。要整段删掉，请用涂黑工具'), 2600);
    return;
  }
  const info = paraPopInfo;
  const res = await reflowParagraph(info.page, info.para, txt,
                                    info.orig, info.pageText, info.cell);
  if (!res) return;

  closeParaPop();
  await applyStagePreview(res);
}

async function confirmInsertRow(where) {
  if (!paraPopInfo || paraPopInfo.gid == null) return;
  const info = paraPopInfo;
  const above = where === 'above';
  const ok = confirm(
    (above ? t('在上面插入一行？\\n\\n') : t('在下面插入一行？\\n\\n')) +
    t('· 新行是**这一行的副本**，插完直接点它、改掉里面的文字即可；\\n') +
    t('· {v}整体下移一行，表格补上边框；\n', { v: above ? t('这一行') : t('下面的内容') }) +
    (above ? t('· 在第一行上用它，就等于给表格加了一行表头；\\n') : '') +
    t('· 页底空间不够时会拒绝，不会把内容挤出页面。'));
  if (!ok) return;

  const res = await insertTableRow(info.page, info.para, info.gid, where);
  if (!res) return;
  closeParaPop();
  await applyStagePreview(res);
}

async function confirmDropRow() {
  if (!paraPopInfo || paraPopInfo.gid == null) return;
  const info = paraPopInfo;
  const preview = (els.paraText && els.paraText.value || '').trim();
  const shown = preview.length > 40 ? preview.slice(0, 40) + '…' : preview;
  const ok = confirm(
    t('删掉表格里的这一整行？\\n\\n') +
    t('这一行现在有：{v}\n', { v: shown ? t('「{text}」', { text: shown }) : t('（空行）') }) +
    t('· 整行的文字和它的下边框线一起消失（不只是这一格）；\\n') +
    t('· 下面的内容整体往上走，表格不留空洞；\\n') +
    t('· 想反悔请点预览条上的「撤销」。\\n\\n继续吗？'));
  if (!ok) return;

  const res = await dropTableRow(info.page, info.para, info.gid);
  if (!res) return;
  closeParaPop();
  await applyStagePreview(res);
}

async function confirmMergeRight() {
  if (!paraPopInfo || paraPopInfo.gid == null || paraPopInfo.mergeRight == null) return;
  const info = paraPopInfo;
  const shown = (info.orig || '').trim();
  const rightTxt = (info.mergeRight.text || '').trim().slice(0, 24);
  const ok = confirm(
    t('把这一格和右边的格子合并成一格？\n\n') +
    t('· 两格文字会拼在一起（{left} + {right}），按合并后的整列宽重新排版；\n',
      { left: shown ? t('「{text}」', { text: shown.slice(0, 24) }) : t('（空）'),
        right: t('「{text}」', { text: rightTxt || '…' }) }) +
    t('· 两格之间的竖分隔线会去掉（上下横线和其它行不动）；\n') +
    t('· 合并后这一格就是一格，以后双击它改的是整格文字；\n') +
    t('· 想反悔请点预览条上的「撤销」。\n\n继续吗？'));
  if (!ok) return;
  const res = await mergeTableCell(info.page, info.para, info.gid,
                                   info.col, info.orig);
  if (!res) return;
  closeParaPop();
  await applyStagePreview(res);
}

function openTextPop(rec, clientX, clientY, editing = null) {
  const pop = els.textPop;
  if (!pop) return;

  const vr = els.viewer.getBoundingClientRect();
  const r = rec.wrap.getBoundingClientRect();

  textPopInfo = {
    rec,
    page: rec.num,
    nx: (clientX - r.left) / (r.width || 1),
    ny: (clientY - r.top) / (r.height || 1),
    editingId: editing ? editing.id : null,
  };

  pop.hidden = false;

  if (els.tipText) els.tipText.value = editing ? (editing.text || '') : '';
  if (els.tipSize) {
    els.tipSize.value = String(editing ? (editing.size || 14) : 14);
  }

  const vw = window.innerWidth;
  const vh = window.innerHeight;
  let left = Math.max(8, Math.min(clientX, vw - 250));
  let top = clientY;
  if (top + 180 > vh) top = Math.max(8, vh - 190);
  pop.style.left = left + 'px';
  pop.style.top = top + 'px';

  setTimeout(() => els.tipText && els.tipText.focus(), 30);
}

function closeTextPop() {
  if (els.textPop) els.textPop.hidden = true;
  textPopInfo = null;

  if (els.tipText && document.activeElement === els.tipText) els.tipText.blur();
}

function textMargins(pageW, pageH) {
  return {
    mX: Math.max(12, pageW * 0.025),
    mTop: Math.max(18, pageH * 0.04),
    mBot: Math.max(30, pageH * 0.08),
  };
}

function pageElScale(pageNum) {
  const W = pageSize(pageNum).width || 595;
  const rec = (state.pages || []).find(r => r.num === pageNum);
  const px = rec && rec.wrap ? rec.wrap.getBoundingClientRect().width : 0;
  return (px || W) / W;
}

let _textMeasureCtx = null;
function makeMeasurer(sizePdf, scale) {
  try {
    if (!_textMeasureCtx) _textMeasureCtx = document.createElement('canvas').getContext('2d');
    _textMeasureCtx.font =
      `${Math.max(6, sizePdf * scale)}px Helvetica, Arial, "NotoSansSC", sans-serif`;
    return (s) => _textMeasureCtx.measureText(s).width;
  } catch (e) { return () => 0; }
}

function layoutText(text, page, xPdf, firstBaseline, size) {
  const { width: W, height: H } = pageSize(page);
  const { mX, mTop, mBot } = textMargins(W, H);
  const scale = pageElScale(page);
  const availPdf = Math.max(size, (W - mX) - xPdf);
  const wrapped = wrapText(text, makeMeasurer(size, scale), availPdf * scale);
  return paginateText(wrapped.split('\n'), {
    page, firstBaseline, pageW: W, pageH: H, size,
    marginX: mX, marginTop: mTop, marginBottom: mBot,
  });
}

function ensurePageExists(num) {
  let guard = 0;
  while (state.pages.length < num && guard++ < 500) {
    insertBlank(state.pages.length - 1);
  }
}

function placeTextPlacements(placements, common) {
  for (const pl of placements) {
    ensurePageExists(pl.page);
    addObject({
      page: pl.page,
      kind: 'text',
      x: common.x,
      y: pl.y,
      w: 0, h: 0,
      text: pl.lines.join('\n'),
      size: common.size,
      font: common.font,
      color: common.color,
    });
  }
}

function confirmTextPop() {
  if (!textPopInfo) return;
  const txt = (els.tipText && els.tipText.value || '').trim();
  const size = parseFloat(els.tipSize && els.tipSize.value) || 14;
  const { page, nx, ny, editingId } = textPopInfo;

  if (editingId) {
    if (!txt) {
      toast(t('文字不能为空。要删掉这段文字，请用选择工具删掉对象'), 2600);
      return;
    }
    const cur = (editState.objects || []).find(o => o.id === editingId);
    if (!cur) { updateObject(editingId, { text: txt, size }); closeTextPop(); return; }

    const { width: W, height: H } = pageSize(cur.page);
    const { mX } = textMargins(W, H);
    const minWrap = Math.max(size * 4, W * 0.12);
    const xPdf = Math.min(Math.max(cur.x || mX, mX), Math.max(mX, (W - mX) - minWrap));
    const placements = layoutText(txt, cur.page, xPdf, cur.y || 0, size);

    if (placements.length === 1 && placements[0].page === cur.page) {
      updateObject(editingId, {
        text: placements[0].lines.join('\n'), size, x: xPdf, y: placements[0].y,
      });
    } else {
      removeObject(editingId);
      placeTextPlacements(placements, {
        x: xPdf, size, font: cur.font || 'Helvetica', color: cur.color || currentColor(),
      });
    }
    closeTextPop();
    toast(t('已更新文字'), 1100);
    return;
  }

  if (!txt) { closeTextPop(); return; }

  const { width: W, height: H } = pageSize(page);
  const { mX } = textMargins(W, H);

  const lineH = size * 1.25;
  const firstBaseline = H * (1 - ny) - lineH;

  const minWrap = Math.max(size * 4, W * 0.12);
  let xPdf = nx * W;
  xPdf = Math.min(Math.max(xPdf, mX), Math.max(mX, (W - mX) - minWrap));

  const placements = layoutText(txt, page, xPdf, firstBaseline, size);
  placeTextPlacements(placements, {
    x: xPdf, size, font: 'Helvetica', color: currentColor(),
  });

  closeTextPop();
  const pages = placements.length ? placements[placements.length - 1].page - page + 1 : 1;
  toast(pages > 1 ? t('已添加文字（跨 {pages} 页）', { pages }) : t('已添加文字'), 1100);
}

let replacePopInfo = null;

function openReplacePop(obj, clientX, clientY) {
  const pop = els.replaceTextPop;
  if (!pop) return;

  replacePopInfo = { id: obj.id };

  pop.hidden = false;
  if (els.replaceText) els.replaceText.value = obj.text || '';

  const vw = window.innerWidth;
  const vh = window.innerHeight;
  let left = Math.max(8, Math.min(clientX, vw - 250));
  let top = clientY;
  if (top + 180 > vh) top = Math.max(8, vh - 190);
  pop.style.left = left + 'px';
  pop.style.top = top + 'px';

  setTimeout(() => els.replaceText && els.replaceText.focus(), 30);
}

function closeReplacePop() {
  if (els.replaceTextPop) els.replaceTextPop.hidden = true;
  replacePopInfo = null;

  if (els.replaceText && document.activeElement === els.replaceText) els.replaceText.blur();
}

function confirmReplacePop() {
  if (!replacePopInfo) return;
  const txt = (els.replaceText && els.replaceText.value || '').trim();
  const { id } = replacePopInfo;
  if (!txt) {
    toast(t('替换文字不能为空'), 1800);
    return;
  }
  updateObject(id, { text: txt });
  closeReplacePop();
  toast(t('已设置替换文字'), 1100);
}

function applyAnnotation(sel, type, color) {
  if (!sel || !sel.parts || !sel.parts.length) {
    toast(t('选区已失效，请重新选择文字'), 1800);
    return;
  }

  if (type === 'note') {

    const an = addAnnotation(sel, 'highlight', color || currentAnnotColorHex, '');
    setTimeout(() => openAnnotPop(an.id), 60);
    return;
  }

  addAnnotation(sel, type, color, '');
  const label = { highlight: t('高亮'), underline: t('下划线'), wavy: t('波浪线'),
                  strike: t('删除线') }[type] || t('标注');
  toast(t('已添加{label}', { label }), 1100);
}

function openAnnotPop(id) {
  const an = annState.items.find(a => a.id === id);
  if (!an) return;
  popAnnotId = id;

  els.apTag.textContent = { highlight: t('高亮'), underline: t('下划线'), wavy: t('波浪线'),
                            strike: t('删除线'), note: t('笔记'), box: t('区域') }[an.type] || an.type;
  els.apText.textContent = an.text || t('（区域标注）');
  els.apNote.value = an.note || '';

  renderSwatches(els.apColors, an.color, (hex) => {
    updateAnnotation(popAnnotId, { color: hex });
  }, { custom: true, customTitle: t('更多颜色') });

  const rec = state.pages[an.page - 1];
  const el = rec && rec.wrap.querySelector(`.an[data-id="${id}"]`);
  const vr = els.viewer.getBoundingClientRect();
  const pop = els.annotPop;
  pop.hidden = false;

  const pw = pop.offsetWidth || 306;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  let left, top;
  if (el) {
    const r = el.getBoundingClientRect();
    left = r.left;
    top = r.bottom + 10;
  } else {
    left = vw / 2 - pw / 2;
    top = 80;
  }
  left = Math.max(8, Math.min(left, vw - pw - 8));
  if (top + 240 > vh) {
    top = Math.max(8, (el ? el.getBoundingClientRect().top : 200) - 250);
  }
  pop.style.left = left + 'px';
  pop.style.top = top + 'px';

  els.apNote.focus();
}

function closeAnnotPop() {
  els.annotPop && (els.annotPop.hidden = true);
  popAnnotId = null;
}

let serverFiles = [];

let mergeSel = [];
let mergeMode = false;

function setMergeMode(on) {
  mergeMode = on;
  document.body.classList.toggle('merge-mode', on);
  const bar = $('mergeBar');
  if (bar) bar.hidden = !on;
  if (!on) { mergeSel = []; paintFileList(); }
  paintMergeBar();
}

function paintMergeBar() {
  const n = $('mergeN');
  if (n) n.textContent = mergeSel.length;
  const go = $('mergeGo');
  if (go) go.disabled = mergeSel.length < 2;
}

async function mergeSelected() {
  if (mergeSel.length < 2) { toast(t('至少勾两份文档'), 1600); return; }
  const go = $('mergeGo');
  if (go) { go.disabled = true; go.classList.add('busy'); }
  try {
    let r = null;
    let d = null;
    for (let tries = 0; ; tries++) {
      r = await fetch('/api/merge', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paths: mergeSel }),
      });
      d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) break;

      if (d.needPassword && tries < 3) {
        const target = d.path || mergeSel[0];
        const nm = String(target).split(/[\\/]/).pop();
        const pwd = await askPassword(
          t('「{name}」有口令保护，请输入密码', { name: nm }));
        if (pwd === null) return;
        if (!pwd) { toast(t('口令不能为空'), 1600); continue; }
        if (!(await unlockWithPassword(target, pwd))) {
          toast(t('口令不正确，请重试'), 2000);
        }
        continue;
      }
      throw new Error(errText(d) || t('合并失败 ({status})', { status: r.status }));
    }
    toast(t('已合并 {pages} 页：{name}', { pages: d.pages, name: d.name }), 5000);

    window.location.href = '/api/file?download=1&path=' +
      encodeURIComponent(d.path);
    setMergeMode(false);
  } catch (e) {
    toast(e.message || t('合并失败'), 4000);
  } finally {
    if (go) { go.disabled = mergeSel.length < 2; go.classList.remove('busy'); }
  }
}

async function renderWelcome() {
  const container = els.pages;
  welcomeReady = true;
  container.classList.add('empty');
  container.innerHTML = `
  <div class="welcome">
    <h1>${t('PDF 查看器')}</h1>
    <p class="sub">${t('选择服务端目录中的 PDF，或直接把文件拖进来。所有解析都在本机完成，文件不会上传到任何地方。')}</p>

    <div class="drop-zone" id="dropZone">
      <div class="big">${t('拖拽 PDF 文件到这里')}</div>
      <div>${t('或点击选择本地文件')}</div>
    </div>

    <div class="welcome-head">
      <h2>${t('服务端文档')}</h2>
      <input class="file-search" id="fileSearch" placeholder="${t('按名称筛选…')}">
      <button class="btn primary" id="btnNewHere" title="${t('从零新建一个空白 PDF')}">
        <svg viewBox="0 0 24 24"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><polyline points="14 3 14 8 19 8"/><line x1="12" y1="12" x2="12" y2="17"/><line x1="9.5" y1="14.5" x2="14.5" y2="14.5"/></svg>
        <span class="lbl">${t('新建 PDF')}</span>
      </button>
      <button class="btn" id="btnPickDir" title="${t('添加其他目录')}">
        <svg viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><line x1="12" y1="11" x2="12" y2="16"/><line x1="9.5" y1="13.5" x2="14.5" y2="13.5"/></svg>
        <span class="lbl">${t('添加目录')}</span>
      </button>
      <button class="btn" id="btnMerge" title="${t('勾选多份文档，按顺序合并成一份')}">
        <svg viewBox="0 0 24 24"><path d="M7 4h7l4 4v12H7z"/><path d="M14 4v4h4"/><path d="M4 8v12h9"/></svg>
        <span class="lbl">${t('合并…')}</span>
      </button>
    </div>

    <div class="merge-bar" id="mergeBar" hidden>
      <span>${t('已选 {n} 份（按点击顺序合并）', { n: '<b id="mergeN">0</b>' })}</span>
      <span class="ep-gap"></span>
      <button class="mini-btn" id="mergeCancel">${t('取消')}</button>
      <button class="mini-btn primary" id="mergeGo" disabled>${t('合并成一份')}</button>
    </div>

    <div class="file-list" id="fileList">
      <div class="empty-tip"><div class="spinner" style="margin:0 auto 10px"></div>${t('正在扫描文档…')}</div>
    </div>

    <div class="welcome-foot">
      <span id="scanInfo"></span>
      <button class="link-btn" id="btnRescan">${t('重新扫描')}</button>
    </div>

    <div class="welcome-foot update-foot" id="updateBox">
      <span class="ver-label" id="verLabel"></span>
      <span class="uf-right">
        <span class="update-msg" id="updateMsg"></span>
        <button class="link-btn" id="btnCheckUpdate">${t('检查更新')}</button>
        <label class="uf-auto">
          <input type="checkbox" id="chkAutoUpdate">
          <span>${t('启动时检查')}</span>
        </label>
      </span>
    </div>
  </div>`;

  bindWelcome();
  bindWelcomeUpdate();
  await loadServerFiles();
}

function bindWelcome() {
  const dz = $('dropZone');
  const picker = $('filePicker');

  dz.addEventListener('click', () => picker.click());
  dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('over'); });
  dz.addEventListener('dragleave', () => dz.classList.remove('over'));
  dz.addEventListener('drop', (e) => {
    e.preventDefault();
    dz.classList.remove('over');
    const f = e.dataTransfer.files[0];
    if (f) handleLocalFile(f);
  });

  $('fileSearch').addEventListener('input', debounce(() => paintFileList(), 120));
  $('btnRescan').addEventListener('click', () => loadServerFiles());
  $('btnPickDir').addEventListener('click', pickServerDir);
  $('btnMerge').addEventListener('click', () => setMergeMode(!mergeMode));
  $('btnNewHere').addEventListener('click', (ev) => openNewPop(ev.currentTarget));
  $('mergeCancel').addEventListener('click', () => setMergeMode(false));
  $('mergeGo').addEventListener('click', mergeSelected);

  mergeMode = false;
  document.body.classList.remove('merge-mode');
  paintMergeBar();
}

async function loadServerFiles() {
  const list = $('fileList');
  if (!list) return;
  try {
    const r = await fetch('/api/files');
    const data = await r.json();
    if (!data.ok) throw new Error(errText(data) || t('扫描失败'));
    serverFiles = data.files || [];
    paintFileList();
    const info = $('scanInfo');
    if (info) {
      info.textContent = t('共 {count} 个文档 · {v} 个扫描目录', { count: data.count, v: (data.dirs || []).length });
      info.title = (data.dirs || []).join('\n');
    }
  } catch (err) {
    list.innerHTML = t('<div class="empty-tip">扫描失败：{v}<br>\n      请确认服务已启动，或点击「重新扫描」</div>', { v: escapeHtml(err.message) });
  }
}

function paintFileList() {
  const list = $('fileList');
  if (!list) return;
  const kw = ($('fileSearch')?.value || '').trim().toLowerCase();
  const items = kw
    ? serverFiles.filter(f => f.name.toLowerCase().includes(kw) ||
                              f.path.toLowerCase().includes(kw))
    : serverFiles;

  if (!items.length) {
    list.innerHTML = serverFiles.length
      ? t('<div class="empty-tip">没有匹配「{v}」的文档</div>', { v: escapeHtml(kw) })
      : t('<div class="empty-tip">未找到 PDF 文件<br><br>\n         把 PDF 放进扫描目录，或启动时指定：<br>\n         <code>python server.py --dir D:\\\\你的PDF目录</code></div>');
    return;
  }

  list.innerHTML = items.slice(0, 300).map((f, i) => `
    <div class="file-item" data-i="${serverFiles.indexOf(f)}">
      <label class="fi-check" title="${t('选中参与合并')}">
        <input type="checkbox" data-path="${escapeHtml(f.path)}"
          ${mergeSel.includes(f.path) ? 'checked' : ''}>
      </label>
      <div class="fi-icon">PDF</div>
      <div class="fi-text">
        <div class="fi-name" title="${escapeHtml(f.path)}">${escapeHtml(f.name)}</div>
        <div class="fi-meta">${escapeHtml(f.folder)} · ${f.sizeText}</div>
      </div>
      <div class="fi-open" title="${t('用系统默认程序打开')}">
        <svg viewBox="0 0 24 24"><path d="M14 4h6v6"/><path d="M20 4l-9 9"/><path d="M18 13v6a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h6"/></svg>
      </div>
    </div>`).join('');

  list.querySelectorAll('.file-item').forEach(el => {
    el.addEventListener('click', (e) => {
      const f = serverFiles[parseInt(el.dataset.i, 10)];

      if (e.target.closest('.fi-check')) {

        const onInput = e.target.matches('input[type="checkbox"]');
        if (!onInput) e.preventDefault();
        const at = mergeSel.indexOf(f.path);
        if (at >= 0) mergeSel.splice(at, 1);
        else mergeSel.push(f.path);
        paintMergeBar();
        el.querySelector('.fi-check input').checked = at < 0;
        return;
      }
      if (e.target.closest('.fi-open')) {

        fetch('/api/open?path=' + encodeURIComponent(f.path),
              { headers: { 'X-PDFViewer-Client': '1' } })
          .then(r => r.json())
          .then(d => toast(d.ok ? t('已用系统默认程序打开') : (t('打开失败：') + errText(d))))
          .catch(() => toast(t('打开失败')));
        return;
      }

      loadPdfFromPath(f.path, f.name, f.docId);
    });
  });
}

async function pickServerDir() {

  const dir = prompt(t('请输入要扫描的文件夹完整路径：\\n例如 D:\\\\我的PDF'), '');
  if (!dir) return;
  showLoading(t('正在扫描目录…'));
  try {

    const r = await fetch('/api/files?dir=' + encodeURIComponent(dir),
                          { headers: { 'X-PDFViewer-Client': '1' } });
    const data = await r.json();
    hideLoading();
    if (!data.ok) { toast(t('扫描失败：') + errText(data)); return; }
    if (!data.files.length) { toast(t('该目录下没有找到 PDF 文件')); return; }
    serverFiles = data.files;
    paintFileList();
    const info = $('scanInfo');
    if (info) info.textContent = t('共 {count} 个文档（含临时目录 {dir}）', { count: data.count, dir });
    toast(t('找到 {count} 个文档', { count: data.count }), 1600);
  } catch (err) {
    hideLoading();
    toast(t('扫描失败：') + err.message);
  }
}

async function handleLocalFile(file) {
  if (!file) return;
  if (!/\.pdf$/i.test(file.name) && file.type !== 'application/pdf') {
    toast(t('请选择 PDF 文件'));
    return;
  }
  await loadPdfFromFile(file);
}

function bindMoreMenu() {
  const btn = els.btnMore;
  const pop = els.morePop;
  if (!btn || !pop) return;

  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    if (!pop.hidden) { pop.hidden = true; return; }
    placePop(pop, btn);
  });

  document.addEventListener('mousedown', (e) => {
    if (pop.hidden) return;
    if (pop.contains(e.target) || btn.contains(e.target)) return;
    pop.hidden = true;
  });

  pop.addEventListener('click', (e) => {
    if (e.target.closest('.more-item')) pop.hidden = true;
  });
}

function bindToolbar() {

  els.stageSave && els.stageSave.addEventListener('click', saveStagePreview);
  els.stageDrop && els.stageDrop.addEventListener('click', exitStagePreview);

  els.btnViewSingle.addEventListener('click', () => applyViewMode('single'));
  els.btnViewDouble.addEventListener('click', () => applyViewMode('double'));
  els.btnScrollPlay.addEventListener('click', startAutoScroll);

  els.btnBookmark.addEventListener('click', toggleBookmark);

  const guardMenu = (e) => {
    e.preventDefault();
    e.stopPropagation();
  };
  els.selMenu.addEventListener('mousedown', guardMenu, true);
  els.selMenu.addEventListener('mouseup', (e) => e.stopPropagation(), true);
  els.selMenu.addEventListener('click', (e) => e.stopPropagation());

  els.selMenu.querySelectorAll('.sm-btn').forEach(btn => {
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      const act = btn.dataset.act;

      if (act === 'copy') {

        const selText = pendingSel ? pendingSel.text
                                   : window.getSelection()?.toString();
        if (selText) {
          navigator.clipboard.writeText(selText).then(
            () => toast(t('已复制到剪贴板'), 1200),
            () => toast(t('复制失败'))
          );
        }
        finishMenuAction();
        return;
      }

      if (!pendingSel) {
        toast(t('选区已失效，请重新选择文字'), 1600);
        finishMenuAction();
        return;
      }

      const color = pickedAnnotColor || btn.dataset.color;
      const sel = pendingSel;
      finishMenuAction();
      applyAnnotation(sel, act, color);
    });
  });

  renderSwatches(els.smColors, pickedAnnotColor, (hex) => {
    pickedAnnotColor = hex;
    currentAnnotColorHex = hex;
  }, { custom: true, customTitle: t('更多颜色') });

  els.selMenu.addEventListener('mousedown', () => {
    menuBusy = true;
    setTimeout(() => { menuBusy = false; }, 300);
  }, true);

  els.annotPop.addEventListener('mousedown', guardMenu, true);
  els.annotPop.addEventListener('mouseup', (e) => e.stopPropagation(), true);
  els.annotPop.addEventListener('mousedown', () => {
    menuBusy = true;
    setTimeout(() => { menuBusy = false; }, 300);
  }, true);
  els.apSave.addEventListener('click', () => {
    if (popAnnotId) {
      updateAnnotation(popAnnotId, { note: els.apNote.value.trim() });
      toast(t('笔记已保存'), 1200);
    }
    closeAnnotPop();
  });
  els.apDelete.addEventListener('click', () => {
    if (popAnnotId) { removeAnnotation(popAnnotId); toast(t('已删除标注'), 1200); }
    closeAnnotPop();
  });
  els.apCancel.addEventListener('click', () => {

    const an = annState.items.find(a => a.id === popAnnotId);
    if (an && !an.note && !an.text) removeAnnotation(popAnnotId);
    closeAnnotPop();
  });
  els.apNote.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); els.apCancel.click(); }
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); els.apSave.click(); }
  });

  els.annotFilter.querySelectorAll('.af-chip').forEach(chip => {
    chip.addEventListener('click', () => {
      els.annotFilter.querySelectorAll('.af-chip').forEach(c => c.classList.remove('on'));
      chip.classList.add('on');
      annState.filter = chip.dataset.filter;
      renderAnnotList();
    });
  });

  els.viewer.addEventListener('click', (e) => {
    const an = e.target.closest('.an');
    if (an) {
      e.stopPropagation();
      openAnnotPop(an.dataset.id);
      return;
    }
  });

  els.annotActions.hidden = false;
  els.btnExportMd.addEventListener('click', () => {
    if (!state.docId) { toast(t('请先打开文档')); return; }
    if (!annState.items.length) { toast(t('还没有标注可导出')); return; }
    window.open('/api/notes?doc=' + encodeURIComponent(state.docId) +
                '&name=' + encodeURIComponent(state.fileName), '_blank');
  });
  els.btnExportJson.addEventListener('click', () => {
    if (!annState.items.length) { toast(t('还没有标注可导出')); return; }
    const blob = new Blob(
      [JSON.stringify({ docId: state.docId, doc: state.fileName, items: annState.items }, null, 2)],
      { type: 'application/json' }
    );
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `${state.fileName}-annotations.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 3000);
  });

  document.addEventListener('mousedown', (e) => {
    if (menuBusy) return;

    if (!els.selMenu.hidden && els.selMenu.contains(e.target)) return;

    if (!els.annotPop.hidden && els.annotPop.contains(e.target)) return;

    if (!els.selMenu.hidden) {
      hideSelMenu();
      pendingSel = null;
    }

    const onText = !!e.target.closest('.text-layer');
    const onAnnot = !!e.target.closest('.an');

    if (!els.annotPop.hidden && !onText && !onAnnot) {

      if (popAnnotId) {
        const an = annState.items.find(a => a.id === popAnnotId);
        if (an) {
          const v = els.apNote.value.trim();
          if (v !== (an.note || '')) {

            if (v || an.text || an.type === 'box') {
              updateAnnotation(popAnnotId, { note: v });
            } else {
              removeAnnotation(popAnnotId);
            }
          }
        }
      }
      closeAnnotPop();
    }
  });

  document.addEventListener('selectionchange', debounce(onSelectionChange, 90));

  els.progressBar.addEventListener('click', (e) => {
    const r = els.progressBar.getBoundingClientRect();
    const ratio = (e.clientX - r.left) / r.width;
    const v = els.viewer;
    v.scrollTop = ratio * (v.scrollHeight - v.clientHeight);
  });

  window.addEventListener('blur', () => {
    if (!els.selMenu.hidden) hideSelMenu();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && !els.selMenu.hidden) hideSelMenu();
  });

  els.viewer.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !els.selMenu.hidden) {
      hideSelMenu();
      pendingSel = null;
    }
  });

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (els.redactConfirm && !els.redactConfirm.hidden) {
      e.preventDefault();
      els.redactConfirm.hidden = true;
    }
  });

  ['zoomSelect', 'btnZoomIn', 'btnZoomOut', 'btnRotate', 'btnFitWidth']
    .forEach(id => {
      const el = els[id];
      if (el) el.addEventListener('click', () => hideSelMenu());
    });

  bindEditUI();

  els.viewer.addEventListener('mousedown', (e) => {
    if (onViewerMouseDown(e)) return;
    if (onFieldMouseDown(e)) return;
    if (onFieldSelectMouseDown(e)) return;
    onEditMouseDown(e);

    if (!(e.target.closest
          && (e.target.closest('.form-layer .ff') || e.target.closest('#fieldBar')))) {
      clearFieldSelection();
    }
  });

  els.viewer.addEventListener('dblclick', onEditDoubleClick);

  els.viewer.addEventListener('dblclick', (e) => {
    if (e.defaultPrevented) return;
    if (!e.target.closest('.page')) return;

    if (dblclickMode(editState.on, editState.tool) === 'draw') return;
    const rec = pageAt(e.clientX, e.clientY);
    if (!rec) return;
    e.preventDefault();
    openInlineEditAt(rec, e.clientX, e.clientY);
  });
  window.addEventListener('mousemove', onEditMouseMove);
  window.addEventListener('mouseup', onEditMouseUp);

  document.addEventListener('pdf:edit-repaint', repaintNativeLayers);

  if (els.tipOk) els.tipOk.addEventListener('click', confirmTextPop);
  if (els.tipCancel) els.tipCancel.addEventListener('click', closeTextPop);
  if (els.tipText) {
    els.tipText.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { e.preventDefault(); closeTextPop(); }
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault(); confirmTextPop();
      }
    });
  }

  document.addEventListener('mousedown', (e) => {
    if (els.objBar && !els.objBar.hidden && !els.objBar.contains(e.target)) {
      hideObjBar();
    }
    if (!els.textPop || els.textPop.hidden) return;
    if (els.textPop.contains(e.target)) return;
    closeTextPop();
  }, true);

  if (els.replaceOk) els.replaceOk.addEventListener('click', confirmReplacePop);
  if (els.replaceCancel) els.replaceCancel.addEventListener('click', closeReplacePop);
  if (els.replaceText) {
    els.replaceText.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { e.preventDefault(); closeReplacePop(); }
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault(); confirmReplacePop();
      }
    });
  }

  document.addEventListener('mousedown', (e) => {
    if (!els.replaceTextPop || els.replaceTextPop.hidden) return;
    if (els.replaceTextPop.contains(e.target)) return;
    closeReplacePop();
  }, true);

  if (els.paraOk) els.paraOk.addEventListener('click', confirmParaPop);
  if (els.paraCancel) els.paraCancel.addEventListener('click', closeParaPop);
  if (els.paraDropRow) els.paraDropRow.addEventListener('click', confirmDropRow);
  if (els.paraInsertBelow) {
    els.paraInsertBelow.addEventListener('click', () => confirmInsertRow('below'));
  }
  if (els.paraInsertAbove) {
    els.paraInsertAbove.addEventListener('click', () => confirmInsertRow('above'));
  }
  if (els.paraMergeRight) {
    els.paraMergeRight.addEventListener('click', confirmMergeRight);
  }
  if (els.btnNewPdf) {
    els.btnNewPdf.addEventListener('click', (ev) => openNewPop(ev.currentTarget));
  }
  if (els.newOk) els.newOk.addEventListener('click', createNewPdf);
  if (els.newCancel) els.newCancel.addEventListener('click', closeNewPop);
  if (els.paraText) {
    els.paraText.addEventListener('input', updateParaCount);
    els.paraText.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { e.preventDefault(); closeParaPop(); }

      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault(); confirmParaPop();
      }
    });
  }

  if (els.sideClose) {
    els.sideClose.addEventListener('click', () => setEditMode(false));
  }

  if (els.paraFold) {
    els.paraFold.addEventListener('click', closeParaPop);
  }

  const DW_KEY = LS_PREFIX + 'drawerW';
  const setDrawerW = (px, persist = true) => {
    const w = Math.max(240, Math.min(620, Math.round(px)));
    document.documentElement.style.setProperty('--drawer-w', w + 'px');
    if (persist) { try { localStorage.setItem(DW_KEY, String(w)); } catch (e) {  } }
  };
  try {
    const saved = parseInt(localStorage.getItem(DW_KEY) || '', 10);
    if (saved >= 240 && saved <= 620) setDrawerW(saved, false);
  } catch (e) {  }

  if (els.spResizer) {
    let dragging = false;
    els.spResizer.addEventListener('pointerdown', (e) => {
      dragging = true;
      els.spResizer.classList.add('dragging');
      try { els.spResizer.setPointerCapture(e.pointerId); } catch (err) {  }
      e.preventDefault();
    });

    window.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      setDrawerW(window.innerWidth - e.clientX);
    });
    window.addEventListener('pointerup', () => {
      if (!dragging) return;
      dragging = false;
      els.spResizer.classList.remove('dragging');
    });
    els.spResizer.addEventListener('dblclick', () => setDrawerW(300));
  }

  if (els.objBarDel) {
    els.objBarDel.addEventListener('click', () => {
      if (objBarId == null) return;

      const ids = editState.selectedIds.length > 1
        ? editState.selectedIds.slice() : [objBarId];
      for (const id of ids) removeObject(id);
      clearSelection();
      repaintEdits();
      hideObjBar();
      toast(ids.length > 1 ? t('已删除 {n} 个对象', { n: ids.length })
                           : t('已删除对象'), 1100);
    });
  }
  if (els.objBarFront) {
    els.objBarFront.addEventListener('click', () => {
      if (objBarId == null) return;

      const i = editState.objects.findIndex(o => o.id === objBarId);
      if (i >= 0 && i < editState.objects.length - 1) {
        const [o] = editState.objects.splice(i, 1);
        editState.objects.push(o);
        repaintEdits();
        toast(t('已置顶'), 900);
      }
    });
  }
  if (els.objBarBack) {
    els.objBarBack.addEventListener('click', () => {
      if (objBarId == null) return;
      const i = editState.objects.findIndex(o => o.id === objBarId);
      if (i > 0) {
        const [o] = editState.objects.splice(i, 1);
        editState.objects.unshift(o);
        repaintEdits();
        toast(t('已置底'), 900);
      }
    });
  }

  const runAlign = (mode) => {
    const items = selectedObjects()
      .map(o => ({ id: o.id, box: objectBox(o) }))
      .filter(it => it.box);
    if (items.length < 2) {
      toast(t('至少选中两个对象才能对齐'), 1600);
      return;
    }
    const moved = applyDeltas(alignDeltas(items, mode));
    refreshObjBar();
    toast(moved ? t('已对齐 {n} 个对象', { n: moved }) : t('已经对齐了'), 1100);
  };

  const runDistribute = (axis) => {
    const items = selectedObjects()
      .map(o => ({ id: o.id, box: objectBox(o) }))
      .filter(it => it.box);
    if (items.length < 3) {
      toast(t('等距分布至少需要 3 个对象'), 1700);
      return;
    }
    const moved = applyDeltas(distributeDeltas(items, axis));
    refreshObjBar();
    toast(moved ? t('已等距分布 {n} 个对象', { n: moved })
                : t('已经是等距的'), 1200);
  };

  const alignBtns = [
    ['obAlignLeft', 'left'], ['obAlignHCenter', 'hcenter'],
    ['obAlignRight', 'right'], ['obAlignTop', 'top'],
    ['obAlignVCenter', 'vcenter'], ['obAlignBottom', 'bottom'],
  ];
  for (const [id, mode] of alignBtns) {
    if (els[id]) els[id].addEventListener('click', () => runAlign(mode));
  }
  if (els.obDistributeH) {
    els.obDistributeH.addEventListener('click', () => runDistribute('x'));
  }
  if (els.obDistributeV) {
    els.obDistributeV.addEventListener('click', () => runDistribute('y'));
  }

  els.btnSidebar.addEventListener('click', () => {
    els.sidebar.classList.toggle('collapsed');

    setTimeout(() => {
      if (state.pdf && state.scaleMode === 'auto') applyScale('auto');
    }, 220);
  });

  els.btnHome.addEventListener('click', () => {
    if (!state.pdf) return;
    goHome();
  });

  els.btnFirst.addEventListener('click', () => goToPage(1));
  els.btnLast.addEventListener('click', () => goToPage(state.pageCount));
  els.btnPrev.addEventListener('click', () => goToPage(state.currentPage - 1));
  els.btnNext.addEventListener('click', () => goToPage(state.currentPage + 1));

  els.pageInput.addEventListener('change', () => goToPage(els.pageInput.value));
  els.pageInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { goToPage(els.pageInput.value); els.viewer.focus(); }
  });

  els.btnZoomIn.addEventListener('click', () => stepZoom(1));
  els.btnZoomOut.addEventListener('click', () => stepZoom(-1));
  els.zoomSelect.addEventListener('change', () => applyScale(els.zoomSelect.value));

  els.btnRotate.addEventListener('click', rotate);

  if (els.thumbExtract) els.thumbExtract.addEventListener('click', extractSelected);
  if (els.thumbSelClear) els.thumbSelClear.addEventListener('click', () => {
    resetReplace();
    clearThumbSel();
  });
  if (els.thumbReplace) els.thumbReplace.addEventListener('click', startReplace);
  if (els.thumbReplaceFile) {
    els.thumbReplaceFile.addEventListener('change', onReplaceFilePicked);
  }
  if (els.thumbReplaceGo) els.thumbReplaceGo.addEventListener('click', doReplace);
  els.btnDark.addEventListener('click', toggleInvert);
  els.btnFitWidth.addEventListener('click', () => {
    applyScale('width');
    els.zoomSelect.value = 'width';
  });

  if (els.btnExportTop) {
    els.btnExportTop.addEventListener('click', () => {
      if (!state.pdf) { toast(t('请先打开一个文档'), 1600); return; }
      exportPdf();
    });
  }

  bindDocxImport();

  els.btnPrint.addEventListener('click', () => {
    if (!state.pdf) return;

    if (redactCount() > 0 || replaceCount() > 0) {
      toast(t('打印不含涂黑 / 替换。要带上它们，请先点对应的「并另存为…」'), 4600);
      return;
    }

    currentPdfBytes().then(async (d) => {

      if (window.pdfDesktop && typeof window.pdfDesktop.printPdf === 'function') {
        try {
          toast(t('正在准备打印…'), 2000);
          const res = await window.pdfDesktop.printPdf(d);
          if (res && res.ok === false && !res.cancelled) {
            toast(t('打印失败：') + (res.error || ''), 3200);
          }
        } catch (e) {
          toast(t('打印失败：') + errText(e), 2800);
        }
        return;
      }

      const blob = new Blob([d], { type: 'application/pdf' });
      const url = URL.createObjectURL(blob);
      const w = window.open(url);
      if (w) setTimeout(() => { try { w.print(); } catch (e) {} }, 800);
      else toast(t('打印窗口被浏览器拦截，请允许弹出窗口'));
    }).catch((e) => {
      toast(t('打开打印失败：') + errText(e), 2800);
    });
  });

  if (els.langLabel) {
    els.langLabel.textContent = LANG_SHORT[currentLang()] || currentLang().toUpperCase();
  }
  if (els.btnLang) {
    els.btnLang.addEventListener('click', () => {
      const busy = document.body.classList.contains('edit-mode')
        || !!(state.stage && state.stage.id);
      if (busy && !confirm(t('切换语言会重新载入页面，未保存的改动会丢失。继续吗？'))) return;

      snapshotOpenTabs();
      setLang(nextLang());
    });
  }

  const si = els.searchInput;
  si.addEventListener('input', debounce(() => {
    els.searchWrap.classList.toggle('has-text', si.value.length > 0);
    runSearch(si.value);
  }, 320));
  si.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      if (state.searchHits.length) gotoHit(state.hitIndex + (e.shiftKey ? -1 : 1));
      else runSearch(si.value);
    }
    if (e.key === 'Escape') { si.value = ''; els.searchWrap.classList.remove('has-text'); runSearch(''); si.blur(); }
  });
  els.searchClear.addEventListener('click', () => {
    si.value = '';
    els.searchWrap.classList.remove('has-text');
    runSearch('');
    si.focus();
  });
  els.btnPrevHit.addEventListener('click', () => gotoHit(state.hitIndex - 1));
  els.btnNextHit.addEventListener('click', () => gotoHit(state.hitIndex + 1));

  document.querySelectorAll('.side-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('.side-tab').forEach(t => t.classList.toggle('on', t === tab));
      const key = tab.dataset.tab;

      $('panelThumbs').classList.toggle('on', key === 'thumbs');
      $('panelOutline').classList.toggle('on', key === 'outline');
      $('panelAnnots').classList.toggle('on', key === 'annots');
    });
  });

  els.viewer.addEventListener('scroll', () => {
    if (!els.selMenu.hidden) hideSelMenu();
  }, { passive: true });

  ['zoomSelect', 'btnZoomIn', 'btnZoomOut', 'btnRotate', 'btnFitWidth']
    .forEach(id => {
      const el = els[id];
      if (el) el.addEventListener('click', () => hideObjBar());
    });

  els.viewer.addEventListener('scroll', debounce(() => {
    updateCurrentPage();
    updateProgress();
  }, 60), { passive: true });

  els.viewer.addEventListener('wheel', (e) => {
    if (!state.pdf) return;
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      stepZoom(e.deltaY < 0 ? 1 : -1);
    }
  }, { passive: false });

  els.viewer.addEventListener('click', (e) => {
    if (!state.pdf) return;
    const rec = e.target.closest('.page');
    if (rec) {
      const n = parseInt(rec.dataset.page, 10);
      state.pages[n - 1] && renderPage(state.pages[n - 1]);
    }
  });

  ['dragover', 'drop'].forEach(ev => {
    document.addEventListener(ev, (e) => {
      if (ev === 'dragover') { e.preventDefault(); return; }
      e.preventDefault();
      const f = e.dataTransfer?.files?.[0];
      if (!f) return;

      if (editState.on && /^image\//.test(f.type || '')) {
        const rec = pageAt(e.clientX, e.clientY);
        if (rec) {
          const r = rec.wrap.getBoundingClientRect();
          const ps = pageSize(rec.num);
          const nx = (e.clientX - r.left) / (r.width || 1);
          const ny = (e.clientY - r.top) / (r.height || 1);
          insertImageFile(f, {
            page: rec.num,
            pdfX: nx * ps.width,
            pdfY: ps.height * (1 - ny),
          });
          return;
        }
      }
      handleLocalFile(f);
    });
  });

  document.addEventListener('keydown', (e) => {
    if (!(e.ctrlKey || e.metaKey) || String(e.key).toLowerCase() !== 's') return;
    e.preventDefault();

    const typing = isTypingTarget(e.target);
    if (typing) {

      toast(t('请先完成当前输入（确定 / 取消）再导出'), 2600);
      return;
    }
    if (!state.pdf) return;
    exportPdf();
  });

  document.addEventListener('keydown', (e) => {

    const typing = isTypingTarget(e.target);

    if ((e.ctrlKey || e.metaKey) && !typing) {

      if (!e.shiftKey && String(e.key).toLowerCase() === 'z') {

        commitEditHistory();
        if (getLastFormTick() >= getLastEditTick()) {
          e.preventDefault();
          if (undoFormAction()) return;
        }

      }

      if (editState.on) {
        const k = e.key.toLowerCase();
        if (k === 'z') { e.preventDefault(); e.shiftKey ? redoEdit() : undoEdit(); return; }
        if (k === 'y') { e.preventDefault(); redoEdit(); return; }
        if (k === 'c') { e.preventDefault(); copySelected(); return; }
        if (k === 'v') { e.preventDefault(); pasteObject(); return; }
        if (k === 'd') { e.preventDefault(); duplicateSelected(); return; }
      }
      if (e.key === 'o') { e.preventDefault(); els.filePicker.click(); return; }
      if (e.key === '=' || e.key === '+') { e.preventDefault(); stepZoom(1); return; }
      if (e.key === '-') { e.preventDefault(); stepZoom(-1); return; }
      if (e.key === '0') { e.preventDefault(); applyScale('auto'); els.zoomSelect.value = 'auto'; return; }
      if (e.key === 'f') { e.preventDefault(); els.searchInput.focus(); els.searchInput.select(); return; }
      if (e.key === 'p') { e.preventDefault(); els.btnPrint.click(); return; }
    }

    if (e.key === 'Escape' && !topModal()
        && !(els.scModal && !els.scModal.hidden)) {

      if (isFieldPlacing()) { e.preventDefault(); stopFieldPlacing(); return; }

      if (els.fieldPop && !els.fieldPop.hidden) {
        e.preventDefault(); closeFieldCfg(); return;
      }

      if (els.morePop && !els.morePop.hidden) {
        e.preventDefault(); els.morePop.hidden = true; return;
      }

      if (e.target && e.target.closest && e.target.closest('.form-layer')) {
        e.preventDefault();
        if (e.target.blur) e.target.blur();
        return;
      }
    }

    if (typing) return;

    if (e.key === '?' || e.key === '？') {
      e.preventDefault(); openShortcuts(); return;
    }

    if (e.key === 'Escape' && els.scModal && !els.scModal.hidden) {
      e.preventDefault(); closeShortcuts(); return;
    }

    if (!state.pdf) return;

    if ((e.key === 'Delete' || e.key === 'Backspace') && getSelectedField()) {
      if (deleteSelectedField()) { e.preventDefault(); return; }
    }

    switch (e.key) {
      case 'PageDown': case 'j': case 'J':
        e.preventDefault(); goToPage(state.currentPage + 1, true); break;
      case 'PageUp': case 'k': case 'K':
        e.preventDefault(); goToPage(state.currentPage - 1, true); break;
      case 'Home':
        e.preventDefault(); goToPage(1); break;
      case 'End':
        e.preventDefault(); goToPage(state.pageCount); break;
      case 'ArrowDown': case 'ArrowUp': case 'ArrowLeft': case 'ArrowRight':
        break;
      case ' ':
        e.preventDefault(); startAutoScroll(); break;
      case 'Escape': {

        if (topModal()) break;
        if (topPopup()) {
          hideSelMenu(); closeAnnotPop(); closeBoxCfg(); break;
        }
        if (isTypingTarget(e.target)) break;
        if (isBoxAnnotActive()) { e.preventDefault(); deactivateBoxAnnot(); break; }
        if (isFieldPlacing()) { e.preventDefault(); stopFieldPlacing(); break; }

        if (getSelectedField()) { e.preventDefault(); clearFieldSelection(); break; }
        if (els.sidePanel && !els.sidePanel.hidden) {
          e.preventDefault(); setEditMode(false); break;
        }
        break;
      }
      case 'r': case 'R': rotate(); break;
      case 'd': case 'D': toggleInvert(); break;
      case 'w': case 'W': applyScale('width'); els.zoomSelect.value = 'width'; break;
      case 'e': case 'E': els.btnEditMode && els.btnEditMode.click(); break;
      case 'b': case 'B': toggleBookmark(); break;
      case '2': applyViewMode(state.viewMode === 'double' ? 'single' : 'double'); break;
      case 's': case 'S': els.btnSidebar.click(); break;
      case 'h': case 'H': {

        if (editState.on || getSelectedField() || isFieldPlacing()) break;
        goHome();
        break;
      }
    }
  });

  els.filePicker.addEventListener('change', () => {
    const f = els.filePicker.files[0];
    if (f) handleLocalFile(f);
    els.filePicker.value = '';
  });
}

function stepZoom(dir) {
  const steps = [0.25, 0.33, 0.5, 0.67, 0.75, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4, 5];
  const cur = state.scale;
  let target;
  if (dir > 0) target = steps.find(s => s > cur + 0.001) ?? steps[steps.length - 1];
  else target = [...steps].reverse().find(s => s < cur - 0.001) ?? steps[0];

  els.zoomSelect.value = String(target);
  const opt = [...els.zoomSelect.options].find(o => o.value === String(target));
  if (!opt) {

    const o = new Option(Math.round(target * 100) + '%', String(target));
    els.zoomSelect.add(o);
    els.zoomSelect.value = String(target);
  }
  applyScale(String(target));
}

const onResize = debounce(() => {
  if (state.pdf && state.scaleMode === 'auto') applyScale('auto');
}, 220);

function cacheAllEls() {
  cacheEls([
    'viewer', 'pages', 'loading', 'loadingText', 'toast', 'sidebar',
    'thumbList', 'outlineList', 'panelThumbs', 'panelOutline',
    'thumbSelBar', 'thumbSelCount', 'thumbExtract', 'thumbSelClear',
    'thumbReplace', 'thumbReplaceBox', 'thumbReplaceHint',
    'thumbReplacePage', 'thumbReplaceGo', 'thumbReplaceFile', 'thumbReplacePick',
    'btnSidebar', 'btnHome', 'navGroup', 'navSep', 'btnFirst', 'btnPrev',
    'pageInput', 'pageTotal', 'btnNext', 'btnLast',
    'zoomGroup', 'zoomSep', 'btnZoomOut', 'zoomSelect', 'zoomSize', 'btnZoomIn',
    'toolGroup', 'toolGroupSep', 'btnRotate', 'btnDark', 'btnFitWidth',
    'boxSep', 'boxGroup', 'btnBoxAnnot', 'btnBoxCfg', 'boxPop',
    'fieldSep', 'fieldGroup', 'btnFormField', 'btnFieldCfg', 'fieldPop',
    'fieldType', 'fieldMulti', 'fieldHint', 'fieldUndo', 'fieldCancel',
    'searchWrap', 'searchInput', 'searchClear', 'searchCount', 'searchNav',
    'btnPrevHit', 'btnNextHit', 'searchSep', 'fileGroup', 'btnExportTop',
    'btnMore', 'morePop',
    'btnSign', 'signMask', 'signKey', 'signCert', 'signReason',
    'signP12Pw', 'signP12PwLabel', 'signP12PwWrap', 'signP12PwEye', 'signCertLabel',
    'signVisible', 'signTsa', 'signErr', 'signCancel', 'signGo',
    'btnVerifySig', 'verifyMask', 'verifyFile', 'verifyBody', 'verifyErr',
    'verifyClose', 'verifyAgain',
    'btnLang', 'langLabel',

    'btnHelp', 'scModal', 'scClose', 'scBody',
    'btnPrint', 'filePicker',

    'pwMask', 'pwInput', 'pwErr', 'pwOk', 'pwCancel',

    'btnEncExportTop', 'btnEncExportPdf', 'encMask', 'encUser', 'encOwner',
    'encAlgo', 'encPrint', 'encCopy', 'encModify', 'encErr', 'encOk', 'encCancel',

    'btnOptExportPdf', 'optMask', 'optImages', 'optDpi', 'optOk', 'optCancel',

    'viewGroup', 'btnViewSingle', 'btnViewDouble', 'btnScrollPlay',
    'btnBookmark',
    'panelAnnots', 'annotList', 'annotFilter', 'annotCount',
    'annotActions', 'btnExportMd', 'btnExportJson',
    'progressBar', 'progressFill', 'progressMarkers',
    'stageBar', 'stageText', 'stageSave', 'stageDrop',
    'selMenu', 'smColors', 'annotPop', 'apTag', 'apText', 'apNote',
    'apColors', 'apSave', 'apCancel', 'apDelete',

    'editGroup', 'editSep', 'btnEditMode', 'editPalette', 'editColor',
    'sidePanel', 'sideClose', 'sideTitle',
    'editColorValue', 'btnEditUndo', 'btnEditRedo', 'btnEditClear', 'btnExportPdf',
    'btnExportDocx', 'btnImportDocx', 'docxPicker',
    'chkKeepRatio',
    'editSaveHint', 'pagePanel', 'pageListBody',
    'textPop', 'tipText', 'tipSize', 'tipCancel', 'tipOk',
    'objBar', 'objBarName', 'objBarFront', 'objBarBack', 'objBarDel',
    'objBarAlign', 'obAlignLeft', 'obAlignHCenter', 'obAlignRight',
    'obAlignTop', 'obAlignVCenter', 'obAlignBottom',
    'obDistributeH', 'obDistributeV',

    'btnRedactPdf', 'redactCount', 'redactConfirm', 'redactConfirmStats',
    'sigLossConfirm', 'sigLossCount', 'sigLossOk', 'sigLossCancel',
    'redactCancel', 'redactOk',

    'btnReplacePdf', 'replaceCount', 'replaceTextPop', 'replaceText',
    'replaceCancel', 'replaceOk',

    'paraEdit', 'paraText', 'paraTip', 'paraPage', 'paraCount',
    'paraFold', 'spResizer',
    'paraCancel', 'paraOk', 'paraDropRow', 'paraInsertAbove', 'paraInsertBelow',
    'paraMergeRight',
    'btnNewPdf', 'newPop', 'newSize', 'newPages', 'newLandscape',
    'newOk', 'newCancel',

    'btnInsertImage', 'imagePicker',

    'saveChip', 'savePop', 'savePath', 'saveNow', 'saveInplaceNote',
  ]);
  els.sideBody = document.querySelector('.side-body');
}

const LANG_REOPEN_KEY = 'pdfviewer:reopen';

function snapshotOpenTabs() {
  const cur = tabs.active();
  const open = [];
  for (const tab of tabs.list()) {
    if (tab.home || !tab.path) continue;
    const page = (cur && tab.id === cur.id)
      ? state.currentPage
      : (tab.snap && tab.snap.state ? tab.snap.state.currentPage : 1);
    open.push({
      path: tab.path,
      name: tab.name,
      docId: tab.docId || null,
      page: page || 1,
    });
  }
  try {
    sessionStorage.setItem(LANG_REOPEN_KEY, JSON.stringify({
      open,
      activePath: cur && !cur.home ? cur.path : null,
    }));
  } catch (e) {  }
}

async function restoreOpenTabs() {
  let data = null;
  try {
    const raw = sessionStorage.getItem(LANG_REOPEN_KEY);
    sessionStorage.removeItem(LANG_REOPEN_KEY);
    data = raw ? JSON.parse(raw) : null;
  } catch (e) { return; }
  if (!data || !Array.isArray(data.open) || !data.open.length) return;

  for (const item of data.open) {
    if (!item || !item.path) continue;
    try {
      await loadPdfFromPath(item.path, item.name, item.docId);
      const page = Math.max(1, Number(item.page) || 1);
      if (page > 1) goToPage(page);
    } catch (e) {

    }
  }
  const back = data.activePath && tabs.findByPath(data.activePath);
  if (back) tabs.activate(back.id);
}

function placeSearchBox() {
  const wrap = $('searchWrap');
  const parts = [wrap, $('searchCount'), $('searchNav'), $('searchSep')];
  if (!wrap || parts.some(p => !p)) return;
  const fixed = document.querySelector('.tb-fixed');
  const scroll = document.querySelector('.tb-scroll');
  if (!fixed || !scroll) return;
  const narrow = window.matchMedia('(max-width: 1360px)').matches;
  const target = narrow ? fixed : scroll;
  if (wrap.parentElement === target) return;
  if (narrow) target.prepend(...parts);
  else target.append(...parts);
}

function bindAutosave() {
  setPayloadProvider(async () => {
    const payload = buildExportPayload();
    try {
      const annots = await annotationsToPdfItems();
      if (annots.length) payload.annotations = annots;
    } catch (e) {

      console.warn(t('批注换算失败，自动保存的副本将不含批注：'), e);
    }
    return payload;
  });

  setWeldHandler(reloadAfterWeld);
  bindAutosaveUI();
}

async function reloadAfterWeld(r) {
  const cur = tabs.active();
  if (!cur || cur.home) return;
  const page = state.currentPage;
  const path = state.filePath || (r && r.path);
  const name = state.fileName;
  const did = (r && r.docId) || state.docId;
  if (!path) return;

  annState.items = [];
  annState.ext = [];
  annState.activeId = null;
  editState.objects = [];
  editState.pages = { order: null, delete: [], rotate: {}, insert: [] };
  resetFormState(did || path);
  resetCreated();
  resetAutosaveUI();

  state.stage = { id: null, path: null };
  updateStageBar(false);

  tabs.close(cur.id);
  try {
    await loadPdfFromPath(path, name, did);
    if (page > 1) goToPage(page);
  } catch (e) {

    toast(t('原文件已写回，但重新打开失败：') + (e.message || e) +
      t('请手动打开该文件。'), 7000);
  }
}

async function init() {

  await initI18n();
  cacheAllEls();

  tabs.initTabs();
  tabs.bindTabHost({
    refreshChrome,
    beforeClose: beforeCloseTab,
    confirmClose: confirmCloseTab,
    pickFile: () => els.filePicker.click(),
  });
  tabs.bindStrip();

  bindNavHelpers(goToPage, renderPage);
  bindEditHelpers({ goToPage, renderPage });

  initBatchUI({
    goToPage: (p) => goToPage(p, true),
    flashBoxes,
    applyStagePreview,
    askPassword,
  });

  initBoxAnnot({
    openAnnotPop,
    exitEditMode: () => { if (editState.on) setEditMode(false); },
  });

  setCreatedProvider(createdForPage);
  initFormCreate({
    exitEditMode: () => { if (editState.on) setEditMode(false); },
    existingNames: () => getSeenNames(),

    isSelectTool: () => editState.on && editState.tool === 'select',

    onChange: () => scheduleEditSave(),
  });
  bindMoreMenu();
  initSignUI({ payload: () => buildExportPayload() });
  initVerifyUI();
  bindToolbar();
  bindShortcutsUI();
  bindAutosave();
  window.addEventListener('resize', onResize);

  placeSearchBox();
  window.matchMedia('(max-width: 1360px)').addEventListener('change', placeSearchBox);

  document.addEventListener('keydown', (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    const k = String(e.key).toLowerCase();
    if (k === 'w') {

      const cur = tabs.active();
      if (cur && !cur.home) { e.preventDefault(); closeDocument(); }
      return;
    }
    if (e.key === 'Tab') {
      e.preventDefault();
      cycleTab(e.shiftKey ? -1 : 1);
      return;
    }

    if (/^[1-9]$/.test(e.key)) {
      const target = tabs.list()[Number(e.key) - 1];
      if (target) { e.preventDefault(); tabs.activate(target.id); }
    }
  });

  window.addEventListener('beforeunload', savePosition);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { savePosition(); doSave(); saveEdits(); }
  });

  const params = new URLSearchParams(location.search);
  const direct = params.get('path');
  if (direct) {

    try {
      await api('/api/allow', { method: 'POST', body: { path: direct } });
    } catch (e) {  }
    await loadPdfFromPath(direct, params.get('name') || t('文档'),
                          params.get('doc') || null);
  } else {
    renderWelcome();
  }
}

window.__openPdfTab = (path, name) => {
  if (!path) return;
  loadPdfFromPath(path, name || t('文档'), null);
};

init();
