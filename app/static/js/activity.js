// "Request & Response" panel (staff and admins): one card per AI step of this report, newest first.
// Plain JS, CSP-safe: no eval, no innerHTML; text only via textContent.
(() => {
  "use strict";

  const root = document.getElementById("activity");
  if (!root) return;
  const $ = (sel) => root.querySelector(sel);
  const panel = $("[data-act-panel]");
  const launcher = $("[data-act-launcher]");
  const list = $("[data-act-list]");
  const status = $("[data-act-status]");
  const OPEN_KEY = "activity-open";
  let ids = 0;

  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const button = (cls, text) => Object.assign(el("button", cls, text), { type: "button" });
  const pretty = (v) => JSON.stringify(v, null, 2);
  const title = (key) => key.replace(/([A-Z])/g, " $1").replace(/^./, (c) => c.toUpperCase());

  function sections(data) {
    const box = el("div", "space-y-2");
    for (const [key, value] of Object.entries(data)) {
      const d = el("details", "overflow-hidden rounded-lg border border-slate-200 bg-white");
      d.open = true;
      d.append(
        el("summary", "cursor-pointer px-3 py-2 text-xs font-semibold text-navy", title(key)),
        el("pre", "max-h-80 overflow-auto bg-ink p-3 font-mono text-[11.5px] leading-relaxed whitespace-pre-wrap break-words text-slate-100", pretty(value)),
      );
      box.append(d);
    }
    return box;
  }

  function copyButton(data) {
    const b = button("rounded border border-slate-300 px-2 py-1 text-xs hover:bg-canvas", "Copy JSON");
    b.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(pretty(data()));
        b.textContent = "Copied ✓";
      } catch {
        b.textContent = "Copy failed";
      }
      setTimeout(() => (b.textContent = "Copy JSON"), 1500);
    });
    return b;
  }

  function tabs(record) {
    const wrap = el("div", "mt-3");
    const bar = el("div", "flex items-center gap-1");
    const strip = el("div", "flex gap-1");
    strip.setAttribute("role", "tablist");
    const parts = [["Request", record.request], ["Response", record.response]];
    let active = 0;
    const tabEls = [];
    const panes = parts.map(([name, data], i) => {
      const id = `act-pane-${++ids}`;
      const tab = button("", name);
      tab.id = `${id}-tab`;
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-controls", id);
      tab.addEventListener("click", () => show(i));
      tab.addEventListener("keydown", (e) => {
        if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
        show(1 - i);
        tabEls[1 - i].focus();
      });
      tabEls.push(tab);
      strip.append(tab);
      const pane = el("div", "mt-2");
      pane.id = id;
      pane.setAttribute("role", "tabpanel");
      pane.setAttribute("aria-labelledby", tab.id);
      pane.append(sections(data));
      return pane;
    });
    function show(i) {
      active = i;
      tabEls.forEach((t, k) => {
        t.className = `rounded-lg px-3 py-1 text-xs font-semibold ${k === i ? "bg-navy text-white" : "bg-canvas text-navy"}`;
        t.setAttribute("aria-selected", String(k === i));
        t.tabIndex = k === i ? 0 : -1;
        panes[k].hidden = k !== i;
      });
    }
    show(0);
    bar.append(strip, el("span", "flex-1"), copyButton(() => parts[active][1]));
    wrap.append(bar, ...panes);
    return wrap;
  }

  function card(r) {
    const c = el("article", "rounded-xl border border-slate-200 bg-white p-4 shadow-sm");
    const ok = r.status === "success";
    const head = el("div", "flex items-center gap-2");
    head.append(
      el("h3", "flex-1 text-sm font-bold text-navy", r.step),
      el("span", `rounded-full px-2 py-0.5 text-xs font-semibold text-white ${ok ? "bg-success" : "bg-alert"}`, ok ? "✓ Success" : "✗ Failed"),
    );
    const facts = [new Date(r.startedAt).toLocaleString()];
    if (r.durationMs != null) facts.push(`${(r.durationMs / 1000).toFixed(1)} s`);
    if (r.attempt > 1) facts.push(`${r.attempt} attempts`);
    if (r.requestId) facts.push(r.requestId);
    c.append(head, el("p", "mt-1 text-xs text-slate-600", facts.join(" · ")));
    if (r.rebuilt) {
      c.append(el("p", "mt-1 text-xs text-slate-600", "Rebuilt from the saved report. Duration was not recorded, and the patient details are today's."));
    }
    if (r.error) {
      const box = el("div", "mt-3 rounded-lg border border-alert bg-alert/10 px-3 py-2 text-sm font-semibold text-alert", r.error.message);
      box.setAttribute("role", "note");
      c.append(box);
    }
    c.append(tabs(r));
    return c;
  }

  async function load() {
    status.textContent = "Loading…";
    let body = null;
    try {
      const res = await fetch(root.dataset.url, { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } });
      body = await res.json();
    } catch {
      /* handled below */
    }
    if (!body || body.status !== "success") {
      status.textContent = (body && body.error && body.error.message) || "Could not load this. Press Refresh to try again.";
      return;
    }
    const items = body.data.activity.slice().reverse();
    list.replaceChildren(...items.map(card));
    status.textContent = items.length
      ? `${items.length} step(s), newest first`
      : "No AI steps for this report. It uses the reviewed standard text.";
  }

  function setOpen(open) {
    panel.hidden = !open;
    launcher.hidden = open;
    launcher.setAttribute("aria-expanded", String(open));
    try {
      localStorage.setItem(OPEN_KEY, open ? "1" : "0");
    } catch {
      /* storage unavailable */
    }
    if (open) load();
  }

  root.querySelectorAll("[data-act-toggle]").forEach((b) =>
    b.addEventListener("click", () => {
      setOpen(panel.hidden);
      (panel.hidden ? launcher : $("[data-act-refresh]")).focus();
    }),
  );
  $("[data-act-refresh]").addEventListener("click", load);
  panel.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      setOpen(false);
      launcher.focus();
    }
  });
  let open = false;
  try {
    open = localStorage.getItem(OPEN_KEY) === "1";
  } catch {
    /* ignore */
  }
  if (open) setOpen(true);
})();
