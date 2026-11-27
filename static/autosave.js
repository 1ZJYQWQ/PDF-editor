import { t } from '/static/i18n.js';
import { state, els, api, toast } from '/static/core.js';

import { pickTarget, shouldFlush } from '/static/savepolicy.js';

const MODE_KEY = 'pdfviewer:saveMode';

const DELAY = { data: 0, copy: 700, inplace: 8000 };

const DRAFT_MS = 200;

let mode = (() => {
  try {
    const v = localStorage.getItem(MODE_KEY);
    return (v === 'data' || v === 'copy' || v === 'inplace') ? v : 'copy';
  } catch (e) { return 'copy'; }
})();

let provider = null;
let onWelded = null;
let timer = null;
let running = null;
let pending = false;

const lastAtByDoc = new Map();
const lastPathByDoc = new Map();
let lastErr = '';
let draftTimers = {};

let warnedNoSource = false;

let encBlocked = false;
let warnedEnc = false;

export function getMode() { return mode; }

export function setMode(m) {
  if (m !== 'data' && m !== 'copy' && m !== 'inplace') return;
  if (m === mode) return;
  mode = m;
  try { localStorage.setItem(MODE_KEY, m); } catch (e) {  }
  lastErr = '';
  if (timer) { clearTimeout(timer); timer = null; }
  paint();

  if (m !== 'data') requestFlush();
}

export function setPayloadProvider(fn) { provider = fn; }
export function setWeldHandler(fn) { onWelded = fn; }

export function requestFlush() {
  if (!provider) return;
  if (!shouldFlush(mode, state.docId, state.filePath)) return;
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => { timer = null; flushNow(); }, DELAY[mode] || 700);
}

export function cancelFlush() {
  if (timer) { clearTimeout(timer); timer = null; }
  pending = false;
}

export async function flushNow() {
  if (!provider) return false;
  if (!shouldFlush(mode, state.docId, state.filePath)) return false;

  if (running) { pending = true; return running; }

  running = (async () => {
    const atDoc = state.docId;
    const atPath = state.filePath;
    paint('saving');
    try {
      const payload = await provider();
      if (!payload || !payload.path) return false;

      payload.source = payload.path;
      payload.path = atPath;
      payload.docId = atDoc;

      const tgt = pickTarget(mode, state.noSource);
      payload.target = tgt;
      if (mode === 'inplace' && tgt === 'copy' && !warnedNoSource) {
        warnedNoSource = true;
        toast(t('这份文档没有可覆盖的原文件（新建或从本地拖入），已改为写工作副本。'), 4200);
      }

      const r = await api('/api/autosave', { method: 'POST', body: payload });

      if (state.docId !== atDoc) {
        if (r && r.target === 'inplace') {
          toast(t('原文件已写回，但当前已切到别的文档。请重新打开该文件再继续编辑。'), 5200);
        }
        return false;
      }

      lastAtByDoc.set(atDoc, r.at || Date.now() / 1000);
      lastPathByDoc.set(atDoc, r.path || '');
      lastErr = '';

      if (r.target === 'inplace') {

        if (r.docId && r.docId !== atDoc) {
          lastAtByDoc.set(r.docId, lastAtByDoc.get(atDoc) || 0);
          lastPathByDoc.set(r.docId, lastPathByDoc.get(atDoc) || '');
        }

        if (onWelded) {
          try { await onWelded(r); } catch (e) { console.warn(e); }
        }
        const name = String(r.path || '').split(/[\\/]/).pop();
        toast(t('已写回原文件：{name}', { name }) +
          (r.backup ? t('（原件备份在 backup/）') : ''), 4200);
      }
      encBlocked = false;
      paint('ok');
      return true;
    } catch (e) {
      lastErr = e.message || String(e);

      encBlocked = /加密/.test(lastErr);
      if (encBlocked && !warnedEnc) {
        warnedEnc = true;
        toast(t('加密文档不走自动保存（会产出明文）。要保存改动请用「导出」，并在那里保持加密。'), 5600);
      }
      paint('err');
      return false;
    }
  })();

  try {
    return await running;
  } finally {
    running = null;

    if (pending) { pending = false; requestFlush(); }
  }
}

