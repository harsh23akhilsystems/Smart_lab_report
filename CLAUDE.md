# CLAUDE.md — Augastam Lab Report

> **DESIGN LOCK — read first.** The owner approved the current report format and design and does not want it
> changed. For ANY task, follow `.claude/skills/report-design-lock/SKILL.md`: keep the look identical, feed
> new data into the existing layout, and change locked design files only when the owner explicitly asks.
> `make design-lock` checks it; `make test` fails if the design changed without approval.

Turns an ordinary lab report (PDF/image) into a fixed-layout, multi-page **Smart Lab Report**.
Tagline: *"Your lab report, explained."*

Full requirements: `docs/PRD.md`. Architecture: `docs/ARCHITECTURE.md`. Specs: `docs/specs/`.

## Stack (Python, plus React for interactive screens)

FastAPI · Jinja2 templates · Tailwind CSS v4 (standalone CLI via `pytailwindcss`) · plain JavaScript
(`src/app/static/js/`, no framework, no `eval` — CSP is `script-src 'self'`) · Pydantic v2 · **MongoDB only** (pymongo; data
layer `src/app/core/db.py`; database `smart_lab_report`, one collection per kind; uploads are not stored) · pdfplumber + pypdfium2 · pytesseract (OCR) · `anthropic` SDK ·
Playwright (Python) for PDF · pypdf · slowapi · pytest · ruff · mypy (strict).
React + TypeScript + Vite in `frontend/` is used **only** for interactive non-report screens (now: the quick upload
home screen), built by `make ui` into `src/app/static/react/`; the report and PDF stay Jinja + SVG. Reusable components:
`frontend/src/components/ui`.
Package manager: **uv** (npm inside `frontend/`). Charts and the body map are **server-rendered inline SVG** (no JS chart lib) so
the web view and the PDF are byte-for-byte the same markup.

## Commands

```bash
make install      # uv sync + playwright chromium
make dev          # build CSS + uvicorn --reload on :8000 (MongoDB indexes are created on start)  (VS Code: Ctrl+Shift+B)
make ui           # build the React screens (needs Node; without it the plain HTML screen is used)
make css-watch    # tailwind watcher (run alongside `make dev` while editing templates)
make test         # unit tests       make e2e   # browser tests (-m e2e)
make lint         # ruff check+format check    make typecheck   # mypy strict
make seed         # demo users (dev only): admin/doctor/staff/patient@augastam.local, password Augastam@123
make sample-pdf   # build a report from tests/fixtures/sample-report.json → generated_pdfs/*.pdf
make check        # lint + typecheck + unit tests
```

## Rule 1 — Fixed structure, AI only for consultation (most important)

