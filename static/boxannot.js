import { t } from '/static/i18n.js';
import { state, $, toast } from '/static/core.js';
import { addBoxAnnotation } from '/static/annot.js';
import { placePop } from '/static/batch.js';
import { renderSwatches } from '/static/swatches.js';

const CFG_KEY = 'pdfviewer.boxcfg';
const DEFAULT_CFG = { color: '#2563eb', width: 1.5, alpha: 0, dash: false };
const MIN_DRAG = 8;

let active = false;
let drag = null;
let cfg = loadCfg();
let hooks = { openAnnotPop: () => {}, exitEditMode: () => {} };

function loadCfg() {
  try {
    const raw = JSON.parse(localStorage.getItem(CFG_KEY) || 'null');
    if (!raw || typeof raw !== 'object') return { ...DEFAULT_CFG };
    return {

      color: /^#[0-9a-fA-F]{6}$/.test(raw.color) ? raw.color : DEFAULT_CFG.color,
      width: clampNum(raw.width, 0.3, 8, DEFAULT_CFG.width),
      alpha: clampNum(raw.alpha, 0, 0.8, DEFAULT_CFG.alpha),
      dash: !!raw.dash,
    };
  } catch (err) {
    return { ...DEFAULT_CFG };
  }
}

function saveCfg() {
  try { localStorage.setItem(CFG_KEY, JSON.stringify(cfg)); } catch (err) {  }
}

function clampNum(v, lo, hi, dflt) {
  const f = Number(v);
  if (!isFinite(f)) return dflt;
  return Math.max(lo, Math.min(hi, f));
}

function syncControls() {
  renderSwatches($('boxColors'), cfg.color, (hex) => {
    cfg.color = hex;
    saveCfg();
  }, { custom: true, customTitle: t('更多颜色') });
  if ($('boxWidth')) $('boxWidth').value = String(cfg.width);
  if ($('boxAlpha')) $('boxAlpha').value = String(cfg.alpha);
  if ($('boxDash')) $('boxDash').checked = cfg.dash;
}

function readControls() {
  cfg = {
    color: cfg.color,
    width: clampNum($('boxWidth') && $('boxWidth').value, 0.3, 8, DEFAULT_CFG.width),
    alpha: clampNum($('boxAlpha') && $('boxAlpha').value, 0, 0.8, DEFAULT_CFG.alpha),
    dash: !!($('boxDash') && $('boxDash').checked),
  };
  saveCfg();
}

function setActive(on) {
  if (active === on) return;
  active = on;
  document.body.classList.toggle('box-active', on);
  const btn = $('btnBoxAnnot');
  if (btn) btn.classList.toggle('on', on);

  if (!on) {
    clearDrag();
    return;
  }

  if (hooks.exitEditMode) hooks.exitEditMode();
  closeCfg();
  toast(t('在页面上拖一个框，Esc 退出'), 2200);
}

function clearDrag() {
  if (drag) {
    if (drag.rb && drag.rb.parentNode) drag.rb.remove();
    drag = null;
  }
  document.querySelectorAll('.box-rubber').forEach(el => el.remove());
}

function relPos(pageEl, e) {
  const b = pageEl.getBoundingClientRect();
  return {
    b,
    x: Math.max(0, Math.min(b.width, e.clientX - b.left)),
    y: Math.max(0, Math.min(b.height, e.clientY - b.top)),
  };
}

function paintRubber() {
  if (!drag || !drag.rb) return;
  const x0 = Math.min(drag.x0, drag.x1);
  const y0 = Math.min(drag.y0, drag.y1);
  const w = Math.abs(drag.x1 - drag.x0);
  const h = Math.abs(drag.y1 - drag.y0);
  drag.rb.style.cssText =
    `left:${x0}px;top:${y0}px;width:${w}px;height:${h}px`;

  drag.rb.style.border = `${Math.max(1, cfg.width * (state.scale || 1))}px `
    + `${cfg.dash ? 'dashed' : 'solid'} ${cfg.color}`;
  drag.rb.style.background = cfg.alpha > 0
    ? hexToRgba(cfg.color, cfg.alpha) : 'transparent';
}

