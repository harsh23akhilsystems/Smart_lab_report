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

  const state = { reportId: null, step: 1, queue: [], files: [], rows: [], catalog: [] };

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

  async function api(method, url, body) {
    const opts = { method, headers: { "X-CSRF-Token": csrf, Accept: "application/json" } };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(url, opts);
    let data = null;
    try { data = await res.json(); } catch (_) { /* empty */ }
    if (!res.ok) throw { status: res.status, detail: (data && data.detail) || res.statusText, errors: (data && data.errors) || [] };
    return data;
  }

  // ───────── UI helpers ─────────
  function showError(err) {
    const box = $("#wizard-error");
    box.replaceChildren();
    if (!err) { box.classList.add("hidden"); return; }
    box.append(h("p", { class: "font-semibold", text: typeof err === "string" ? err : err.detail || "Something went wrong." }));
    if (err.errors && err.errors.length) {
      box.append(h("ul", { class: "ml-4 mt-1 list-disc" }, err.errors.map((e) => h("li", { text: `${e.field ? e.field.replace(/_/g, " ") + ": " : ""}${e.message}` }))));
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
      height_cm: num("height_cm"), weight_kg: num("weight_kg"), waist_cm: num("waist_cm"),
      phone: $("#phone").value.trim(), email: $("#email").value.trim(),
      diet_preference: $("#diet_preference").value, region: $("#region").value.trim(),
      allergies: $("#allergies").value.split(",").map((s) => s.trim()).filter(Boolean),
      is_pregnant: $("#is_pregnant").checked, consent: $("#consent").checked,
      language: $("#language").value, package_name: $("#package_name").value.trim(),
      problems: $$("#problem-chips [aria-pressed=true]").map((b) => b.dataset.problem),
      problems_other: $("#problems_other").value.trim(),
      current_medicines: $("#current_medicines").value.trim(),
      activity: (f.ownerDocument.querySelector('input[name="activity"]:checked') || {}).value || "sedentary",
    };
  }

  function fillDetails(d) {
    for (const k of ["name", "age", "gender", "height_cm", "weight_kg", "waist_cm", "phone", "email", "diet_preference", "region", "language", "package_name", "problems_other", "current_medicines"]) {
      const el = $("#" + k);
      if (el && d[k] !== null && d[k] !== undefined) el.value = d[k];
    }
    $("#allergies").value = (d.allergies || []).join(", ");
    $("#is_pregnant").checked = !!d.is_pregnant;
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
        errs.push({ field: "", message: el.id === "consent" ? "Please give consent to continue." : `${label.replace("*", "").trim()} is required or invalid.` });
      }
    }
    for (const el of $$("input[type=number]:not([required]), input[type=email], input[type=tel]", f)) {
      if (el.value && !el.checkValidity()) { el.classList.add("ring-2", "ring-alert"); errs.push({ field: "", message: `Check ${el.name.replace(/_/g, " ")}.` }); }
    }
    if (errs.length) { showError({ detail: "Please complete the highlighted fields.", errors: errs }); return false; }
    return true;
  }

  async function saveDetails() {
    const body = details();
    if (state.reportId) await api("PUT", `/api/reports/${state.reportId}`, body);
    else {
      const res = await api("POST", "/api/reports", body);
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
      state.queue.push({ file, is_current: state.queue.length === 0 && state.files.length === 0, sample_date: "", progress: 0, error: null });
    }
    if (state.queue.length && !state.queue.some((q) => q.is_current) && !state.files.some((f) => f.is_current)) state.queue[0].is_current = true;
    renderFiles();
  }

  function renderFiles() {
    const ul = $("#file-list");
    ul.replaceChildren();
    for (const f of state.files) {
      ul.append(h("li", { class: "flex flex-wrap items-center gap-3 rounded-xl bg-white p-3 ring-1 ring-slate-200" },
        h("span", { class: "pill-NORMAL", text: "✓ Uploaded" }),
        h("span", { class: "flex-1 font-medium text-navy", text: f.name }),
        h("span", { class: "text-xs text-slate-500", text: `${fmtSize(f.size)} · ${f.is_current ? "Current report" : "Previous report"}${f.sample_date ? " · " + f.sample_date : ""}${f.extraction_method ? " · read" : ""}` }),
        h("button", { type: "button", class: "text-sm text-red-700 hover:underline", text: "Remove", onclick: () => removeUploaded(f.id) })));
    }
    state.queue.forEach((q, i) => {
      const li = h("li", { class: "rounded-xl bg-white p-3 ring-1 ring-slate-200" });
      const row = h("div", { class: "flex flex-wrap items-center gap-3" },
        h("span", { class: "flex-1 font-medium text-navy", text: q.file.name }),
        h("span", { class: "text-xs text-slate-500", text: fmtSize(q.file.size) }));
      const sel = h("select", { class: "input !w-auto", "aria-label": "Current or previous report", onchange: (e) => { q.is_current = e.target.value === "1"; } },
        h("option", { value: "1", text: "Current report" }), h("option", { value: "0", text: "Previous report" }));
      sel.value = q.is_current ? "1" : "0";
      const date = h("input", { type: "date", class: "input !w-auto", "aria-label": "Sample date", value: q.sample_date, onchange: (e) => { q.sample_date = e.target.value; } });
      row.append(sel, date, h("button", { type: "button", class: "text-sm text-red-700 hover:underline", text: "Remove", onclick: () => { state.queue.splice(i, 1); renderFiles(); } }));
      li.append(row);
      const bar = h("div", { class: "mt-2 h-2 overflow-hidden rounded bg-slate-100" }, h("div", { class: "h-2 bg-royal transition-all", style: `width:${q.progress}%` }));
      li.append(bar);
      if (q.error) li.append(h("p", { class: "mt-1 text-sm text-red-700", text: q.error }));
      ul.append(li);
    });
    if (!state.files.length && !state.queue.length) ul.append(h("li", { class: "text-sm text-slate-500", text: "No files chosen yet." }));
  }

  function uploadOne(q) {
    return new Promise((resolve, reject) => {
      const fd = new FormData();
      fd.append("file", q.file);
      fd.append("is_current", q.is_current ? "true" : "false");
      if (q.sample_date) fd.append("sample_date", q.sample_date);
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/reports/${state.reportId}/files`);
      xhr.setRequestHeader("X-CSRF-Token", csrf);
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) { q.progress = Math.round((e.loaded / e.total) * 100); renderFiles(); } };
      xhr.onload = () => {
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch (_) { /* empty */ }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject({ detail: data.detail || `Upload failed (${xhr.status})` });
      };
      xhr.onerror = () => reject({ detail: "Network error while uploading." });
      xhr.send(fd);
    });
  }

  async function removeUploaded(id) {
    try {
      await api("DELETE", `/api/reports/${state.reportId}/files/${id}`);
      state.files = state.files.filter((f) => f.id !== id);
      state.rows = state.rows.filter((r) => r.file_id !== id);
      renderFiles();
    } catch (e) { showError(e); }
  }

  async function uploadAndExtract() {
    if (!state.queue.length && !state.files.length) { showError("Please choose at least one lab report."); return false; }
    if (![...state.queue, ...state.files].some((f) => f.is_current)) { showError("Mark one file as the current report."); return false; }
    const missingDate = state.queue.find((q) => !q.is_current && !q.sample_date);
    if (missingDate) { showError(`${missingDate.file.name}: add the sample date for previous reports so trends are in the right order.`); return false; }
    for (const q of [...state.queue]) {
      busy(true, `Uploading ${q.file.name}…`);
      try {
        const f = await uploadOne(q);
        state.files.push(f);
        state.queue.splice(state.queue.indexOf(q), 1);
      } catch (e) { q.error = e.detail; renderFiles(); busy(false); showError(e); return false; }
      renderFiles();
    }
    busy(true, "Reading values from your report… (scanned pages can take up to a minute)");
    try {
      const res = await api("POST", `/api/reports/${state.reportId}/extract`);
      state.rows = res.rows;
      state.files = res.files;
      const box = $("#extract-messages");
      box.replaceChildren(...(res.messages || []).map((m) => h("p", { class: "notice", text: m })));
      renderFiles();
      renderRows();
      return true;
    } catch (e) { showError(e); return false; } finally { busy(false); }
  }

  // ───────── Step 4: review table ─────────
  function catalogSelect(row) {
    const sel = h("select", { class: "input !py-1 min-w-48", "aria-label": "Matched test", onchange: (e) => { row.analyte_code = e.target.value || null; row.warnings = (row.warnings || []).filter((w) => w !== "unrecognised"); renderRows(); } },
      h("option", { value: "", text: "— Not recognised —" }));
    let group = null, og = null;
    for (const a of state.catalog) {
      if (a.group !== group) { group = a.group; og = h("optgroup", { label: group.replace(/_/g, " ").toUpperCase() }); sel.append(og); }
      og.append(h("option", { value: a.code, text: `${a.name}${a.unit ? " (" + a.unit + ")" : ""}` }));
    }
    sel.value = row.analyte_code || "";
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
      const warns = (row.warnings || []).filter((w) => WARN_TEXT[w]).concat(row.low_confidence ? ["low_confidence"] : []);
      const nameCell = h("td", {},
        h("input", { class: "input !py-1 min-w-40", "aria-label": "Test name", value: row.raw_name, onchange: (e) => { row.raw_name = e.target.value; } }),
        h("div", { class: "mt-1 flex flex-wrap gap-1" }, [...new Set(warns)].map((w) => h("span", { class: "pill-BORDERLINE", text: WARN_TEXT[w] }))));
      const valInput = h("input", { class: "input !py-1 w-24", "aria-label": "Value", value: row.value ?? row.value_text ?? "",
        onchange: (e) => {
          const v = e.target.value.trim();
          const n = Number(v);
          if (v !== "" && !Number.isNaN(n) && /^-?\d+(\.\d+)?$/.test(v)) { row.value = n; row.value_text = null; }
          else { row.value = null; row.value_text = v || null; const m = v.match(/^[<>]=?\s*(\d+(\.\d+)?)$/); if (m) row.value_text = v; }
        } });
      const unit = h("input", { class: "input !py-1 w-28", "aria-label": "Unit", value: row.unit ?? "", onchange: (e) => { row.unit = e.target.value.trim() || null; } });
      const date = h("input", { type: "date", class: "input !py-1", "aria-label": "Sample date", value: row.sample_date || "", onchange: (e) => { row.sample_date = e.target.value || null; } });
      const cur = h("select", { class: "input !py-1", "aria-label": "Current or previous", onchange: (e) => { row.is_current = e.target.value === "1"; } },
        h("option", { value: "1", text: "Current" }), h("option", { value: "0", text: "Previous" }));
      cur.value = row.is_current ? "1" : "0";
      const del = h("button", { type: "button", class: "text-sm text-red-700 hover:underline", "aria-label": `Remove ${row.raw_name}`, text: "✕",
        onclick: () => { state.rows.splice(i, 1); renderRows(); } });
      tb.append(h("tr", { class: row.analyte_code ? "" : "bg-amber/5" }, nameCell, h("td", {}, catalogSelect(row)), h("td", {}, valInput), h("td", {}, unit),
        h("td", {}, numInput(row, "ref_low", "Range low")), h("td", {}, numInput(row, "ref_high", "Range high")), h("td", {}, date), h("td", {}, cur), h("td", {}, del)));
    });
  }

  async function generate() {
    const usable = state.rows.filter((r) => r.analyte_code && (r.value !== null || r.value_text));
    if (!usable.some((r) => r.is_current)) { showError("Add at least one current test value with a matched test."); return; }
    const unmatched = state.rows.filter((r) => !r.analyte_code).length;
    if (unmatched && !window.confirm(`${unmatched} row(s) have no matched test and will not be used. Continue?`)) return;
    busy(true, "Saving your values…");
    try {
      const rows = state.rows.filter((r) => r.value !== null || r.value_text).map((r) => ({
        id: r.id || null, file_id: r.file_id || null, analyte_code: r.analyte_code || null, raw_name: r.raw_name || "Unnamed test",
        value: r.value, value_text: r.value === null ? r.value_text : null, unit: r.unit || null, ref_low: r.ref_low, ref_high: r.ref_high,
        sample_date: r.sample_date || null, is_current: !!r.is_current, source: r.source || "manual",
      }));
      await api("PUT", `/api/reports/${state.reportId}/results`, { rows });
      busy(true, "Building your Smart Report…");
      const res = await api("POST", `/api/reports/${state.reportId}/generate`);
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
      const current = state.files.find((f) => f.is_current);
      state.rows.push({ raw_name: "", analyte_code: null, value: null, value_text: null, unit: null, ref_low: null, ref_high: null,
        sample_date: current ? current.sample_date : null, is_current: true, source: "manual", warnings: [] });
      renderRows();
    });

    try { state.catalog = await api("GET", "/api/catalog"); } catch (_) { state.catalog = []; }
    const resume = $("#wizard").dataset.resume;
    if (resume) {
      try {
        const r = await api("GET", `/api/reports/${resume}`);
        state.reportId = r.id; state.files = r.files; state.rows = r.rows;
        fillDetails(r.details);
        renderFiles(); renderRows();
        showStep(r.rows.length ? 4 : r.files.length ? 3 : 1);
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
