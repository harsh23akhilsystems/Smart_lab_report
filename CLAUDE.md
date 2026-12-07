# CLAUDE.md — Augastam Lab Report

> **DESIGN LOCK — read first.** The owner approved the current report format and design and does not want it
> changed. For ANY task, follow `.claude/skills/report-design-lock/SKILL.md`: keep the look identical, feed
> new data into the existing layout, and change locked design files only when the owner explicitly asks.
> `make design-lock` checks it; `make test` fails if the design changed without approval.

Turns an ordinary lab report (PDF/image) into a fixed-layout, multi-page **Smart Lab Report**.
Tagline: *"Your lab report, explained."*

Full requirements: `docs/PRD.md`. Architecture: `docs/ARCHITECTURE.md`. Specs: `docs/specs/`.

## Stack (Python only)

FastAPI · Jinja2 templates · Tailwind CSS v4 (standalone CLI via `pytailwindcss`) · plain JavaScript
(`app/static/js/`, no framework, no `eval` — CSP is `script-src 'self'`) · Pydantic v2 · SQLAlchemy 2 + Alembic
(SQLite dev / PostgreSQL prod) · pdfplumber + pypdfium2 · pytesseract (OCR) · `groq` SDK ·
Playwright (Python) for PDF · pypdf · slowapi · pytest · ruff · mypy (strict).
Package manager: **uv**. Charts and the body map are **server-rendered inline SVG** (no JS chart lib) so
the web view and the PDF are byte-for-byte the same markup.

## Commands

```bash
make install      # uv sync + playwright chromium
make dev          # build CSS + migrate + uvicorn --reload on :8000  (VS Code: Ctrl+Shift+B)
make css-watch    # tailwind watcher (run alongside `make dev` while editing templates)
make test         # unit tests       make e2e   # browser tests (-m e2e)
make lint         # ruff check+format check    make typecheck   # mypy strict
make migrate      # alembic upgrade head
make seed         # demo users (dev only): admin/doctor/staff/patient@augastam.local, password Augastam@123
make sample-pdf   # build a report from tests/fixtures/sample-report.json → generated_pdfs/*.pdf
make check        # lint + typecheck + unit tests
uv run alembic revision --autogenerate -m "msg"   # after changing app/models
```

## Rule 1 — Fixed structure, AI only for consultation (most important)