- The report is a **coded template**: 17 sections (Section 14 "Doctor's Prescription" was removed at the
  owner's request), always in the order defined in
  `src/app/services/report/sections.py` (`SECTIONS`) and `docs/specs/report-template.md`. Never let AI
  output decide layout, HTML, section order, or styling. AI strings are rendered with Jinja autoescape — never `|safe`.
- **Every number and flag is deterministic Python** (`src/app/services/rules/`): value extraction,
  range matching, status (NORMAL/BORDERLINE/HIGH/LOW/CRITICAL), trends, BMI, calories, health score,
  follow-up tests, body-map regions. The AI never produces or alters a number shown in the report.
- AI (Anthropic Claude) produces **only consultation text**, as strict JSON validated by the Pydantic model
  `ConsultationOutput` in `src/app/services/ai/advice/schemas.py`. Invalid → retry once with the validation error →
  still invalid → static fallback from `content/fallbacks/`. A report must always generate.
- Determinism: temperature ≤ 0.2; AI output cached per report (`Consultation` row, keyed by input hash).
  Re-rendering/re-exporting never calls the AI. Only the explicit "Regenerate advice" action does.
- Empty section → render the friendly "All good here" state. Never remove a section. Only exception:
  Weight Management (9) appears only when height and weight are known; visible numbers then close the gap.

## Rule 2 — Medicine safety (mandatory)

- AI never names medicines, drugs, or supplement doses in patient-facing text. After validation, the
  **medicine guard** (`src/app/services/ai/safety/guard.py`) strips blocklisted drug names and dose patterns
  (`\d+\s?(mg|mcg|µg|iu|units?|ml)\b`, etc.) and logs the trigger (without the text).
- The patient report has no prescription section and never lists medicines. Prescriptions and the audit log
  were removed at the owner's request (2026-12-08): the app keeps no prescription data and writes no audit rows.
  The disclaimer still says: do not start, stop or change any medicine on your own.
- `doctorOnlyConsiderations` appear **only** in the Doctor Dashboard, labelled
  "AI-generated, for clinician review only". Never pass them to patient templates.

## Rule 3 — AI provider (Anthropic Claude only) / PII

- `ANTHROPIC_API_KEY` lives in `.env.local`, read via `src/app/core/config.py` (`SecretStr`).
  `make ai-check` verifies key + model; `make ai-usage` shows the tokens used (table `ai_usage`). Never render it, log it,
  or send it to the browser. All AI calls are server-side.
- Send the AI **only** de-identified input built by `src/app/services/ai/advice/input_builder.py`: age, gender, BMI,
  diet, region, activity, allergies, problems, clinical values. Never name/phone/email/address/lab IDs.
  Raw report text sent for structuring must first pass `src/app/services/extraction/deidentify.py`.
- Model from `ANTHROPIC_MODEL` (default `claude-opus-5-5`), 60–180 s timeouts, 1 retry with backoff.
  Claude takes no temperature or seed; determinism comes from the per-report cache (`AnthropicChat`).
- System prompt lives in `src/app/services/ai/advice/prompts/consultation.py` with a `PROMPT_VERSION` constant.
  Bump it on any prompt or schema change.

## Rule 4 — Design system (Smart Lab Intelligence)

Visual first, numbers in the details. Zone colours must come from `rules.status.zone_bounds`, so visuals never
contradict status. No patient-facing 0–100 score (doctor-only). Choose the visual per test type in
`src/app/services/report/visuals.py`. See the visual-honesty rules in `docs/DESIGN_SYSTEM.md`.


Tokens are defined once in `src/app/static/css/input.css` (`@theme`). Use the token class names
(`bg-navy`, `text-gold`, `text-alert`, `bg-canvas`…), never raw hex in templates.
Navy `#0B1F4D`, royal `#1456A8`, gold `#F5C04A`, alert `#E02424`, success `#16A34A`, amber `#F59E0B`,
canvas `#F5F8FC`. Montserrat headings, Inter body. Never rely on colour alone: always pair a status colour
with a text label and ↑ ↓ → icon. Print pages are A4 (`.a4-page`), cards use `.avoid-break`.
See `docs/DESIGN_SYSTEM.md`.

## Rule 5 — Security

`AUTH_DISABLED=true` (dev only) skips sign-in: auto sign-in as the local patient plus a "View as" role switch
(`POST /switch-role`). It must never be enabled outside development; `validate_for_production()` enforces this.

Role check on every route (`require_role`). Uploaded files are read in memory and never stored; only the
values read from them are kept. Consent recorded before upload.
Never log report contents, extracted text, AI prompts/outputs, or secrets. See `docs/SECURITY_PRIVACY.md`.

## API format (`/api/v1`)

Every JSON route returns `ok(<model from src/app/routers/api/schemas.py>)` and raises `ApiError` (`src/app/routers/api/envelope.py`); camelCase,
unknown fields refused. Never add model, provider, tokens, prompt version or upstream ids to a response: they go to
`ai_usage`, keyed by `request_id`. After a route or schema change run `make openapi`; the contract and leak tests are in
`tests/unit/test_api_contract.py`.

## Working agreements

- Before touching patient-facing text, run the `medical-safety-review` skill checklist.
- Adding an analyte or lab format → `lab-report-parsing` skill / `/new-analyte` command.
- Changing a report section → `report-section` skill. Changing prompt/schema → `ai-consultation` skill.
- Switching/adding an AI provider or model → `ai-provider` skill. MongoDB storage (`src/app/core/db.py`,
  the `smart_lab_report` database, one collection per kind), the `report_trace` collection (`make mongo-sync`), latency traces or timing → `mongodb-tracing` skill.
- Hospitals, report branding, accreditation and printing formats → `docs/specs/hospitals.md`
  (`src/app/services/hospitals/`). Accreditation prints only when an admin verified it; never mark it verified in code.
- Keep `docs/specs/*` in sync with code in the same change.
- After each build phase: run `make lint typecheck test`, run the app, summarise what changed.

## Layout

The Python package `app` lives in `src/` (src layout). Imports stay `from app...`; the Makefile, pytest, mypy
and the Dockerfile put `src/` on the path. Outside `make`, run modules as `PYTHONPATH=src uv run python -m app.…`. Dependencies point one way: routers → services → models / core.

```
src/app/
  main.py            app setup: middleware, routers, static files
  config.py          forwards to core/config.py, only for two locked design files (do not use in new code)
  web.py             Jinja env + filters
  core/              config.py (settings, APP_DIR, PROJECT_ROOT), db.py (MongoDB session, models → collections,
                     indexes), connections/ (app_db.py: the database `smart_lab_report`, one collection per kind),
                     security.py (sessions, roles, CSRF, signed links), limiter.py, logging_setup.py,
                     request_context.py
  models/            data models, one collection each (docs/specs/data-model.md)
  schemas/           Pydantic request/response models; common.py: CamelModel (shared base)
  routers/
    api/             /api/v1 envelope, errors, allowlisted schemas, serializer, review, request-id/idempotency
                     middleware
      v1/            reports.py, hospitals.py (JSON routes)
    pages/           reports.py (home, wizard, report web/print, PDF), auth.py, doctor.py, admin.py, lis.py,
                     theme_preview.py
  services/
    extraction/      pdf_text.py, ocr.py, parser.py, normalize.py, deidentify.py, store.py (results only)
    rules/           catalog.py, status.py, trends.py, bmi.py, score.py, followup.py, engine.py
    ai/
      providers/     client.py (ChatClient, retries), registry.py (provider table), anthropic_chat.py
      advice/        service.py, schemas.py (ConsultationOutput), input_builder.py, fallback.py,
                     doctor_edit.py, prompts/consultation.py
      reading/       structure.py, extract_values.py (AI help to read reports)
      safety/        guard.py (medicine guard), postprocess.py
      evaluation/    independent check of every advice: evaluator, gate, llm_judge, policies …
      monitoring/    usage.py (tokens → ai_usage), inspector.py, activity.py (Request & Response records)
    bodymap/         categories.py, illustrated.py (the medical illustration: the one body map, web + PDF),
                     stage.py (icons, links, colours), anatomy.py: real anatomy
                     from BodyParts3D in assets/body-models/, built by scripts/build_anatomy.py
    report/          sections.py (fixed order), context.py (patient allow-list), svg_charts.py, generate.py
    hospitals/       branding, accreditation, printing formats
    pdf/             export.py (Playwright)
    quick.py         one-step report: read the upload in memory, keep the values
    demo.py          demo patient and sample report (DEMO_MODE)
  integrations/      org_db.py (read-only organization database), etl/ (organization ETL), lis_browser.py
  data/              analytes.json, urgency_rules.json, medicine_blocklist.txt
  i18n/              en.json, hi.json
  cli/               seed.py, test_report.py, ai_usage.py, ai_check.py, api_key.py, org_etl.py
  templates/         base.html, wizard/, report/{web,print_body,print_cover,print_overlay}.html,
                     report/sections/NN_*.html, doctor/, auth/, partials/
  static/            css/input.css → css/app.css (built), js/, react/ (built by `make ui`)
frontend/            React + TypeScript source of the interactive screens
assets/              body-map illustration, diet and lifestyle photo sources
content/fallbacks/   static consultation text used when AI fails
scripts/             build_catalog.py (authors src/app/data/analytes.json), design_lock.py, openapi_spec.py …
tools/postman/       Postman collection and environment for /api/v1
tests/               unit/ (incl. API flow), e2e/ (browser), fixtures/ (sample-report.json, reports/*.pdf|png)
docs/                PRD, ARCHITECTURE, specs/, DESIGN_SYSTEM, SECURITY_PRIVACY, prototypes/
```
