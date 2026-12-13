import { t } from '/static/i18n.js';
import { state, $, escapeHtml, toast , errText, pdfjsLib} from '/static/core.js';
import { exportPdf, downloadServerFile } from '/static/edit.js';

let hooks = {
  goToPage: () => {},
  flashBoxes: () => {},
  applyStagePreview: null,
  askPassword: null,
};

export function initBatchUI(h) {
  Object.assign(hooks, h || {});
  bindFindReplace();
  bindTermRedact();
  bindRangeExport();
  bindStamp();
  bindCrop();
  bindNormalize();
  bindImageExport();
}

const keyOf = (h) =>
  `${h.page}:${h.para}:${h.cell ? h.cell[0] + '.' + h.cell[1] : ''}`;

const labelOf = (h) =>
  t('第 {page} 页 · 第 {v} 段', { page: h.page, v: h.para + 1 }) + (h.cell ? t('（表格第 {v} 行第 {v2} 列）', { v: h.cell[0] + 1, v2: h.cell[1] + 1 }) : '');

function escapeRe(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function markPreview(text, term, ignoreCase) {
  if (!term) return escapeHtml(text);
  const re = new RegExp(escapeRe(term), ignoreCase ? 'gi' : 'g');
  let out = '';
  let last = 0;
  let m;
  let guard = 0;
  while ((m = re.exec(text)) && guard++ < 200) {
    if (!m[0]) { re.lastIndex++; continue; }
    out += escapeHtml(text.slice(last, m.index)) +
      '<mark>' + escapeHtml(m[0]) + '</mark>';
    last = m.index + m[0].length;
  }
  out += escapeHtml(text.slice(last));
  return out;
}

export function placePop(pop, anchor) {
  pop.hidden = false;
  const r = anchor.getBoundingClientRect();
  const w = pop.offsetWidth || 300;
  const h = pop.offsetHeight || 200;
  let left = r.left;
  if (left + w > window.innerWidth - 12) left = window.innerWidth - w - 12;
  let top = r.bottom + 8;
  if (top + h > window.innerHeight - 12) top = Math.max(12, r.top - h - 8);
  pop.style.left = Math.max(12, left) + 'px';
  pop.style.top = top + 'px';
}

let hits = [];
let picked = new Set();
let lastTerm = '';
let lastIgnoreCase = false;

function bindFindReplace() {
  const btnFind = $('bpSearch');
  const btnAll = $('bpReplaceAll');
  const btnSel = $('bpReplaceSel');
  if (!btnFind) return;

  btnFind.addEventListener('click', doFind);
  $('bpFind').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); doFind(); }
  });
  $('bpRepl').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); doReplace(false); }
  });
  btnAll.addEventListener('click', () => doReplace(false));
  btnSel.addEventListener('click', () => doReplace(true));

  $('bpList').addEventListener('click', (e) => {
    const row = e.target.closest('.bp-hit');
    if (!row) return;
    const h = hits[parseInt(row.dataset.i, 10)];
    if (!h) return;
    if (e.target.matches('input[type=checkbox]')) {
      const k = keyOf(h);
      if (e.target.checked) picked.add(k); else picked.delete(k);
      row.classList.toggle('off', !e.target.checked);
      syncPickButtons();
      return;
    }

    hooks.goToPage(h.page);
    hooks.flashBoxes(h.page, h.boxes);
  });
}

function syncPickButtons() {
  const n = picked.size;
  const btnSel = $('bpReplaceSel');
  if (btnSel) btnSel.disabled = n === 0;
  const btnAll = $('bpReplaceAll');
  if (btnAll) btnAll.disabled = hits.length === 0;
  const scope = document.querySelector('.bp-scope');
  if (scope) scope.textContent = n === hits.length ? t('整篇') : t('选中 {n}', { n });
}

