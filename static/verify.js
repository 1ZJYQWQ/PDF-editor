import { t } from '/static/i18n.js';
import { state, els, api, errText } from '/static/core.js';

let busy = false;

const MDP_TEXT = {
  1: 'P=1 · 终版，之后不允许任何改动',
  2: 'P=2 · 允许填表单、继续签名',
  3: 'P=3 · 允许填表与批注',
};

export function initVerifyUI() {
  const mask = els.verifyMask;
  if (!mask) return;

  if (els.btnVerifySig) {
    els.btnVerifySig.addEventListener('click', () => {
      if (!state.pdf) return;
      open();
      run();
    });
  }
  if (els.verifyClose) els.verifyClose.addEventListener('click', close);
  if (els.verifyAgain) els.verifyAgain.addEventListener('click', run);

  mask.addEventListener('mousedown', (e) => {
    if (e.target === mask) close();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || mask.hidden) return;
    e.preventDefault();
    close();
  });
}

function open() {
  if (!els.verifyMask) return;
  if (els.verifyErr) { els.verifyErr.hidden = true; els.verifyErr.textContent = ''; }
  els.verifyMask.hidden = false;
}

function close() {
  if (els.verifyMask) els.verifyMask.hidden = true;
}

function setBusy(on) {
  busy = !!on;
  if (els.verifyAgain) {
    els.verifyAgain.disabled = busy;
    els.verifyAgain.textContent = busy ? t('核对中…') : t('重新核对');
  }
}

function showError(msg) {
  if (!els.verifyErr) return;
  els.verifyErr.textContent = msg;
  els.verifyErr.hidden = false;
}

async function run() {
  if (busy) return;
  const path = state.filePath;
  if (!path) { showError(t('先打开一份文档')); return; }

  setBusy(true);
  if (els.verifyErr) els.verifyErr.hidden = true;
  if (els.verifyBody) els.verifyBody.textContent = '';
  if (els.verifyFile) els.verifyFile.textContent = '';
  try {
    const r = await api('/api/verify-sig', { method: 'POST', body: { path } });
    render(r);
  } catch (e) {
    showError(errText(e) || String(e.message || e));
  } finally {
    setBusy(false);
  }
}

