import { t } from '/static/i18n.js';
import { state, els, api, toast, errText } from '/static/core.js';
import { redactCount, replaceCount } from '/static/edit.js';
import { annotationsToPdfItems } from '/static/annot.js';

let payloadProvider = null;
let busy = false;

export function initSignUI(opts) {
  payloadProvider = (opts && opts.payload) || null;
  const mask = els.signMask;
  if (!mask) return;

  if (els.btnSign) {
    els.btnSign.addEventListener('click', () => {
      if (!state.pdf) return;
      openDialog();
    });
  }
  if (els.signCancel) els.signCancel.addEventListener('click', closeDialog);
  if (els.signGo) els.signGo.addEventListener('click', submit);

  if (els.signP12PwEye && els.signP12Pw) {
    els.signP12PwEye.addEventListener('click', () => {
      const show = els.signP12Pw.type === 'password';
      els.signP12Pw.type = show ? 'text' : 'password';
      els.signP12PwEye.classList.toggle('on', show);
      const label = t(show ? '隐藏口令' : '显示口令');
      els.signP12PwEye.setAttribute('aria-label', label);
      els.signP12PwEye.setAttribute('title', label);

      els.signP12Pw.focus();
    });
  }

  if (els.signKey) {
    els.signKey.addEventListener('change', async () => {
      clearError();
      const f = els.signKey.files && els.signKey.files[0];
      let p12 = false;
      if (f) {
        try {
          p12 = looksLikeP12(new Uint8Array(await f.arrayBuffer()));
        } catch (e) { p12 = false; }
      }
      if (els.signP12PwWrap) els.signP12PwWrap.hidden = !p12;
      if (els.signP12PwLabel) els.signP12PwLabel.hidden = !p12;

      if (els.signP12Pw) els.signP12Pw.value = '';
      if (els.signCert) els.signCert.hidden = p12;
      if (els.signCertLabel) els.signCertLabel.hidden = p12;
    });
  }

  mask.addEventListener('mousedown', (e) => {
    if (e.target === mask) closeDialog();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || mask.hidden) return;
    e.preventDefault();
    closeDialog();
  });
}

function openDialog() {
  const mask = els.signMask;
  if (!mask) return;
  clearError();
  if (els.signKey) els.signKey.value = '';
  if (els.signCert) { els.signCert.value = ''; els.signCert.hidden = false; }
  if (els.signCertLabel) els.signCertLabel.hidden = false;
  if (els.signP12Pw) { els.signP12Pw.value = ''; els.signP12Pw.type = 'password'; }
  if (els.signP12PwWrap) els.signP12PwWrap.hidden = true;
  if (els.signP12PwLabel) els.signP12PwLabel.hidden = true;
  if (els.signP12PwEye) els.signP12PwEye.classList.remove('on');
  if (els.signReason) els.signReason.value = '';

  if (els.signVisible) els.signVisible.checked = true;
  mask.hidden = false;
}

function looksLikeP12(buf) {
  if (!buf || !buf.length) return false;
  if (buf[0] !== 0x30) return false;
  const head = new TextDecoder('utf-8', { fatal: false }).decode(buf.slice(0, 24));
  return !head.includes('BEGIN');
}

function closeDialog() {
  if (els.signMask) els.signMask.hidden = true;
  setBusy(false);
}

function setBusy(on) {
  busy = !!on;
  if (els.signGo) {
    els.signGo.disabled = busy;
    els.signGo.textContent = busy ? t('签名中…') : t('签名并保存');
  }
  if (els.signCancel) els.signCancel.disabled = busy;
}

function showError(msg) {
  if (!els.signErr) { toast(msg, 4000); return; }
  els.signErr.textContent = msg;
  els.signErr.hidden = false;
}

function clearError() {
  if (!els.signErr) return;
  els.signErr.hidden = true;
  els.signErr.textContent = '';
}

async function readCert(file) {
  const buf = new Uint8Array(await file.arrayBuffer());
  const head = new TextDecoder('utf-8').decode(buf.slice(0, 24));
  if (head.includes('BEGIN')) {
    return { cert: await file.text() };
  }
  let bin = '';
  for (let i = 0; i < buf.length; i += 1) bin += String.fromCharCode(buf[i]);
  return { certDer: btoa(bin) };
}

async function submit() {
  if (busy) return;
  const keyFile = els.signKey && els.signKey.files && els.signKey.files[0];
  const certFile = els.signCert && els.signCert.files && els.signCert.files[0];
  if (!keyFile) { showError(t('先选证书文件（.pfx，或 PEM 私钥）')); return; }

  const raw = new Uint8Array(await keyFile.arrayBuffer());
  const isP12 = looksLikeP12(raw);
  if (!isP12 && !certFile) {
    showError(t('PEM 私钥还要配一个证书文件；手上是 .pfx 的话，只选那一个就够'));
    return;
  }

  const nR = redactCount ? redactCount() : 0;
  const nP = replaceCount ? replaceCount() : 0;
  if (nR || nP) {
    showError(t('当前文档里有涂黑 / 替换：它们不在导出管道里，签名不会包含。' +
               '请先按对应按钮另存，再对新文件签名。'));
    return;
  }

  setBusy(true);
  if (els.signErr) els.signErr.hidden = true;
  try {

    let cred;
    if (isP12) {
      let bin = '';
      for (let i = 0; i < raw.length; i += 1) bin += String.fromCharCode(raw[i]);
      cred = {
        p12: btoa(bin),
        p12Password: (els.signP12Pw && els.signP12Pw.value) || '',
      };
    } else {
      cred = Object.assign({ key: await keyFile.text() }, await readCert(certFile));
    }
    const body = Object.assign(payloadProvider ? payloadProvider() : {}, cred, {
      reason: (els.signReason && els.signReason.value.trim()) || '',
      visible: !!(els.signVisible && els.signVisible.checked),

      appearanceLabels: {
        signer: t('签名者'),
        time: t('时间'),
        reason: t('原因'),
      },

      tsa: !els.signTsa || els.signTsa.checked,
      name: state.fileName,
    });

    try {
      const annots = await annotationsToPdfItems();
      if (annots && annots.length) body.annotations = annots;
    } catch (e) {
      console.warn(t('批注换算失败，签名文件将不含批注：'), e);
    }

    const r = await api('/api/sign', { method: 'POST', body });
    closeDialog();

    const tsInfo = r.timestamp;
    toast(t('已签名：{name}', { name: r.name })
      + (tsInfo && tsInfo.time ? t('（时间戳 {time}）', { time: tsInfo.time }) : '')
      + (r.tsWarn ? t('（时间戳没拿到，签名仍然有效）') : ''), 5200,
      r.tsWarn ? 'warn' : 'ok');

    if (r.path) {

      api('/api/open?path=' + encodeURIComponent(r.path)).catch(() => {
        toast(t('文件已保存到：{path}', { path: r.path }), 8000, 'warn');
      });
    }
  } catch (e) {
    showError(errText(e) || String(e.message || e));
  } finally {
    setBusy(false);
  }
}