async function doFind() {
  const term = ($('bpFind').value || '').trim();
  if (!term) { toast(t('先输入要查找的内容'), 1600); return; }
  const src = state.contentPath || state.filePath;
  if (!src) { toast(t('请先打开一个文档'), 1600); return; }

  const btn = $('bpSearch');
  btn.disabled = true;
  $('bpCount').textContent = t('查找中…');
  try {
    const r = await fetch('/api/find', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path: src, term, ignore_case: !!$('bpIgnoreCase').checked,
      }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok || !d.ok) throw new Error(errText(d) || t('查找失败 ({status})', { status: r.status }));

    lastTerm = term;
    lastIgnoreCase = !!$('bpIgnoreCase').checked;
    hits = d.hits || [];
    picked = new Set(hits.map(keyOf));

    const total = hits.reduce((a, h) => a + h.count, 0);
    $('bpCount').textContent = hits.length
      ? t('{length} 段 / {total} 处', { length: hits.length, total })
      : t('没有找到');
    paintHits();
    syncPickButtons();
    if (!hits.length) toast(t('「{term}」没有找到', { term }), 2200);
  } catch (e) {
    $('bpCount').textContent = t('查找失败');
    toast(e.message || t('查找失败'), 4000);
  } finally {
    btn.disabled = false;
  }
}

function paintHits() {
  const box = $('bpList');
  if (!box) return;
  if (!hits.length) {
    box.hidden = false;
    box.innerHTML = t('<div class="bp-empty">没有匹配的段落</div>');
    return;
  }
  box.hidden = false;
  box.innerHTML = hits.slice(0, 200).map((h, i) => `
    <div class="bp-hit" data-i="${i}" title="${escapeHtml(labelOf(h))}">
      <input type="checkbox" checked>
      <span class="bp-page">${h.page}</span>
      <span class="bp-text">${markPreview(h.preview, lastTerm, lastIgnoreCase)}</span>
    </div>`).join('');
}

async function doReplace(onlyPicked) {
  const term = ($('bpFind').value || '').trim();
  const repl = $('bpRepl').value || '';
  if (!term) { toast(t('先输入要查找的内容'), 1600); return; }
  if (!hits.length) { toast(t('先点「查找」'), 1600); return; }

  if (onlyPicked && !picked.size) { toast(t('没有勾选任何一处'), 1600); return; }

  const targets = onlyPicked
    ? hits.filter(h => picked.has(keyOf(h)))
        .map(h => [h.page, h.para, h.cell])
    : null;
  const n = onlyPicked ? targets.length : hits.length;

  const btnAll = $('bpReplaceAll');
  const btnSel = $('bpReplaceSel');
  btnAll.disabled = true;
  btnSel.disabled = true;
  const before = $('bpCount').textContent;
  $('bpCount').textContent = t('替换中…');

  try {
    const body = {
      path: state.contentPath || state.filePath,
      term, repl,
      ignore_case: !!$('bpIgnoreCase').checked,
      name: state.fileName,
    };
    if (targets) body.targets = targets;

    if (state.stage && state.stage.id) body.stage = state.stage.id;

    const r = await fetch('/api/replace_all', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });

    if (!r.ok) {
      let msg = t('替换失败 ({status})', { status: r.status });
      try { const j = await r.json(); const m2 = errText(j); if (m2) msg = m2; } catch (e) {}
      throw new Error(msg);
    }

    const sid = r.headers.get('X-Stage-Id') || '';
    const rawPath = r.headers.get('X-Stage-Path') || '';
    let spath = rawPath;
    if (rawPath) {
      try { spath = decodeURIComponent(rawPath); } catch (e) { spath = rawPath; }
    }
    try { await r.arrayBuffer(); } catch (e) {  }

    if (!sid || !spath) throw new Error(t('服务端没有返回预览位置'));
    state.stage = { id: sid, path: spath };
    state.contentPath = spath;

    const edits = r.headers.get('X-Replace-Edits') || '0';
    const occ = r.headers.get('X-Replace-Occurrences') || '0';
    const skipped = r.headers.get('X-Replace-Skipped') || '';

    if (hooks.applyStagePreview) {
      await hooks.applyStagePreview({ stagePath: spath });
    }
    toast(t('已替换 {edits} 段（{occ} 处）', { edits, occ }) +
      (skipped ? t('；跳过：{v}', { v: decodeURIComponent(skipped) }) : ''),
      skipped ? 6000 : 3800);

    await doFind();
  } catch (e) {
    $('bpCount').textContent = before;
    toast(e.message || t('替换失败'), 5000);
  } finally {
    btnAll.disabled = false;
    btnSel.disabled = false;
    syncPickButtons();
  }
}

