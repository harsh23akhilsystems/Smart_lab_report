# Architecture

A single **FastAPI** service renders the HTML pages (Jinja2) and runs all the logic. There is no separate
frontend app. Interactivity (wizard steps, upload progress, editable table, body-map popovers) is **plain
JavaScript** in `src/app/static/js/` — no framework and no `eval`, so the CSP can stay `script-src 'self'`.
The same section partials render the web report and the A4 print report, and Playwright prints the print
HTML to PDF.

## Pipeline

```mermaid
flowchart TD
    A[Wizard step 1-2<br/>patient + problems + consent] --> B[Step 3 upload<br/>PDF / JPG / PNG ≤15 MB, read in memory]
    B --> D{PDF has text layer?}
    D -- yes --> E[pdfplumber text]
    D -- no / image --> F[pypdfium2 render → Pillow preprocess → Tesseract OCR]
    E --> G[Regex row parser]
    F --> G
    G -- unparsed lines --> H[De-identify → Claude structuring<br/>JSON rows only]
    H --> I
    G --> I[Normalise to analyte catalog<br/>synonyms · units · ranges]
    I --> J[Step 4 review table<br/>user edits + confirms]
    J --> K[Rules engine — deterministic<br/>status · trends · BMI · kcal · score · follow-ups · body regions]
    K --> L[De-identified consultation input]
    L --> M{Cached Consultation<br/>for input hash?}
    M -- yes --> O
    M -- no --> N[Claude → Pydantic validate<br/>→ retry once → fallback]
    N --> N2[Medicine guard] --> O[(smart_lab_report)]
    K --> O
    O --> P[Fixed 17-section Jinja2 template]
    P --> Q[/report/id — web view/]
    P --> R[/report/id/print — A4/]
    R --> S[Playwright Chromium → PDF<br/>first download sets Downloaded: Yes]
    O --> T[Doctor review → Approve → Consultation: Yes]
    T --> P
```

The uploaded file is **never stored**: the server reads it in memory, keeps only the values (unconfirmed
`lab_results` rows) and discards the bytes.

## Storage

Everything the app keeps lives in the **`smart_lab_report` database**, one collection per kind: `users`,
`patients`, `reports`, `lab_results`, `consultations`, `ai_usage`, `report_trace`, and for hospital branding
`hospitals`, `hospital_labs`, `hospital_branding`, `hospital_accreditations`, `hospital_assets`,
`report_templates` (`docs/specs/hospitals.md`). Documents keep their plain ids.
`src/app/core/connections/app_db.py` gives each kind a collection object.
See `docs/specs/data-model.md`.

## Request routes

