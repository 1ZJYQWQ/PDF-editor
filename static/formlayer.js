import { t } from '/static/i18n.js';

let state = null;

let createdProvider = null;

export function setCreatedProvider(fn) {
  createdProvider = fn;
}

let removedProvider = null;

export function setRemovedProvider(fn) {
  removedProvider = fn;
}

let selectionProvider = null;

export function setSelectionProvider(fn) {
  selectionProvider = fn;
}

let valueGrowProvider = null;

export function setValueGrowProvider(fn) {
  valueGrowProvider = fn;
}

const seenNames = new Set();

export function getSeenNames() {
  return Array.from(seenNames);
}

function ensure(docKey) {
  if (!state || state.docKey !== docKey) {
    state = { docKey, values: new Map(), dirty: new Set() };
  }
  return state;
}

export function resetFormState(docKey) {
  state = docKey ? { docKey, values: new Map(), dirty: new Set() } : null;

  seenNames.clear();
}

export function hasFormFields() {
  return !!document.querySelector('.form-layer .ff');
}

export function getFormValues() {
  if (!state) return {};
  const out = {};
  for (const name of state.dirty) {
    if (state.values.has(name)) out[name] = state.values.get(name);
  }
  return out;
}

export function getFormSnapshot() {
  if (!state) return {};
  const out = {};
  for (const [k, v] of state.values) out[k] = v;
  return out;
}

const MULTILINE = 1 << 12;
const READONLY = 1 << 0;

function fieldKind(f) {

  const ft = f.fieldType;
  if (ft === 'Tx') return 'text';
  if (ft === 'Ch') return 'choice';
  if (ft === 'Btn') {
    if (f.checkBox) return 'check';
    if (f.radioButton) return 'radio';
    return null;
  }
  if (ft === 'Sig') return 'sig';
  return null;
}

export function paintFormLayer(rec, page, docKey) {
  if (!rec || !rec.wrap || !rec.viewport) return;
  const st = ensure(docKey || '');

  let layer = rec.wrap.querySelector(':scope > .form-layer');
  if (!layer) {
    layer = document.createElement('div');
    layer.className = 'form-layer';

    rec.wrap.appendChild(layer);
  }
  layer.textContent = '';

  const build = (list) => {
    let n = 0;
    const hidden = removedProvider ? removedProvider() : null;
    for (const f of list || []) {
      if (!f || f.subtype !== 'Widget' || !f.fieldName) continue;
      const name = String(f.fieldName);
      seenNames.add(name);
      if (hidden && hidden.has && hidden.has(name)) continue;
      const el = buildField(f, rec.viewport, st, layer, page.pageNumber);
      if (el) { layer.appendChild(el); n += 1; }
    }
    return n;
  };

  const extra = createdProvider ? createdProvider(page.pageNumber) : [];

  page.getAnnotations({ intent: 'display' })
    .then(list => {
      if (rec.wrap.querySelector(':scope > .form-layer') !== layer) return;
      build((list || []).concat(extra));

      document.dispatchEvent(new CustomEvent('pdf:form-layer-painted'));
    })
    .catch(() => {  });
}

function beginInlineEdit(cell, input) {
  cell.classList.add('ff-editing');
  try {
    input.focus();
    if (input.select) input.select();
  } catch (err) {  }

  const end = () => {
    cell.classList.remove('ff-editing');
    input.removeEventListener('blur', end);
  };
  input.addEventListener('blur', end);
}