function bindTermRedact() {
  const btn = $('btnTermRedact');
  const pop = $('termPop');
  if (!btn || !pop) return;

  btn.addEventListener('click', () => {
    if (pop.hidden) placePop(pop, btn);
    else pop.hidden = true;
    if (!pop.hidden) $('termText').focus();
  });
  $('termCancel').addEventListener('click', () => { pop.hidden = true; });
  $('termOk').addEventListener('click', runTermRedact);

  const sel = $('termMode');
  if (sel) {
    const paint = () => {
      const del = sel.value === 'delete';
      const ok = $('termOk');
      if (ok) ok.textContent = del ? t('删除并另存为…') : t('涂黑并另存为…');
    };
    sel.addEventListener('change', paint);
    paint();
  }
}

async function runTermRedact() {
  const raw = $('termText').value || '';
  const terms = raw.split('\n').map(s => s.trim()).filter(Boolean);
  if (!terms.length) { toast(t('先输入要删除的词（一行一个）'), 2000); return; }
  const src = state.contentPath || state.filePath;
  if (!src) { toast(t('请先打开一个文档'), 1600); return; }

  const sel = ($('termMode') && $('termMode').value) || 'delete';
  const style = sel.startsWith('redact') ? 'redact' : 'delete';
  const mode = style === 'redact' ? sel.slice(7) : null;

  const scopeText = style === 'delete'
    ? t('删掉这些词，该段落重新折行，后面的文字往前补位，不留黑块')
    : {
      term: t('涂黑命中的那几个字（版面不动，盖一块黑）'),
      line: t('连命中的整行一起涂黑（版面不动）'),
      para: t('连命中的整段一起涂黑（版面不动）'),
    }[mode];

  const ok = confirm(
    t('将从文档里永久删除这些词命中的每一处：\n\n{v}\n\n', { v: terms.join(t('、')) }) +
    t('处理方式：{scopeText}\n', { scopeText }) +
    t('· 文字会被真正删掉，另存为新文件；\\n') +
    t('· 图片/扫描件里的文字删不掉。\\n\\n继续吗？'));
  if (!ok) return;

  const btn = $('termOk');
  btn.disabled = true;
  btn.textContent = t('处理中…');
  try {
    const r = await fetch('/api/redact_terms', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: src, terms, ignore_case: true, style, mode }),
    });
    if (!r.ok) {
      let msg = t('删除失败 ({status})', { status: r.status });
      try { const j = await r.json(); const m2 = errText(j); if (m2) msg = m2; } catch (e) {}
      throw new Error(msg);
    }

    const rawOut = r.headers.get('X-Out-Path') || '';
    let outPath = '';
    if (rawOut) {
      try { outPath = decodeURIComponent(rawOut); } catch (e) { outPath = rawOut; }
    }
    const cd = r.headers.get('Content-Disposition') || '';
    let name = t('{fileName}-{v}.pdf', { fileName: state.fileName, v: style === 'delete' ? t('已删除') : t('已涂黑') });
    const m = /filename\*=UTF-8''([^;]+)/.exec(cd);
    if (m) { try { name = decodeURIComponent(m[1]); } catch (e) {} }

    if (outPath) {
      downloadServerFile(outPath, name);
    } else {
      const blob = await r.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = name; a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    }

    $('termPop').hidden = true;

    let msg;
    let bad;
    if (style === 'delete') {
      const edits = r.headers.get('X-Delete-Edits') || '0';
      const removed = r.headers.get('X-Delete-Removed') || '0';
      const remaining = parseInt(r.headers.get('X-Delete-Remaining') || '0', 10);
      const residue = r.headers.get('X-Delete-Residue');
      const missing = r.headers.get('X-Delete-Missing') || '';
      const skipped = r.headers.get('X-Delete-Skipped') || '';
      const check = residue == null ? '' :
        (residue === '0' ? t('，复查残留 0 处') : t('，⚠ 复查仍有 {residue} 处残留', { residue }));

      const more = remaining > 0 ? t('；还有 {remaining} 段没处理，请再点一次', { remaining }) : '';
      msg = t('已删掉 {removed} 处（{edits} 段）{check}', { removed, edits, check }) +
        (missing ? t('；没找到：{v}', { v: decodeURIComponent(missing) }) : '') +
        (skipped ? t('；跳过：{v}', { v: decodeURIComponent(skipped) }) : '') + more;
      bad = !!missing || (residue && residue !== '0') || !!skipped || remaining > 0;
    } else {
      const regions = r.headers.get('X-Redact-Regions') || '0';
      const glyphs = r.headers.get('X-Redact-Glyphs') || '0';
      const missing = r.headers.get('X-Redact-Missing') || '';
      const residue = r.headers.get('X-Redact-Residue');
      const check = residue == null ? '' :
        (residue === '0' ? t('；复查残留 0 处') : t('；⚠ 复查仍有 {residue} 处残留', { residue }));
      msg = t('已涂黑 {regions} 处 / {glyphs} 个字形{check}', { regions, glyphs, check }) +
        (missing ? t('；没找到：{v}', { v: decodeURIComponent(missing) }) : '');
      bad = !!missing || (residue && residue !== '0');
    }
    toast(msg, bad ? 7000 : 4200);
  } catch (e) {
    toast(e.message || t('删除失败'), 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = t('删除并另存为…');
  }
}