| Route | Method | Role | Purpose |
|---|---|---|---|
| `/` | GET | any signed-in | Wizard / one-step report |
| `/login`, `/logout` | GET/POST | public | Session auth |
| `/api/v1/reports` | POST | patient/staff | Create draft (steps 1–2, consent) |
| `/api/v1/catalog`, `/api/v1/problems` | GET | signed in | Analyte list for step 4, problem chips |
| `/api/v1/reports/{id}` | GET/PUT | owner/staff | Resume / update wizard details |
| `/api/v1/reports/{id}/upload` | POST | owner/staff | Read one uploaded file in memory, save its values (rate-limited) → status `EXTRACTED` |
| `/api/v1/reports/{id}/results` | PUT | owner/staff | Save confirmed step-4 rows |
| `/api/v1/reports/{id}/generate` | POST | owner/staff | Rules + consultation → `AWAITING_DOCTOR_REVIEW` (rate-limited) |
| `/api/v1/reports/{id}/regenerate-advice` | POST | staff/doctor | Explicit new AI call |
| `/report/{id}` | GET | owner/staff/doctor | Web smart report |
| `/report/{id}/print` | GET | owner/staff/doctor | Preview of the exact body HTML the PDF prints |
| `/report/{id}/download` | GET | owner/staff/doctor | Issues a signed 5-minute link → `/files/report/{token}` |
| `/files/report/{token}` | GET | same user as the token | Renders and streams the PDF, sets `downloaded_at` (rate-limited) |
| `/doctor` | GET | doctor | Review queue |
| `/doctor/reports/{id}` | GET | doctor | Review page |
| `/doctor/reports/{id}/advice` | POST | doctor | Edit diet/lifestyle text (new consultation version) |
| `/doctor/reports/{id}/approve` | POST | doctor | Approve → `DOCTOR_APPROVED` (cover: Consultation: Yes) |
| `/doctor/reports/{id}/reopen` | POST | doctor | Back to `AWAITING_DOCTOR_REVIEW` |
| `/doctor/profile` | GET/POST | doctor | Name, registration no. |
| `/api/v1/reports` | GET | signed in | The reports this user may see |
| `/api/v1/reports/{id}` | DELETE | owner/staff/admin | Delete report and its values |
| `/api/v1/quick-report` | POST | patient/staff | One-step report from a file and/or typed values |
| `/api/v1/reviews` | POST | staff/doctor/admin | Values → advice → independent review (paid AI calls; nothing about the patient saved) |
| `/api/v1/reports/{id}/review` | GET | staff/doctor/admin | The review stored with a report's advice |
| `/api/v1/reports/{id}/activity` | GET | staff/admin | Sanitised record of each AI step (the report page's "Request & Response" panel) |
| `/api/reports/{id}/regenerate-advice`, `/api/reports/{id}/delete` | POST | as above | Browser form versions for the report page's buttons (redirect; `report/web.html` is design-locked) |

### API format (`src/app/routers/api/`)

Full contract: `docs/openapi.yaml` (`make openapi`; a test fails when it is out of date).

- One envelope: `{requestId, status, data | error, meta}`, camelCase, `meta.apiVersion` = `v1`. `error` is
  `{code, message, details: [{field, issue}]}`; codes and HTTP statuses are in `src/app/routers/api/envelope.py`.
- `src/app/routers/api/schemas.py` is the allowlist: a route returns `ok(<model>)`, so a field that is not in a model cannot
  leave. `src/app/routers/api/review.py` turns the internal evaluation into the public review.
- Requests refuse unknown fields. Status and flags are always calculated by the rules engine.
- `Idempotency-Key` (optional, POST): the same request sent again within an hour gets the first answer. Kept in
  process memory, like the rate limits, so several workers need a shared store first.
- Sign-in: browser session + CSRF token, or `X-API-Key` (`make api-key EMAIL=…`), which acts as that user.

## Key design decisions

| Decision | Why |
|---|---|
| Server-rendered Jinja2 (no SPA) | One language, one render path. The web view and PDF share identical markup. |
| Charts and body map as server-generated SVG | Deterministic output with no JS timing in Playwright, so the PDF matches the web view exactly. |
| Plain JS, no framework | Small, no build step, compatible with a strict CSP (no `eval`). |
| PDF = cover + body + back cover, merged with pypdf | Full-bleed covers without header/footer; a separate overlay PDF stamps the header and "Page X of Y" on body pages; hidden `[[Snn]]` markers give the table-of-contents page numbers (two-pass render). |
| Tailwind v4 standalone CLI (`pytailwindcss`) | Tailwind without a Node toolchain. |
| Pydantic for the AI contract | Strict schema with readable errors fed back on retry. |
| Rules output snapshotted on `Report.rules_snapshot` | Re-rendering can never drift even if the catalog changes later. Regenerate explicitly. |
| Consultation cached by sha256 of the de-identified input | Same input → same advice. No AI call on re-render. |
| Uploads are not stored | Only the values are needed; nothing of the file is kept. |

## Folder structure

The Python package `app` lives in `src/` (src layout). Dependencies point one way:
routers → services → models / core.

```
src/app/
  main.py                  app setup, middleware (sessions, rate limit), router includes
  web.py                   Jinja environment + filters
  core/                    config (pydantic-settings, secrets as SecretStr), db (MongoDB session + model ↔ document
                           mapping + indexes), connections/app_db (one collection per kind), security, limiter,
                           logging_setup, request_context
  models/                  data models (one kind each)
  schemas/                 Pydantic request/response models; common.CamelModel
  routers/
    api/                   /api/v1 envelope, errors, schemas (allowlist), serializer, review, middleware
      v1/                  reports, hospitals
    pages/                 reports (home, wizard, report web/print, PDF), auth, doctor, admin, lis, theme_preview
  services/
    extraction/            pdf_text, ocr, parser, normalize, deidentify, store (results only)
    rules/                 catalog, status, trends, bmi, score, followup, engine
    ai/
      providers/           client, registry (provider table), anthropic_chat
      advice/              service, schemas, input_builder, fallback, doctor_edit, prompts/consultation.py
      reading/             structure, extract_values
      safety/              guard, postprocess
      evaluation/          evaluator, gate, llm_judge, policies, validators
      monitoring/          usage, inspector, activity
    bodymap/               categories, illustrated (the body map), stage, anatomy
    report/                sections.py (fixed order), context.py, svg_charts.py, generate.py
    hospitals/             branding, accreditation, printing
    pdf/                   export.py
    quick.py               one-step report
    demo.py                demo patient (DEMO_MODE)
  integrations/            org_db (read-only organization DB), etl/, lis_browser
  data/analytes.json       analyte catalog
  i18n/                    en.json, hi.json
  templates/               base.html, wizard/, report/{web,print}.html, report/sections/NN_*.html, doctor/
  static/                  css/input.css → css/app.css (built), js/, react/ (built)
frontend/                  React + TypeScript source (built into src/app/static/react/)
content/fallbacks/         static consultation text per analyte / section
tests/unit · tests/e2e · tests/fixtures
tools/postman/             Postman collection for /api/v1
docs/                      PRD, ARCHITECTURE, specs/, DESIGN_SYSTEM, SECURITY_PRIVACY, prototypes/
.claude/                   skills/, commands/
```

## Data flow guarantees

1. **Numbers** flow only from `LabResult` (confirmed) → rules engine → `rules_snapshot` → template.
2. **AI text** flows only from `Consultation.output` → guard → template, autoescaped and placed in fixed slots.
3. **Doctor-only data** (`doctorOnlyConsiderations`, current medicines) is passed only into `templates/doctor/*`.
   Patient templates receive a context object without those keys (enforced by a test).
4. **PII** never leaves the server except in the patient's own rendered report.
