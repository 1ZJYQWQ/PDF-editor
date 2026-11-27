let colorCtx = null;

export function normalizeColor(color) {
  if (!color) return '';
  const h = String(color).trim();

  if (/^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(h)) {
    const full = h.length === 4
      ? '#' + h.slice(1).split('').map(c => c + c).join('')
      : h;
    return full.toLowerCase();
  }
  try {
    colorCtx = colorCtx || document.createElement('canvas').getContext('2d');
    colorCtx.fillStyle = '#000000';
    colorCtx.fillStyle = h;
    const v = String(colorCtx.fillStyle);
    if (v.charAt(0) === '#') return v.toLowerCase();
    const m = v.match(/rgba?\(([^)]+)\)/);
    if (!m) return '';
    const c = m[1].split(',').map(x => parseInt(x, 10));
    return '#' + c.slice(0, 3)
      .map(n => Math.max(0, Math.min(255, n)).toString(16).padStart(2, '0')).join('');
  } catch (err) {
    return '';
  }
}

export const SWATCHES = [
  '#fbbf24',
  '#ef4444',
  '#f97316',
  '#22c55e',
  '#3b82f6',
  '#8b5cf6',
  '#ec4899',
  '#64748b',
];

export function renderSwatches(box, current, onPick, opts = {}) {
  if (!box) return;
  const cur = normalizeColor(current);
  box.innerHTML = '';

  const list = SWATCHES.slice();
  if (cur && list.indexOf(cur) < 0) list.push(cur);

  for (const c of list) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'sw-dot' + (c.toLowerCase() === cur ? ' on' : '');
    b.dataset.color = c;
    b.style.setProperty('--c', c);
    b.addEventListener('click', (e) => {

      e.preventDefault();
      e.stopPropagation();
      markOn(box, c);
      onPick(c);
    });
    box.appendChild(b);
  }

  if (!opts.custom) return;

  const lab = document.createElement('label');
  lab.className = 'sw-dot sw-pick';
  lab.title = opts.customTitle || '更多颜色';
  const inp = document.createElement('input');
  inp.type = 'color';
  inp.value = cur || '#fbbf24';

  inp.addEventListener('input', () => {
    const hex = inp.value;
    markOn(box, hex);
    onPick(hex);
  });
  inp.addEventListener('click', (e) => e.stopPropagation());
  lab.appendChild(inp);
  box.appendChild(lab);
}

function markOn(box, hex) {
  const v = normalizeColor(hex);
  box.querySelectorAll('.sw-dot').forEach(d => {
    d.classList.toggle('on', normalizeColor(d.dataset.color) === v);
  });
}
