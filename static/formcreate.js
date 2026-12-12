import { t } from '/static/i18n.js';
import { state, $, toast, nextActionTick, debounce } from '/static/core.js';
import { placePop } from '/static/batch.js';
import {
  paintFormLayer, setRemovedProvider, setSelectionProvider,
  setValueGrowProvider,
} from '/static/formlayer.js';

const MIN_DRAG = 8;
const MIN_FIELD_PT = 8;
const MAX_UNDO = 50;

const LABEL_GAP = 4;
const LABEL_PAD = 3;
const MIN_INPUT_W = 48;

let active = false;
let drag = null;
let created = [];
let seq = 0;
let cfg = {
  type: 'text', multiline: false, label: '',

  options: ['选项 1', '选项 2'],
};
let hooks = {
  exitEditMode: () => {},
  existingNames: () => [],

  onChange: () => {},
};

let selectedName = null;
let selectedPage = 0;
let removedPdf = new Set();
let undoStack = [];
let lastFormTick = 0;
let warnedSelect = false;

function docKey() {
  return state.docId || state.filePath || '';
}

function uniqueName(base) {
  const used = new Set(hooks.existingNames ? hooks.existingNames() : []);
  for (const f of created) used.add(f.name);
  let name = base;
  let n = 2;
  while (used.has(name)) {
    name = base + '_' + n;
    n += 1;
  }
  return name;
}

function toPdfRect(pno, x0, y0, x1, y1) {
  const rec = state.pages[pno - 1];
  if (!rec || !rec.viewport) return null;
  try {
    const a = rec.viewport.convertToPdfPoint(x0, y0);
    const b = rec.viewport.convertToPdfPoint(x1, y1);
    if (!a || !b) return null;
    return [
      Math.min(a[0], b[0]), Math.min(a[1], b[1]),
      Math.max(a[0], b[0]), Math.max(a[1], b[1]),
    ];
  } catch (err) {
    return null;
  }
}

const measureCtx = (() => {
  try { return document.createElement('canvas').getContext('2d'); } catch (err) { return null; }
})();

function labelSize(h) {
  return Math.max(6, Math.min(h * 0.62, 18));
}

function measureLabel(text, size) {
  if (!text) return 0;
  let w = 0;
  if (measureCtx) {
    measureCtx.font = `${size}px "Noto Sans SC", "Microsoft YaHei", sans-serif`;
    w = measureCtx.measureText(text).width;
  }

  if (!Number.isFinite(w) || w < 0.5) {
    let em = 0;
    for (const ch of String(text)) {
      em += /[\u2e80-\u9fff\uff00-\uffef]/.test(ch) ? 1 : 0.55;
    }
    w = em * size;
  }
  return w;
}

function pageWidthPt(pno) {
  const rec = state.pages[pno - 1];
  const vb = rec && rec.viewport && rec.viewport.viewBox;
  return (vb && vb.length === 4) ? vb[2] - vb[0] : 595;
}

function withLabel(pno, rect, type, label) {
  const [x0, y0, x1, y1] = rect;
  const h = y1 - y0;
  const size = labelSize(h);

  const hasLabel = type === 'check' || type === 'choice';
  const lw = hasLabel ? measureLabel(label, size) : 0;

  const box = type === 'check' ? Math.min(h, x1 - x0) : 0;
  let nx1 = x1;

  if (type === 'check') {
    nx1 = x0 + box + (lw ? LABEL_GAP + lw + LABEL_PAD : 0);
  } else if (type === 'choice') {

    const head = lw ? LABEL_PAD + lw + LABEL_GAP : LABEL_PAD;
    nx1 = Math.max(nx1, x0 + head + 64);
  }

  nx1 = Math.max(nx1, x0 + MIN_FIELD_PT);
  nx1 = Math.min(nx1, pageWidthPt(pno) - LABEL_PAD);

  const total = nx1 - x0;
  return {
    rect: [x0, y0, nx1, y1],
    label,
    labelW: lw,
    size,

    boxFrac: type === 'check' && total > 0 ? box / total : 0,

    labelFrac: total > 0
      ? (lw ? (LABEL_PAD + lw + LABEL_GAP) / total : 0) : 0,
  };
}

