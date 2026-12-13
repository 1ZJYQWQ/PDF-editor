import { t } from '/static/i18n.js';
import { state, els, api, toast } from '/static/core.js';
import { nativePayloadOf } from '/static/geom.js';

export const natState = {
  on: false,
  byPage: {},
  ops: [],
  sel: null,
};

const swapPreview = new Map();

function opIndex(page, index) {
  return natState.ops.findIndex(o => o.page === page && o.index === index);
}
export function opFor(page, index) {
  const i = opIndex(page, index);
  return i < 0 ? null : natState.ops[i];
}

export function setOp(op) {
  const i = opIndex(op.page, op.index);
  if (i >= 0) natState.ops.splice(i, 1);
  natState.ops.push(op);
}

export function dropOp(page, index) {
  const i = opIndex(page, index);
  if (i >= 0) natState.ops.splice(i, 1);
}

export function resetNative() {
  natState.byPage = {};
  natState.ops = [];
  natState.sel = null;
  swapPreview.clear();
  hideBar();
}

export function nativeOpsCount() {
  return natState.ops.length;
}

export async function ensurePageObjects(page, force = false) {
  const path = state.contentPath || state.filePath;
  if (!path) return [];
  const hit = natState.byPage[page];
  if (hit && hit.loaded && !force) return hit.objects;
  if (hit && hit.loading) return hit.promise;

  const entry = { objects: [], loaded: false, loading: true, err: null };
  natState.byPage[page] = entry;
  entry.promise = api('/api/objects?path=' + encodeURIComponent(path)
    + '&page=' + encodeURIComponent(page))
    .then((j) => {
      entry.objects = Array.isArray(j && j.objects) ? j.objects : [];
      entry.loaded = true;
      entry.loading = false;
      return entry.objects;
    })
    .catch((e) => {

      entry.objects = [];
      entry.loaded = true;
      entry.loading = false;
      entry.err = String((e && e.message) || e);
      return [];
    });
  return entry.promise;
}

export function pageObjects(page) {
  const e = natState.byPage[page];
  return (e && e.objects) || [];
}

export function rectScreen(rec, o) {
  const vp = rec && rec.viewport;
  if (!vp || typeof vp.convertToViewportPoint !== 'function') return null;
  const xs = [];
  const ys = [];
  for (const [px, py] of [[o.x0, o.y0], [o.x1, o.y0], [o.x0, o.y1], [o.x1, o.y1]]) {
    const p = vp.convertToViewportPoint(px, py);
    if (!p || !isFinite(p[0]) || !isFinite(p[1])) return null;
    xs.push(p[0]);
    ys.push(p[1]);
  }
  const left = Math.min(...xs);
  const top = Math.min(...ys);

  return {
    left,
    top,
    width: Math.max(1, Math.max(...xs) - left),
    height: Math.max(1, Math.max(...ys) - top),
  };
}

export function paintPageNative(rec) {
  if (!rec || !rec.wrap) return;
  const old = rec.wrap.querySelector('.nat-layer');
  if (old) old.remove();
  if (!natState.on) { hideBar(); return; }

  const list = pageObjects(rec.num);
  if (!list.length) { hideBar(); return; }

  const layer = document.createElement('div');
  layer.className = 'nat-layer';
  for (const o of list) {
    const r = rectScreen(rec, o);
    if (!r) continue;
    const el = document.createElement('div');
    el.className = 'nat-obj';
    el.dataset.page = String(rec.num);
    el.dataset.index = String(o.index);
    el.style.left = r.left + 'px';
    el.style.top = r.top + 'px';
    el.style.width = r.width + 'px';
    el.style.height = r.height + 'px';

    const op = opFor(rec.num, o.index);
    if (op) el.classList.add('has-op', 'op-' + op.action);

    if (op && op.action === 'replace') {
      const url = swapPreview.get(rec.num + ':' + o.index);
      if (url) {
        el.classList.add('swap');
        el.style.backgroundImage = 'url("' + url + '")';
      }
    }
    if (natState.sel && natState.sel.page === rec.num
      && natState.sel.index === o.index) {
      el.classList.add('on');
    }
    layer.appendChild(el);
  }
  rec.wrap.appendChild(layer);

  if (natState.sel && natState.sel.page === rec.num) {
    const o = list.find((x) => x.index === natState.sel.index);
    if (o) showBar(rec, o);
    else hideBar();
  }
}

