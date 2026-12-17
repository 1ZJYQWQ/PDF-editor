export function normRot(rot) {
  return ((Number(rot) || 0) % 360 + 360) % 360;
}

export function screenToNorm(clientX, clientY, left, top, rw, rh, rot = 0) {
  const sx = (clientX - left) / (rw || 1);
  const sy = (clientY - top) / (rh || 1);
  const r = normRot(rot);
  if (r === 90) return { x: sy, y: 1 - sx, w: 0, h: 0 };
  if (r === 180) return { x: 1 - sx, y: 1 - sy, w: 0, h: 0 };
  if (r === 270) return { x: 1 - sy, y: sx, w: 0, h: 0 };
  return { x: sx, y: sy, w: 0, h: 0 };
}

export function normToScreen(nx, ny, nw, nh, rw, rh, rot = 0) {
  const r = normRot(rot);
  if (r === 90) {
    return {
      left: (1 - ny - nh) * rw,
      top: nx * rh,
      width: nh * rw,
      height: nw * rh,
    };
  }
  if (r === 180) {
    return {
      left: (1 - nx - nw) * rw,
      top: (1 - ny - nh) * rh,
      width: nw * rw,
      height: nh * rh,
    };
  }
  if (r === 270) {
    return {
      left: ny * rw,
      top: (1 - nx - nw) * rh,
      width: nh * rw,
      height: nw * rh,
    };
  }
  return {
    left: nx * rw,
    top: ny * rh,
    width: nw * rw,
    height: nh * rh,
  };
}

export function normRectFromScreen(x, y, w, h, rot = 0) {
  const r = normRot(rot);
  if (r === 90) return { x: y, y: 1 - x - w, w: h, h: w };
  if (r === 180) return { x: 1 - x - w, y: 1 - y - h, w, h };
  if (r === 270) return { x: 1 - y - h, y: x, w: h, h: w };
  return { x, y, w, h };
}

export function normToPdf(nx, ny, nw, nh, pw, ph) {
  return {
    x: nx * pw,
    y: ph * (1 - ny - nh),
    w: nw * pw,
    h: nh * ph,
  };
}

export function pdfToNorm(x, y, w, h, pw, ph) {
  if (!pw || !ph) return { x: 0, y: 0, w: 0, h: 0 };
  return {
    x: x / pw,
    y: 1 - (y + h) / ph,
    w: w / pw,
    h: h / ph,
  };
}