- The report is a **coded template**: 17 sections (Section 14 "Doctor's Prescription" was removed at the
  owner's request), always in the order defined in
  `app/services/report/sections.py` (`SECTIONS`) and `docs/specs/report-template.md`. Never let AI
  output decide layout, HTML, section order, or styling. AI strings are rendered with Jinja autoescape — never `|safe`.
- **Every number and flag is deterministic Python** (`app/services/rules/`): value extraction,
  range matching, status (NORMAL/BORDERLINE/HIGH/LOW/CRITICAL), trends, BMI, calories, health score,
  follow-up tests, body-map regions. The AI never produces or alters a number shown in the report.
- AI (Groq) produces **only consultation text**, as strict JSON validated by the Pydantic model
  `ConsultationOutput` in `app/services/ai/schemas.py`. Invalid → retry once with the validation error →
  still invalid → static fallback from `content/fallbacks/`. A report must always generate.
- Determinism: temperature ≤ 0.2; AI output cached per report (`Consultation` row, keyed by input hash).
  Re-rendering/re-exporting never calls Groq. Only the explicit "Regenerate advice" action does.
- Empty section → render the friendly "All good here" state. Never remove a section. Only exception:
  Weight Management (9) appears only when height and weight are known; visible numbers then close the gap.

## Rule 2 — Medicine safety (mandatory)

- AI never names medicines, drugs, or supplement doses in patient-facing text. After validation, the
  **medicine guard** (`app/services/ai/guard.py`) strips blocklisted drug names and dose patterns
  (`\d+\s?(mg|mcg|µg|iu|units?|ml)\b`, etc.) and logs the trigger (without the text).
- The patient report has no prescription section and never lists medicines. Doctors can still record a
  prescription in the Doctor Dashboard (audited); only its drug–food caution reaches the patient, in the
  diet section ("From your doctor"). The disclaimer keeps the caution: do not start, stop or change any
  medicine on your own.
- `doctorOnlyConsiderations` appear **only** in the Doctor Dashboard, labelled
  "AI-generated, for clinician review only". Never pass them to patient templates.
- Every prescription change writes an `AuditLog` row (timestamp, doctor ID, diff).

## Rule 3 — AI provider (OpenAI default, Groq optional) / PII

- `OPENAI_API_KEY` (or `GROQ_API_KEY` with `AI_PROVIDER=groq`, or `ANTHROPIC_API_KEY` with `AI_PROVIDER=anthropic`) lives in `.env.local`, read via `app/config.py` (`SecretStr`).
  `make ai-check` verifies key + model; `make ai-usage` shows the tokens used (table `ai_usage`). Never render it, log it,
  or send it to the browser. All Groq calls are server-side.
- Send Groq **only** de-identified input built by `app/services/ai/input_builder.py`: age, gender, BMI,
  diet, region, activity, allergies, problems, clinical values. Never name/phone/email/address/lab IDs.
  Raw report text sent for structuring must first pass `app/services/extraction/deidentify.py`.
- Model from `OPENAI_MODEL` (default `gpt-6-luna`; Groq: `GROQ_MODEL`), JSON mode, 30 s timeout, 1 retry with backoff.
  Unsupported model params (temperature/seed/JSON mode) are dropped and retried once (`OpenAIChat`).
- System prompt lives in `app/services/ai/prompts/consultation.py` with a `PROMPT_VERSION` constant.
  Bump it on any prompt or schema change.

## Rule 4 — Design system (Smart Lab Intelligence)

Visual first, numbers in the details. Zone colours must come from `rules.status.zone_bounds`, so visuals never
contradict status. No patient-facing 0–100 score (doctor-only). Choose the visual per test type in
`app/services/report/visuals.py`. See the visual-honesty rules in `docs/DESIGN_SYSTEM.md`.


Tokens are defined once in `app/static/css/input.css` (`@theme`). Use the token class names
(`bg-navy`, `text-gold`, `text-alert`, `bg-canvas`…), never raw hex in templates.
Navy `#0B1F4D`, royal `#1456A8`, gold `#F5C04A`, alert `#E02424`, success `#16A34A`, amber `#F59E0B`,
canvas `#F5F8FC`. Montserrat headings, Inter body. Never rely on colour alone: always pair a status colour
with a text label and ↑ ↓ → icon. Print pages are A4 (`.a4-page`), cards use `.avoid-break`.
See `docs/DESIGN_SYSTEM.md`.

## Rule 5 — Security

`AUTH_DISABLED=true` (dev only) skips sign-in: auto sign-in as the local patient plus a "View as" role switch
(`POST /switch-role`). It must never be enabled outside development; `validate_for_production()` enforces this.

Role check on every route (`require_role`). Files encrypted at rest (Fernet). Consent recorded before upload.
Never log report contents, extracted text, AI prompts/outputs, or secrets. See `docs/SECURITY_PRIVACY.md`.

## Working agreements

- Before touching patient-facing text, run the `medical-safety-review` skill checklist.
- Adding an analyte or lab format → `lab-report-parsing` skill / `/new-analyte` command.
- Changing a report section → `report-section` skill. Changing prompt/schema → `ai-consultation` skill.
- Switching/adding an AI provider or model → `ai-provider` skill. MongoDB copy, latency traces or
  timing (`make mongo-sync`, the single `report_trace` collection) → `mongodb-tracing` skill.
- Keep `docs/specs/*` in sync with code in the same change.
- After each build phase: run `make lint typecheck test`, run the app, summarise what changed.

## Layout

```
app/
  main.py  config.py  db.py
  models/            SQLAlchemy models (docs/specs/data-model.md)
  schemas/           Pydantic request/response models
  security.py        sessions, roles (require_role), CSRF, signed download tokens
  web.py             Jinja env + filters;  limiter.py  slowapi
  routers/           auth.py, pages.py (wizard, report web/print, PDF), reports_api.py, doctor.py
  services/
    extraction/      pdf_text.py, ocr.py, parser.py, normalize.py, deidentify.py, store.py
    rules/           catalog.py, status.py, trends.py, bmi.py, score.py, followup.py, engine.py
    ai/              client.py, providers.py, schemas.py, input_builder.py, postprocess.py, guard.py,
                     doctor_edit.py, fallback.py, usage.py (tokens → ai_usage), prompts/
    bodymap/         regions.py, render.py
    report/          sections.py (fixed order), context.py (patient allow-list), svg_charts.py, generate.py
    audit.py         append-only audit log helper
    pdf/             export.py (Playwright)
    storage/         local.py, s3.py (encrypted)
  data/analytes.json
  i18n/              en.json, hi.json
  cli/               seed.py, test_report.py
  templates/         base.html, wizard/, report/{web,print_body,print_cover,print_overlay}.html,
                     report/sections/NN_*.html, doctor/, auth/, partials/
  static/            css/input.css → css/app.css (built), js/ (wizard, report, doctor, common)
content/fallbacks/   static consultation text used when AI fails
alembic/             migrations
scripts/             build_catalog.py (authors app/data/analytes.json), make_sample_lab_report.py
tests/               unit/ (incl. API flow), e2e/ (browser), fixtures/ (sample-report.json, reports/*.pdf|png)
```
