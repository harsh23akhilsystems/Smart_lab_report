// "Choose your report printing format": opens from the Download button (data-print-dialog), previews the
// PDF (POST /api/v1/reports/{id}/print-preview) and downloads it (POST …/print-link). Without this script
// the button is a plain link that prints the hospital's default format.
(() => {
  "use strict";
  const NUMBERS = ["topMm", "bottomMm", "sideMm", "logoHeightMm"];
  const SWITCHES = ["showHospitalLogo", "showLabLogo", "showHospitalName", "showLabName", "showAccreditation", "showContact", "showBackCover"];

  function init() {
    const dialog = document.getElementById("print-dialog");
    const opener = document.querySelector("[data-print-dialog]");
    if (!dialog || !opener || typeof dialog.showModal !== "function") return;
    const form = document.getElementById("print-form");
    const err = document.getElementById("print-error");
    const status = document.getElementById("print-status");
    const pages = document.getElementById("print-pages");
    const msgs = document.getElementById("print-msgs").dataset;
    const csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
    const report = dialog.dataset.report;
    let busy = false;

    function kind() { return (form.querySelector('input[name="kind"]:checked') || {}).value || "plain"; }

    function showFor() {
      const k = kind();
      form.querySelectorAll("[data-for]").forEach((el) => {
        el.hidden = !el.dataset.for.split(" ").includes(k);
      });
      // Plain paper keeps its own margins: only the side margin applies there.
      const side = form.querySelector('[name="sideMm"]').closest("label");
      if (k === "plain") {
        const box = form.querySelector('[data-for="letterhead custom"]');
        box.hidden = false;
        box.querySelectorAll("label").forEach((l) => { l.hidden = l !== side; });
      } else {
        form.querySelectorAll('[data-for="letterhead custom"] label').forEach((l) => { l.hidden = false; });
      }
    }

    function body() {
      const k = kind();
      const settings = {};
      for (const n of NUMBERS) {
        const el = form.elements[n];
        if (el && el.value !== "") settings[n] = Number(el.value);
      }
      for (const n of ["headerNote", "footerNote"]) settings[n] = form.elements[n].value.trim();
      if (k === "custom") {
        for (const n of SWITCHES) settings[n] = form.elements[n].checked;
        settings.coverStyle = form.elements.coverStyle.value;
        settings.logoAlign = form.elements.logoAlign.value;
      }
      const save = form.elements.saveAsPreferred;
      return { kind: k, settings, saveAsPreferred: !!(save && save.checked) };
    }

    function setError(msg) { err.textContent = msg || ""; err.classList.toggle("hidden", !msg); }

    async function post(path) {
      const res = await fetch(`/api/v1/reports/${encodeURIComponent(report)}/${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify(body()),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok || !data || data.status !== "success") {
        const details = (data && data.error && data.error.details) || [];
        const named = details.map((d) => d.field.replace(/^settings\./, "")).filter(Boolean);
        named.forEach((n) => form.elements[n] && form.elements[n].setAttribute("aria-invalid", "true"));
        throw new Error((data && data.error && data.error.message) || msgs.error);
      }
      return data.data;
    }

    async function run(label, fn) {
      if (busy) return;
      busy = true;
      setError("");
      form.querySelectorAll("[aria-invalid]").forEach((el) => el.removeAttribute("aria-invalid"));
      status.textContent = label;
      form.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      try { await fn(); } catch (e) { setError(e.message || msgs.error); status.textContent = ""; }
      finally { busy = false; form.querySelectorAll("button").forEach((b) => { b.disabled = false; }); }
    }

    function preview() {
      return run(msgs.previewing, async () => {
        const data = await post("print-preview");
        pages.replaceChildren(...data.pages.map((src, i) => {
          const img = document.createElement("img");
          img.src = src;
          img.alt = `Page ${i + 1}`;
          img.className = "w-full rounded bg-white shadow ring-1 ring-slate-200";
          return img;
        }));
        status.textContent = msgs.pages.replace("{n}", data.pageCount);
      });
    }

    opener.addEventListener("click", (e) => {
      e.preventDefault();
      showFor();
      setError("");
      dialog.showModal();
    });
    form.addEventListener("change", (e) => { if (e.target.name === "kind") showFor(); pages.replaceChildren(); status.textContent = ""; });
    dialog.querySelector("[data-close]").addEventListener("click", () => dialog.close());
    document.getElementById("print-preview-btn").addEventListener("click", preview);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      run(msgs.downloading, async () => {
        const data = await post("print-link");
        window.location.assign(data.url);
        status.textContent = "";
        dialog.close();
      });
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