export function onViewerMouseDown(e) {
  if (!active) return false;
  if (e.button !== 0) return false;
  const pageEl = e.target.closest && e.target.closest('.page');
  if (!pageEl) return false;
  const pno = parseInt(pageEl.dataset.page, 10);
  if (!pno) return false;

  e.preventDefault();
  e.stopPropagation();
  closeCfg();

  const p = relPos(pageEl, e);
  let rb = pageEl.querySelector(':scope > .box-rubber');
  if (rb) rb.remove();
  rb = document.createElement('div');
  rb.className = 'box-rubber';
  pageEl.appendChild(rb);

  drag = { pageEl, pno, b: p.b, x0: p.x, y0: p.y, x1: p.x, y1: p.y, rb };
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
  e.preventDefault();
}

function onUp(e) {
  if (!drag) return;
  const d = drag;
  drag = null;
  document.removeEventListener('mousemove', onMove);
  document.removeEventListener('mouseup', onUp, true);

  const x0 = Math.min(d.x0, d.x1);
  const x1 = Math.max(d.x0, d.x1);
  const y0 = Math.min(d.y0, d.y1);
  const y1 = Math.max(d.y0, d.y1);

  if (x1 - x0 < MIN_DRAG || y1 - y0 < MIN_DRAG) {

    if (d.rb) d.rb.remove();
    return;
  }

  const b = d.b;
  const W = b.width || 1;
  const H = b.height || 1;
  const r2 = (v) => Math.round(v * 100) / 100;
  const rect = {
    x: r2((x0 / W) * 100),
    y: r2((y0 / H) * 100),
    w: r2(((x1 - x0) / W) * 100),
    h: r2(((y1 - y0) / H) * 100),
  };

  if (d.rb) d.rb.remove();
  const item = addBoxAnnotation(d.pno, rect, cfg);
  setActive(false);

  hooks.openAnnotPop(item.id);
}

function openCfg() {
  const pop = $('boxPop');
  const btn = $('btnBoxAnnot');
  if (!pop || !btn) return;
  syncControls();
  placePop(pop, btn);
  const hint = $('boxHint');
  if (hint) {
    hint.textContent = active
      ? t('拖框即添加，Esc 退出')
      : t('参数只影响之后新画的框');
  }
}

function closeCfg() {
  const pop = $('boxPop');
  if (pop) pop.hidden = true;
}

export function initBoxAnnot(h) {
  Object.assign(hooks, h || {});
  const main = $('btnBoxAnnot');
  const caret = $('btnBoxCfg');
  const pop = $('boxPop');
  if (!main || !caret || !pop) return;

  main.addEventListener('click', (e) => {
    e.stopPropagation();

    if (active) { openCfg(); return; }
    setActive(true);
  });

  caret.addEventListener('click', (e) => {
    e.stopPropagation();
    if (!pop.hidden) { closeCfg(); return; }
    openCfg();
  });

  ['boxWidth', 'boxAlpha', 'boxDash'].forEach(id => {
    const el = $(id);
    if (el) el.addEventListener('change', readControls);
  });

  if ($('boxCancel')) $('boxCancel').addEventListener('click', closeCfg);
  if ($('boxStart')) {
    $('boxStart').addEventListener('click', () => {
      closeCfg();
      if (!active) setActive(true);
    });
  }

  document.addEventListener('mousedown', (e) => {
    if (pop.hidden) return;
    if (pop.contains(e.target)) return;
    if (e.target.closest && e.target.closest('#boxGroup')) return;
    closeCfg();
  });
}

export function isBoxAnnotActive() {
  return active;
}

export function deactivateBoxAnnot() {
  setActive(false);
}

export function closeBoxCfg() {
  closeCfg();
}

function hexToRgba(hex, alpha) {
  const h = (hex || '#2563eb').replace('#', '');
  const v = h.length === 3 ? h.split('').map(c => c + c).join('') : h;
  const n = parseInt(v, 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`;
}
