const POPUP = ".popupAnnotation";
const TRIGGER = ".popupTriggerArea, .highlightArea";

export function installAnnotationUX(root) {
  let current = null;

  const sectionOf = (el) => el?.closest?.(POPUP) || null;

  function closeSection(sec) {
    if (!sec || sec.hidden) return;
    sec.dispatchEvent(new MouseEvent("click", { bubbles: false }));
    if (!sec.hidden) sec.dispatchEvent(new MouseEvent("click", { bubbles: false }));
    if (!sec.hidden) {
      sec.hidden = true;
      sec.classList.remove("focused");
    }
    if (current === sec) current = null;
  }

  function closeAll(except) {
    for (const sec of root.querySelectorAll(POPUP)) {
      if (sec !== except) closeSection(sec);
    }
  }

  function place(pop) {
    const sec = sectionOf(pop);
    const pageEl = pop.closest(".page");
    if (!sec || !pageEl) return;
    const pw = pageEl.clientWidth, ph = pageEl.clientHeight;
    if (!pw || !ph) return;

    let lp = sec.dataset.lp, tp = sec.dataset.tp;
    if (lp == null) {
      lp = String(parseFloat(sec.style.left) || 0);
      tp = String(parseFloat(sec.style.top) || 0);
      sec.dataset.lp = lp;
      sec.dataset.tp = tp;
    }
    sec.style.left = "0px";
    sec.style.top = "0px";

    pop.style.maxWidth = Math.round(pw * 0.72) + "px";
    pop.style.maxHeight = Math.round(ph * 0.62) + "px";

    const w = pop.offsetWidth, h = pop.offsetHeight;
    let x = (pw * parseFloat(lp)) / 100 + 8;
    let y = (ph * parseFloat(tp)) / 100;
    x = Math.min(Math.max(8, x), Math.max(8, pw - w - 8));
    y = Math.min(Math.max(8, y), Math.max(8, ph - h - 8));
    pop.style.left = x + "px";
    pop.style.top = y + "px";
    pop.style.right = "auto";
    pop.style.bottom = "auto";

    if (!pop.querySelector(".popupClose")) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "popupClose";
      b.title = "关闭";
      b.setAttribute("aria-label", "关闭");
      b.textContent = "×";
      b.addEventListener("click", (ev) => {
        ev.stopPropagation();
        closeSection(sec);
      });
      pop.appendChild(b);
    }
  }

  const obs = new MutationObserver((muts) => {
    for (const m of muts) {
      if (m.attributeName !== "hidden") continue;
      const sec = m.target;
      if (!sec.classList?.contains("popupAnnotation")) continue;
      if (sec.hidden) {
        if (current === sec) current = null;
        continue;
      }
      closeAll(sec);
      current = sec;
      const pop = sec.querySelector(".popup");
      if (pop) place(pop);
    }
  });

  obs.observe(root, {
    subtree: true,
    attributes: true,
    attributeFilter: ["hidden"],
  });

  document.addEventListener("pointerdown", (e) => {
    if (!current) return;
    if (e.target.closest?.(".popup")) return;
    if (e.target.closest?.(TRIGGER)) return;
    closeSection(current);
  }, true);

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && current) {
      e.stopPropagation();
      closeSection(current);
    }
  }, true);

  return { closeAll, closeSection };
}

const SAFE_PROTO = new Set(["http:", "https:", "mailto:", "tel:"]);

function safeUrl(url) {

  try {
    const u = new URL(String(url));
    if (SAFE_PROTO.has(u.protocol)) return u.href;
  } catch (e) {  }
  return null;
}

export function createLinkService({ goDest, namedAction } = {}) {
  return {
    eventBus: null,
    addLinkAttributes(link, url, newWindow) {
      const href = safeUrl(url);
      if (!href) return;
      link.href = href;

      link.target = "_blank";
      link.rel = "noopener noreferrer";
    },

    getDestinationHash() { return "#"; },
    getAnchorUrl(hash) { return "#" + (hash || ""); },
    goToDestination(dest) {
      try { goDest?.(dest); } catch (e) {  }
    },
    executeNamedAction(name) {
      try { namedAction?.(name); } catch (e) {  }
    },

    executeSetOCGState() {},
  };
}
