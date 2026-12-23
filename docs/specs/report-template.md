# Spec — Fixed Report Template

The section list, order and design are **code**. Source of truth: `src/app/services/report/sections.py`:

```python
SECTIONS: tuple[SectionSpec, ...]  # (number, key, template, source, title_i18n_key)
```

A unit test asserts that `SECTIONS` matches the table below exactly, in order. Each section is one Jinja2
partial, `src/app/templates/report/sections/NN_key.html`, included by both `report/web.html` and `report/print.html`.

## Rendering rules

- Every section **always renders**. When there is no relevant data, show the **"All good here"** empty
  state (`partials/empty_state.html`): a green check icon, a title and one line of text.
- Page frame (print): A4 `210×297 mm`. Every page except the covers has a header (Augastam logo left,
  section title right) and a footer (`Report ID · Page X of Y`).
- Page numbers are computed in a two-pass print render (see **Page numbering** below).
- Cards use `.avoid-break`. A long table repeats its header row on each printed page (`thead { display: table-header-group }`).
- AI text renders through Jinja autoescape, **never `|safe`**, and only into the slots listed below.
- Status always shows colour + text label + icon (↑ HIGH, ↓ LOW, ⚠ BORDERLINE, ‼ CRITICAL, ✓ NORMAL).

## Sections

`#` is the template file number (`sections/NN_key.html`). Number 14 (prescription) was removed at the
owner's request; readers see consecutive numbers per report (`sections.sections_for`).

| # | Key | Source | Content | Empty state |
|---|---|---|---|---|
| 1 | `cover` | Template | Navy + gold cover; logo, patient name, age, gender, report date, report ID (`public_ref`), package name, tagline | n/a |
| 2 | `contents` | Template + rules | **Right after the cover.** Fixed section list, adapted to this report: per-section notes (e.g. "4 of 14 values in range", "Awaiting doctor review"), sub-entries for every out-of-range finding (section 7) and every tested panel (section 8), and print page numbers for each, from hidden markers `[[Snn]]`, `[[B:CODE]]`, `[[G:group]]` | n/a |
| 3 | `how_to_read` | Static (i18n) | Colour legend: Green = normal, Amber = borderline, Red = needs attention, Dark red = critical. One line per section explaining it | n/a |
| 4 | `overview` | Rules | "Your Health Overview": in-range ring (counts within / borderline / outside), a templated summary sentence, up to 4 important findings (one-line interpretation each), and body-system cards with icons, most serious first (worst status + counts, or "Test not part of the package"). **No 0–100 score**, which is doctor-only (see `health-score.md`) | All-good summary + empty findings state |
| 5 | `body_map` | Rules | Medical illustration test-category map (web and PDF) with clickable panels and 3-result comparison (see `body-map.md`) | All dots green/grey + "All good here" banner |
| 6 | `oor_summary` | Rules | Table: analyte · current · prev 1 · prev 2 · unit · reference range · trend arrow (↑ ↓ →) · status pill. Sorted most serious first (`rules/severity.py`): status (critical › high/low), then how far outside the range (value ÷ limit), then catalog order. Same order in sections 4 (findings) and 7 | "All your tested values are within range." |
| 7 | `oor_details` | Rules + AI | One card per abnormal analyte (see below) | "Nothing needs a closer look." |
| 8 | `detailed_results` | Rules | One panel per catalog group with a panel-specific visual (lipid profile, thyroid axis, nutrient tanks, dot plot, word chips) and a collapsible exact-values table (open in the PDF). Panels are ordered most serious first (worst status, then number out of range, then distance from range); rows inside a panel keep the usual lab order. Groups: (CBC, Diabetes, Lipid, Liver, Kidney, Electrolytes, Thyroid, Vitamins, Iron, Inflammation, Cardiac risk, Urine, Other). Each value is coloured by status with a word under it: normal **green** + "✓ Normal", high/low/critical **red** + "↑/↓/‼ Needs attention", borderline **amber** + "⚠ Borderline"; normal range in its own column. Shows which range was used (report/catalog) | Group omitted if no results; at least one group always exists |
| 9 | `weight` | Rules + AI | **Shown only when height and weight are known** (else left out and the following sections are renumbered without a gap; `sections_for`). BMI value + Asian-Indian band + gauge SVG; ideal weight range; waist risk (if given); Mifflin-St Jeor BMR × activity factor → daily kcal target; weekly goal; AI `weightManagement.summary` + `tips` | Healthy BMI → maintenance message |
| 10 | `diet` | AI + rules | Visual cards in a 1/2/3-column grid (print: 3), each with a round real-food photograph (curated library `src/app/static/img/diet/<theme>.webp`, one reusable photo per theme, chosen by `report/diet_photos.py` from the card category + title + food chips; dark navy circular border; lazy-loaded on the web, embedded as a data: URI in print/PDF; vegetarian photos, dairy themes use a `_vegan` variant for vegan patients; sources and licences in `assets/diet-photos/CREDITS.md`). If a theme has no photo yet, the card shows a round food platter drawing of 1–5 foods named on that card (`report/food_art.py` `platter_svg`: food chips + title only, never the advice text; plant-food fillers only for eat-more/produce/protein/fats/hydration; inline SVG, no network), category chip (Eat more · Fruits & vegetables · Protein · Healthy fats · Smart swap · Limit · Hydration), short title, up to 4 food chips, "Why it helps" (≤ 25 words) and "Based on" linked results. Cards come from `dietCards` and must link to a validated abnormal result or stated problem (postprocess). Fixed notes: general guidance vs doctor's advice (always); doctor-guided diet note when kidney/electrolyte/urine-protein results are abnormal (then no protein/hydration cards, no potassium-rich foods); the signed prescription's drug–food caution as "From your doctor". Sample day: 5 meals (Breakfast, Mid-morning snack, Lunch, Evening snack, Dinner) with dish name + short note + a platter of the dishes named. Older reports: principles shown as cards, plain meal items as dishes | Fallback cards per body system + diet-preference meal plan |
| 11 | `nutrients` | AI | Table: nutrient · why (linked results) · best food sources (Indian first) | Fallback |
| 12 | `eat_avoid` | AI | Two columns, green ✓ "Eat more" / red ✗ "Limit or avoid", item + reason, grouped by the condition (linked analyte group) | Fallback |
| 13 | `lifestyle` | AI | Grouped by fixed category order: activity, sleep, stress, hydration, sunlight, habits. Each card has a medium round real photo of its category on top (curated library `src/app/static/img/lifestyle/<category>.webp` via `report/lifestyle_photos.py`; dark navy border; lazy-loaded on the web, data: URI in print/PDF; sources in `assets/lifestyle-photos/CREDITS.md`); without a photo the card shows only its icon badge | Fallback per category |
| 15 | `followups` | Rules | Deterministic list (test, reason, linked analyte, suggested timing) + note "Consult your doctor before booking any test" | "No additional tests suggested right now." |
| 16 | `references` | Static | ICMR-NIN Dietary Guidelines for Indians (2024); WHO; American Heart Association; American Thyroid Association; Endocrine Society; Cardiological Society of India | n/a |
| 17 | `disclaimer` | Static | Not a diagnosis; not a substitute for a doctor; not for under-18s or pregnant women; check food allergies; explanations and diet/lifestyle guidance are generated by software (disclosed here once; sections show no AI badge, only "Doctor reviewed" when a doctor has reviewed them) | n/a |
| 18 | `back_cover` | Template | Augastam branding, tagline, contact | n/a |