function pickImageFile() {
  return new Promise((resolve) => {
    const inp = document.createElement('input');
    inp.type = 'file';
    inp.accept = 'image/png,image/jpeg';
    inp.addEventListener('change', () => {
      resolve(inp.files && inp.files[0] ? inp.files[0] : null);
    });

    inp.addEventListener('cancel', () => resolve(null));
    inp.click();
  });
}

function readAsDataURL(file) {
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => resolve(String(fr.result));
    fr.onerror = () => reject(new Error(t('读不了这个文件')));
    fr.readAsDataURL(file);
  });
}

async function uploadImage(dataUrl) {
  const r = await fetch('/api/image', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ data: dataUrl }),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok || !d.ok) throw new Error(d.error || d.msg || t('上传图片失败'));
  return d.id;
}

async function swapImage(rec, obj) {
  const key = rec.num + ':' + obj.index;
  const op = opFor(rec.num, obj.index);

  if (op && op.action === 'replace') {
    dropOp(rec.num, obj.index);
    swapPreview.delete(key);
    paintPageNative(rec);
    toast(t('已换回原图'));
    return;
  }

  const file = await pickImageFile();
  if (!file) return;
  try {
    const url = await readAsDataURL(file);
    const name = await uploadImage(url);
    setOp({ page: rec.num, index: obj.index, action: 'replace', img: name });
    swapPreview.set(key, url);
    paintPageNative(rec);
    toast(t('已换图，导出时写入文件'), 2600, 'ok');
  } catch (e) {
    toast(e.message || t('换图失败'), 4200, 'err');
  }
}

export function previewMove(rec, index, dxScreen, dyScreen) {
  const el = rec.wrap.querySelector(
    `.nat-obj[data-page="${rec.num}"][data-index="${index}"]`);
  if (el) el.style.transform = `translate(${dxScreen}px, ${dyScreen}px)`;
}

const HIT_PAD = 4;

export function hitTestNative(rec, clientX, clientY) {
  if (!rec || !rec.wrap) return null;
  const list = pageObjects(rec.num);
  if (!list.length) return null;
  const box = rec.wrap.getBoundingClientRect();
  const x = clientX - box.left;
  const y = clientY - box.top;

  let best = null;
  for (const o of list) {
    const r = rectScreen(rec, o);
    if (!r) continue;
    if (x < r.left - HIT_PAD || x > r.left + r.width + HIT_PAD) continue;
    if (y < r.top - HIT_PAD || y > r.top + r.height + HIT_PAD) continue;

    const area = r.width * r.height;
    if (!best || area < best.area) best = { obj: o, area };
  }
  return best ? best.obj : null;
}

export function selectNative(rec, obj) {
  natState.sel = { page: rec.num, index: obj.index };
  paintPageNative(rec);
  showBar(rec, obj);
}

export function clearNativeSelection() {
  const sel = natState.sel;
  natState.sel = null;
  hideBar();
  if (!sel) return;
  const rec = state.pages.find(p => p.num === sel.page);
  if (rec) paintPageNative(rec);
}

export function toggleDelete(rec, obj) {
  const op = opFor(rec.num, obj.index);
  if (op && op.action === 'delete') dropOp(rec.num, obj.index);
  else setOp({ page: rec.num, action: 'delete', index: obj.index });
  paintPageNative(rec);
  if (natState.sel) showBar(rec, obj);
  return !!(opFor(rec.num, obj.index));
}

