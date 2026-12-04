// One-step demo: upload any lab report and/or type values → AI reads data → Smart Lab Report.
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const OK = ["application/pdf", "image/jpeg", "image/png"];
  const STEPS = ["Uploading…", "Reading your report…", "AI is picking out the test values…", "Building your Smart Lab Report…"];

  function init() {
    const form = $("#quick"), input = $("#q-file"), drop = $("#q-drop"), err = $("#q-error"), status = $("#q-status"), go = $("#q-go");
    if (!form) return;
    let file = null;

    function showErr(msg) { err.textContent = msg || ""; err.classList.toggle("hidden", !msg); }
    function setFile(f) {
      showErr("");
      if (!f) return;
      if (!OK.includes(f.type)) { showErr("Please choose a PDF, JPG or PNG file."); return; }
      if (f.size > 15 * 1048576) { showErr("Files must be 15 MB or smaller."); return; }
      file = f;
      $("#q-file-label").textContent = "✓ " + f.name;
      drop.classList.add("border-success", "bg-success/5");
    }
    input.addEventListener("change", (e) => setFile(e.target.files[0]));
    ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("border-royal"); }));
    ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("border-royal"); }));
    drop.addEventListener("drop", (e) => setFile(e.dataTransfer.files[0]));
    document.querySelectorAll("[data-problem]").forEach((b) => b.addEventListener("click", () => {
      b.setAttribute("aria-pressed", String(b.getAttribute("aria-pressed") !== "true"));
    }));

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = $("#q-text").value.trim();
      if (!file && !text) { showErr("Upload a lab report or type at least one value."); return; }
      showErr("");
      const fd = new FormData();
      if (file) fd.append("file", file);
      fd.append("text", text);
      for (const [id, key] of [["q-name", "name"], ["q-age", "age"], ["q-gender", "gender"], ["q-height", "height_cm"], ["q-weight", "weight_kg"], ["q-diet", "diet_preference"]]) {
        const v = document.getElementById(id).value.trim();
        if (v) fd.append(key, v);
      }
      document.querySelectorAll('[data-problem][aria-pressed="true"]').forEach((b) => fd.append("problems", b.dataset.problem));

      go.disabled = true;
      let i = 0;
      status.textContent = STEPS[0];
      const tick = setInterval(() => { i = Math.min(i + 1, STEPS.length - 1); status.textContent = STEPS[i]; }, 1800);
      try {
        const res = await fetch("/api/quick-report", { method: "POST", body: fd, headers: { "X-CSRF-Token": csrf, Accept: "application/json" } });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || "Something went wrong. Please try again.");
        const pt = data.patient || {};
        const who = [pt.name, pt.age, pt.gender && pt.gender !== "unknown" ? pt.gender : null].filter(Boolean).join(", ");
        status.textContent = `Found ${data.found} test values${data.by_ai ? ` (${data.by_ai} read by AI)` : ""}${who ? ` · Patient: ${who}` : ""}. Opening your report…`;
        window.location.assign(data.url);
      } catch (ex) {
        showErr(ex.message);
        status.textContent = "";
        go.disabled = false;
      } finally {
        clearInterval(tick);
      }
    });
  }
  document.addEventListener("DOMContentLoaded", init);
})();