function bindRangeExport() {
  const btn = $('btnRange');
  const pop = $('rangePop');
  if (!btn || !pop) return;

  btn.addEventListener('click', () => {
    if (pop.hidden) {
      placePop(pop, btn);
      $('rangeHint').textContent = state.pageCount
        ? t('本文档 {pageCount} 页', { pageCount: state.pageCount }) : '';
      $('rangeSpec').focus();
    } else {
      pop.hidden = true;
    }
  });
  $('rangeCancel').addEventListener('click', () => { pop.hidden = true; });

  $('rangeOk').addEventListener('click', async () => {
    const spec = ($('rangeSpec').value || '').trim();
    pop.hidden = true;
    await exportPdf(spec ? { range: spec } : {});
  });

  $('splitOk').addEventListener('click', runSplit);
}

async function runSplit() {
  const src = state.contentPath || state.filePath;
  if (!src) { toast(t('请先打开一个文档'), 1600); return; }
  const per = parseInt($('splitPer').value || '0', 10);
  if (!per || per < 1) { toast(t('先填每份几页'), 1800); return; }

  const btn = $('splitOk');
  btn.disabled = true;
  btn.textContent = t('拆分中…');
  try {
    let r = null;
    let d = null;
    for (let tries = 0; ; tries++) {
      r = await fetch('/api/split', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: src, per, name: state.fileName }),
      });
      d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) break;

      if (d.needPassword && tries < 3) {
        if (typeof hooks.askPassword !== 'function') {
          throw new Error(errText(d) || t('这份文档有口令保护'));
        }
        const pwd = await hooks.askPassword(
          t('「{name}」有口令保护，请输入密码', { name: state.fileName || '' }));
        if (pwd === null) { btn.textContent = t('拆分整篇'); return; }
        if (!pwd) { toast(t('口令不能为空'), 1600); continue; }
        const u = await fetch('/api/unlock', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: src, password: pwd }),
        });
        const ud = await u.json().catch(() => ({}));
        if (!u.ok || !ud.ok) toast(t('口令不正确，请重试'), 2000);
        continue;
      }
      throw new Error(errText(d) || t('拆分失败 ({status})', { status: r.status }));
    }

    const pop = $('rangePop');
    let box = pop.querySelector('.split-list');
    if (!box) {
      box = document.createElement('div');
      box.className = 'split-list';
      pop.appendChild(box);
    }
    box.innerHTML = d.files.map(f => `
      <a class="split-item" href="/api/file?download=1&path=${
        encodeURIComponent(f.path)}" title="${escapeHtml(f.path)}">
        ${escapeHtml(f.name)}
      </a>`).join('');
    $('rangeHint').textContent = t('已拆成 {count} 份，点名字下载', { count: d.count });
    toast(t('已拆分 {count} 份（每份 {per} 页）', { count: d.count, per }), 3200);
  } catch (e) {
    toast(e.message || t('拆分失败'), 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = t('拆分整篇');
  }
}

function bindStamp() {
  const btn = $('btnStamp');
  const pop = $('stampPop');
  if (!btn || !pop) return;

  btn.addEventListener('click', () => {
    if (pop.hidden) {
      placePop(pop, btn);
      $('stampHint').textContent = state.pageCount
        ? t('共 {pageCount} 页', { pageCount: state.pageCount })
        : '';
      $('stampWmText').focus();
    } else {
      pop.hidden = true;
    }
  });
  $('stampCancel').addEventListener('click', () => { pop.hidden = true; });

  $('stampOk').addEventListener('click', runStamp);
}

