const TYPE_LABEL = {
  highlight: "高亮", underline: "下划线", wavy: "波浪线", strike: "删除线",
};
const DEFAULT_COLOR = {
  highlight: "#fbbf24", underline: "#ef4444", wavy: "#3b82f6", strike: "#71717a",
  note: "#fbbf24",
};
const SWATCHES = [
  "#fbbf24", "#ef4444", "#f97316", "#22c55e",
  "#3b82f6", "#8b5cf6", "#ec4899", "#64748b",
];

function hexToRgba(hex, alpha) {
  let h = String(hex || "#fbbf24").trim();
  if (h.length === 4) h = "#" + h.slice(1).split("").map((c) => c + c).join("");
  const m = /^#([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})$/.exec(h);
  if (!m) return `rgba(251, 191, 36, ${alpha})`;
  const r = parseInt(m[1], 16), g = parseInt(m[2], 16), b = parseInt(m[3], 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function uid() {
  return "a" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
}

function debounce(fn, ms) {
  let t = 0;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

export function docKeyOf(bytes, key) {
  const k = String(key || "");
  if (k && !k.startsWith("local:") && k !== "selftest") return "u:" + k;
  const u8 = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes || []);
  const total = u8.length;

  const stride = total > 262144 ? Math.max(1, Math.floor(total / 131072)) : 1;
  let h1 = 0x811c9dc5, h2 = 0x7a3f19c5;
  for (let i = 0; i < total; i += stride) {
    const b = u8[i];
    h1 = Math.imul(h1 ^ b, 0x01000193);
    h2 = Math.imul(h2 ^ b, 0x01000193) ^ (i & 255);
  }
  const hex = (n) => (n >>> 0).toString(16).padStart(8, "0");
  return "h:" + total + ":" + hex(h1) + hex(h2);
}

export function createMarkup({ stage, state, storeGet, storeSet, toast }) {
  let items = [];
  let key = "";
  let pickedColor = null;
  let pendingSel = null;
  let menuBusy = false;
  let popId = null;

  let menu = null, colorsBox = null;
  let pop = null, popTag = null, popText = null, popColors = null;
  let popNote = null, popDel = null, popCancel = null, popSave = null;

  function spanMapOf(rec) {
    const map = new Map();
    if (!rec || !rec.textLayer || !rec.textContent) return map;
    const srcItems = rec.textContent.items || [];
    const spans = [...rec.textLayer.querySelectorAll("span:not(.markedContent)")];
    let si = 0;
    for (let i = 0; i < srcItems.length; i++) {
      const it = srcItems[i];
      if (!it || typeof it.str !== "string" || it.str === "") continue;
      let sp = spans[si];
      if (sp && sp.textContent === it.str) {
        map.set(i, sp);
        si += 1;
        continue;
      }

      let found = -1;
      for (let k = si; k < spans.length; k++) {
        if (spans[k].textContent === it.str) { found = k; break; }
      }
      if (found >= 0) {
        map.set(i, spans[found]);
        si = found + 1;
      }
    }
    return map;
  }

  function offsetWithin(span, container, offset) {
    if (container === span) {
      let count = 0;
      const walker = document.createTreeWalker(span, NodeFilter.SHOW_TEXT);
      let n;
      while ((n = walker.nextNode())) {
        let top = n;
        while (top.parentNode && top.parentNode !== span) top = top.parentNode;
        const topIndex = [...span.childNodes].indexOf(top);
        if (topIndex >= offset) return count;
        count += n.textContent.length;
      }
      return count;
    }
    let count = 0;
    const walker = document.createTreeWalker(span, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = walker.nextNode())) {
      if (n === container) return count + offset;
      count += n.textContent.length;
    }
    if (container.nodeType === 1 && span.contains(container)) {
      let acc = 0;
      const w2 = document.createTreeWalker(span, NodeFilter.SHOW_TEXT);
      let n2;
      while ((n2 = w2.nextNode())) {
        if (container.contains(n2)) {
          let inner = 0;
          for (let i = 0; i < offset && i < container.childNodes.length; i++) {
            inner += container.childNodes[i].textContent.length;
          }
          return acc + inner;
        }
        acc += n2.textContent.length;
      }
    }
    return count;
  }

  function selectionToAnchors(range) {
    let node = range.commonAncestorContainer;
    if (node && node.nodeType !== 1) node = node.parentElement;
    let pageEl = node;
    while (pageEl && !(pageEl.classList && pageEl.classList.contains("page"))) {
      pageEl = pageEl.parentElement;
    }
    if (!pageEl) return null;
    const pno = parseInt(pageEl.dataset.page, 10);
    const rec = state.pages[pno - 1];
    if (!rec || !rec.textContent || !rec.textLayer) return null;
    if (!rec.textLayer.contains(node) && !range.intersectsNode(rec.textLayer)) return null;

    const srcItems = rec.textContent.items || [];
    const map = spanMapOf(rec);
    const parts = [];
    for (const [itemIndex, span] of map) {
      if (!range.intersectsNode(span)) continue;
      const full = srcItems[itemIndex].str || "";
      let start = 0, end = full.length;
      if (span.contains(range.startContainer)) {
        start = offsetWithin(span, range.startContainer, range.startOffset);
      }
      if (span.contains(range.endContainer)) {
        end = offsetWithin(span, range.endContainer, range.endOffset);
      }
      start = Math.max(0, Math.min(start, full.length));
      end = Math.max(start, Math.min(end, full.length));
      if (start >= end) continue;
      parts.push({ itemIndex, charStart: start, charEnd: end });
    }
    if (!parts.length) return null;
    parts.sort((a, b) => a.itemIndex - b.itemIndex);
    const text = parts.map((p) => {
      const s = srcItems[p.itemIndex].str || "";
      return s.slice(p.charStart, p.charEnd);
    }).join("");
    if (!text.trim()) return null;
    return { page: pno, parts, text };
  }

  function charRects(span, start, end) {
    const raw = span.textContent || "";
    start = Math.max(0, Math.min(start, raw.length));
    end = Math.max(start, Math.min(end, raw.length));
    if (start === end) return [];
    const pageEl = span.closest(".page");
    if (!pageEl) return [];
    const pageRect = pageEl.getBoundingClientRect();

    const map = [];
    const walker = document.createTreeWalker(span, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = walker.nextNode())) {
      for (let i = 0; i < n.textContent.length; i++) map.push([n, i]);
    }
    if (map.length >= end) {
      const s = map[start], e = map[end - 1];
      if (s && e) {
        const range = document.createRange();
        try {
          range.setStart(s[0], s[1]);
          range.setEnd(e[0], e[1] + 1);
          const out = [];
          const list = range.getClientRects();
          for (let i = 0; i < list.length; i++) {
            const cr = list[i];
            if (cr.width < 0.5 || cr.height < 0.5) continue;
            out.push({
              left: cr.left - pageRect.left,
              top: cr.top - pageRect.top,
              width: cr.width, height: cr.height,
            });
          }
          if (out.length) return out;
        } catch (err) {  }
      }
    }

    const r = span.getBoundingClientRect();
    if (r.width < 0.5 || r.height < 0.5) return [];
    const ratio = r.width / Math.max(1, raw.length);
    return [{
      left: r.left - pageRect.left + start * ratio,
      top: r.top - pageRect.top,
      width: Math.max(0.5, (end - start) * ratio),
      height: r.height,
    }];
  }

  function mergeVerticalRuns(rects) {
    const sorted = [...rects].sort((a, b) => a.left - b.left || a.top - b.top);
    const cols = [];
    for (const r of sorted) {
      const col = cols.find((g) => Math.abs(g.left - r.left) <= Math.max(2.5, r.width * 0.25));
      if (col) col.items.push(r);
      else cols.push({ left: r.left, items: [r] });
    }
    const out = [];
    for (const col of cols) {
      col.items.sort((a, b) => a.top - b.top);
      let left = Infinity, right = 0;
      for (const r of col.items) {
        left = Math.min(left, r.left);
        right = Math.max(right, r.left + r.width);
      }
      let cur = null;
      const segs = [];
      for (const r of col.items) {
        const bottom = r.top + r.height;
        if (cur && r.top <= cur.bottom + 1.6) cur.bottom = Math.max(cur.bottom, bottom);
        else { cur = { top: r.top, bottom }; segs.push(cur); }
      }
      for (const s of segs) {
        out.push({
          left, top: s.top,
          width: Math.max(1, right - left),
          height: Math.max(1, s.bottom - s.top),
        });
      }
    }
    return out;
  }

  function mergeLineRuns(rects, rot) {
    if (!rects || !rects.length) return [];
    if (rot === 90 || rot === 270) return mergeVerticalRuns(rects);
    const sorted = [...rects].sort((a, b) => a.top - b.top || a.left - b.left);
    const rows = [];
    for (const r of sorted) {
      const row = rows.find((g) => Math.abs(g.top - r.top) <= Math.max(2.5, r.height * 0.25));
      if (row) row.items.push(r);
      else rows.push({ top: r.top, items: [r] });
    }
    const out = [];
    for (const row of rows) {
      row.items.sort((a, b) => a.left - b.left);
      let top = Infinity, bottom = 0;
      for (const r of row.items) {
        top = Math.min(top, r.top);
        bottom = Math.max(bottom, r.top + r.height);
      }
      let cur = null;
      const segs = [];
      for (const r of row.items) {
        const right = r.left + r.width;
        if (cur && r.left <= cur.right + 1.6) cur.right = Math.max(cur.right, right);
        else { cur = { left: r.left, right }; segs.push(cur); }
      }
      for (const s of segs) {
        out.push({
          left: s.left, top,
          width: Math.max(1, s.right - s.left),
          height: Math.max(1, bottom - top),
        });
      }
    }
    return out;
  }

  function repaintLayer(rec) {
    const old = rec.el.querySelector(".markupLayer");
    if (old) old.remove();
    if (!rec.textLayer || !rec.textContent) return;

    const pageNo = parseInt(rec.el.dataset.page, 10) || 0;
    const mine = items.filter((a) => a.page === pageNo);
    if (!mine.length) return;

    const layer = document.createElement("div");
    layer.className = "markupLayer";
    const spanByItem = spanMapOf(rec);
    const rot = ((state.rotation || 0) % 360 + 360) % 360;

    for (const an of mine) {
      if (!an || !Array.isArray(an.parts)) continue;
      const rects = [];
      for (const part of an.parts) {
        const span = spanByItem.get(part.itemIndex);
        if (!span) continue;
        for (const r of charRects(span, part.charStart, part.charEnd)) rects.push(r);
      }

      if (!rects.length && an.text) {
        for (const [, span] of spanByItem) {
          const k = (span.textContent || "").indexOf(an.text);
          if (k >= 0) {
            for (const r of charRects(span, k, k + an.text.length)) rects.push(r);
            break;
          }
        }
      }
      for (const r of mergeLineRuns(rects, rot)) {
        const el = document.createElement("div");
        el.className = "mk mk-" + an.type;
        el.style.left = r.left + "px";
        el.style.top = r.top + "px";
        el.style.width = r.width + "px";
        el.style.height = r.height + "px";
        el.dataset.id = an.id;
        el.dataset.page = String(pageNo);

        if (an.type === "wavy" && (rot === 90 || rot === 270)) {
          el.style.setProperty("--wlen", Math.max(1, Math.round(r.height)) + "px");
          el.classList.add(rot === 90 ? "mk-wave-vert" : "mk-wave-vert-l");
        }
        if (an.type === "highlight") {
          el.style.background = hexToRgba(an.color || DEFAULT_COLOR.highlight, 0.42);
        } else {
          el.style.color = an.color || DEFAULT_COLOR[an.type] || "#71717a";
        }
        if (an.note) el.classList.add("has-note");
        if (an.id === popId) el.classList.add("active");
        el.title = an.note ? an.note.slice(0, 80) : "点击编辑 / 删除标注";
        el.addEventListener("click", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          openPopover(an.id);
        });
        layer.appendChild(el);
      }
    }
    if (layer.childElementCount) rec.el.appendChild(layer);
  }

  function repaint() {
    for (const rec of state.pages) {
      if (!rec) continue;
      if (rec.rendered || rec.el.querySelector(".markupLayer")) repaintLayer(rec);
    }
  }

  function paintPage(rec) {
    if (!rec) return;
    repaintLayer(rec);
  }

  function invalidate() {
    hideMenu();
    pendingSel = null;
    closePopover();
    for (const rec of state.pages) {
      const old = rec && rec.el && rec.el.querySelector(".markupLayer");
      if (old) old.remove();
    }
  }

  function save() {
    if (!key) return;
    try { storeSet(key, items); } catch (e) {  }
  }

  async function load(k) {
    key = k || "";
    pendingSel = null;
    hideMenu();
    closePopover();
    let data = null;
    if (key) {
      try { data = await storeGet(key); } catch (e) { data = null; }
    }
    items = Array.isArray(data)
      ? data.filter((a) => a && a.id && a.page >= 1 && Array.isArray(a.parts))
      : [];
    repaint();
  }

  function reset() {
    key = "";
    items = [];
    pendingSel = null;
    pickedColor = null;
    hideMenu();
    closePopover();
    for (const rec of state.pages) {
      const old = rec && rec.el && rec.el.querySelector(".markupLayer");
      if (old) old.remove();
    }
  }

  function buildUI() {
    if (menu) return;

    menu = document.createElement("div");
    menu.className = "sel-menu";
    menu.id = "selMenu";
    menu.hidden = true;
    menu.innerHTML = `
      <button class="sm-btn" data-act="highlight" data-color="#fbbf24" title="高亮（黄）">
        <span class="sm-swatch" style="background:#fbbf24"></span><span>高亮</span>
      </button>
      <button class="sm-btn" data-act="underline" data-color="#ef4444" title="下划线（红）">
        <span class="sm-swatch sm-underline"></span><span>下划线</span>
      </button>
      <button class="sm-btn" data-act="wavy" data-color="#3b82f6" title="波浪线（蓝）">
        <span class="sm-swatch sm-wavy"></span><span>波浪线</span>
      </button>
      <button class="sm-btn" data-act="strike" data-color="#71717a" title="删除线">
        <span class="sm-swatch sm-strike"></span><span>删除线</span>
      </button>
      <span class="sm-sep"></span>
      <button class="sm-btn" data-act="note" title="添加笔记">
        <span class="sm-swatch sm-note"></span><span>笔记</span>
      </button>
      <button class="sm-btn" data-act="copy" title="复制文本">
        <span class="sm-swatch sm-copy"></span><span>复制</span>
      </button>
      <span class="sm-sep"></span>
      <span class="sm-colors" id="mkColors"></span>
    `;
    stage.appendChild(menu);
    colorsBox = menu.querySelector("#mkColors");

    menu.addEventListener("mousedown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      menuBusy = true;
      setTimeout(() => { menuBusy = false; }, 300);
    }, true);
    menu.addEventListener("mouseup", (e) => e.stopPropagation(), true);
    menu.addEventListener("click", (e) => e.stopPropagation());

    menu.querySelectorAll(".sm-btn").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        applyAction(btn.dataset.act, btn);
      });
    });

    renderSwatches(colorsBox, pickedColor, (hex) => {
      pickedColor = hex;
    }, { custom: true, customTitle: "更多颜色" });

    pop = document.createElement("div");
    pop.className = "annot-pop";
    pop.id = "mkPop";
    pop.hidden = true;
    pop.innerHTML = `
      <div class="ap-head">
        <span class="ap-tag" id="mkTag">高亮</span>
        <span class="ap-text" id="mkText"></span>
      </div>
      <div class="ap-colors" id="mkPopColors"></div>
      <textarea class="ap-note" id="mkNote" placeholder="写下你的批注…" rows="3"></textarea>
      <div class="ap-foot">
        <button class="ap-btn danger" id="mkDel">删除</button>
        <span class="ap-flex"></span>
        <button class="ap-btn" id="mkCancel">取消</button>
        <button class="ap-btn primary" id="mkSave">保存</button>
      </div>
    `;
    document.body.appendChild(pop);
    popTag = pop.querySelector("#mkTag");
    popText = pop.querySelector("#mkText");
    popColors = pop.querySelector("#mkPopColors");
    popNote = pop.querySelector("#mkNote");
    popDel = pop.querySelector("#mkDel");
    popCancel = pop.querySelector("#mkCancel");
    popSave = pop.querySelector("#mkSave");

    pop.addEventListener("mousedown", (e) => e.stopPropagation());
    pop.addEventListener("click", (e) => e.stopPropagation());
    pop.addEventListener("keydown", (e) => e.stopPropagation());

    popDel.addEventListener("click", () => {
      if (!popId) return;
      const del = popId;
      items = items.filter((a) => a.id !== del);
      save();
      closePopover();
      repaint();
      toast("已删除标注", 1200);
    });
    popCancel.addEventListener("click", () => closePopover());
    popSave.addEventListener("click", () => {
      const an = items.find((a) => a.id === popId);
      if (an) {
        an.note = popNote.value.trim();
        save();
        repaint();
        toast("笔记已保存", 1200);
      }
      closePopover();
    });
    popNote.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); closePopover(); }
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); popSave.click(); }
    });

    document.addEventListener("mousedown", (e) => {
      if (menuBusy) return;
      if (menu && !menu.hidden && menu.contains(e.target)) return;
      if (pop && !pop.hidden && pop.contains(e.target)) return;
      if (e.target.closest && e.target.closest(".mk")) return;
      if (menu && !menu.hidden) { hideMenu(); pendingSel = null; }
      if (pop && !pop.hidden) closePopover();
    });

    document.addEventListener("selectionchange", debounce(onSelectionChange, 90));

    stage.addEventListener("scroll", () => { if (pop && !pop.hidden) closePopover(); }, true);

    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (menu && !menu.hidden) {
        hideMenu();
        pendingSel = null;
        try { window.getSelection()?.removeAllRanges(); } catch (err) {  }
        e.stopPropagation();
      } else if (pop && !pop.hidden) {
        closePopover();
        e.stopPropagation();
      }
    }, true);
  }

  function hideMenu() {
    if (menu) menu.hidden = true;
  }

  function closePopover() {
    if (pop) pop.hidden = true;
    if (popId != null) {
      popId = null;
      repaint();
    }
  }

  function onSelectionChange() {
    if (menuBusy) return;
    if (!menu) return;
    if (window.getSelection) {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || !sel.rangeCount) {
        hideMenu();
        pendingSel = null;
        return;
      }
      if (!sel.toString().trim()) { hideMenu(); pendingSel = null; return; }
      const range = sel.getRangeAt(0);
      let node = range.commonAncestorContainer;
      if (node && node.nodeType !== 1) node = node.parentElement;
      if (!stage.contains(node)) { hideMenu(); return; }

      const anchors = selectionToAnchors(range);
      if (!anchors) { hideMenu(); return; }
      pendingSel = anchors;

      let rect = null;
      try {
        const list = range.getClientRects();
        const first = list && list[0];
        const whole = range.getBoundingClientRect();
        if (first) {
          rect = { left: whole.left, width: whole.width, top: first.top, bottom: first.bottom };
        }
      } catch (e) {  }
      showMenu(rect || range.getBoundingClientRect());
    }
  }

  function showMenu(rect) {
    if (!menu) return;
    menu.hidden = false;
    const box = menu.getBoundingClientRect();
    const mw = box.width || menu.offsetWidth || 320;
    const mh = box.height || menu.offsetHeight || 36;

    const vr = stage.getBoundingClientRect();
    const sx = stage.scrollLeft, sy = stage.scrollTop;
    const selLeft = rect.left - vr.left + sx;
    const selTop = rect.top - vr.top + sy;
    const selBottom = rect.bottom - vr.top + sy;
    const viewTop = sy + 6;
    const viewBottom = sy + Math.max(40, stage.clientHeight) - 6;
    const EDGE = 6, GAP = 8;

    const minLeft = sx + EDGE;
    const maxLeft = sx + Math.max(EDGE, stage.clientWidth - mw - EDGE);
    let left = selLeft + rect.width / 2 - mw / 2;
    left = Math.min(Math.max(left, minLeft), maxLeft);

    const above = selTop - mh - GAP;
    const below = selBottom + GAP;
    let top;
    if (above >= viewTop) top = above;
    else if (below + mh <= viewBottom) top = below;
    else top = Math.min(Math.max(above, viewTop), viewBottom - mh);
    top = Math.min(Math.max(top, viewTop), viewBottom - mh);

    menu.style.left = left + "px";
    menu.style.top = top + "px";
  }

  function finishMenu() {
    hideMenu();
    pendingSel = null;
    try { window.getSelection()?.removeAllRanges(); } catch (e) {  }
  }

  function copyText(text) {
    if (!text) return;
    const ok = () => toast("已复制到剪贴板", 1200);
    const fail = () => {
      try {
        if (document.execCommand("copy")) { ok(); return; }
      } catch (e) {  }
      toast("复制失败", 1600);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(ok, fail);
    } else {
      fail();
    }
  }

  function applyAction(act, btn) {
    if (act === "copy") {
      const txt = pendingSel ? pendingSel.text : (window.getSelection()?.toString() || "");
      copyText(txt);
      finishMenu();
      return;
    }
    if (!pendingSel || !pendingSel.parts || !pendingSel.parts.length) {
      toast("选区已失效，请重新选择文字", 1600);
      finishMenu();
      return;
    }
    const sel = pendingSel;
    const color = pickedColor || (btn && btn.dataset.color) || DEFAULT_COLOR[act] || "#fbbf24";
    finishMenu();
    if (act === "note") {
      const an = addItem(sel, "highlight", color, "");
      openPopover(an.id);
      return;
    }
    addItem(sel, act, color, "");
    toast("已添加" + (TYPE_LABEL[act] || "标注"), 1100);
  }

  function addItem(sel, type, color, note) {
    const an = {
      id: uid(),
      type,
      color: color || DEFAULT_COLOR[type] || "#fbbf24",
      page: sel.page,
      parts: sel.parts,
      text: sel.text,
      note: note || "",
      created: Date.now(),
    };
    items.push(an);
    save();
    repaint();
    return an;
  }

  function renderSwatches(box, current, onPick, opts = {}) {
    if (!box) return;
    box.textContent = "";
    const cur = current ? String(current).toLowerCase() : "";
    const list = SWATCHES.slice();
    if (cur && !list.includes(cur)) list.push(cur);
    for (const c of list) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "sw-dot" + (c.toLowerCase() === cur ? " on" : "");
      b.dataset.color = c;
      b.style.setProperty("--c", c);
      b.title = c;
      b.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        renderSwatches(box, c, onPick, opts);
        onPick(c);
      });
      box.appendChild(b);
    }
    if (!opts.custom) return;
    const lab = document.createElement("label");
    lab.className = "sw-dot sw-pick";
    lab.title = opts.customTitle || "更多颜色";
    const inp = document.createElement("input");
    inp.type = "color";
    inp.value = cur || "#fbbf24";
    inp.addEventListener("input", () => {
      const hex = inp.value;
      onPick(hex);
    });
    inp.addEventListener("click", (e) => e.stopPropagation());
    lab.appendChild(inp);
    box.appendChild(lab);
  }

  function openPopover(id) {
    const an = items.find((a) => a.id === id);
    if (!an || !pop) return;
    if (popId !== id) {
      const prev = popId;
      popId = id;
      if (prev) repaint();
    } else {
      repaint();
    }
    popTag.textContent = TYPE_LABEL[an.type] || "标注";
    popText.textContent = an.text || "";
    popNote.value = an.note || "";
    renderSwatches(popColors, an.color, (hex) => {
      const cur = items.find((a) => a.id === id);
      if (!cur) return;
      cur.color = hex;
      save();
      repaint();
    }, { custom: true, customTitle: "更多颜色" });

    pop.hidden = false;
    const rec = state.pages[an.page - 1];
    const el = rec && rec.el.querySelector(`.mk[data-id="${id.replace(/"/g, '\\"')}"]`);
    const pr = el ? el.getBoundingClientRect() : null;
    const pw = pop.offsetWidth || 306;
    const ph = pop.offsetHeight || 210;
    const vw = window.innerWidth, vh = window.innerHeight;
    let left = pr ? pr.left : vw / 2 - pw / 2;
    left = Math.max(8, Math.min(left, vw - pw - 8));
    let top = pr ? pr.bottom + 10 : 80;
    if (top + ph > vh - 8) top = pr ? Math.max(8, pr.top - ph - 10) : Math.max(8, vh - ph - 8);
    pop.style.left = Math.round(left) + "px";
    pop.style.top = Math.round(top) + "px";
    popNote.focus();
  }

  return {
    install: buildUI,
    load,
    reset,
    invalidate,
    paintPage,
    repaint,

    _debug: () => ({ items: items.map((x) => ({ ...x })), key, menuHidden: menu ? menu.hidden : null, popHidden: pop ? pop.hidden : null }),
  };
}