export function commitMove(rec, obj, dxScreen, dyScreen) {
  const vp = rec.viewport;
  const op = opFor(rec.num, obj.index);
  if (op && op.action === 'delete') return null;

  let dx = 0;
  let dy = 0;
  if (vp && typeof vp.convertToPdfPoint === 'function') {
    const a = vp.convertToPdfPoint(0, 0);
    const b = vp.convertToPdfPoint(dxScreen, dyScreen);
    dx = b[0] - a[0];
    dy = b[1] - a[1];
  } else {

    const s = (vp && vp.scale) || 1;
    dx = dxScreen / s;
    dy = -dyScreen / s;
  }
  if (!isFinite(dx) || !isFinite(dy)) return null;
  if (Math.abs(dx) < 0.05 && Math.abs(dy) < 0.05) return null;

  const base = op && op.action === 'move' ? { dx: op.dx || 0, dy: op.dy || 0 } : { dx: 0, dy: 0 };
  const next = {
    page: rec.num,
    action: 'move',
    index: obj.index,
    dx: Math.round((base.dx + dx) * 10) / 10,
    dy: Math.round((base.dy + dy) * 10) / 10,
  };
  setOp(next);
  return next;
}

export function nativePayload() {
  return nativePayloadOf(natState.ops);
}

let barEl = null;

function ensureBar() {
  if (barEl && document.body.contains(barEl)) return barEl;
  const bar = document.createElement('div');
  bar.className = 'nat-bar';
  bar.hidden = true;

  bar.innerHTML = '<span class="nb-name"></span>'
    + '<button class="ob-btn" data-act="swap"></button>'
    + '<button class="ob-btn danger" data-act="del"></button>';
  document.body.appendChild(bar);
  bar.addEventListener('mousedown', (e) => {

    e.preventDefault();
    e.stopPropagation();
  });
  bar.addEventListener('click', (e) => {
    const btn = e.target.closest('.ob-btn');
    if (!btn) return;
    e.preventDefault();
    e.stopPropagation();
    const sel = natState.sel;
    if (!sel) return;
    const rec = state.pages.find(p => p.num === sel.page);
    const obj = pageObjects(sel.page).find(o => o.index === sel.index);
    if (!rec || !obj) return;
    if (btn.dataset.act === 'del') toggleDelete(rec, obj);
    else if (btn.dataset.act === 'swap') swapImage(rec, obj);
  });
  barEl = bar;
  return bar;
}

export function hideBar() {
  if (barEl) barEl.hidden = true;
}

function showBar(rec, obj) {
  const bar = ensureBar();
  const r = rectScreen(rec, obj);
  if (!r) { hideBar(); return; }
  const box = rec.wrap.getBoundingClientRect();
  const op = opFor(rec.num, obj.index);
  const del = op && op.action === 'delete';

  const base = obj.kind === 'image' ? t('图片') : t('图形');
  bar.querySelector('.nb-name').textContent = del
    ? t('已标记删除')
    : (obj.movable === false ? base + t('（不可移动）') : base);
  const btn = bar.querySelector('[data-act="del"]');
  btn.textContent = del ? t('撤销删除') : t('删除');
  btn.classList.toggle('danger', !del);

  const swap = bar.querySelector('[data-act="swap"]');
  const canSwap = obj.kind === 'image' && !del;
  swap.hidden = !canSwap;
  if (canSwap) {
    swap.textContent = op && op.action === 'replace' ? t('换回原图') : t('换图');
  }
  bar.hidden = false;

  const top = box.top + r.top - bar.offsetHeight - 8;
  const left = box.left + r.left;
  const useBelow = top < 8;
  bar.style.left = Math.max(8, Math.min(left, window.innerWidth - bar.offsetWidth - 8)) + 'px';
  bar.style.top = (useBelow ? box.top + r.top + r.height + 8 : top) + 'px';
}
