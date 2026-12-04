// Doctor review page: add / remove prescription rows.
(() => {
  "use strict";
  function init() {
    const body = document.getElementById("rx-rows");
    const add = document.getElementById("rx-add");
    if (!body || !add) return;
    add.addEventListener("click", () => {
      const tpl = body.querySelector("tr");
      const row = tpl.cloneNode(true);
      row.querySelectorAll("input, select").forEach((el) => { el.value = el.tagName === "SELECT" ? el.options[0].value : ""; });
      body.append(row);
      row.querySelector("input").focus();
    });
    body.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-rx-remove]");
      if (!btn) return;
      const rows = body.querySelectorAll("tr");
      if (rows.length === 1) rows[0].querySelectorAll("input").forEach((el) => { el.value = ""; });
      else btn.closest("tr").remove();
    });
  }
  document.addEventListener("DOMContentLoaded", init);
})();