async function runStamp() {
  const src = state.contentPath || state.filePath;
  if (!src) { toast(t('请先打开一个文档'), 1600); return; }

  const wmText = ($('stampWmText').value || '').trim();
  const pnFormat = ($('stampPnFormat').value || '').trim();
  if (!wmText && !pnFormat) {
    toast(t('水印和页码都是空的，没什么可加'), 2400);
    $('stampWmText').focus();
    return;
  }

  const pagesSpec = ($('stampPages').value || '').trim();
  const spec = {
    watermark: {
      text: wmText,
      size: Number($('stampWmSize').value || 0),
      color: $('stampWmColor').value,
      opacity: Number($('stampWmOpacity').value || 0.25),
      angle: Number($('stampWmAngle').value || 45),
      tile: $('stampWmTile').checked,
      pages: pagesSpec,
    },
    pagenum: {
      format: pnFormat,
      size: Number($('stampPnSize').value || 10),
      pos: $('stampPnPos').value,
      start: Number($('stampPnStart').value || 1),
      skip_first: $('stampPnSkipFirst').checked,
      pages: pagesSpec,
    },
  };

  const btn = $('stampOk');
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = t('生成中…');
  try {
    let r = null;
    let d = null;
    for (let tries = 0; ; tries++) {
      r = await fetch('/api/stamp', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: src, spec, name: state.fileName }),
      });
      d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) break;

      if (d.needPassword && tries < 3) {
        if (typeof hooks.askPassword !== 'function') {
          throw new Error(errText(d) || t('这份文档有口令保护'));
        }
        const pwd = await hooks.askPassword(
          t('「{name}」有口令保护，请输入密码', { name: state.fileName || '' }));
        if (pwd === null) return;
        if (!pwd) { toast(t('口令不能为空'), 1600); continue; }
        const u = await fetch('/api/unlock', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: src, password: pwd }),
        });
        const ud = await u.json().catch(() => ({}));
        if (!u.ok || !ud.ok) toast(t('口令不正确，请重试'), 2000);
        continue;
      }
      throw new Error(errText(d) || t('生成失败 ({status})', { status: r.status }));
    }

    const missing = (d.missing || []).join('');
    const tail = missing ? t('；字体里没有这些字：{v}', { v: missing }) : '';
    toast(t('已生成「{name}」，{pages} 页{tail}',
      { name: d.name, pages: d.pages, tail }), 6000);

    let box = $('stampPop').querySelector('.split-list');
    if (!box) {
      box = document.createElement('div');
      box.className = 'split-list';
      $('stampPop').appendChild(box);
    }
    box.innerHTML = `
      <a class="split-item" href="/api/file?download=1&path=${
        encodeURIComponent(d.path)}" title="${escapeHtml(d.path)}">
        ${escapeHtml(d.name)}
      </a>`;
    $('stampHint').textContent = t('点文件名下载');
  } catch (e) {
    toast(e.message || t('生成失败'), 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

const MM_TO_PX = 72 / 25.4;
const CROP_MIN_PX = 20;

let cropDrag = null;

function cropRec() {
  return (state.pages && state.pages[state.currentPage - 1]) || null;
}

function cropMm(id) {
  const v = parseFloat($(id).value);
  return isFinite(v) && v > 0 ? v : 0;
}

function paintCropPx(rec, x0, y0, x1, y1) {
  const mask = rec.wrap.querySelector(':scope > .crop-mask');
  if (!mask) return;
  const parts = mask.querySelectorAll('.cm-part');
  const frame = mask.querySelector('.cm-frame');
  if (parts.length < 4 || !frame) return;

  const W = rec.wrap.offsetWidth;
  const H = rec.wrap.offsetHeight;
  const l = Math.max(0, x0), t = Math.max(0, y0);
  const r = Math.max(0, W - x1), b = Math.max(0, H - y1);
  const iw = Math.max(0, W - l - r);
  const ih = Math.max(0, H - t - b);

  parts[0].style.cssText = `left:0;top:0;width:${W}px;height:${t}px`;
  parts[1].style.cssText = `left:0;bottom:0;width:${W}px;height:${b}px`;
  parts[2].style.cssText = `left:0;top:${t}px;width:${l}px;height:${ih}px`;
  parts[3].style.cssText = `right:0;top:${t}px;width:${r}px;height:${ih}px`;
  frame.style.cssText = `left:${l}px;top:${t}px;width:${iw}px;height:${ih}px`;
}

function updateCropMask() {
  const pop = $('cropPop');
  if (!pop || pop.hidden) return;
  const rec = cropRec();
  if (!rec || !rec.wrap) return;

  ensureCropMask(rec);
  if (cropDrag) return;

  const k = (state.scale || 1) * MM_TO_PX;
  const W = rec.wrap.offsetWidth;
  const H = rec.wrap.offsetHeight;

  let mt = cropMm('cropTop') * k;
  let mb = cropMm('cropBottom') * k;
  let ml = cropMm('cropLeft') * k;
  let mr = cropMm('cropRight') * k;

  const sv = mt + mb, sh = ml + mr;
  if (sv > H - 2) { const s = (H - 2) / sv; mt *= s; mb *= s; }
  if (sh > W - 2) { const s = (W - 2) / sh; ml *= s; mr *= s; }

  paintCropPx(rec, ml, mt, W - mr, H - mb);
}

function ensureCropMask(rec) {
  let mask = rec.wrap.querySelector(':scope > .crop-mask');
  if (mask) return mask;

  document.querySelectorAll('.crop-mask').forEach(m => m.remove());

  mask = document.createElement('div');
  mask.className = 'crop-mask';
  mask.innerHTML = '<div class="cm-part"></div><div class="cm-part"></div>'
    + '<div class="cm-part"></div><div class="cm-part"></div>'
    + '<div class="cm-frame"></div>';
  mask.style.pointerEvents = 'auto';
  mask.style.cursor = 'crosshair';
  mask.style.touchAction = 'none';
  rec.wrap.appendChild(mask);
  bindCropPicker(mask);
  return mask;
}

function cropRelPos(e, rec) {
  const b = rec.wrap.getBoundingClientRect();
  return {
    x: Math.max(0, Math.min(b.width, e.clientX - b.left)),
    y: Math.max(0, Math.min(b.height, e.clientY - b.top)),
  };
}

function bindCropPicker(mask) {
  mask.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    const rec = cropRec();
    if (!rec) return;
    const p = cropRelPos(e, rec);
    cropDrag = { x0: p.x, y0: p.y, x1: p.x, y1: p.y };
    try { mask.setPointerCapture(e.pointerId); } catch (err) {  }
    e.preventDefault();
  });

  mask.addEventListener('pointermove', (e) => {
    if (!cropDrag) return;
    const rec = cropRec();
    if (!rec) return;
    const p = cropRelPos(e, rec);
    cropDrag.x1 = p.x;
    cropDrag.y1 = p.y;
    paintCropPx(rec, Math.min(cropDrag.x0, p.x), Math.min(cropDrag.y0, p.y),
      Math.max(cropDrag.x0, p.x), Math.max(cropDrag.y0, p.y));
    e.preventDefault();
  });

  const finish = (e) => {
    if (!cropDrag) return;
    const d = cropDrag;
    cropDrag = null;
    const rec = cropRec();
    if (!rec) return;

    const x0 = Math.min(d.x0, d.x1), x1 = Math.max(d.x0, d.x1);
    const y0 = Math.min(d.y0, d.y1), y1 = Math.max(d.y0, d.y1);

    if (x1 - x0 < CROP_MIN_PX || y1 - y0 < CROP_MIN_PX) {
      updateCropMask();
      return;
    }
    writeCropNumbers(rec, x0, y0, x1, y1);
    if (e && e.pointerId != null) {
      try { mask.releasePointerCapture(e.pointerId); } catch (err) {  }
    }
  };
  mask.addEventListener('pointerup', finish);
  mask.addEventListener('pointercancel', finish);
}

