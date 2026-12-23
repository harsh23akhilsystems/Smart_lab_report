# Design System — Smart Lab Intelligence

Product name: **Smart Lab Intelligence — Your Personal Health Intelligence Platform** (by Augastam).
Report look (web and PDF): **clean clinical**, approved by the owner on 2026-12-17. White cards with a thin border,
flat charts, one flat colour for every icon badge, no gradients, gloss or shadows. Strong colour means status only.
The body map (medical illustration, web and PDF) keeps its dark stage. Other pages (upload, wizard, doctor) keep the glass style. Visual first, numbers one tap away (progressive disclosure).

## Visual-honesty rules (medical)

1. Zone colours on every scale come from `rules.status.zone_bounds`, the same thresholds that decide the
   status. A visual can never show an abnormal value as normal (`tests/unit/test_visuals.py`).
2. Scales are linear in the value domain, and the domain always includes the patient's value.
3. Exact value, unit and lab range stay visible in the card details, which are always open in the PDF.
4. No patient-facing 0–100 health score: the index in `score.py` is not clinically validated, so only
   doctors see it. The patient overview shows counts (in range / borderline / outside).
5. Status is never colour alone: always a word plus an icon.

## Visual components (`src/app/services/report/svg_charts.py`, chosen in `report/visuals.py`)

| Component | Used for |
|---|---|
| `zone_scale` | Any single biomarker: low · borderline · normal · borderline · high, with a marker at the value |
| `nutrient_tank` | Vitamin D, B12, folate, ferritin, iron: filled to the level, dashed line at the minimum healthy level |
| `lipid_profile` | Lipid panel: each lipid against its own limit (HDL shows its minimum) |
| `vertical_gauge` ×2 | Thyroid axis: TSH (signal from the brain) next to Free T4 (hormone from the thyroid) |
| `panel_dots` | Liver, kidney, CBC and other panels: one dot per marker on its own normal band |
| word chips | Word-only results (urine "Nil", "Trace") |
| `range_ring` | Overview: in range / borderline / outside counts |
| `trend_line` | Previous results, with the normal band shaded |
| `bmi_gauge` | Semicircle with Asian-Indian BMI bands |
| Body map (`bodymap/illustrated.py`) | Medical illustration of real anatomy; organs shaded by status only when tested; category icons with labels |

Icons: an inline SVG set in `report/icons.py`, one icon per body system and per section, all in the same flat royal tint.


Tokens are defined once in `src/app/static/css/input.css` (`@theme`) and used through Tailwind classes.
**Never hard-code hex values in templates.**

## Colour

| Token | Hex | Use |
|---|---|---|
| `navy` | `#0B1F4D` | Cover, headings, header bar, body-map stroke |
| `royal` | `#1456A8` | Links, primary buttons, chart lines, section accents |
| `gold` | `#F5C04A` | Brand accent: cover rules, logo mark, score dial highlight. Never for status |
| `success` | `#0F9F8F` (teal) | NORMAL |
| `amber` | `#F59E0B` | BORDERLINE |
| `alert` | `#E5484D` (coral) | HIGH / LOW ("needs attention") |
| `cyan` / `sky` / `violet` / `ink` | `#06B6D4` / `#3B82F6` / `#7C3AED` / `#0A1633` | Gradients, accents, cover |
| `critical` | `#9B1C1C` | CRITICAL |
| `canvas` | `#F5F8FC` | Page background (web) |
| slate scale | Tailwind | Body text `slate-800`, secondary `slate-600`, borders `slate-200` |

**Contrast (WCAG AA).** White text on navy, royal, alert and critical passes. Amber and gold fail as text colours on white,
so for amber pills use `bg-amber/15` with `text-amber-800`, and use gold only as a decorative accent on navy.

## Status pills: never colour alone

| Status | Icon | Label | Classes |
|---|---|---|---|
| NORMAL | ✓ | Normal | `bg-success/10 text-green-800` |
| BORDERLINE | ⚠ | Borderline | `bg-amber/15 text-amber-800` |
| HIGH | ↑ | High | `bg-alert/10 text-red-800` |
| LOW | ↓ | Low | `bg-alert/10 text-red-800` |
| CRITICAL | ‼ | Critical | `bg-critical text-white` |
| UNKNOWN | ? | No range | `bg-slate-100 text-slate-700` |

Trend arrows: `↑` / `↓` / `→`, always with a text label ("Up from 10.8"). Implemented in the `status_pill()` and `trend()` macros in `templates/partials/macros.html`.

## Typography

| Role | Font | Size / weight |
|---|---|---|
| Display (cover) | Montserrat | 40–48 px / 800 |
| H1 section title | Montserrat | 28 px / 700, navy |
| H2 card title | Montserrat | 18 px / 700 |
| Body | Inter | 15 px / 400 (print: 10.5 pt) |
| Big result number | Montserrat | 36 px / 800 |
| Table | Inter | 14 px (print: 9.5 pt), tabular-nums |

Fonts come from Google Fonts with `font-display: swap` and fall back to `ui-sans-serif, system-ui`. For PDF export,
Playwright waits for `document.fonts.ready`.

## Components (Jinja macros, `templates/partials/`)

- **Report card:** inside `.report-section`, `.card` is white with a 1 px slate border, 10 px corners and no shadow.
- **Card (other pages):** `.card` = `glass` utility (translucent white, blur, inset highlight, soft layered shadow), `rounded-3xl`.
  Status accents: `tone-{STATUS}` with `tone-bar` (left stripe), `tone-soft` (tinted surface) and `tone-glow` (coloured glow).
  Hover lift: `.lift`. Entrance: `.reveal` (played on scroll). Print turns glass into plain white with a border.
- **Section header:** flat icon badge + number + H1 + thin rule below
- **Status pill**, **trend arrow**, **analyte chip** (linkedTo codes, small royal outline)
- **Print scale:** print pages use a 14 px root size (`.print-root`) so two detail cards fit per A4 page
- **Range bar** (SVG): grey track, green normal zone, amber borderline zones, marker triangle + value label
- **Trend chart** (SVG): ≤ 6 points, royal line, shaded normal band, labelled points, date ticks
- **Score dial** (SVG): 270° arc, band colour + numeric label + band text
- **BMI gauge** (SVG): 4 Asian-Indian bands with labels, marker
- **Empty state:** green check circle, "All good here", one line
- **Notice:** royal-tinted box for info. Alert-tinted for the pregnancy / under-18 notices
- **Buttons:** primary `bg-royal text-white`, secondary `ring-1 ring-royal text-royal`, min height 44 px
- Icons: small inline SVGs and text glyphs (✓ ⚠ ↑ ↓ ‼ ✗), always next to a text label or with `aria-label`
  (no icon font or external sprite, so the PDF renders offline)

## Layout

- Web: max width 1040 px (`max-w-5xl`), 16 px mobile gutters, cards stack on mobile, sections as `<section id="s-{key}">`.
- Print: A4, body margins 22 mm top / 18 mm bottom (header and footer are stamped into those margins), 14 mm side padding,
  each section starts a new page, `break-inside: avoid` on cards and table rows, table headers repeat.
- Cover and back cover: full-bleed flat navy with a gold accent line and the logo.
- PDF small text is at least 11.5 px (about 8.5 pt); chart labels may be slightly smaller.

## Motion

Only the body-map pulse and small popover fades. Disabled under `prefers-reduced-motion` and in print.

## Language

English default, Hindi optional (`i18n/hi.json`). Body text uses Noto Sans Devanagari as the Hindi fallback.
Numbers and units stay Latin.
