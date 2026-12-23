---
name: report-design-lock
description: MANDATORY for any request that touches the Smart Lab Report, uploads, AI reading, data, templates, CSS, charts, body map or PDF. The owner has approved the current report FORMAT and DESIGN and does not want it changed each time. Use this skill to keep the look identical, feed new data into the existing layout, and only change design when the owner explicitly asks.
---

# Report design lock

The owner approved the current **Smart Lab Intelligence** report. Its format and design are **frozen**.
New reports, new data, new AI models and new features must flow **into the existing design**. They must
never change how the report looks.

Guard: `scripts/design_lock.py` fingerprints every design file (list below). `make test` runs
`tests/unit/test_design_lock.py`, which **fails** if any locked file changes. Only the owner can approve a
design change, and approving it means running `make design-lock-update`.

## What is locked (do not edit without explicit approval)

| Locked | Defines |
|---|---|
| `src/app/static/css/input.css` | Colours, glass cards, fonts, spacing, animations, print/PDF rules |
| `src/app/templates/report/**` | All 17 section templates, web + PDF wrappers, cover, contents, header/footer |
| `src/app/templates/partials/macros.html`, `logo.html` | Status pills, trend arrows, empty states, logo |
| `src/app/services/report/sections.py` | The 17 sections and their order (contents is section 2) |
| `src/app/services/report/svg_charts.py` | Zone scale, nutrient tank, lipid profile, thyroid gauges, panel dots, trend, 3-result compare, BMI gauge |
| `src/app/services/report/icons.py` | Icon set and colour identity of each body system and section |
| `src/app/services/report/visuals.py` | Which visual each test type gets |
| `src/app/services/bodymap/stage.py`, `illustrated.py`, `categories.py` | Body map (medical illustration), 14 categories, positions, colours |
| `src/app/services/pdf/export.py` | A4 layout, covers, header/footer, "Page X of Y", contents page numbers |

## What is free to change (no approval needed)

Everything that produces **data** for the design: extraction and OCR (`src/app/services/extraction/`), the AI
reader and advice (`src/app/services/ai/`, prompts, models via `ANTHROPIC_MODEL`), the analyte catalog
(`src/app/data/analytes.json` via `scripts/build_catalog.py`), the rules engine (`src/app/services/rules/`), the quick
upload flow, the database, APIs, the wizard and other non-report pages, tests and docs. The report context
(`src/app/services/report/context.py`) may change **only to supply data** to existing template slots.

## Steps for every request

1. **Classify the request.**
   - *Data / behaviour* (new lab format, new test, new model, a bug in values or text, personal details,
     speed): do it without touching locked files.
   - *Design / format* (colours, layout, order, charts, icons, body map, PDF look, new section): **stop and
     ask the owner first**, unless the request explicitly asks for that exact design change.
   - *Unclear*: assume data-only and keep the design.
2. **Before editing**, run `make design-lock` and confirm `Design lock OK`.
3. **Implement** the change in the free areas. If new information needs to appear in the report, put it into
   an **existing** slot (an existing card, table, chip or detail list). Do not invent new layout.
4. **Never** restyle as a side effect: no new colours, fonts, spacing, section order, chart types or wording
   of fixed labels, and no "while I'm here" visual tweaks.
5. **Verify**:
   - `make design-lock` → `Design lock OK` (unless the owner approved a design change).
   - `make check` → lint, types and all tests pass (the design-lock test is one of them).
   - Run `make sample-pdf` and open the report web page. All 17 sections are present, in the same order,
     looking the same, with the new data in place.
   - Stop any server you started (`make stop`). The owner runs the app with Ctrl+Shift+B.
6. **Report back** in plain words: what changed, and the line "Design unchanged (design lock OK)". If a
   design change was approved, list exactly which locked files changed.

## When the owner explicitly asks for a design change

1. Make only the requested change, in the locked files involved.
2. Follow the existing design system (`docs/DESIGN_SYSTEM.md`): tokens, glass cards, status = colour + word + icon,
   and visual honesty (zones from `rules.status.zone_bounds`, no patient-facing health score).
3. Check the web view, phone width (390 px, no sideways scroll) and the PDF.
4. Run `make design-lock-update` to approve the new design, then `make check`.
5. Tell the owner which locked files changed and that the lock was updated.

## Checklist

- [ ] Request classified (data vs design); asked first if it is a design change
- [ ] No locked file edited, or the owner explicitly approved that design change
- [ ] New information placed into existing slots, not new layout
- [ ] `make design-lock` OK (or lock updated after approval)
- [ ] `make check` passes
- [ ] Web, phone and PDF still show the same 17 sections and design
- [ ] Any test server stopped (`make stop`)
- [ ] Final message says "Design unchanged (design lock OK)" or lists the approved design changes