function relPos(pageEl, e) {
  const b = pageEl.getBoundingClientRect();
  return { x: e.clientX - b.left, y: e.clientY - b.top };
}

function paintRubber() {
  if (!drag) return;
  const { rb, x0, y0, x1, y1 } = drag;
  rb.style.left = Math.min(x0, x1) + 'px';
  rb.style.top = Math.min(y0, y1) + 'px';
  rb.style.width = Math.abs(x1 - x0) + 'px';
  rb.style.height = Math.abs(y1 - y0) + 'px';
}

function clearDrag() {
  document.removeEventListener('mousemove', onMove);
  document.removeEventListener('mouseup', onUp, true);
  if (!drag) return;
  if (drag.rb) drag.rb.remove();
  drag = null;
}

export function onFieldMouseDown(e) {
  if (!active) return false;
  if (e.button !== 0) return false;
  const pageEl = e.target.closest && e.target.closest('.page');
  if (!pageEl) return false;
  const pno = parseInt(pageEl.dataset.page, 10);
  if (!pno) return false;

  e.preventDefault();
  e.stopPropagation();

  const p = relPos(pageEl, e);
  let rb = pageEl.querySelector(':scope > .field-rubber');
  if (rb) rb.remove();
  rb = document.createElement('div');
  rb.className = 'field-rubber';
  pageEl.appendChild(rb);

  drag = { pageEl, pno, x0: p.x, y0: p.y, x1: p.x, y1: p.y, rb };
  paintRubber();

  document.addEventListener('mousemove', onMove);
  document.addEventListener('mouseup', onUp, true);
  return true;
}

function onMove(e) {
  if (!drag) return;
  const p = relPos(drag.pageEl, e);
  drag.x1 = p.x;
  drag.y1 = p.y;
  paintRubber();
}

function onUp() {
  document.removeEventListener('mousemove', onMove);
  document.removeEventListener('mouseup', onUp, true);
  if (!drag) return;
  const d = drag;
  const w = Math.abs(d.x1 - d.x0);
  const h = Math.abs(d.y1 - d.y0);
  const pno = d.pno;
  const x0 = Math.min(d.x0, d.x1);
  const y0 = Math.min(d.y0, d.y1);
  const x1 = Math.max(d.x0, d.x1);
  const y1 = Math.max(d.y0, d.y1);
  clearDrag();
  if (w < MIN_DRAG || h < MIN_DRAG) return;

  const rect = toPdfRect(pno, x0, y0, x1, y1);
  if (!rect) {
    toast(t('这一页还没渲染完，稍等一下再拖'), 2200);
    return;
  }
  if (rect[2] - rect[0] < MIN_FIELD_PT || rect[3] - rect[1] < MIN_FIELD_PT) {
    toast(t('框太小了，拉大一点再松手'), 2000);
    return;
  }
  addField(pno, rect);

  const pop = $('fieldPop');
  const cfgWasOpen = !!(pop && !pop.hidden);
  setActive(false, { keepCfg: cfgWasOpen });
}

function addField(pno, rawRect) {
  seq += 1;
  const type = (cfg.type === 'check' || cfg.type === 'choice')
    ? cfg.type : 'text';
  const prefix = type === 'check' ? 'check' : (type === 'choice' ? 'choice' : 'text');
  const name = uniqueName(prefix + seq);
  const label = type === 'text' ? '' : cfg.label;
  const g = withLabel(pno, rawRect, type, label);

  const opts = type === 'choice' ? (cfg.options || []).slice() : [];
  created.push({
    page: pno,

    baseRect: rawRect.slice(),
    rect: g.rect,
    type,
    name,
    value: type === 'check' ? false : '',
    multiline: type === 'text' && !!cfg.multiline,
    label: g.label,
    labelW: g.labelW,
    size: g.size,
    boxFrac: g.boxFrac,
    labelFrac: g.labelFrac,
    options: opts,
  });
  pushUndo({ kind: 'place', name, page: pno });
  repaint(pno);
  updateHint();
  hooks.onChange();

  selectField(name, pno);

  toast(g.label
    ? t('已放置第 {n} 个框，带说明文字「{label}」', { n: created.length, label: g.label })
    : (type === 'check'
      ? t('已放置第 {n} 个复选框。点右侧箭头可以给它加说明文字', { n: created.length })
      : t('已放置第 {n} 个文本框，双击就能填', { n: created.length })), 2600);
}