function buildField(f, vp, st, layer, pageNo) {
  const kind = fieldKind(f);
  if (!kind) return null;

  const r = f.rect;
  if (!Array.isArray(r) || r.length !== 4) return null;
  const box = vp.convertToViewportRectangle(r);
  if (!box || box.length !== 4) return null;

  const left = Math.min(box[0], box[2]);
  const top = Math.min(box[1], box[3]);
  const w = Math.abs(box[2] - box[0]);
  const h = Math.abs(box[3] - box[1]);
  if (w < 4 || h < 4) return null;
  if (!Number.isFinite(left) || !Number.isFinite(top)) return null;

  const name = String(f.fieldName);
  const ro = !!f.readOnly || (typeof f.fieldFlags === 'number'
    && (f.fieldFlags & READONLY) !== 0);

  const cell = document.createElement('div');
  cell.className = 'ff' + (ro ? ' ff-ro' : '');
  cell.style.left = left + 'px';
  cell.style.top = top + 'px';
  cell.style.width = w + 'px';
  cell.style.height = h + 'px';
  cell.dataset.field = name;
  if (pageNo) cell.dataset.page = String(pageNo);

  if (selectionProvider && selectionProvider() === name) {
    cell.classList.add('ff-sel');
  }

  const fs = Math.max(9, Math.min(Math.round(h * 0.58), 20));

  const remembered = st.values.has(name) ? st.values.get(name) : undefined;

  if (kind === 'sig') {

    const signed = !!f.hasAppearance;
    cell.classList.add('ff-sig');
    if (signed) {
      cell.classList.add('ff-sig-done');
      cell.title = '已签名';
    } else {
      cell.textContent = '签名域';
    }
    return cell;
  }

  let input;

  if (kind === 'check') {
    input = document.createElement('input');
    input.type = 'checkbox';

    const cur = remembered !== undefined
      ? String(remembered)
      : String(f.fieldValue == null ? 'Off' : f.fieldValue);
    input.checked = cur !== 'Off' && cur !== '';
    input.__onValue = String(f.exportValue || 'Yes');
    input.addEventListener('change', () => {
      st.values.set(name, input.checked ? input.__onValue : 'Off');
      st.dirty.add(name);
    });
  } else if (kind === 'radio') {
    input = document.createElement('input');
    input.type = 'radio';

    input.name = 'rad-' + name;
    const cur = remembered !== undefined
      ? String(remembered)
      : String(f.fieldValue == null ? 'Off' : f.fieldValue);
    const on = String(f.exportValue || 'Yes');
    input.value = on;
    input.checked = cur !== 'Off' && cur === on;
    input.addEventListener('change', () => {
      if (!input.checked) return;
      st.values.set(name, on);
      st.dirty.add(name);
    });
  } else if (kind === 'choice') {
    input = document.createElement('select');
    const opts = Array.isArray(f.options) ? f.options : [];
    const cur = remembered !== undefined
      ? String(remembered)
      : (Array.isArray(f.fieldValue)
        ? String(f.fieldValue[0] == null ? '' : f.fieldValue[0])
        : String(f.fieldValue == null ? '' : f.fieldValue));
    for (const o of opts) {
      const opt = document.createElement('option');
      opt.value = String(o.exportValue == null ? o.displayValue : o.exportValue);
      opt.textContent = String(o.displayValue == null ? o.exportValue : o.displayValue);
      if (opt.value === cur) opt.selected = true;
      input.appendChild(opt);
    }

    const hasCur = cur !== '' && [...input.options].some(o => o.value === cur);
    if (!hasCur) {
      const ph = document.createElement('option');
      ph.value = '';
      ph.textContent = t('（未选择）');
      ph.selected = true;
      ph.disabled = true;
      input.insertBefore(ph, input.firstChild);
    }
    input.addEventListener('change', () => {
      st.values.set(name, input.value);
      st.dirty.add(name);
    });
  } else {

    const multi = typeof f.fieldFlags === 'number'
      && (f.fieldFlags & MULTILINE) !== 0;
    input = document.createElement(multi ? 'textarea' : 'input');
    if (!multi) input.type = 'text';
    input.value = remembered !== undefined
      ? String(remembered)
      : (f.fieldValue == null ? '' : String(f.fieldValue));

    if (!ro && !input.value) input.placeholder = t('填写');
    if (f.maxLen > 0) input.maxLength = f.maxLen;
    input.addEventListener('input', () => {
      st.values.set(name, input.value);
      st.dirty.add(name);

      if (!multi && valueGrowProvider) valueGrowProvider(cell, input, name);
    });
  }

  input.className = 'ff-input';
  input.disabled = ro;
  input.style.fontSize = fs + 'px';
  if (!ro) {

    input.setAttribute('spellcheck', 'false');
  }

  if (!ro) {
    cell.addEventListener('dblclick', (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      beginInlineEdit(cell, input);
    });
  }

  const hasLabel = kind === 'check' || kind === 'choice';
  const labelText = (hasLabel && f.__label) ? String(f.__label) : '';
  const boxFrac = Number(f.__boxFrac) || 0;
  const labelFrac = Number(f.__labelFrac) || 0;

  if (!labelText) {
    cell.appendChild(input);
    return cell;
  }

  const lab = document.createElement('span');
  lab.className = 'ff-label';
  lab.textContent = labelText;

  lab.style.fontSize = fs + 'px';

  if (kind === 'check') {

    input.style.flex = 'none';
    input.style.width = Math.max(4, Math.round(Math.min(w * boxFrac, h))) + 'px';
    lab.style.flex = '1 1 auto';
    lab.style.minWidth = '0';
    cell.appendChild(input);
    cell.appendChild(lab);
  } else {

    lab.style.flex = 'none';
    lab.style.width = Math.max(0, Math.round(w * labelFrac)) + 'px';
    input.style.flex = '1 1 auto';
    input.style.width = 'auto';
    cell.appendChild(lab);
    cell.appendChild(input);
  }
  return cell;
}

export function dropFormLayer(rec) {
  if (!rec || !rec.wrap) return;
  const old = rec.wrap.querySelector(':scope > .form-layer');
  if (old) old.remove();
}