export function requestDraft(kind, data) {
  if (!state.docId) return;
  if (!data) return;
  const did = state.docId;
  clearTimeout(draftTimers[kind]);
  draftTimers[kind] = setTimeout(() => {
    draftTimers[kind] = null;

    if (state.docId !== did) return;
    api('/api/draft', {
      method: 'POST',
      body: { docId: did, kind, data },
    }).catch(() => {  });
  }, DRAFT_MS);
}

export async function clearDraft(kind) {
  if (!state.docId) return;
  try {
    await api('/api/draft/clear', {
      method: 'POST', body: { docId: state.docId, kind: kind || null },
    });
  } catch (e) {  }
}

function clock(sec) {
  try {
    return new Date(sec * 1000).toLocaleTimeString();
  } catch (e) { return ''; }
}

function paint(phase) {
  const pop = els.savePop;
  if (pop) {
    pop.querySelectorAll('input[name="saveMode"]').forEach(inp => {
      inp.checked = inp.value === mode;

      if (inp.value === 'inplace') inp.disabled = !!state.noSource;
    });
  }
  if (els.saveInplaceNote) {
    els.saveInplaceNote.textContent = state.noSource
      ? t('这份文档没有原文件（新建或从本地拖入），选它会改为写工作副本。')
      : t('先备份原件，再覆盖它。写完这一轮编辑就焊进 PDF 了。');
  }
  if (els.savePath) {
    const lp = state.docId ? lastPathByDoc.get(state.docId) : '';
    els.savePath.textContent = lp ? t('最近写入：{path}', { path: lp }) : '';
  }

  const chip = els.saveChip;
  if (!chip) return;

  const hasDoc = !!state.docId;
  chip.hidden = !hasDoc;
  if (!hasDoc) return;

  const lastAt = lastAtByDoc.get(state.docId) || 0;

  let text = '';
  let cls = '';
  if (phase === 'saving') {
    text = t('保存中…'); cls = 'saving';
  } else if (!state.filePath) {

    text = t('仅存数据'); cls = 'err';
  } else if (encBlocked) {

    text = t('加密文档 · 用导出'); cls = 'err';
  } else if (phase === 'err' || lastErr) {
    text = t('保存失败'); cls = 'err';
  } else if (mode === 'data') {

    text = t('数据已保存'); cls = 'ok';
  } else if (lastAt) {
    text = t('已保存 {time}', { time: clock(lastAt) }); cls = 'ok';
  } else {
    text = t('自动保存'); cls = '';
  }
  chip.textContent = text;
  chip.className = 'save-chip' + (cls ? ' ' + cls : '');
  chip.title = encBlocked
    ? t('加密文档不走自动保存（会产出明文）。请用「导出」并保持加密。')
    : lastErr ? t('自动保存失败：') + lastErr
      : t('改动会自动落盘。点这里看/改保存位置');
}

export function bindAutosaveUI() {
  const chip = els.saveChip;
  const pop = els.savePop;
  if (!chip || !pop) return;

  chip.addEventListener('click', (e) => {
    e.stopPropagation();
    pop.hidden = !pop.hidden;
    if (!pop.hidden) paint();
  });

  pop.addEventListener('click', (e) => e.stopPropagation());
  pop.addEventListener('change', (e) => {
    const inp = e.target;
    if (inp && inp.name === 'saveMode') setMode(inp.value);
  });

  if (els.saveNow) {
    els.saveNow.addEventListener('click', () => {
      if (mode === 'data') {
        toast(t('「只存数据」不会产出 PDF，要拿文件请用「导出」'), 3200);
        return;
      }
      flushNow();
    });
  }

  document.addEventListener('mousedown', (e) => {
    if (pop.hidden) return;
    if (pop.contains(e.target) || chip.contains(e.target)) return;
    pop.hidden = true;
  });

  paint();
}

export function refreshChip() { paint(); }

export function resetAutosaveUI() {
  lastErr = '';
  warnedNoSource = false;
  encBlocked = false;
  warnedEnc = false;
  if (timer) { clearTimeout(timer); timer = null; }
  paint();
}