function repaint(pno) {
  const rec = state.pages[pno - 1];
  if (!rec || !rec.rendered) return;
  if (rec.pdfPage) {
    paintFormLayer(rec, rec.pdfPage, docKey());
    return;
  }

  state.pdf.getPage(pno).then(pg => {
    rec.pdfPage = pg;
    paintFormLayer(rec, pg, docKey());
  }).catch(() => {  });
}

function findCreated(name) {
  if (!name) return null;
  return created.find(f => f.name === name) || null;
}

export function applyLabel(text) {
  const val = String(text == null ? '' : text);

  const f = findCreated(selectedName);

  if (f && f.type !== 'check') return false;

  cfg.label = val;

  updateHint();

  if (!f) return false;

  const g = withLabel(f.page, f.baseRect, f.type, val);
  f.rect = g.rect;
  f.label = val;
  f.labelW = g.labelW;
  f.size = g.size;
  f.boxFrac = g.boxFrac;
  f.labelFrac = g.labelFrac;
  repaint(f.page);
  hooks.onChange();
  return true;
}

export function labelOfSelected() {
  const f = findCreated(selectedName);
  return f ? (f.label || '') : null;
}

const schedulePersist = debounce(() => {
  if (hooks.onChange) hooks.onChange();
}, 500);

export function growFieldToValue(cell, input, name) {
  const f = findCreated(name);
  if (!f || f.type !== 'text' || !cell || !f.rect) return;

  const h = f.rect[3] - f.rect[1];
  const size = f.size || labelSize(h);
  const textW = measureLabel(input.value || '', size);
  if (textW <= 0) return;

  const head = f.labelW ? LABEL_PAD + f.labelW + LABEL_GAP : LABEL_PAD;
  const need = head + textW + size * 0.8 + LABEL_PAD;
  const cur = f.rect[2] - f.rect[0];
  if (need <= cur + 0.5) return;

  const nx1 = Math.min(f.rect[0] + need, pageWidthPt(f.page) - LABEL_PAD);
  const grow = nx1 - f.rect[2];
  if (grow <= 0.5) return;

  f.baseRect[2] += grow;
  f.rect[2] = nx1;

  const rec = state.pages[f.page - 1];
  const vpScale = rec && rec.viewport ? rec.viewport.scale : 0;
  const screenW = cell.getBoundingClientRect().width;
  const scale = vpScale > 0 ? vpScale : (cur > 0 ? screenW / cur : 1);
  const len = Math.round((nx1 - f.rect[0]) * scale);
  const rot = ((state.rotation || 0) % 360 + 360) % 360;
  if (rot === 90 || rot === 270) cell.style.height = len + 'px';
  else cell.style.width = len + 'px';

  repositionFieldBar();
  schedulePersist();
}

export function setActive(on, opts) {
  const keepCfg = !!(opts && opts.keepCfg);
  active = !!on;
  const btn = $('btnFormField');
  if (btn) {
    btn.classList.toggle('on', active);
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  }
  document.body.classList.toggle('field-placing', active);
  if (active) {

    if (hooks.exitEditMode) hooks.exitEditMode();

    clearDrag();
    updateHint();
    toast(t('在页面上拖一个框，拖完自动退出'), 2200);
  } else {

    clearDrag();
    if (!keepCfg) closeCfg();
    updateHint();
  }
}