function writeCropNumbers(rec, x0, y0, x1, y1) {
  const k = (state.scale || 1) * MM_TO_PX;
  const W = rec.wrap.offsetWidth;
  const H = rec.wrap.offsetHeight;
  const r1 = (v) => Math.round(Math.max(0, v) * 10) / 10;

  $('cropTop').value = r1(y0 / k);
  $('cropBottom').value = r1((H - y1) / k);
  $('cropLeft').value = r1(x0 / k);
  $('cropRight').value = r1((W - x1) / k);
  updateCropMask();
}

function clearCropMask() {
  cropDrag = null;
  document.querySelectorAll('.crop-mask').forEach(m => m.remove());
}

function bindCrop() {
  const btn = $('btnCrop');
  const pop = $('cropPop');
  if (!btn || !pop) return;

  btn.addEventListener('click', () => {
    if (pop.hidden) {
      placePop(pop, btn);

      $('cropHint').textContent = t('拖框：框内保留');
      updateCropMask();
    } else {
      pop.hidden = true;
      clearCropMask();
    }
  });
  $('cropCancel').addEventListener('click', () => {
    pop.hidden = true;
    clearCropMask();
  });

  for (const id of ['cropTop', 'cropBottom', 'cropLeft', 'cropRight']) {
    const el = $(id);
    if (el) {
      el.addEventListener('input', updateCropMask);
      el.addEventListener('change', updateCropMask);
    }
  }
  $('cropOk').addEventListener('click', runCrop);
}

