---
name: report-section
description: Use when adding, changing or restyling any of the 17 fixed Smart Report sections (Jinja templates in app/templates/report/sections/, SECTIONS in app/services/report/sections.py). Keeps the section order, the web/print parity and the data-source rules intact.
---

# Modify a fixed report section safely

Spec: `docs/specs/report-template.md`. Design: `docs/DESIGN_SYSTEM.md`. Rules: `CLAUDE.md` Rule 1, 2, 4.

## Ground rules

- There are **exactly 17 sections, in a fixed order**. You may change what is inside a section. Adding,
  removing or reordering sections is a product decision: get explicit approval, then update `SECTIONS`,
  the spec table, `i18n/*.json` and `tests/unit/test_sections_and_static.py` in the same change.
- **Numbers come only from `rules_snapshot`** (or the prescription for section 14). Never display a number taken from AI text.
- **AI text** goes only in the slots the spec lists for the section, with Jinja autoescape. **Never `|safe`.**
- Sections never disappear. When there's no data, use `{% include "partials/empty_state.html" %}`.
- The web view and print use the **same partial**. Use the `print` context flag only for interaction (popovers, buttons) and pagination, never for content.

## Steps

1. Read the section's row in `report-template.md` and its partial `app/templates/report/sections/NN_key.html`.
2. If you need new data, add it to the **rules engine output** (deterministic) or the **context builder**
   `app/services/report/context.py::build_patient_context` (allow-list based). Never add doctor-only keys to the patient context.
3. Edit the partial using the design-system macros (`partials/macros.html`): `card`, `status_pill`, `trend`, `chip`, `empty_state`.
   Use token classes only (no raw hex).
4. Add new static strings to `app/i18n/en.json` **and** `hi.json`. If you can't provide Hindi, use the English string and add the key to `docs/i18n-todo.md`.
5. Charts: add a pure function in `app/services/report/svg_charts.py` that returns an SVG string, with a unit test on the output. No JS chart libraries.
6. Print check: `make dev`, open `/report/<id>/print`, then run `/test-report` to produce the PDF. Check page breaks (`.avoid-break`), the header and footer, and that the table of contents page numbers still match.
7. Update the spec row if the content changed.

## Checklist

- [ ] Section count and order unchanged (`tests/unit/test_sections_and_static.py` passes)
- [ ] Every number traces back to `rules_snapshot` / prescription
- [ ] AI text only in documented slots, no `|safe`, per-slot fallback present
- [ ] Empty state renders (test with a report that has no abnormal values)
- [ ] Status shown with colour + icon + text
- [ ] No doctor-only data reachable from the patient template
- [ ] Hindi keys added (or tracked in `docs/i18n-todo.md`)
- [ ] Web and PDF look identical; no awkward breaks; TOC numbers correct
- [ ] Ran the `medical-safety-review` checklist if patient-facing wording changed
- [ ] `make lint typecheck test` passes
