# Spec — Body Map

## Current design: medical illustration (final, 2026-12-21)

The owner chose the medical illustration as the only body map: the web report and the PDF show the same
figure. The hologram figure, the line drawing and the web style switch were removed.

Code: `src/app/services/bodymap/categories.py` (what), `illustrated.py` (the figure; `render_body_map`),
`stage.py` (stage, category icons, links, colours), `anatomy.py` (assets),
`templates/report/sections/05_body_map.html` (panels), `static/js/report.js` (interaction).

- **Stage:** dark navy panel (viewBox 1000 × 760). In the centre, the medical illustration: real anatomy outlines
  (BodyParts3D, projected from 3D) with shaded skin, skeleton, vessels and organs (custom SVG styled with lxml).
- **14 test categories** around the body (7 per side): B12, Thyroid, Liver, CBC, Kidney, Urine, Vitamin D |
  Lipid Profile, hs-CRP & Heart Risk, Iron, Glucose, HbA1c, Electrolytes, ESR. Every catalog test belongs to
  exactly one category, except the "other" group (e.g. prolactin), listed under "Other Tests". Each category
  links to a real body part (`anatomy.ORGANS`); links end at the anchors in `anchors.json`.
- **State = real data only:** worst status of the category's tests in this report. Green normal, amber borderline,
  red outside range, dark red critical, grey "Not in report". Colours come from `stage.STATE_COLOR`.
- **Visual honesty:** an organ gets a status colour only when its category was tested; untested organs and context
  anatomy (skeleton, lungs, stomach, vessels) stay neutral, never natural red. Every colour has a text label.
- **Interaction (web):** clicking or pressing Enter on a category icon or chip highlights the body part, brightens
  its link line and opens its panel (each test with status, value, unit, range, a link to the full card, and the
  last up-to-3 results when previous results exist). The first abnormal category opens by default.
- **Print / PDF:** the same figure, static (no pulse), without the panels.
- **Anatomy:** BodyParts3D (© DBCLS, CC BY 4.0), converted once by `scripts/build_anatomy.py` into
  `assets/body-models/anatomy/` (`illustration.svg` + `anchors.json`; the `.npz` meshes are build inputs). No
  thyroid in BodyParts3D: a two-lobed stand-in is shaped on the trachea. Blood (CBC / Iron) = the arm arteries;
  Vitamin D = femurs; ESR and CRP = knees (patellae). The credit "Anatomy: BodyParts3D © DBCLS, CC BY 4.0" is
  drawn in the figure (required by CC BY).
- Wording: "related values"; blood tests do not image organs.

## Earlier design (superseded)


Code: `src/app/services/bodymap/regions.py` (fixed coordinates) and `render.py` (SVG string).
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
| blood | Hb, RBC, PCV/HCT, MCV, MCH, MCHC, RDW, WBC + differential, platelets, iron, TIBC, transferrin sat., ferritin, ESR, CRP |
| bones_joints | Vitamin D, calcium, phosphorus |
| brain_nerves | Vitamin B12, folate, prolactin (group "other": not on the hologram) |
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