function node(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

function fmtBytes(n) {
  const v = Number(n) || 0;
  if (v < 1024) return t('{n} 字节', { n: v });
  if (v < 1024 * 1024) return t('{n} KB', { n: (v / 1024).toFixed(1) });
  return t('{n} MB', { n: (v / 1024 / 1024).toFixed(2) });
}

function render(r) {
  if (!els.verifyBody) return;

  if (els.verifyFile) {
    const f = r.file || {};

    const shown = state.fileName || f.name || '';
    const bits = [shown, fmtBytes(f.bytes)];
    if (f.revisions > 1) bits.push(t('{n} 处增量修订', { n: f.revisions }));
    bits.push(t('{n} 个签名', { n: (r.signatures || []).length }));
    els.verifyFile.textContent = bits.filter(Boolean).join(' · ');
  }

  const list = r.signatures || [];
  if (!list.length) {
    const empty = node('div', 'vfy-empty');
    empty.appendChild(node('div', 'vfy-empty-title', t('这份文档没有数字签名')));
    (r.notes || []).forEach((n) => empty.appendChild(node('div', 'vfy-note', n)));
    els.verifyBody.appendChild(empty);
    return;
  }

  list.forEach((s, i) => els.verifyBody.appendChild(card(s, i + 1)));

  if (r.notes && r.notes.length) {
    const wrap = node('div', 'vfy-notes');
    r.notes.forEach((n) => wrap.appendChild(node('div', 'vfy-note', n)));
    els.verifyBody.appendChild(wrap);
  }
}

function card(s, idx) {

  const probs = s.problems || [];
  const unreadable = s.digestOk == null && s.signatureOk == null && probs.length > 0;
  const failed = !unreadable && (probs.length > 0
    || s.digestOk === false || s.signatureOk === false);
  const state = unreadable ? 'dim' : failed ? 'bad' : 'ok';
  const label = unreadable ? t('无法核对')
    : failed ? t('有问题') : t('完整性通过');

  const card = node('div', 'vfy-sig' + (state === 'bad' ? ' bad' : ''));

  const head = node('div', 'vfy-head');
  head.appendChild(node('span', 'vfy-title', t('签名 {n}', { n: idx })));
  if (s.field) head.appendChild(node('span', 'vfy-field', s.field));
  head.appendChild(node('span', 'vfy-badge ' + state, label));
  card.appendChild(head);

  const who = [s.signer && s.signer.cn, s.signer && s.signer.org,
    s.signer && s.signer.country].filter(Boolean).join(' · ');
  if (who) card.appendChild(node('div', 'vfy-who', who));

  const rows = node('div', 'vfy-rows');
  const add = (k, v, cls) => {
    if (v == null || v === '') return;
    const row = node('div', 'vfy-row');
    row.appendChild(node('span', 'vfy-k', k));
    row.appendChild(node('b', 'vfy-v' + (cls ? ' ' + cls : ''), v));
    rows.appendChild(row);
  };

  add(t('摘要算法'), s.digestName || t('未知'));

  if (s.coversWholeFile) {
    add(t('覆盖范围'), t('整个文件，签名之后没有追加字节'));
  } else if (s.appendedBytes) {
    add(t('覆盖范围'),
      t('签名之后文件又被追加了 {n} 字节（多签名或后续改动）',
        { n: s.appendedBytes }));
  } else {
    add(t('覆盖范围'), t('没有覆盖到文件末尾'));
  }

  const yn = (v) => (v === true ? 'ok' : v === false ? 'bad' : 'dim');

  add(t('文件摘要'), s.digestOk === true ? t('与签名里记录的一致')
    : s.digestOk === false ? t('不一致') : t('无法核对'),
    yn(s.digestOk));
  add(t('签名值'), s.signatureOk === true ? t('通过')
    : s.signatureOk === false ? t('验不过') : t('无法核对'),
    yn(s.signatureOk));

  add(t('签署时间'), s.signedAt || t('未写入'));
  if (s.modifiedAt && s.modifiedAt !== s.signedAt) {
    add(t('批注记录时间'), s.modifiedAt);
  }

  const ts = s.timestamp || {};
  if (!ts.present) {
    add(t('时间戳'), t('无'), 'dim');
  } else {
    let txt = [ts.tsa, ts.time].filter(Boolean).join(' · ');
    if (!txt) txt = t('有');
    if (ts.imprintOk === false) txt += t('（与签名值对不上）');
    else if (ts.imprintOk === null) txt += t('（未能核对）');
    add(t('时间戳'), txt, ts.imprintOk === false ? 'bad' : null);
  }

  if (s.docMdp == null) {
    add(t('权限声明'), t('未声明 —— 普通批准签名'), 'dim');
  } else {
    add(t('权限声明'), MDP_TEXT[s.docMdp] || t('P={n}', { n: s.docMdp }));
  }

  const sg = s.signer || {};
  if (sg.notAfter) {
    let cert = sg.selfSigned ? t('自签') : t('由 {name} 签发',
      { name: sg.issuer || t('未知机构') });
    cert += t(' · 有效期至 {d}', { d: sg.notAfter });
    if (sg.expired) cert += t(' · 已过期');
    add(t('证书'), cert, sg.expired ? 'bad' : null);
  }

  card.appendChild(rows);

  if (probs.length) {
    const box = node('div', 'vfy-problems');
    probs.forEach((p) => box.appendChild(node('div', 'vfy-problem', p)));
    card.appendChild(box);
  }
  (s.notes || []).forEach((n) => card.appendChild(node('div', 'vfy-note', n)));

  return card;
}