export function distToSegment(px, py, ax, ay, bx, by) {
  const dx = bx - ax;
  const dy = by - ay;
  const len2 = dx * dx + dy * dy;
  if (len2 < 1e-9) return Math.hypot(px - ax, py - ay);
  let t = ((px - ax) * dx + (py - ay) * dy) / len2;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

export const HIT_LINE_TOL = 0.012;

export function hitTestNorm(objects, pageNum, nx, ny, getSize) {
  const mine = objects.filter(o => o.page === pageNum);
  for (let i = mine.length - 1; i >= 0; i--) {
    const o = mine[i];
    const { width, height } = getSize(o.page);

    if (o.kind === 'line') {
      const a = pdfToNorm(o.x, o.y, 0, 0, width, height);
      const b = pdfToNorm(o.x2, o.y2, 0, 0, width, height);
      if (distToSegment(nx, ny, a.x, a.y, b.x, b.y) < HIT_LINE_TOL) return o;
      continue;
    }

    if (o.kind === 'text') {
      const b = o._box;
      if (b && nx >= b.x && nx <= b.x + b.w &&
          ny >= b.y && ny <= b.y + b.h) {
        return o;
      }
      continue;
    }

    const p = pdfToNorm(o.x, o.y, o.w, o.h, width, height);
    if (nx >= p.x && nx <= p.x + p.w && ny >= p.y && ny <= p.y + p.h) {
      return o;
    }
  }
  return null;
}

export function payloadObjects(objects) {
  return objects
    .filter(o => o.kind !== 'redact' && o.kind !== 'replace')
    .map(o => {
      const out = { ...o };

      delete out._norm;
      delete out._box;
      delete out.id;
      if (o.kind === 'text') {
        out.text = o.text || '';
        out.size = o.size || 12;
        out.font = o.font || 'Helvetica';
      }
      return out;
    });
}

export function hasAnyEdit(payload) {
  if (payload.objects && payload.objects.length > 0) return true;
  const p = payload.pages || {};
  if (p.delete && p.delete.length) return true;
  if (p.insert && p.insert.length) return true;
  if (p.order) return true;
  if (Object.keys(p.rotate || {}).length) return true;
  return false;
}

export function nativePayloadOf(ops) {
  const out = new Map();
  for (const o of ops || []) {
    if (!o || !o.page) continue;
    const index = Number(o.index);
    if (!Number.isInteger(index) || index < 0) continue;
    if (o.action !== 'delete' && o.action !== 'move' && o.action !== 'replace') continue;

    const item = { page: o.page, kind: 'object', action: o.action, index };
    if (o.action === 'move') {
      const dx = Number(o.dx);
      const dy = Number(o.dy);
      if (!Number.isFinite(dx) || !Number.isFinite(dy)) continue;
      item.dx = Math.round(dx * 10) / 10;
      item.dy = Math.round(dy * 10) / 10;
    } else if (o.action === 'replace') {
      if (!o.img) continue;
      item.img = String(o.img);
    }
    out.set(o.page + ':' + index, item);
  }
  return [...out.values()];
}

export function dragDeltaToPdf(dxScreen, dyScreen, rw, rh, pw, ph, rot = 0) {
  const sx = dxScreen / (rw || 1);
  const sy = dyScreen / (rh || 1);
  const r = normRot(rot);

  let nx = sx, ny = sy;
  if (r === 90) { nx = sy; ny = -sx; }
  else if (r === 180) { nx = -sx; ny = -sy; }
  else if (r === 270) { nx = -sy; ny = sx; }
  return { dx: nx * pw, dy: -ny * ph };
}

export function movedPosition(orig, d) {
  const out = { x: orig.x + d.dx, y: orig.y + d.dy };
  if (orig.x2 !== undefined && orig.x2 !== null) {
    out.x2 = orig.x2 + d.dx;
    out.y2 = orig.y2 + d.dy;
  }
  return out;
}

export function resizedRect(orig, corner, d, keepRatio = false) {
  const MIN = 6;
  const east = corner.indexOf('e') >= 0;
  const north = corner.indexOf('n') >= 0;

  let x = orig.x, y = orig.y, w = orig.w, h = orig.h;

  if (east) {
    w = w + d.dx;
  } else {
    x = x + d.dx;
    w = w - d.dx;
  }
  if (north) {
    h = h + d.dy;
  } else {
    y = y + d.dy;
    h = h - d.dy;
  }

  if (keepRatio && orig.w > 0 && orig.h > 0) {
    const ratio = orig.w / orig.h;
    let nw, nh;
    if (Math.abs(w / orig.w - 1) >= Math.abs(h / orig.h - 1)) {
      nw = w;
      nh = w / ratio;
    } else {
      nh = h;
      nw = h * ratio;
    }

    if (nw < MIN) { nw = MIN; nh = MIN / ratio; }
    if (nh < MIN) { nh = MIN; nw = MIN * ratio; }

    if (!east) x = orig.x + orig.w - nw;
    else x = orig.x;
    if (!north) y = orig.y + orig.h - nh;
    else y = orig.y;
    return { x, y, w: nw, h: nh };
  }

  if (w < MIN) {
    w = MIN;
    if (!east) x = orig.x + orig.w - MIN;
  }
  if (h < MIN) {
    h = MIN;
    if (!north) y = orig.y + orig.h - MIN;
  }
  return { x, y, w, h };
}

export function resizedTextBox(orig, boxPdf, corner, d, minSize = 4) {
  if (!boxPdf || !(boxPdf.w > 0) || !(boxPdf.h > 0)) return null;
  const east = corner.indexOf('e') >= 0;
  const north = corner.indexOf('n') >= 0;

  const growW = east ? d.dx : -d.dx;
  const growH = north ? d.dy : -d.dy;
  let kw = 1 + growW / boxPdf.w;
  let kh = 1 + growH / boxPdf.h;
  const minK = Math.max(0.01, (minSize || 1) / (orig.size || 12));

  if (!(kw > 0)) kw = minK;
  if (!(kh > 0)) kh = minK;

  const k = Math.max(minK, Math.abs(kw - 1) >= Math.abs(kh - 1) ? kw : kh);
  const size = Math.max(minSize, (orig.size || 12) * k);
  const realScale = size / (orig.size || 12);
  const rx = boxPdf.w * realScale;
  const ry = boxPdf.h * realScale;

  const nx0 = east ? boxPdf.x : boxPdf.x + boxPdf.w - rx;
  const ny0 = north ? boxPdf.y : boxPdf.y + boxPdf.h - ry;
  return {
    x: orig.x + (nx0 - boxPdf.x),
    y: orig.y + (ny0 - boxPdf.y),
    size,
  };
}

export function movedLineEndpoint(orig, which, d) {
  if (which === 'b') {
    return { x: orig.x, y: orig.y, x2: orig.x2 + d.dx, y2: orig.y2 + d.dy };
  }
  return { x: orig.x + d.dx, y: orig.y + d.dy, x2: orig.x2, y2: orig.y2 };
}

export function lineEndScreen(recW, recH, pageW, pageH, x, y, x2, y2, rot = 0) {
  const rotN = normRot(rot);
  const a = pdfToNorm(x, y, 0, 0, pageW, pageH);
  const b = pdfToNorm(x2, y2, 0, 0, pageW, pageH);
  const sa = normToScreen(a.x, a.y, 0, 0, recW, recH, rotN);
  const sb = normToScreen(b.x, b.y, 0, 0, recW, recH, rotN);
  return [
    { x: sa.left, y: sa.top },
    { x: sb.left, y: sb.top },
  ];
}

export function makeTextBoxAuto(el) {
  el.style.width = 'auto';
  el.style.height = 'auto';
  el.style.overflow = 'visible';
  el.style.whiteSpace = 'pre';
  return el;
}

export function wrapText(text, measure, maxWidth) {
  const src = String(text == null ? '' : text);
  if (!(maxWidth > 0) || typeof measure !== 'function') return src;
  const out = [];
  for (const para of src.split('\n')) {
    if (para === '') { out.push(''); continue; }
    let line = '';
    for (const ch of para) {
      if (line === '' || measure(line + ch) <= maxWidth) {
        line += ch;
        continue;
      }
      const sp = line.lastIndexOf(' ');
      if (sp > 0) {
        out.push(line.slice(0, sp));
        line = line.slice(sp + 1) + ch;
      } else {
        out.push(line);
        line = ch;
      }
    }
    out.push(line);
  }
  return out.join('\n');
}

export function paginateText(lines, opts) {
  const { page, firstBaseline, pageW, pageH, size } = opts;
  const marginTop = opts.marginTop != null ? opts.marginTop : Math.max(18, pageH * 0.04);
  const marginBot = opts.marginBottom != null ? opts.marginBottom : Math.max(30, pageH * 0.08);
  const lineH = size * 1.25;
  const asc = size * 0.80;
  const desc = size * 0.20;
  const topMost = (pageH - marginTop) - asc;
  const botMost = marginBot + desc;
  const perPage = Math.max(1, Math.floor((topMost - botMost) / lineH) + 1);

  const arr = (lines && lines.length) ? lines : [''];
  const out = [];
  let i = 0, pageNo = page, firstPage = true;
  while (i < arr.length) {
    const remaining = arr.length - i;
    let fb = firstPage ? firstBaseline : topMost;
    if (!(fb <= topMost)) fb = topMost;
    if (fb < botMost) fb = botMost;
    let take = Math.floor((fb - botMost) / lineH) + 1;
    if (take < 1) take = 1;
    if (take > perPage) take = perPage;
    if (take > remaining) take = remaining;
    out.push({ page: pageNo, y: fb, lines: arr.slice(i, i + take) });
    i += take;
    firstPage = false;
    pageNo += 1;
  }
  return out;
}