export function isFieldPlacing() {
  return active;
}

export function stopFieldPlacing() {
  setActive(false);
}

export function closeFieldCfg() {
  closeCfg();
}

function findCell(name) {
  if (!name) return null;
  const cells = document.querySelectorAll('.form-layer .ff');
  for (const el of cells) {
    if (el.dataset.field === name) return el;
  }
  return null;
}

function placeFieldBar(cell) {
  const bar = $('fieldBar');
  if (!bar || bar.hidden || !cell) return;
  const r = cell.getBoundingClientRect();
  const w = bar.offsetWidth || 280;
  const h = bar.offsetHeight || 34;
  let left = r.left;
  if (left + w > window.innerWidth - 12) left = window.innerWidth - w - 12;
  let top = r.bottom + 8;
  if (top + h > window.innerHeight - 12) top = Math.max(12, r.top - h - 8);
  bar.style.left = Math.max(12, left) + 'px';
  bar.style.top = top + 'px';
}

let barPendingName = '';

function showFieldBar(name) {
  cancelBarHide();
  const bar = $('fieldBar');
  if (!bar) return;
  const cell = findCell(name);
  if (!cell) {
    bar.hidden = true;
    barPendingName = name;
    return;
  }
  barPendingName = '';
  const f = findCreated(name);

  const nameEl = $('fbName');
  if (nameEl) {
    nameEl.textContent = f
      ? (f.type === 'check' ? t('复选框') : t('文本框'))
      : t('原文件字段');
  }
  const inp = $('fbLabel');
  if (inp) {
    const isCheck = !!(f && f.type === 'check');

    inp.value = isCheck ? (f.label || '') : '';
    inp.disabled = !isCheck;
    inp.placeholder = !f
      ? t('原文件字段')
      : (isCheck ? t('说明文字（可留空）') : t('文本框不需要说明文字'));
    inp.title = !f
      ? t('这个字段来自原 PDF，旁边那行字是页面内容，不是字段属性')
      : (isCheck
        ? t('框左边的文字；改一个字，框的宽度就跟着重算')
        : t('文本框本身就是输入区，不需要额外的说明文字'));
  }
  bar.hidden = false;
  placeFieldBar(cell);
}

function hideFieldBar() {
  cancelBarHide();
  barPendingName = '';
  const bar = $('fieldBar');
  if (bar) bar.hidden = true;
}

let barHideTimer = 0;

function cancelBarHide() {
  if (barHideTimer) { clearTimeout(barHideTimer); barHideTimer = 0; }
}

export function repositionFieldBar() {
  if (!selectedName) return;
  const cell = findCell(selectedName);
  if (cell) {
    cancelBarHide();
    placeFieldBar(cell);
    return;
  }

  cancelBarHide();
  barHideTimer = setTimeout(() => {
    barHideTimer = 0;
    if (!selectedName) return;
    if (!findCell(selectedName)) hideFieldBar();
  }, 600);
}

export function onFieldSelectMouseDown(e) {
  if (e.button !== 0) return false;
  const cell = e.target.closest && e.target.closest('.form-layer .ff');
  if (!cell || !cell.dataset.field) return false;

  if (cell.classList.contains('ff-editing')) return false;

  if (e.detail > 1) return false;

  if (document.body.classList.contains('edit-mode')
      && hooks.isSelectTool && !hooks.isSelectTool()) return false;

  e.preventDefault();
  selectField(cell.dataset.field, parseInt(cell.dataset.page, 10) || 0);
  return true;
}

export function selectField(name, pageNo) {
  const changed = name && name !== selectedName;
  selectedName = name || null;
  selectedPage = name ? (pageNo || 0) : 0;
  paintSelection();

  if (selectedName) showFieldBar(selectedName);
  else hideFieldBar();

  const pop = $('fieldPop');
  if (pop && !pop.hidden) syncControls();

  if (changed && !warnedSelect) {
    warnedSelect = true;
    toast(t('已选中：双击填写，Delete 删除，Esc 取消'), 2600);
  }
}