### Section 7 card layout (per abnormal analyte), progressive disclosure

Visible first: icon + name + status pill · one-line interpretation (`visuals.interpretation`, from the real
status and trend) · the test-type visual (`zone_scale` or `nutrient_tank`) · "Why it matters" (first sentence
of the impact text) · big value + trend chart. Collapsed under **Exact values & details** (always open in the PDF):
exact value, unit, range and its source, converted unit, previous results, what it is, common causes, and doctor
questions. The table below lists where each slot's text comes from.

| Slot | Source |
|---|---|
| Name, group, status pill | Rules |
| "What it is" | AI `parameterExplanations[code].whatItIs` → fallback `staticDescription` |
| "Impact on your health" | AI `.impact` → fallback `staticImpactHigh`/`staticImpactLow` |
| "Your result" big number + unit | Rules (confirmed value) |
| Normal range + "range source" | Rules |
| Horizontal range bar with marker | `svg_charts.range_bar()` |
| Trend chart (≥ 2 points) | `svg_charts.trend_line()`; with 1 point show "First result, so there is no trend yet." |
| Possible common causes | AI `.commonCauses` → fallback |
| Discuss with your doctor | AI `.doctorQuestions` → fallback |

If AI text for a code is missing, use the fallback for that slot only (per-slot fallback, not whole-card).

## Special cases

- **Pregnant** (step 1): sections 9–13 show the notice "Diet and lifestyle guidance in this report is not
  designed for pregnancy. Please follow your obstetrician's advice." in place of AI content. The sections still render.
- **Age < 18:** same treatment as pregnancy, with the under-18 notice.
- **Language `hi`:** static strings come from `i18n/hi.json` and AI text is requested in Hindi. Numbers,
  units and analyte codes stay in Latin script.

## Page numbering

Implemented in `src/app/services/pdf/export.py`:
1. Cover and back cover are rendered as separate one-page, full-bleed PDFs (no header/footer, not numbered visibly).
2. The body (sections 2–17, each starting on a new page) is rendered once. Each section heading carries a hidden
   `[[Snn]]` marker; pypdf reads the page text to find the page each section starts on.
3. The body is rendered again with those numbers in the table of contents (and once more if the page count changed).
4. A header/footer overlay (logo, patient + report ID, "Page X of Y") is rendered as its own PDF and stamped onto
   each body page. Numbers count the cover, so the first body page is page 2 and Y includes both covers.
5. cover + stamped body + back cover are merged.

Printing formats (`docs/specs/hospitals.md`): the chosen `PrintTemplate` sets the body margins (blank
top and bottom areas for a pre-printed letterhead), the side margin, the cover style (coloured, white title
page inside the margins, or none) and whether the back page prints. With no cover, the first body page is
page 1. A report made for a hospital shows that hospital's name, logo, lab, contact and verified
accreditation on the cover, the running header and footer, and the back page. A report without a hospital
looks exactly as before.
The web view uses the same section partials; only interaction (links, popovers) differs.
