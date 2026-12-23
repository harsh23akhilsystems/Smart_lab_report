// Augastam wizard — plain JS (CSP: script-src 'self', no eval). All user data is rendered via
// textContent / value, never innerHTML.
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
  const csrf = $('meta[name="csrf-token"]').content;
  const MAX_MB = 15;
  const OK_TYPES = ["application/pdf", "image/jpeg", "image/png"];
  const WARN_TEXT = {
    low_confidence: "Check (unclear scan)",
    unit_unknown: "Check unit",
    implausible_value: "Check value",
    unrecognised: "Choose test",
    ai_structured: "Read by AI — check",
    duplicate_in_file: "Duplicate",
    censored_value: "Below/above limit",
  };

  // queue: files picked but not read yet. uploaded: files already read in this visit (names only; the file itself is never kept).
const state = { reportId: null, step: 1, queue: [], uploaded: [], rows: [], catalog: [] };

  function h(tag, attrs = {}, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (k === "value") el.value = v;
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat()) if (c != null) el.append(c instanceof Node ? c : document.createTextNode(c));
    return el;
  }

  const camel = (k) => k.replace(/_(\w)/g, (_, c) => c.toUpperCase());

  // Every answer is { status, data } or { status, error: { code, message, details: [{ field, issue }] } }.
  function apiError(body) {
    const e = (body && body.error) || {};
    return { detail: e.message || "Something went wrong. Please try again.", errors: e.details || [] };
  }

  async function api(method, url, body) {
    const opts = { method, headers: { "X-CSRF-Token": csrf, Accept: "application/json" } };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(url, opts);
    let data = null;
    try { data = await res.json(); } catch (_) { /* empty */ }
    if (!res.ok || !data || data.status !== "success") throw apiError(data);
    return data.data;
  }

  // ───────── UI helpers ─────────
  function showError(err) {
    const box = $("#wizard-error");
    box.replaceChildren();
    if (!err) { box.classList.add("hidden"); return; }
    box.append(h("p", { class: "font-semibold", text: typeof err === "string" ? err : err.detail || "Something went wrong." }));
    if (err.errors && err.errors.length) {
      box.append(h("ul", { class: "ml-4 mt-1 list-disc" }, err.errors.map((e) => h("li", { text: `${e.field ? e.field.replace(/([A-Z])/g, " $1").toLowerCase() + ": " : ""}${e.issue}` }))));
    }
    box.classList.remove("hidden");
    box.scrollIntoView({ behavior: "smooth", block: "center" });
  }
  const status = (t) => { $("#wizard-status").textContent = t || ""; };
  function busy(on, label) {
    $("#btn-next").disabled = on; $("#btn-back").disabled = on;
    status(on ? label || "Working…" : "");
  }

  function showStep(n) {
    state.step = n;
    $$("[data-step]").forEach((s) => s.classList.toggle("hidden", Number(s.dataset.step) !== n));
    $$("[data-stepper]").forEach((li) => {
      const k = Number(li.dataset.stepper);
      li.className = "border-b-2 px-2 py-3 " + (k === n ? "border-royal text-royal" : k < n ? "border-success text-green-800" : "border-transparent text-slate-400");
    });
    $("#btn-back").classList.toggle("invisible", n === 1);
    $("#btn-next").textContent = n === 3 ? "Upload & read values →" : n === 4 ? "Generate Smart Report ✓" : "Continue →";
    showError(null);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ───────── Step 1 & 2 ─────────
  function toggleGenderFields() {
    const female = $("#gender").value === "female";
    $("#pregnancy-wrap").classList.toggle("hidden", !female);
    if (!female) $("#is_pregnant").checked = false;
    $("#pregnancy-notice").classList.toggle("hidden", !$("#is_pregnant").checked);
  }

  function details() {
    const f = $("#f-details");
    const num = (id) => { const v = $("#" + id).value.trim(); return v === "" ? null : Number(v); };
    return {
      name: $("#name").value.trim(), age: num("age"), gender: $("#gender").value,
      heightCm: num("height_cm"), weightKg: num("weight_kg"), waistCm: num("waist_cm"),
      phone: $("#phone").value.trim(), email: $("#email").value.trim(),
      dietPreference: $("#diet_preference").value, region: $("#region").value.trim(),
      allergies: $("#allergies").value.split(",").map((s) => s.trim()).filter(Boolean),
      isPregnant: $("#is_pregnant").checked, consent: $("#consent").checked,
      language: $("#language").value, packageName: $("#package_name").value.trim(),
      problems: $$("#problem-chips [aria-pressed=true]").map((b) => b.dataset.problem),
      problemsOther: $("#problems_other").value.trim(),
      currentMedicines: $("#current_medicines").value.trim(),
      activity: (f.ownerDocument.querySelector('input[name="activity"]:checked') || {}).value || "sedentary",
      hospitalId: $("#hospital_id") ? $("#hospital_id").value || null : null,
    };
  }

  function fillDetails(d) {
    if (d.hospitalId && $("#hospital_id")) $("#hospital_id").value = d.hospitalId;
    for (const k of ["name", "age", "gender", "height_cm", "weight_kg", "waist_cm", "phone", "email", "diet_preference", "region", "language", "package_name", "problems_other", "current_medicines"]) {
      const el = $("#" + k);
      const v = d[camel(k)]; // the form ids are snake_case, the API is camelCase
      if (el && v !== null && v !== undefined) el.value = v;
    }
    $("#allergies").value = (d.allergies || []).join(", ");
    $("#is_pregnant").checked = !!d.isPregnant;
    $("#consent").checked = !!d.consent;
    $$("#problem-chips [data-problem]").forEach((b) => b.setAttribute("aria-pressed", String((d.problems || []).includes(b.dataset.problem))));
    const act = $(`input[name="activity"][value="${CSS.escape(d.activity || "sedentary")}"]`);
    if (act) act.checked = true;
    $("#other-wrap").classList.toggle("hidden", !(d.problems || []).includes("other"));
    toggleGenderFields();
  }

  function validateStep1() {
    const errs = [];
    const f = $("#f-details");
    $$("input, select", f).forEach((el) => el.classList.remove("ring-2", "ring-alert"));
    for (const el of $$("[required]", f)) {
      const bad = el.type === "checkbox" ? !el.checked : !el.value.trim() || !el.checkValidity();
      if (bad) {
        el.classList.add("ring-2", "ring-alert");
        const label = (f.querySelector(`label[for="${el.id}"]`) || {}).textContent || el.name;
        errs.push({ field: "", issue: el.id === "consent" ? "Please give consent to continue." : `${label.replace("*", "").trim()} is required or invalid.` });
      }
    }
    for (const el of $$("input[type=number]:not([required]), input[type=email], input[type=tel]", f)) {
      if (el.value && !el.checkValidity()) { el.classList.add("ring-2", "ring-alert"); errs.push({ field: "", issue: `Check ${el.name.replace(/_/g, " ")}.` }); }
    }
    if (errs.length) { showError({ detail: "Please complete the highlighted fields.", errors: errs }); return false; }
    return true;
  }

  async function saveDetails() {
    const body = details();
    if (state.reportId) await api("PUT", `/api/v1/reports/${state.reportId}`, body);
    else {
      const res = await api("POST", "/api/v1/reports", body);
      state.reportId = res.id;
      history.replaceState(null, "", `/?report=${res.id}`);
    }
  }

  // ───────── Step 3: files ─────────
  function fmtSize(b) { return b > 1048576 ? (b / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB"; }

  function addFiles(list) {
    showError(null);
    for (const file of list) {
      if (!OK_TYPES.includes(file.type)) { showError(`${file.name}: please choose a PDF, JPG or PNG file.`); continue; }
      if (file.size > MAX_MB * 1048576) { showError(`${file.name}: files must be ${MAX_MB} MB or smaller.`); continue; }
      state.queue.push({ file, isCurrent: state.queue.length === 0 && state.uploaded.length === 0, sampleDate: "", progress: 0, error: null });
    }
    if (state.queue.length && !state.queue.some((q) => q.isCurrent) && !state.uploaded.some((f) => f.isCurrent)) state.queue[0].isCurrent = true;
    renderFiles();
  }

  function renderFiles() {
    const ul = $("#file-list");
    ul.replaceChildren();
    for (const f of state.uploaded) {
      ul.append(h("li", { class: "flex flex-wrap items-center gap-3 rounded-xl bg-white p-3 ring-1 ring-slate-200" },
        h("span", { class: "pill-NORMAL", text: "✓ Read" }),
        h("span", { class: "flex-1 font-medium text-navy", text: f.name }),
        h("span", { class: "text-xs text-slate-500", text: `${f.isCurrent ? "Current report" : "Previous report"}${f.sampleDate ? " · " + f.sampleDate : ""} · ${f.found} value(s) found` })));
    }
    state.queue.forEach((q, i) => {
      const li = h("li", { class: "rounded-xl bg-white p-3 ring-1 ring-slate-200" });
      const row = h("div", { class: "flex flex-wrap items-center gap-3" },
        h("span", { class: "flex-1 font-medium text-navy", text: q.file.name }),
        h("span", { class: "text-xs text-slate-500", text: fmtSize(q.file.size) }));
      const sel = h("select", { class: "input !w-auto", "aria-label": "Current or previous report", onchange: (e) => { q.isCurrent = e.target.value === "1"; } },
        h("option", { value: "1", text: "Current report" }), h("option", { value: "0", text: "Previous report" }));
      sel.value = q.isCurrent ? "1" : "0";
      const date = h("input", { type: "date", class: "input !w-auto", "aria-label": "Sample date", value: q.sampleDate, onchange: (e) => { q.sampleDate = e.target.value; } });
      row.append(sel, date, h("button", { type: "button", class: "text-sm text-red-700 hover:underline", text: "Remove", onclick: () => { state.queue.splice(i, 1); renderFiles(); } }));
      li.append(row);
      const bar = h("div", { class: "mt-2 h-2 overflow-hidden rounded bg-slate-100" }, h("div", { class: "h-2 bg-royal transition-all", style: `width:${q.progress}%` }));
      li.append(bar);
      if (q.error) li.append(h("p", { class: "mt-1 text-sm text-red-700", text: q.error }));
      ul.append(li);
    });
    if (!state.uploaded.length && !state.queue.length) ul.append(h("li", { class: "text-sm text-slate-500", text: "No files chosen yet." }));
  }

  // Sends one file; the server reads it in memory and answers with the values it found (the file is not kept).
  function uploadOne(q) {
    return new Promise((resolve, reject) => {
      const fd = new FormData();
      fd.append("file", q.file);
      fd.append("isCurrent", q.isCurrent ? "true" : "false");
      if (q.sampleDate) fd.append("sampleDate", q.sampleDate);
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/v1/reports/${state.reportId}/upload`);
      xhr.setRequestHeader("X-CSRF-Token", csrf);
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) { q.progress = Math.round((e.loaded / e.total) * 100); renderFiles(); } };
      xhr.onload = () => {
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch (_) { /* empty */ }
        if (xhr.status >= 200 && xhr.status < 300 && data.status === "success") resolve(data.data);
        else reject(apiError(data));
      };
      xhr.onerror = () => reject({ detail: "Network error while uploading." });
      xhr.send(fd);
    });
  }

  async function uploadAndExtract() {
    if (!state.queue.length) {
      if (state.rows.length) return true;
      showError("Please choose at least one lab report."); return false;
    }
    if (![...state.queue, ...state.uploaded].some((f) => f.isCurrent)) { showError("Mark one file as the current report."); return false; }
    const missingDate = state.queue.find((q) => !q.isCurrent && !q.sampleDate);
    if (missingDate) { showError(`${missingDate.file.name}: add the sample date for previous reports so trends are in the right order.`); return false; }
    const box = $("#extract-messages");
    try {
      for (const q of [...state.queue]) {
        busy(true, `Reading ${q.file.name}… (scanned pages can take up to a minute)`);
        try {
          const res = await uploadOne(q);
          state.rows = res.rows;
          state.uploaded.push({ name: res.name, found: res.found, isCurrent: q.isCurrent, sampleDate: q.sampleDate || null });
          state.queue.splice(state.queue.indexOf(q), 1);
          box.append(...(res.messages || []).map((m) => h("p", { class: "notice", text: m })));
        } catch (e) { q.error = e.detail; renderFiles(); showError(e); return false; }
        renderFiles();
      }
      renderRows();
      return true;
    } finally { busy(false); }
  }

  // ───────── Step 4: review table ─────────
  function catalogSelect(row) {
    const sel = h("select", { class: "input !py-1 min-w-48", "aria-label": "Matched test", onchange: (e) => { row.analyteCode = e.target.value || null; row.warnings = (row.warnings || []).filter((w) => w !== "unrecognised"); renderRows(); } },
      h("option", { value: "", text: "— Not recognised —" }));
    let group = null, og = null;
    for (const a of state.catalog) {
      if (a.group !== group) { group = a.group; og = h("optgroup", { label: group.replace(/_/g, " ").toUpperCase() }); sel.append(og); }
      og.append(h("option", { value: a.code, text: `${a.name}${a.unit ? " (" + a.unit + ")" : ""}` }));
    }
    sel.value = row.analyteCode || "";
    return sel;
  }

  function numInput(row, key, label) {
    return h("input", { class: "input !py-1 w-24", inputmode: "decimal", "aria-label": label, value: row[key] ?? "",
      onchange: (e) => { const v = e.target.value.trim(); row[key] = v === "" ? null : Number(v); } });
  }

  function renderRows() {
    const tb = $("#rows-body");
    tb.replaceChildren();
    if (!state.rows.length) {
      tb.append(h("tr", {}, h("td", { colspan: "9", class: "py-6 text-center text-slate-500", text: "No values found yet. Add them with “+ Add a value”." })));
      return;
    }
    state.rows.forEach((row, i) => {
      const warns = (row.warnings || []).filter((w) => WARN_TEXT[w]).concat(row.lowConfidence ? ["low_confidence"] : []);
      const nameCell = h("td", {},
        h("input", { class: "input !py-1 min-w-40", "aria-label": "Test name", value: row.rawName, onchange: (e) => { row.rawName = e.target.value; } }),
        h("div", { class: "mt-1 flex flex-wrap gap-1" }, [...new Set(warns)].map((w) => h("span", { class: "pill-BORDERLINE", text: WARN_TEXT[w] }))));
      const valInput = h("input", { class: "input !py-1 w-24", "aria-label": "Value", value: row.value ?? row.valueText ?? "",
        onchange: (e) => {
          const v = e.target.value.trim();
          const n = Number(v);
          if (v !== "" && !Number.isNaN(n) && /^-?\d+(\.\d+)?$/.test(v)) { row.value = n; row.valueText = null; }
          else { row.value = null; row.valueText = v || null; const m = v.match(/^[<>]=?\s*(\d+(\.\d+)?)$/); if (m) row.valueText = v; }
        } });
      const unit = h("input", { class: "input !py-1 w-28", "aria-label": "Unit", value: row.unit ?? "", onchange: (e) => { row.unit = e.target.value.trim() || null; } });
      const date = h("input", { type: "date", class: "input !py-1", "aria-label": "Sample date", value: row.sampleDate || "", onchange: (e) => { row.sampleDate = e.target.value || null; } });
      const cur = h("select", { class: "input !py-1", "aria-label": "Current or previous", onchange: (e) => { row.isCurrent = e.target.value === "1"; } },
        h("option", { value: "1", text: "Current" }), h("option", { value: "0", text: "Previous" }));
      cur.value = row.isCurrent ? "1" : "0";
      const del = h("button", { type: "button", class: "text-sm text-red-700 hover:underline", "aria-label": `Remove ${row.rawName}`, text: "✕",
        onclick: () => { state.rows.splice(i, 1); renderRows(); } });
      tb.append(h("tr", { class: row.analyteCode ? "" : "bg-amber/5" }, nameCell, h("td", {}, catalogSelect(row)), h("td", {}, valInput), h("td", {}, unit),
        h("td", {}, numInput(row, "refLow", "Range low")), h("td", {}, numInput(row, "refHigh", "Range high")), h("td", {}, date), h("td", {}, cur), h("td", {}, del)));
    });
  }

  async function generate() {
    const usable = state.rows.filter((r) => r.analyteCode && (r.value !== null || r.valueText));
    if (!usable.some((r) => r.isCurrent)) { showError("Add at least one current test value with a matched test."); return; }
    const unmatched = state.rows.filter((r) => !r.analyteCode).length;
    if (unmatched && !window.confirm(`${unmatched} row(s) have no matched test and will not be used. Continue?`)) return;
    busy(true, "Saving your values…");
    try {
      const rows = state.rows.filter((r) => r.value !== null || r.valueText).map((r) => ({
        id: r.id || null, analyteCode: r.analyteCode || null, rawName: r.rawName || "Unnamed test",
        value: r.value, valueText: r.value === null ? r.valueText : null, unit: r.unit || null, refLow: r.refLow, refHigh: r.refHigh,
        sampleDate: r.sampleDate || null, isCurrent: !!r.isCurrent, source: r.source || "manual",
      }));
      await api("PUT", `/api/v1/reports/${state.reportId}/results`, { rows });
      busy(true, "Building your Smart Report…");
      const res = await api("POST", `/api/v1/reports/${state.reportId}/generate`);
      window.location.assign(res.url);
    } catch (e) { showError(e); busy(false); }
  }

  // ───────── navigation ─────────
  async function next() {
    showError(null);
    try {
      if (state.step === 1) { if (validateStep1()) showStep(2); return; }
      if (state.step === 2) {
        busy(true, "Saving…");
        try { await saveDetails(); } finally { busy(false); }
        renderFiles();
        showStep(state.rows.length ? 4 : 3);
        if (state.rows.length) renderRows();
        return;
      }
      if (state.step === 3) { if (await uploadAndExtract()) showStep(4); return; }
      if (state.step === 4) await generate();
    } catch (e) { showError(e); }
  }

  function back() { if (state.step > 1) showStep(state.step - 1); }

  async function init() {
    $("#btn-next").addEventListener("click", next);
    $("#btn-back").addEventListener("click", back);
    $("#gender").addEventListener("change", toggleGenderFields);
    $("#is_pregnant").addEventListener("change", toggleGenderFields);
    $$("#problem-chips [data-problem]").forEach((b) => b.addEventListener("click", () => {
      b.setAttribute("aria-pressed", String(b.getAttribute("aria-pressed") !== "true"));
      if (b.dataset.problem === "other") $("#other-wrap").classList.toggle("hidden", b.getAttribute("aria-pressed") !== "true");
    }));
    const dz = $("#dropzone");
    ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("border-royal", "bg-royal/5"); }));
    ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("border-royal", "bg-royal/5"); }));
    dz.addEventListener("drop", (e) => addFiles(e.dataTransfer.files));
    $("#file-input").addEventListener("change", (e) => { addFiles(e.target.files); e.target.value = ""; });
    $("#add-row").addEventListener("click", () => {
      const current = state.uploaded.find((f) => f.isCurrent);
      state.rows.push({ rawName: "", analyteCode: null, value: null, valueText: null, unit: null, refLow: null, refHigh: null,
        sampleDate: current ? current.sampleDate : null, isCurrent: true, source: "manual", warnings: [] });
      renderRows();
    });

    try { state.catalog = (await api("GET", "/api/v1/catalog")).analytes; } catch (_) { state.catalog = []; }
    const resume = $("#wizard").dataset.resume;
    if (resume) {
      try {
        const r = await api("GET", `/api/v1/reports/${resume}`);
        state.reportId = r.id; state.uploaded = []; state.rows = r.rows;
        fillDetails(r.details);
        renderFiles(); renderRows();
        showStep(r.rows.length ? 4 : 3);
        return;
      } catch (e) { showError(e); }
    }
    const demo = document.getElementById("demo-patient");
    if (demo) fillDetails(JSON.parse(demo.textContent));
    toggleGenderFields();
    renderFiles();
    showStep(1);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