export function clearFieldSelection() {
  if (!selectedName) return;
  selectedName = null;
  selectedPage = 0;
  paintSelection();
  hideFieldBar();
}

export function getSelectedField() {
  if (!selectedName) return null;

  if (document.body.classList.contains('edit-mode')
      && hooks.isSelectTool && !hooks.isSelectTool()) return null;
  return { name: selectedName, page: selectedPage };
}

function paintSelection() {
  for (const el of document.querySelectorAll('.form-layer .ff')) {
    el.classList.toggle('ff-sel', !!selectedName && el.dataset.field === selectedName);
  }
}

export function deleteSelectedField() {
  const sel = getSelectedField();
  if (!sel) return false;
  const name = sel.name;

  const at = created.findIndex(f => f.name === name);
  if (at >= 0) {
    const f = created[at];
    created.splice(at, 1);

    removedPdf.add(name);
    pushUndo({ kind: 'created', field: f, index: at });
    selectedName = null;
    selectedPage = 0;
    repaint(f.page);
  } else {
    if (removedPdf.has(name)) return false;
    removedPdf.add(name);
    pushUndo({ kind: 'pdf', name, page: sel.page });
    selectedName = null;
    selectedPage = 0;
    repaint(sel.page);
  }

  updateHint();
  hooks.onChange();
  toast(t('已删除这个字段（导出时生效）'), 2000);
  return true;
}

export function getRemovedFields() {
  return Array.from(removedPdf);
}

export function restoreRemovedFields(list) {
  const next = new Set();
  for (const n of (Array.isArray(list) ? list : [])) {
    if (typeof n === 'string' && n) next.add(n);
  }
  removedPdf = next;
  if (selectedName && removedPdf.has(selectedName)) {
    selectedName = null;
    selectedPage = 0;
  }

  for (let i = 0; i < (state.pages || []).length; i += 1) {
    if (state.pages[i] && state.pages[i].rendered) repaint(i + 1);
  }
}

export function getLastFormTick() {
  return lastFormTick;
}

export function undoFormAction() {
  const act = undoStack.pop();
  if (!act) return false;

  if (act.kind === 'place') {

    const at = created.findIndex(f => f.name === act.name);
    if (at < 0) return false;
    created.splice(at, 1);
    repaint(act.page);
  } else if (act.kind === 'created') {

    const at = Math.max(0, Math.min(act.index, created.length));
    created.splice(at, 0, act.field);

    removedPdf.delete(act.field.name);
    repaint(act.field.page);
  } else if (act.kind === 'pdf') {

    removedPdf.delete(act.name);
    repaint(act.page);
  } else {
    return false;
  }

  if (selectedName && !fieldExists(selectedName)) {
    selectedName = null;
    selectedPage = 0;
  }

  if (!selectedName) hideFieldBar();
  paintSelection();
  updateHint();
  hooks.onChange();
  toast(t('已撤销'), 900);
  return true;
}

function fieldExists(name) {
  if (created.some(f => f.name === name)) return true;
  if (removedPdf.has(name)) return false;

  for (const el of document.querySelectorAll('.form-layer .ff')) {
    if (el.dataset.field === name) return true;
  }
  return false;
}

function pushUndo(act) {
  undoStack.push(act);
  if (undoStack.length > MAX_UNDO) undoStack.shift();

  lastFormTick = nextActionTick();
}

export function getCreatedFields() {
  return created.map(f => ({
    page: f.page,
    rect: f.rect.slice(),
    type: f.type,
    name: f.name,
    value: f.value,
    multiline: !!f.multiline,

    label: f.type === 'text' ? '' : (f.label || ''),
    labelW: f.type === 'text' ? 0 : (f.labelW || 0),
    options: f.type === 'choice' ? (f.options || []).slice() : [],
  }));
}