async function runCrop() {
  const src = state.contentPath || state.filePath;
  if (!src) { toast(t('请先打开一个文档'), 1600); return; }

  const spec = {
    top: Number($('cropTop').value || 0),
    bottom: Number($('cropBottom').value || 0),
    left: Number($('cropLeft').value || 0),
    right: Number($('cropRight').value || 0),
    pages: ($('cropPages').value || '').trim(),
  };
  if (spec.top + spec.bottom + spec.left + spec.right <= 0) {
    toast(t('四个边距都是 0，没有要裁的部分'), 2400);
    $('cropTop').focus();
    return;
  }

  const btn = $('cropOk');
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = t('生成中…');
  try {
    let d = null;
    for (let tries = 0; ; tries++) {
      const r = await fetch('/api/crop', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: src, spec, name: state.fileName }),
      });
      d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) break;

      if (d.needPassword && tries < 3) {
        if (typeof hooks.askPassword !== 'function') {
          throw new Error(errText(d) || t('这份文档有口令保护'));
        }
        const pwd = await hooks.askPassword(
          t('「{name}」有口令保护，请输入密码', { name: state.fileName || '' }));
        if (pwd === null) return;
        if (!pwd) { toast(t('口令不能为空'), 1600); continue; }
        const u = await fetch('/api/unlock', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: src, password: pwd }),
        });
        const ud = await u.json().catch(() => ({}));
        if (!u.ok || !ud.ok) toast(t('口令不正确，请重试'), 2000);
        continue;
      }
      throw new Error(errText(d) || t('生成失败 ({status})', { status: r.status }));
    }

    const skipped = d.skipped || [];
    const tail = skipped.length
      ? t('；第 {v} 页有旋转，未裁剪', { v: skipped.join('、') })
      : '';
    toast(t('已生成「{name}」，{pages} 页{tail}',
      { name: d.name, pages: d.pages, tail }), 6000);

    let box = $('cropPop').querySelector('.split-list');
    if (!box) {
      box = document.createElement('div');
      box.className = 'split-list';
      $('cropPop').appendChild(box);
    }
    box.innerHTML = `
      <a class="split-item" href="/api/file?download=1&path=${
        encodeURIComponent(d.path)}" title="${escapeHtml(d.path)}">
        ${escapeHtml(d.name)}
      </a>`;
    $('cropHint').textContent = t('点文件名下载');
  } catch (e) {
    toast(e.message || t('生成失败'), 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

function bindNormalize() {
  const btn = $('btnNormalize');
  const pop = $('normPop');
  if (!btn || !pop) return;

  btn.addEventListener('click', () => {

    const hint = $('normHint');
    if (hint) {
      const ps = state.pageSize;
      hint.textContent = ps
        ? t('当前 {w}×{h} 英寸',
            { w: (ps.w / 72).toFixed(1), h: (ps.h / 72).toFixed(1) })
        : '';
    }
    if ($('morePop')) $('morePop').hidden = true;
    placePop(pop, btn);
    pop.hidden = false;
  });

  $('normCancel').addEventListener('click', () => { pop.hidden = true; });
  $('normOk').addEventListener('click', runNormalize);
}

async function runNormalize() {
  const src = state.contentPath || state.filePath;
  if (!src) { toast(t('请先打开一个文档'), 1600); return; }

  const spec = {
    size: $('normSize').value || 'auto',
    orient: $('normOrient').value || 'auto',
    pages: ($('normPages').value || '').trim(),
  };

  const btn = $('normOk');
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = t('生成中…');
  try {
    let d = null;
    for (let tries = 0; ; tries++) {
      const r = await fetch('/api/normalize', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: src, spec, name: state.fileName }),
      });
      d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) break;

      if (d.needPassword && tries < 3) {
        if (typeof hooks.askPassword !== 'function') {
          throw new Error(errText(d) || t('这份文档有口令保护'));
        }
        const pwd = await hooks.askPassword(
          t('「{name}」有口令保护，请输入密码', { name: state.fileName || '' }));
        if (pwd === null) return;
        if (!pwd) { toast(t('口令不能为空'), 1600); continue; }
        const u = await fetch('/api/unlock', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: src, password: pwd }),
        });
        const ud = await u.json().catch(() => ({}));
        if (!u.ok || !ud.ok) toast(t('口令不正确，请重试'), 2000);
        continue;
      }
      throw new Error(errText(d) || t('生成失败 ({status})', { status: r.status }));
    }

    const skipped = d.skipped || [];
    const tail = skipped.length
      ? t('；第 {v} 页有旋转，未处理', { v: skipped.join('、') })
      : '';
    toast(t('已生成「{name}」，{pages} 页{tail}',
      { name: d.name, pages: d.pages, tail }), 6000);

    const pop = $('normPop');
    let box = pop.querySelector('.split-list');
    if (!box) {
      box = document.createElement('div');
      box.className = 'split-list';
      pop.appendChild(box);
    }
    box.innerHTML = `
      <a class="split-item" href="/api/file?download=1&path=${
        encodeURIComponent(d.path)}" title="${escapeHtml(d.path)}">
        ${escapeHtml(d.name)}
      </a>`;
    $('normHint').textContent = t('点文件名下载');
  } catch (e) {
    toast(e.message || t('生成失败'), 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

const IMG_MAX_PIXELS = 4.2e7;

function bindImageExport() {
  const btn = $('btnImage');
  const pop = $('imgPop');
  if (!btn || !pop) return;

  btn.addEventListener('click', () => {
    if (pop.hidden) {
      placePop(pop, btn);
      $('imgHint').textContent = state.pageCount
        ? t('共 {pageCount} 页', { pageCount: state.pageCount })
        : '';
    } else {
      pop.hidden = true;
    }
  });
  $('imgCancel').addEventListener('click', () => { pop.hidden = true; });
  $('imgOk').addEventListener('click', runExportImage);
}

function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();

  setTimeout(() => {
    a.remove();
    URL.revokeObjectURL(url);
  }, 5000);
}

async function pageToBlob(pdf, num, scale, mime) {
  const page = await pdf.getPage(num);

  let s = scale;
  const probe = page.getViewport({ scale: s, rotation: 0 });
  if (probe.width * probe.height > IMG_MAX_PIXELS) {
    s = scale * Math.sqrt(IMG_MAX_PIXELS / (probe.width * probe.height));
  }
  const vp = page.getViewport({ scale: s, rotation: 0 });
  const canvas = document.createElement('canvas');
  canvas.width = Math.floor(vp.width);
  canvas.height = Math.floor(vp.height);
  const ctx = canvas.getContext('2d', { alpha: false });

  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  await page.render({ canvasContext: ctx, viewport: vp }).promise;
  return new Promise((resolve, reject) => {
    canvas.toBlob(b => (b ? resolve(b) : reject(new Error(t('导出失败')))),
      mime, 0.92);
  });
}

async function runExportImage() {
  const pdf = state.pdf;
  if (!pdf) { toast(t('请先打开一个文档'), 1600); return; }

  const mime = $('imgFormat').value || 'image/png';
  const dpi = Number($('imgDpi').value || 200);
  const all = $('imgAllPages').checked;
  const scale = dpi / 72;
  const ext = mime === 'image/jpeg' ? 'jpg' : 'png';
  const base = (state.fileName || 'page').replace(/\.pdf$/i, '');

  const nums = all
    ? Array.from({ length: state.pageCount }, (_, i) => i + 1)
    : [state.currentPage];

  const btn = $('imgOk');
  const old = btn.textContent;
  btn.disabled = true;
  try {
    for (let i = 0; i < nums.length; i++) {
      const n = nums[i];
      btn.textContent = nums.length > 1
        ? t('导出中 {i}/{n}', { i: i + 1, n: nums.length })
        : t('导出中…');
      const blob = await pageToBlob(pdf, n, scale, mime);
      const name = nums.length > 1
        ? `${base}-${String(n).padStart(3, '0')}.${ext}`
        : `${base}-第${n}页.${ext}`;
      saveBlob(blob, name);

      if (i < nums.length - 1) await new Promise(r => setTimeout(r, 450));
    }
    toast(nums.length > 1
      ? t('已导出 {n} 张图片', { n: nums.length })
      : t('已导出图片'), 3000);
  } catch (e) {
    toast(e.message || t('导出失败'), 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}
