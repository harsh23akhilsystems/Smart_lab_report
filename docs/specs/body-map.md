# Spec — Body Map

## Current design: holographic test-category map (2026-12-02)

Code: `app/services/bodymap/categories.py` (what), `hologram.py` (draw), `templates/report/sections/05_body_map.html`
(panels), `static/js/report.js` (interaction).

- **Stage:** dark navy, deterministic neural-network lines and twinkling particles, a glowing cyan holographic body
  with skeleton and organ outlines, a scan line, and a glowing platform. Male, female or neutral silhouette from
  `patient.gender` (female adds a hair outline).
- **14 test categories** around the body (7 per side): B12, Thyroid, Liver, CBC, Kidney, Urine, Vitamin D |
  Lipid Profile, hs-CRP & Heart Risk, Iron, Glucose, HbA1c, Electrolytes, ESR. Every catalog test belongs to
  exactly one category (tested). Each category has a body anchor and an organ shape.
- **State = real data only:** worst status of the category's tests in this report. Green normal, amber borderline,
  red outside range, dark red critical, grey "Not in report". A category is red exactly when one of its tests is in
  `out_of_range` (tested).
- **Interaction (web):** clicking or pressing Enter on a category icon or chip highlights the organ, brightens its
  link line and opens its panel. The panel lists each test (status, value, unit, range, a link to the full card) and a
  **comparison of the last up-to-3 results** (`svg_charts.compare_bars`) when previous results exist. The DB already
  stores previous results (`LabResult.is_current = False`); the comparison appears automatically.
  The first abnormal category opens by default.
- **Print:** static map (animations off) plus panels only for categories that need attention.
- Wording: "related values"; blood tests do not image organs.

## Earlier design (superseded)


Code: `app/services/bodymap/regions.py` (fixed coordinates) and `render.py` (SVG string).
Template: `report/sections/05_body_map.html`.

## Figure (3D-style)

- Smooth symmetric silhouette built from a Catmull-Rom spline (`render.body_path`), lit with a horizontal skin
  gradient, a radial sheen, a drop shadow and a floor shadow. Organs are radial-gradient shapes shaded by
  their region's status (teal / amber / coral / dark red; untested = pale grey). Blood is shown as vessels.
- Flagged regions get a glossy pulsing marker and a white callout card (status stripe, name,
  "N related values need attention"). Normal regions get a small teal dot and a muted card.
- Web: a gentle pointer-following tilt (CSS perspective) and organ highlight on hover or focus. Disabled for
  reduced motion and touch screens; static in the PDF.
- Wording: "related values" and a note that blood tests do not image organs.

## Figure (original notes)

- Stylised, gender-neutral front-view silhouette drawn as SVG paths. `viewBox="0 0 400 700"`.
- Fill navy at 8% opacity, stroke royal 1.5 px, organ outlines at 25% opacity. Back view is a later option.
- Server-rendered as inline SVG, so the web view and PDF markup are identical. Callouts sit on fixed left and right label columns so they never overlap.

## Regions (`regions.py`)

| Key | Label | Anchor (x, y) | Callout side |
|---|---|---|---|
| `brain_nerves` | Brain & Nerves | (200, 55) | left |
| `skin_hair` | Skin & Hair | (232, 40) | right |
| `thyroid` | Thyroid | (200, 128) | right |
| `lungs` | Lungs | (168, 200) | left |
| `heart` | Heart & Vessels | (214, 212) | right |
| `liver` | Liver | (176, 262) | left |
| `stomach_gut` | Stomach & Gut | (222, 280) | right |
| `pancreas` | Pancreas (Blood sugar) | (206, 300) | right |
| `kidneys` | Kidneys | (180, 318) | left |
| `blood` | Blood | (128, 330) vessel icon on the left forearm | left |
| `bones_joints` | Bones & Joints | (170, 520) left knee | left |

Coordinates are constants. A test asserts that every catalog `bodyRegion` exists in `REGIONS`.

## Analyte → region mapping (catalog `bodyRegion`)

| Region | Analytes |
|---|---|
| thyroid | TSH, FT3, FT4, T3, T4, Anti-TPO |
| heart | TC, TG, HDL, LDL, VLDL, non-HDL, ApoA1, ApoB, hs-CRP, Lp(a) |
| liver | AST, ALT, AST:ALT, GGT, ALP, bilirubin T/D/I, total protein, albumin, globulin, A:G |
| kidneys | creatinine, eGFR, urea, BUN, uric acid, Na, K, Cl, urine routine |
| pancreas | HbA1c, fasting glucose, PP glucose |
| blood | Hb, RBC, PCV/HCT, MCV, MCH, MCHC, RDW, WBC + differential, platelets, iron, TIBC, transferrin sat., ferritin |
| bones_joints | Vitamin D, calcium, phosphorus |
| brain_nerves | Vitamin B12, folate |
| stomach_gut | (reserved: e.g. H. pylori, stool tests) |
| lungs | (reserved) |
| skin_hair | (reserved) |

## States

Region state = worst status among its analytes in the current report:

| State | Marker | Callout |
|---|---|---|
| CRITICAL | dark-red dot r=9, pulsing ring | "‼ {Label}: {n} value(s) critical" |
| HIGH / LOW | red dot r=8, pulsing ring | "{Label}: {n} value(s) need attention" |
| BORDERLINE only | amber dot r=7, pulsing ring | "{Label}: {n} borderline" |
| NORMAL | green dot r=5, no callout line | label only |
| untested | grey dot r=4, 50% opacity | none |

- "Abnormal" for the highlight rule = HIGH, LOW or CRITICAL. **Acceptance:** the set of red/dark-red regions
  equals the set of regions of the `out_of_range` analytes (tested).
- Pulse is a CSS animation (`@keyframes pulse` on `.bm-pulse`), disabled with `@media print` and `prefers-reduced-motion`.
- The count `n` counts the abnormal (and, for amber, borderline) values in that region.

## Interaction (web only)

- Hotspots with abnormal or borderline values are SVG groups with `role="button"`, `tabindex="0"` and `aria-label`
  (normal/untested dots are not interactive).
- Click, hover or Enter opens a popover (`static/js/report.js`, data from a `tojson` script tag) listing the region's values (name, value, unit, status pill), each linking to `#oor-{code}` (section 7 card).
- Keyboard: Tab through hotspots, Enter opens, Esc closes.
- Print: no buttons or popovers. Static callouts only.

## Legend

Under the figure: four legend chips (Critical, Needs attention, Borderline, Normal) plus "Not tested", each with a text label.