export function createdForPage(pno) {
  return created
    .filter(f => f.page === pno)
    .map(f => ({
      subtype: 'Widget',
      fieldType: f.type === 'check' ? 'Btn'
        : (f.type === 'choice' ? 'Ch' : 'Tx'),
      fieldName: f.name,
      fieldValue: f.type === 'check' ? (f.value ? 'Yes' : 'Off')
        : (f.value || ''),
      fieldFlags: f.multiline ? (1 << 12) : 0,
      checkBox: f.type === 'check',
      exportValue: 'Yes',

      options: f.type === 'choice'
        ? (f.options || []).map(o => ({ exportValue: o, displayValue: o }))
        : undefined,
      readOnly: false,
      rect: f.rect.slice(),

      __label: f.type === 'text' ? '' : (f.label || ''),
      __labelSize: f.size || 0,
      __boxFrac: f.boxFrac || 0,
      __labelFrac: f.labelFrac || 0,
    }));
}

export function resetCreated() {
  created = [];
  seq = 0;
  removedPdf = new Set();
  selectedName = null;
  selectedPage = 0;
  undoStack = [];
  lastFormTick = 0;
  updateHint();
}

export function snapshotForm() {
  return {
    created: created.map(f => ({ ...f, rect: f.rect.slice() })),
    removed: Array.from(removedPdf),
    undo: undoStack.map(a => ({ ...a })),
    seq,
    tick: lastFormTick,
    sel: selectedName,
    selPage: selectedPage,
  };
}

export function restoreForm(snap) {
  if (!snap) { resetCreated(); return; }
  created = (snap.created || []).map(f => ({ ...f, rect: (f.rect || []).slice() }));
  removedPdf = new Set(snap.removed || []);
  undoStack = (snap.undo || []).map(a => ({ ...a }));
  seq = snap.seq || 0;
  lastFormTick = snap.tick || 0;
  selectedName = snap.sel || null;
  selectedPage = snap.selPage || 0;
  updateHint();
}

function updateHint() {
  const el = $('fieldHint');
  if (!el) return;
  const lab = (cfg.label || '').trim();

  const isCheck = cfg.type === 'check';
  const isChoice = cfg.type === 'choice';
  const hasLabel = isCheck || isChoice;

  if (active) {
    if (isCheck) {
      el.textContent = lab
        ? t('拖一个框：右边会跟上「{label}」', { label: lab })
        : t('在页面上拖一个框，旁边会自动跟一行说明文字');
    } else if (isChoice) {
      const n = (cfg.options || []).length;
      if (!n) el.textContent = t('先在下面写好选项，再拖框');
      else el.textContent = lab
        ? t('拖一个框：{n} 个选项可选，右边跟上「{label}」',
            { n, label: lab })
        : t('拖一个框：{n} 个选项可选', { n });
    } else {
      el.textContent = t('在页面上拖一个框，拖完自动退出');
    }
  } else if (hasLabel && lab) {
    el.textContent = t('下一个框会带「{label}」，拖一个试试', { label: lab });
  } else if (created.length) {
    el.textContent = t('已放置 {n} 个可填写框，再点按钮继续加', { n: created.length });
  } else {
    el.textContent = isCheck
      ? t('拖一个框＝一个小方块；写「说明文字」后旁边会跟一行字')
      : (isChoice
        ? t('拖一个框＝一个下拉菜单，选项在下面填，每行一个')
        : t('拖一个框＝留一个空位，双击就能填字'));
  }
}

function syncControls() {
  if ($('fieldType')) $('fieldType').value = cfg.type;
  if ($('fieldMulti')) {
    $('fieldMulti').checked = !!cfg.multiline;

    $('fieldMulti').disabled = cfg.type !== 'text';
  }

  const row = $('fieldLabelRow');
  if (row) row.hidden = !(cfg.type === 'check' || cfg.type === 'choice');

  const optRow = $('fieldOptionsRow');
  if (optRow) optRow.hidden = cfg.type !== 'choice';
  if ($('fieldOptions')) {
    const want = (cfg.options || []).join('\n');
    if ($('fieldOptions').value !== want) $('fieldOptions').value = want;
  }
  const lab = $('fieldLabel');
  if (lab) {

    const sel = labelOfSelected();
    const v = (sel && sel.length) ? sel : cfg.label;
    if (lab.value !== v) lab.value = v;
  }
}

