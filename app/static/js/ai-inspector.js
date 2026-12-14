// Dev-only API inspector: a right-side drawer with two boxes, REQUEST PAYLOAD and RESPONSE, showing the
// real HTTP request sent to the AI API and the real response (or error) for each AI call of this report.
// Data comes from GET <data-url> (server memory, filled while the calls run); while a generation is
// running it polls, so calls appear live. Plain JS, CSP-safe: no eval, no innerHTML; text via textContent.
(() => {
  "use strict";

  const root = document.getElementById("ai-inspector");
  if (!root) return;

  const $ = (sel, el = root) => el.querySelector(sel);
  const panel = $("[data-ai-panel]");
  const callSel = $("[data-ai-call]");
  const attemptSel = $("[data-ai-attempt]");
  const status = $("[data-ai-status]");
  const follow = $("[data-ai-follow]");
  const live = $("[data-ai-live]");
  const boxes = { request: $('[data-ai-box="request"]'), response: $('[data-ai-box="response"]') };
  const OPEN_KEY = "ai-inspector-open";
  const WIDE_KEY = "ai-inspector-wide";
  const POLL_MS = 1500;
  const HIGHLIGHT_LIMIT = 400000; // larger payloads are shown as plain text (still scrollable)
  const NAMES = { extract: "Value reading", consultation: "Advice", judge: "Judge", structure: "Structuring", ai: "AI" };

  let calls = [];
  let rebuilt = false;
  let selectedId = null; // the call shown, by id (indexes change as calls arrive)
  let knownIds = new Set();
  let busy = false; // a generate/regenerate request from this page is running
  let pollTimer = null;
  let lastLoadFailed = false;
  const copyText = { request: "", response: "" };

  // ---------- helpers ----------
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const pretty = (v) => (v == null ? "" : typeof v === "string" ? v : JSON.stringify(v, null, 2));
  const time = (t) => (t ? new Date(t * 1000).toLocaleTimeString() : "—");
  const callId = (c, i) => c.id || `rebuilt-${i}`;

  // JSON syntax highlighting as DOM spans (never innerHTML).
  const TOKEN = /("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
  function highlight(text) {
    const frag = document.createDocumentFragment();
    if (text.length > HIGHLIGHT_LIMIT) {
      frag.append(text);
      return frag;
    }
    let last = 0;
    for (const m of text.matchAll(TOKEN)) {
      if (m.index > last) frag.append(text.slice(last, m.index));
      let cls = "text-gold"; // number
      if (m[1]) cls = m[2] ? "text-sky-300" : "text-emerald-300"; // key : string
      else if (m[3]) cls = "text-violet-300"; // true/false/null
      frag.append(el("span", cls, m[1] ? m[1] : m[0]));
      if (m[2]) frag.append(m[2]);
      last = m.index + m[0].length;
    }
    frag.append(text.slice(last));
    return frag;
  }

  // The model's reply text is JSON: show it parsed, so it reads like the request.
  function readable(response) {
    if (!response || typeof response !== "object" || !Array.isArray(response.content)) return response;
    return {
      ...response,
      content: response.content.map((b) => {
        if (b && b.type === "text" && typeof b.text === "string") {
          try {
            return { ...b, text: JSON.parse(b.text.replace(/^\s*```(?:json)?\s*|\s*```\s*$/g, "")) };
          } catch {
            return b;
          }
        }
        return b;
      }),
    };
  }

  const BADGE = {
    ok: "bg-success text-white",
    error: "bg-alert text-white",
    pending: "bg-amber text-navy",
    info: "bg-white/15 text-slate-100",
  };
  function setBadge(box, kind, text) {
    const b = $("[data-ai-badge]", box);
    b.className = `rounded px-1.5 py-0.5 text-[10px] font-semibold ${BADGE[kind]}`;
    b.textContent = text;
    b.hidden = !text;
  }
  function metaRow(meta, label, value, cls = "") {
    const row = el("div", "flex gap-2");
    row.append(el("span", "w-20 shrink-0 text-slate-400", label), el("span", `min-w-0 break-all ${cls}`, value));
    meta.append(row);
  }
  function metaDetails(meta, label, obj) {
    if (!obj || !Object.keys(obj).length) return;
    const d = el("details", "");
    d.append(el("summary", "cursor-pointer text-slate-400 hover:text-slate-200", `${label} (${Object.keys(obj).length})`));
    const pre = el("pre", "mt-1 max-h-40 overflow-auto rounded bg-black/30 p-2 whitespace-pre-wrap break-all");
    pre.append(highlight(pretty(obj)));
    d.append(pre);
    meta.append(d);
  }
  function banner(meta, kind, text) {
    const cls = kind === "error" ? "border-alert/60 bg-alert/15 text-red-200" : "border-amber/60 bg-amber/15 text-amber-100";
    meta.prepend(el("div", `rounded border px-2 py-1 font-sans text-xs whitespace-pre-wrap ${cls}`, text));
  }
  function setBody(which, value, plainNote) {
    const body = $("[data-ai-body]", boxes[which]);
    body.replaceChildren();
    if (plainNote) {
      body.append(el("span", "font-sans text-slate-300", plainNote));
      copyText[which] = "";
      return;
    }
    const text = pretty(value);
    copyText[which] = text;
    body.append(highlight(text));
  }

  // ---------- rendering ----------
  function current() {
    const i = calls.findIndex((c, k) => callId(c, k) === selectedId);
    return i >= 0 ? calls[i] : null;
  }

  function renderRequest(c, a) {
    const box = boxes.request;
    const meta = $("[data-ai-meta]", box);
    meta.replaceChildren();
    const http = a.http || {};
    const method = http.method || "POST";
    const url = http.url || "https://api.anthropic.com/v1/messages";
    metaRow(meta, "Endpoint", `${method} ${url}`, "text-sky-300");
    metaRow(meta, "Sent at", time(a.started_at));
    if (c.id) metaRow(meta, "Call ID", c.id);
    metaRow(meta, "Call", `${NAMES[c.purpose] || c.purpose}${c.part ? " · " + c.part : ""}`);
    metaDetails(meta, "Request headers (secrets masked)", http.request_headers);
    if (c.outcome === "rebuilt") banner(meta, "info", "Rebuilt from the saved report (the server restarted since this call ran).");
    setBadge(box, "info", method);
    setBody("request", a.request);
  }

  function renderResponse(c, a) {
    const box = boxes.response;
    const meta = $("[data-ai-meta]", box);
    meta.replaceChildren();
    const http = a.http || {};
    const code = http.status_code;
    if (a.state === "pending") {
      const secs = a.started_at ? Math.max(0, Date.now() / 1000 - a.started_at).toFixed(1) : "…";
      setBadge(box, "pending", "PENDING");
      metaRow(meta, "Status", `Waiting for the response… ${secs} s`, "text-amber-200");
      setBody("response", null, "The request has been sent; the response will appear here as soon as it arrives.");
      return;
    }
    if (c.outcome === "rebuilt") {
      setBadge(box, "info", "SAVED");
      metaRow(meta, "Source", "Saved report (raw response not in memory)");
      setBody("response", a.response);
      return;
    }
    const failed = a.state === "error" || (code != null && code >= 400);
    setBadge(box, failed ? "error" : "ok", code != null ? `${code} ${failed ? "ERROR" : "OK"}` : failed ? "ERROR" : "OK");
    metaRow(meta, "Status", code != null ? String(code) : a.error ? "no HTTP response" : "—", failed ? "text-red-300" : "text-emerald-300");
    if (http.elapsed_ms != null) metaRow(meta, "Time", `${http.elapsed_ms} ms`);
    metaRow(meta, "Received", time(a.finished_at));
    if (http.request_id) metaRow(meta, "Request ID", http.request_id);
    metaDetails(meta, "Response headers", http.response_headers);
    if (a.validation_error) banner(meta, "error", `Validation error — the reply did not match the schema:\n${a.validation_error}`);
    if (a.error) banner(meta, "error", `API failure: ${a.error}`);
    setBody("response", a.response != null ? readable(a.response) : { error: a.error });
  }

  function renderEmpty(message) {
    for (const which of ["request", "response"]) {
      $("[data-ai-meta]", boxes[which]).replaceChildren();
      setBadge(boxes[which], "info", "");
      setBody(which, null, message);
    }
  }

  function showAttempt() {
    const c = current();
    const a = c && c.attempts[Number(attemptSel.value) || 0];
    if (!a) return renderEmpty(busy ? "Waiting for the first AI request…" : emptyMessage());
    renderRequest(c, a);
    renderResponse(c, a);
  }

  function fillAttempts(c, pickLast) {
    const keep = attemptSel.value;
    attemptSel.replaceChildren();
    (c ? c.attempts : []).forEach((a, i) => {
      const label = `Request ${i + 1}${i ? " (retry)" : ""} · ${a.state || "saved"}`;
      attemptSel.append(new Option(label, String(i)));
    });
    attemptSel.hidden = !c || c.attempts.length < 2;
    if (c && c.attempts.length) {
      attemptSel.value = pickLast || keep === "" || Number(keep) >= c.attempts.length ? String(c.attempts.length - 1) : keep;
    }
  }

  function callLabel(c, i) {
    const name = NAMES[c.purpose] || c.purpose;
    const part = c.part ? ` · ${c.part.replace(/^Advice/, "")}` : "";
    if (c.outcome === "rebuilt") return `${i + 1}. ${name}${part} · saved`;
    const last = c.attempts[c.attempts.length - 1] || {};
    const code = last.http && last.http.status_code;
    const state = last.state === "pending" ? "⏳ pending" : `${last.state === "error" ? "✗" : "✓"} ${code || ""} ${c.outcome}`;
    const tries = c.attempts.length > 1 ? ` · ${c.attempts.length} requests` : "";
    const secs = c.outcome === "running" ? "" : ` · ${(c.latency_ms / 1000).toFixed(1)} s`;
    return `${i + 1}. ${name}${part} · ${state.trim()}${secs}${tries}`;
  }

  function fillCalls() {
    callSel.replaceChildren();
    const runs = [];
    calls.forEach((c, i) => {
      const run = c.run || "saved";
      let g = runs.find((r) => r.run === run);
      if (!g) runs.push((g = { run, items: [] }));
      g.items.push([c, i]);
    });
    runs.reverse().forEach((g, n) => {
      const first = g.items[0][0];
      const title = g.run === "saved" ? "Rebuilt from saved report" : `Run at ${time(first.at)}${n === 0 ? " (latest)" : ""}`;
      const og = document.createElement("optgroup");
      og.label = title;
      g.items.forEach(([c, i]) => og.append(new Option(callLabel(c, i), callId(c, i))));
      callSel.append(og);
    });
    if (selectedId) callSel.value = selectedId;
  }

  function emptyMessage() {
    return (
      "No AI calls for this report yet.\n\nPress “Regenerate advice” (or create a new report): every request sent " +
      "to the AI API and its response will appear here live, as each call runs.\n\nIf this report's advice is the " +
      "reviewed fallback text (AI off, or the advice did not pass the checks) there may be nothing to show."
    );
  }

  function updateIndicators() {
    const pending = calls.some((c) => c.attempts.some((a) => a.state === "pending"));
    live.hidden = !(pending || busy);
    const count = $("[data-ai-count]");
    count.textContent = calls.length ? `(${calls.length})` : "";
    const lastCall = calls[calls.length - 1];
    const lastA = lastCall && lastCall.attempts[lastCall.attempts.length - 1];
    const dot = $("[data-ai-dot]");
    const kind = pending || busy ? "bg-amber" : !lastA ? "bg-slate-400" : lastA.state === "error" ? "bg-alert" : "bg-success";
    dot.className = `size-2 rounded-full ${kind}`;
    return pending;
  }

  function setStatus(text, kind = "") {
    status.textContent = text;
    status.className = `px-3 pt-2 text-xs ${kind === "error" ? "text-alert font-semibold" : kind === "busy" ? "text-amber font-semibold" : "text-slate-600"}`;
  }

  // ---------- data ----------
  async function load() {
    if (!calls.length && !lastLoadFailed) setStatus("Loading…");
    let data;
    try {
      const r = await fetch(root.dataset.url, { credentials: "same-origin", cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      data = await r.json();
      lastLoadFailed = false;
    } catch (e) {
      lastLoadFailed = true;
      setStatus(`Could not load the AI calls (${e.message}). The last data stays shown; retrying…`, "error");
      schedule();
      return;
    }
    calls = data.calls || [];
    rebuilt = Boolean(data.rebuilt);
    const ids = calls.map(callId);
    const fresh = ids.filter((id) => !knownIds.has(id));
    const hadData = knownIds.size > 0;
    knownIds = new Set(ids);

    let pickLast = false;
    if (!selectedId || !ids.includes(selectedId) || (follow.checked && fresh.length && hadData)) {
      selectedId = ids.length ? ids[ids.length - 1] : null; // newest call
      pickLast = true;
    }
    if (follow.checked && !fresh.length && selectedId) pickLast = true; // newest attempt of a retrying call
    fillCalls();
    fillAttempts(current(), pickLast);
    const pending = updateIndicators();
    if (busy) setStatus("Request in progress — AI calls appear here as they are sent and answered…", "busy");
    else if (pending) setStatus("Live: a request is in flight; the response box fills when it arrives.", "busy");
    else if (!calls.length) setStatus("");
    else if (rebuilt) setStatus("Rebuilt from the saved report (the server restarted since these calls ran). Press “Regenerate advice” to record the live HTTP exchange.");
    else setStatus(`${calls.length} AI call(s) · real HTTP requests and responses, kept in server memory only (cleared on restart or after 2 hours).`);
    showAttempt();
    schedule(pending);
  }

  function schedule(pending = false) {
    clearTimeout(pollTimer);
    if (!panel.hidden && (busy || pending || lastLoadFailed)) pollTimer = setTimeout(load, POLL_MS);
  }

  // ---------- controls ----------
  function setOpen(open) {
    panel.hidden = !open;
    $("[data-ai-launcher]").hidden = open;
    try {
      localStorage.setItem(OPEN_KEY, open ? "1" : "0");
    } catch {
      /* storage unavailable */
    }
    if (open) load();
    else clearTimeout(pollTimer);
  }

  function setWide(wide) {
    panel.dataset.wide = String(wide);
    const b = $("[data-ai-wide]");
    b.setAttribute("aria-pressed", String(wide));
    b.textContent = wide ? "Narrow" : "Wide";
    try {
      localStorage.setItem(WIDE_KEY, wide ? "1" : "0");
    } catch {
      /* ignore */
    }
  }

  root.querySelectorAll("[data-ai-toggle]").forEach((b) => b.addEventListener("click", () => setOpen(panel.hidden)));
  $("[data-ai-wide]").addEventListener("click", () => setWide(panel.dataset.wide !== "true"));
  $("[data-ai-refresh]").addEventListener("click", load);
  callSel.addEventListener("change", () => {
    selectedId = callSel.value;
    follow.checked = selectedId === callId(calls[calls.length - 1] || {}, calls.length - 1);
    fillAttempts(current(), true);
    showAttempt();
  });
  attemptSel.addEventListener("change", showAttempt);

  for (const which of ["request", "response"]) {
    const box = boxes[which];
    const copy = $("[data-ai-copy]", box);
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(copyText[which]);
        copy.textContent = copyText[which] ? "Copied ✓" : "Nothing to copy";
      } catch {
        copy.textContent = "Copy failed";
      }
      setTimeout(() => (copy.textContent = "Copy JSON"), 1500);
    });
    const toggle = $("[data-ai-collapse]", box);
    toggle.addEventListener("click", () => {
      const collapsed = box.dataset.collapsed !== "true";
      box.dataset.collapsed = String(collapsed);
      $("[data-ai-content]", box).hidden = collapsed;
      toggle.textContent = collapsed ? "Expand" : "Collapse";
      toggle.setAttribute("aria-expanded", String(!collapsed));
    });
  }

  // Loading state: a generate / regenerate form posted from this page runs for a while before the page
  // reloads. Meanwhile, keep the last request/response shown and poll so the new calls appear live.
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (!(form instanceof HTMLFormElement) || !/\/(regenerate-advice|generate)\b/.test(form.action)) return;
    setTimeout(() => {
      if (e.defaultPrevented) return; // e.g. the user cancelled the confirm dialog
      busy = true;
      follow.checked = true;
      if (panel.hidden) setOpen(true);
      updateIndicators();
      setStatus("Request in progress — AI calls appear here as they are sent and answered…", "busy");
      schedule();
    }, 0);
  });

  // Closed by default so it never covers the report's own buttons; it opens by itself when a
  // generation starts, and stays open across reloads once the user opens it.
  let startOpen = false;
  try {
    startOpen = localStorage.getItem(OPEN_KEY) === "1";
    setWide(localStorage.getItem(WIDE_KEY) === "1");
  } catch {
    /* ignore */
  }
  if (startOpen) setOpen(true);
  else {
    $("[data-ai-launcher]").hidden = false;
    load(); // fills the count on the launcher
  }
})();
