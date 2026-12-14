// Smart report interactions (web only). Plain JS; all data inserted with textContent.
// - Hologram body map: click/Enter on a test icon, body link or chip highlights the organ and opens its panel.
// - 3D-style controls: rotation, zoom, front/rear view, tooltips, measured-vs-inferred legend.
// - No eval; no external 3D library (keeps server-rendered SVG print/web parity).
(() => {
  "use strict";

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function injectStyles() {
    if (document.getElementById("bm-3d-styles")) return;
    const s = document.createElement("style");
    s.id = "bm-3d-styles";
    s.textContent = `
      #bm-3d-styles { display: none; }
      .hb-ctrl { display:inline-flex; align-items:center; justify-content:center; border-radius:0.75rem; padding:0.5rem 1rem; font-size:0.875rem; font-weight:500; color:#334155; border:1px solid #cbd5e1; background:#f8fafc; transition:box-shadow .2s, border-color .2s; cursor:pointer; }
      .hb-ctrl:hover { border-color:#1456A8; box-shadow:0 0 0 3px color-mix(in srgb, #1456A8 20%, transparent); }
      .hb-ctrl[aria-pressed="true"] { color:#fff; border-color:#0B1F4D; background:#0B1F4D; box-shadow:0 0 0 3px color-mix(in srgb, #0B1F4D 25%, transparent); }
      .hb-ctrl--secondary { color:#1456A8; border-color:color-mix(in srgb, #1456A8 40%, transparent); background:#fff; }
      .hb-ctrl--secondary:hover { background:color-mix(in srgb, #1456A8 5%, transparent); }
      .hb-slider { accent-color:#1456A8; width:6rem; height:0.5rem; border-radius:9999px; cursor:pointer; }
      .bm-tooltip { position:absolute; z-index:50; padding:0.5rem 0.75rem; border-radius:0.75rem; background:#0A1633; color:#fff; font-size:0.75rem; line-height:1.3; box-shadow:0 10px 15px -3px rgb(0 0 0 / 0.1), 0 4px 6px -4px rgb(0 0 0 / 0.1); pointer-events:none; white-space:nowrap; border:1px solid color-mix(in srgb, #fff 20%, transparent); }
      .sr-only { position:absolute; width:1px; height:1px; padding:0; margin:-1px; overflow:hidden; clip:rect(0,0,0,0); border:0; white-space:nowrap; }
    `;
    // Tailwind @apply inside a style tag is processed by the Tailwind build; at runtime use plain CSS fallback.
    document.head?.appendChild(s);
  }
  const pointerFine = window.matchMedia("(pointer: fine)").matches;

  // ─────────────────────────── body map core ───────────────────────────
  function initBodyMap() {
    const wrap = document.getElementById("bodymap");
    if (!wrap) return;
    const tilt = wrap.querySelector(".bm-tilt");

    // simple non-diagnostic one-line explanations per category
    const EXPLANATIONS = {
      b12: "Vitamin B12 / folate relate to nerves and blood cells.",
      thyroid: "Thyroid tests relate to the thyroid gland in the neck.",
      liver: "Liver tests relate to the liver, which processes nutrients and filters blood.",
      cbc: "CBC (blood count) relates to red and white blood cells and platelets.",
      kidney: "Kidney tests relate to the kidneys, which filter waste from blood.",
      urine: "Urine tests relate to the bladder and urinary tract.",
      vitd: "Vitamin D relates to bones and muscles.",
      lipid: "Lipid tests relate to the heart and blood vessels.",
      hscrp: "hs-CRP relates to inflammation and heart-vessel health.",
      iron: "Iron studies relate to blood and how the body carries oxygen.",
      glucose: "Glucose tests relate to the pancreas and blood-sugar control.",
      hba1c: "HbA1c relates to long-term blood-sugar control (pancreas).",
      electrolytes: "Electrolytes relate to kidneys, nerves and muscle function.",
      esr: "ESR is a general inflammation marker, not tied to one organ.",
    };

    let rotation = 0;   // degrees around Y
    let scale = 1;      // zoom factor

    function applyTransform() {
      const svg = wrap.querySelector(".hb-svg"); // re-queried: the body view switch replaces the SVG
      if (!tilt || !svg) return;
      tilt.style.transform = `rotateY(${rotation}deg)`;
      svg.style.transform = `scale(${scale})`;
      svg.style.transformOrigin = "center";
    }

    function activate(key, scroll, announce) {
      document.querySelectorAll(".hb-panel").forEach((p) =>
        p.classList.toggle("hidden", p.dataset.panel !== key)
      );
      document.querySelectorAll(".hb-hl").forEach((h) =>
        h.classList.toggle("is-active", h.dataset.hl === key)
      );
      document.querySelectorAll(".hb-link").forEach((l) =>
        l.classList.toggle("is-active", l.dataset.link === key)
      );
      document.querySelectorAll(".hb-cat[data-cat]").forEach((c) =>
        c.classList.toggle("is-active", c.dataset.cat === key)
      );
      document.querySelectorAll(".hb-chip").forEach((c) =>
        c.setAttribute("aria-selected", String(c.dataset.cat === key))
      );
      const el = document.querySelector(`[data-cat="${CSS.escape(key)}"]`);
      if (el && announce) {
        const label = el.getAttribute("aria-label") || key;
        announceResult(label);
      }
      if (scroll) {
        const panel = document.getElementById("bm-panel-" + key);
        if (panel) panel.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "nearest" });
      }
    }

    function announceResult(text) {
      let live = document.getElementById("bm-live");
      if (!live) {
        live = document.createElement("div");
        live.id = "bm-live";
        live.setAttribute("aria-live", "polite");
        live.setAttribute("aria-atomic", "true");
        live.className = "no-print sr-only";
        wrap.parentNode?.insertBefore(live, wrap);
      }
      live.textContent = text;
    }

    // Event delegation: the body figure can be swapped (body view switch), so listen on the document.
    const catOf = (e) => (e.target instanceof Element ? e.target.closest("[data-cat]") : null);
    document.addEventListener("click", (e) => {
      const el = catOf(e);
      if (el) activate(el.dataset.cat, true, true);
    });
    document.addEventListener("keydown", (e) => {
      const el = catOf(e);
      if (el && (e.key === "Enter" || e.key === " ")) {
        e.preventDefault();
        activate(el.dataset.cat, true, true);
      }
    });
    // tooltip: show simple explanation on focus / hover
    let tipFor = null;
    const enter = (e) => {
      const el = catOf(e);
      if (el && el !== tipFor) { hideTooltip(); tipFor = el; showTooltip(el); }
    };
    const leave = (e) => {
      const el = catOf(e);
      const to = e.relatedTarget instanceof Element ? e.relatedTarget.closest("[data-cat]") : null;
      if (el && to !== el) { tipFor = null; hideTooltip(); }
    };
    document.addEventListener("mouseover", enter);
    document.addEventListener("focusin", enter);
    document.addEventListener("mouseout", leave);
    document.addEventListener("focusout", leave);

    const first = document.querySelector('.hb-chip[aria-selected="true"]');
    if (first) activate(first.dataset.cat, false, false);

    initStyleSwitch(wrap, tilt, () => {
      const cur = document.querySelector('.hb-chip[aria-selected="true"]');
      if (cur) activate(cur.dataset.cat, false, false);
      applyTransform();
    });

    // pointer tilt (existing 3D feel) — disabled under reduced motion
    if (tilt && !reduceMotion && pointerFine) {
      wrap.addEventListener("pointermove", (e) => {
        const b = wrap.getBoundingClientRect();
        const x = (e.clientX - b.left) / b.width - 0.5;
        const y = (e.clientY - b.top) / b.height - 0.5;
        tilt.style.transform = `rotateY(${(x * 6).toFixed(2)}deg) rotateX(${
          (-y * 4).toFixed(2)
        }deg)`;
      });
      wrap.addEventListener("pointerleave", () => {
        if (rotation === 0) tilt.style.transform = "";
      });
    }

    // ───────── 3D control panel (additive, outside locked SVG) ─────────
    const panel = document.createElement("div");
    panel.className = "no-print mt-4 flex flex-wrap items-center justify-center gap-3 p-3 rounded-2xl bg-white/90 border border-slate-200";
    panel.setAttribute("aria-label", "Body map 3D controls");
    panel.innerHTML = `
      <div class="flex flex-col items-center gap-1">
        <button type="button" id="bm-view-front" class="hb-ctrl" aria-pressed="true">Front view</button>
        <button type="button" id="bm-view-rear" class="hb-ctrl">Rear perspective</button>
      </div>
      <div class="flex flex-col items-center gap-1">
        <label class="text-[10px] text-slate-500 uppercase tracking-wider">Rotate</label>
        <input type="range" id="bm-rotate" min="0" max="360" step="15" value="0" class="hb-slider w-24" aria-label="Rotate body map" />
      </div>
      <div class="flex flex-col items-center gap-1">
        <label class="text-[10px] text-slate-500 uppercase tracking-wider">Zoom</label>
        <input type="range" id="bm-zoom" min="60" max="160" step="10" value="100" class="hb-slider w-24" aria-label="Zoom body map" />
      </div>
      <button type="button" id="bm-reset" class="hb-ctrl hb-ctrl--secondary" title="Reset view">Reset</button>
    `;
    wrap.parentNode?.insertBefore(panel, wrap.nextSibling);

    const btnFront = panel.querySelector("#bm-view-front");
    const btnRear = panel.querySelector("#bm-view-rear");
    const inputRot = panel.querySelector("#bm-rotate");
    const inputZoom = panel.querySelector("#bm-zoom");
    const btnReset = panel.querySelector("#bm-reset");

    function syncPressed() {
      btnFront.setAttribute("aria-pressed", rotation === 0 ? "true" : "false");
      btnRear.setAttribute("aria-pressed", rotation === 180 ? "true" : "false");
    }
    syncPressed();

    btnFront.addEventListener("click", () => {
      rotation = 0; inputRot.value = 0; applyTransform(); syncPressed(); announceResult("Front view");
    });
    btnRear.addEventListener("click", () => {
      rotation = 180; inputRot.value = 180; applyTransform(); syncPressed(); announceResult("Rear perspective");
    });
    inputRot.addEventListener("input", () => {
      rotation = Number(inputRot.value); applyTransform(); syncPressed();
    });
    inputZoom.addEventListener("input", () => {
      scale = Number(inputZoom.value) / 100; applyTransform();
    });
    btnReset.addEventListener("click", () => {
      rotation = 0; scale = 1; inputRot.value = 0; inputZoom.value = 100;
      applyTransform(); syncPressed(); announceResult("View reset");
      if (tilt) tilt.style.transform = "";
    });

    // measured vs inferred legend
    const legend = document.createElement("div");
    legend.className = "no-print mt-2 text-xs text-slate-500 text-center leading-relaxed";
    legend.innerHTML =
      '<span class="inline-flex items-center gap-1"><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--color-alert)"></span> Measured from your results</span> &nbsp;·&nbsp; <span class="inline-flex items-center gap-1"><svg width="8" height="8" viewBox="0 0 8 8" fill="none" stroke="currentColor" stroke-width="1" stroke-linecap="round"><circle cx="4" cy="4" r="3"/></svg> Not in this report</span>';
    wrap.parentNode?.insertBefore(legend, panel.nextSibling);

    function showTooltip(el) {
      const key = el.dataset.cat;
      const tip = document.createElement("div");
      tip.className = "no-print bm-tooltip absolute z-50 px-2 py-1.5 rounded-xl bg-navy text-white text-[11px] leading-tight shadow-lg pointer-events-none whitespace-nowrap";
      tip.id = "bm-tooltip";
      tip.textContent = EXPLANATIONS[key] || key;
      tip.setAttribute("role", "tooltip");
      document.body.appendChild(tip);
      const rect = el.getBoundingClientRect();
      tip.style.left = `${rect.left + rect.width / 2 - tip.offsetWidth / 2}px`;
      tip.style.top = `${rect.top - tip.offsetHeight - 8}px`;
      el.setAttribute("aria-describedby", "bm-tooltip");
    }
    function hideTooltip() {
      const tip = document.getElementById("bm-tooltip");
      if (tip) tip.remove();
      document.querySelectorAll("[data-cat]").forEach((e) => e.removeAttribute("aria-describedby"));
    }
  }

  // ─────────────────────────── body view switch ───────────────────────────
  // Swaps only the figure: GET /report/<id>/body-map?style=… returns the server-rendered SVG (same icons,
  // links and colours). The hologram markup from the page is kept, so switching back needs no request.
  const STYLE_KEY = "slr.bodyStyle";
  function initStyleSwitch(wrap, tilt, after) {
    const group = document.getElementById("bm-styles");
    const reportId = wrap.dataset.reportId;
    if (!group || !tilt || !reportId) return;
    const status = group.querySelector(".bm-style-status");
    const buttons = Array.from(group.querySelectorAll("[data-bm-style]"));
    const cache = new Map([["hologram", tilt.innerHTML]]);
    let pending = 0;

    function mark(style) {
      buttons.forEach((b) => {
        const on = b.dataset.bmStyle === style;
        b.setAttribute("aria-checked", String(on));
        b.setAttribute("aria-pressed", String(on));
        b.tabIndex = on ? 0 : -1;
      });
    }
    function show(style, markup) {
      tilt.innerHTML = markup; // server-rendered SVG from our own origin (autoescaped Jinja/markupsafe)
      mark(style);
      after();
    }
    async function choose(style) {
      if (!buttons.some((b) => b.dataset.bmStyle === style)) style = "hologram";
      const id = ++pending;
      if (cache.has(style)) {
        status.textContent = "";
        show(style, cache.get(style));
      } else {
        status.textContent = status.dataset.loading || "";
        wrap.setAttribute("aria-busy", "true");
        mark(style);
        try {
          const res = await fetch(`/report/${encodeURIComponent(reportId)}/body-map?style=${encodeURIComponent(style)}`,
            { credentials: "same-origin", headers: { Accept: "image/svg+xml, text/html" } });
          if (!res.ok) throw new Error(String(res.status));
          const markup = await res.text();
          cache.set(style, markup);
          if (id !== pending) return; // a newer choice won
          status.textContent = "";
          show(style, markup);
        } catch (_) {
          if (id !== pending) return;
          status.textContent = status.dataset.error || "";
          show("hologram", cache.get("hologram"));
          style = "hologram";
        } finally {
          if (id === pending) wrap.removeAttribute("aria-busy");
        }
      }
      try { localStorage.setItem(STYLE_KEY, style); } catch (_) { /* storage blocked */ }
    }

    group.addEventListener("click", (e) => {
      const b = e.target instanceof Element ? e.target.closest("[data-bm-style]") : null;
      if (b) choose(b.dataset.bmStyle);
    });
    group.addEventListener("keydown", (e) => { // radiogroup: arrow keys move the choice
      const i = buttons.indexOf(document.activeElement);
      if (i < 0) return;
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (!step) return;
      e.preventDefault();
      const next = buttons[(i + step + buttons.length) % buttons.length];
      next.focus();
      choose(next.dataset.bmStyle);
    });

    let saved = "hologram";
    try { saved = localStorage.getItem(STYLE_KEY) || "hologram"; } catch (_) { /* storage blocked */ }
    mark("hologram");
    if (saved !== "hologram") choose(saved);
  }

  // ─────────────────────────── reveal animations ───────────────────────────
  function initReveal() {
    if (reduceMotion || !("IntersectionObserver" in window)) return;
    const items = document.querySelectorAll(".reveal");
    items.forEach((n) => { n.style.animationPlayState = "paused"; });
    const io = new IntersectionObserver((entries) => {
      for (const en of entries) if (en.isIntersecting) { en.target.style.animationPlayState = "running"; io.unobserve(en.target); }
    }, { rootMargin: "0px 0px -8% 0px" });
    items.forEach((n) => io.observe(n));
  }

  document.addEventListener("DOMContentLoaded", () => { injectStyles(); initBodyMap(); initReveal(); });
})();