function openCfg() {
  const pop = $('fieldPop');
  const btn = $('btnFormField');
  if (!pop || !btn) return;
  syncControls();
  updateHint();
  placePop(pop, btn);
}

function closeCfg() {
  const pop = $('fieldPop');
  if (pop) pop.hidden = true;
}

export function initFormCreate(h) {
  Object.assign(hooks, h || {});
  const main = $('btnFormField');
  const caret = $('btnFieldCfg');
  const pop = $('fieldPop');
  if (!main || !caret || !pop) return;

  setRemovedProvider(() => removedPdf);
  setSelectionProvider(() => selectedName);

  setValueGrowProvider(growFieldToValue);

  const barEl = $('fieldBar');
  if (barEl) {
    barEl.addEventListener('mousedown', (e) => {
      e.stopPropagation();

      const fbNow = $('fbLabel');
      if (e.target === barEl && fbNow && !fbNow.disabled) {
        e.preventDefault();
        fbNow.focus();
      }
    });
  }
  const fb = $('fbLabel');
  if (fb) {
    const relabelBar = debounce(() => {
      applyLabel(fb.value);
      repositionFieldBar();
    }, 120);
    fb.addEventListener('input', relabelBar);
    fb.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape' && e.key !== 'Enter') return;

      e.preventDefault();
      e.stopPropagation();

      fb.blur();
    });

    fb.addEventListener('mousedown', (e) => e.stopPropagation());
  }
  const fbDel = $('fbDelete');
  if (fbDel) {
    fbDel.addEventListener('mousedown', (e) => e.stopPropagation());
    fbDel.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (deleteSelectedField()) hideFieldBar();
    });
  }
  document.addEventListener('scroll', () => {
    if (selectedName) repositionFieldBar();
  }, true);

  document.addEventListener('pdf:form-layer-painted', () => {
    if (!selectedName) return;

    if (barPendingName === selectedName) showFieldBar(selectedName);
    else repositionFieldBar();
  });

  main.addEventListener('click', (e) => {
    e.stopPropagation();

    setActive(!active);
  });

  caret.addEventListener('click', (e) => {
    e.stopPropagation();
    if (!pop.hidden) { closeCfg(); return; }
    openCfg();
  });

  if ($('fieldType')) {
    $('fieldType').addEventListener('change', () => {
      const v = $('fieldType').value;
      cfg.type = (v === 'check' || v === 'choice') ? v : 'text';
      syncControls();
      updateHint();
    });
  }
  if ($('fieldMulti')) {
    $('fieldMulti').addEventListener('change', () => {
      cfg.multiline = !!$('fieldMulti').checked;
    });
  }
  if ($('fieldOptions')) {

    $('fieldOptions').addEventListener('input', () => {
      cfg.options = $('fieldOptions').value
        .split('\n').map(x => x.trim()).filter(Boolean);
    });
  }
  if ($('fieldLabel')) {

    const relabel = debounce(() => {
      applyLabel($('fieldLabel').value);
    }, 120);
    $('fieldLabel').addEventListener('input', relabel);
  }
  if ($('fieldCancel')) {
    $('fieldCancel').addEventListener('click', () => {
      closeCfg();
      setActive(false);
    });
  }
  if ($('fieldUndo')) {

    $('fieldUndo').addEventListener('click', () => {
      const last = created.pop();
      if (!last) return;
      repaint(last.page);
      updateHint();
    });
  }

  document.addEventListener('mousedown', (e) => {
    if (pop.hidden) return;
    if (pop.contains(e.target)) return;
    if (e.target.closest && e.target.closest('#fieldGroup')) return;
    closeCfg();
  });
}
