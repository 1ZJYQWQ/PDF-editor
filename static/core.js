import { t } from '/static/i18n.js';
import * as pdfjsLib from '/static/vendor/pdf.min.mjs';

pdfjsLib.GlobalWorkerOptions.workerSrc = '/static/vendor/pdf.worker.min.mjs';

export { pdfjsLib };

if (typeof window !== 'undefined' && window.__PDFVIEW_DEBUG__ === undefined) {
  window.__PDFVIEW_DEBUG__ = false;
}

export function blankState() {
  return {
    pdf: null,
    filePath: null,
    fileName: '',
    docId: null,
    pageCount: 0,

    pageSize: null,
    scale: 1,
    scaleMode: 'auto',
    rotation: 0,
    invert: false,
    currentPage: 1,
    pages: [],
    observer: null,
    renderQueue: new Set(),
    searchHits: [],
    searchHitsByPage: new Map(),
    hitIndex: -1,
    outlinMap: new Map(),
    viewMode: 'single',
    bookmarks: new Map(),
    contentPath: null,
    savedPath: null,
    stage: { id: null, path: null },

    noSource: false,
  };
}

export const state = {
  pdf: null,
  filePath: null,
  fileName: '',
  docId: null,
  pageCount: 0,
  scale: 1,
  scaleMode: 'auto',
  rotation: 0,
  invert: false,
  currentPage: 1,
  pages: [],
  observer: null,
  renderQueue: new Set(),
  searchHits: [],
  searchHitsByPage: new Map(),
  hitIndex: -1,
  outlinMap: new Map(),
  viewMode: 'single',

  bookmarks: new Map(),
  bmSort: 'page',

  contentPath: null,

  savedPath: null,

  stage: { id: null, path: null },

  noSource: false,

  exportPassword: null,
};

export const els = {};

export function cacheEls(ids) {
  ids.forEach(id => { els[id] = document.getElementById(id); });
}

export function $(id) { return document.getElementById(id); }

export function uid() {
  return 'a' + Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
}

let _actionTick = 0;

export function nextActionTick() {
  _actionTick += 1;
  return _actionTick;
}

export function resetActionTick() {
  _actionTick = 0;
}

export function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

export function debounce(fn, ms) {
  let tid;
  return (...args) => {
    clearTimeout(tid);
    tid = setTimeout(() => fn(...args), ms);
  };
}

function positionToast() {
  const el = els.toast;
  const v = els.viewer;
  if (!el || !v) return;
  const r = v.getBoundingClientRect();
  if (r.width > 0) el.style.left = (r.left + r.width / 2) + 'px';
}

let toastWatched = false;

export function toast(msg, ms = 1800, type = 'info') {
  const el = els.toast;
  if (!el) return;
  el.textContent = msg;
  el.dataset.type = type;

  if (!toastWatched && els.viewer && typeof ResizeObserver !== 'undefined') {
    toastWatched = true;
    new ResizeObserver(positionToast).observe(els.viewer);
  }
  positionToast();

  el.classList.add('show');
  clearTimeout(el._tid);
  el._tid = setTimeout(() => el.classList.remove('show'), ms);
}

export function showLoading(text) {
  if (!els.loading) return;
  els.loadingText.textContent = text || t('正在加载…');
  els.loading.classList.remove('hide');
}

export function hideLoading() {
  if (els.loading) els.loading.classList.add('hide');
}

export function errText(d) {
  const raw = d && (d.code || d.error);
  return raw ? t(raw) : '';
}

export async function api(url, opts = {}) {
  const init = { method: opts.method || 'GET' };
  if (opts.body !== undefined) {
    init.headers = { 'Content-Type': 'application/json' };
    init.body = JSON.stringify(opts.body);
  }
  const r = await fetch(url, init);
  let data;
  try {
    data = await r.json();
  } catch (e) {
    throw new Error(t('服务返回异常 ({status})', { status: r.status }));
  }
  if (!r.ok || data.ok === false) {
    throw new Error(errText(data) || t('请求失败 ({status})', { status: r.status }));
  }
  return data;
}
