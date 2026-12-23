# Augastam Lab Report

> Your lab report, explained.

Upload an ordinary lab report (PDF, JPG or PNG). Augastam Lab Report gives you back a fixed-layout,
multi-page Smart Report. It includes colour-coded results, trends against your previous reports, a body
map of problem areas, and diet and lifestyle guidance. A doctor reviews the medicine section before you see it.

Built with **Python 3.12 + FastAPI**. The pages are server-side Jinja2 templates styled with Tailwind CSS.

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Tesseract OCR **with English language data**, for scanned PDFs and photos (text PDFs work without it)
  - Manjaro/Arch: `sudo pacman -S tesseract tesseract-data-eng`
  - Debian/Ubuntu: `sudo apt install tesseract-ocr tesseract-ocr-eng`
  - Data in a custom folder? Set `TESSDATA_DIR` in `.env.local`
- An Anthropic API key (optional in development: without one, the built-in reader and fallback advice are used)

## Setup

```bash
make install                 # uv sync + Playwright Chromium (for PDF export)
cp .env.example .env.local   # then fill in SECRET_KEY, ANTHROPIC_API_KEY
make ai-check                # confirms the Anthropic key + model work
make ai-usage                # input/output tokens the AI key has used (all time + last 7 days)
make seed                    # demo users (development only)
make dev                     # http://localhost:8000
```

### Run with Ctrl+Shift+B (VS Code)

Open this folder in VS Code and press **Ctrl+Shift+B**. The task *Run Augastam* (`.vscode/tasks.json`) builds the CSS,
starts the server (MongoDB must be running; indexes are created on start) and opens http://localhost:8000. Stop it with Ctrl+C in the task terminal.

### Home screen: any lab report → Smart Lab Report

`/` opens the React upload screen (`frontend/`, built by `make ui`, and inside the Docker image by its `ui` stage)
in every mode; there is no landing page. Signed out, `/` goes straight to sign-in (`AUTH_DISABLED=true` in development
skips it). `/?mode=wizard` opens the step-by-step wizard; `DEMO_MODE=true` adds the "See a sample report" button.
The Docker image builds React, the page CSS and Chromium (PDF export) itself, so it serves the same screens as local.

The home page is a single screen. **Upload a PDF or photo from any lab, or type values** (e.g. `TSH 13.4`,
`Total cholesterol 302`, one per line), then click **Generate Smart Lab Report**.

- **AI reads the data** (`src/app/services/ai/reading/extract_values.py`, Anthropic Claude) from any report layout and maps each test to
  the catalog. Guards: personal details are removed before the AI call; a value is kept only if that number
  appears in the report; unknown tests are dropped.
- The **built-in reader always runs too**. AI only fills in tests it missed, so the demo works without a key.
  Add `ANTHROPIC_API_KEY` to `.env.local` to turn AI reading on (the page shows "AI reading: on").
- **The report format never changes.** Status, ranges, trends, visuals and layout come from the rules engine and
  the fixed template; AI also writes the diet and lifestyle text, as before.
- Missing "About you" details fall back to the demo patient (`DEMO_PATIENT` in `src/app/services/demo.py`).
- `/?mode=wizard` opens the step-by-step wizard, where you can review every value before generating.

### No sign-in in development (`AUTH_DISABLED=true`)

With `AUTH_DISABLED=true` in `.env.local` there is no sign-in screen: you start as the patient, and the
**View as** switch in the top bar changes to Doctor, Staff or Admin. The local users are created automatically.
The app refuses to start with this setting outside `APP_ENV=development`. Set it to `false` to use real accounts.

### Demo users (`make seed`, development only)

| Role | Email | Password |
|---|---|---|
| Patient | `patient@augastam.local` | `Augastam@123` |
| Staff | `staff@augastam.local` | `Augastam@123` |
| Doctor | `doctor@augastam.local` | `Augastam@123` (has a demo registration no.) |
| Admin | `admin@augastam.local` | `Augastam@123` |

### Try it

1. Sign in as the patient, then fill steps 1–2 of the wizard.
2. In step 3, upload `tests/fixtures/reports/sample-lab.pdf` as the current report, and optionally
   `sample-lab-previous.pdf` as a previous report with sample date 2026-05-18, to see trends.
3. Check the values in step 4, then click **Generate Smart Report** and **Download PDF**.
4. Sign out, sign in as the doctor, open the report from the review queue, then **Approve**.
5. Sign in as the patient again: the cover shows **Consultation: Yes** and, after the PDF download, **Downloaded: Yes**.

Without `ANTHROPIC_API_KEY`, the report uses the reviewed static fallback advice (marked "Standard guidance").

Generate a file-encryption key:

```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## Environment variables

| Variable | Purpose | Default |
|---|---|---|
| `APP_ENV` | `development` / `production` | `development` |
| `APP_BASE_URL` | Base URL Playwright uses to render the PDF | `http://localhost:8000` |
| `SECRET_KEY` | Session cookie signing | — (required in prod) |
| `MONGODB_URL`, `MONGODB_DB` | The only database: `smart_lab_report`, with one collection per kind (users, patients, reports, lab_results, consultations, ai_usage, report_trace). Uploaded files are never stored | `mongodb://localhost:27017/`, `smart_lab_report` |
| `AI_PROVIDER` | `anthropic` (the only supported provider) | `anthropic` |
| `ANTHROPIC_API_KEY` | Anthropic key, **server-side only** | — |
| `ANTHROPIC_MODEL` | Claude model | `claude-opus-5-5` |
| `AI_TEMPERATURE` / `AI_TIMEOUT_SECONDS` | ≤ 0.2 for reproducible advice / request timeout | `0.2` / `30` |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | Only when `AI_PROVIDER=anthropic` (Claude Console API key) | `claude-opus-5-5` |
| `MAX_UPLOAD_MB` | Upload size limit (the file is read in memory and not stored) | `15` |
| `TESSDATA_DIR` | Folder holding `eng.traineddata`, if not the system default | — |
| `BORDERLINE_PCT` | Borderline band near a range limit | `0.10` |
| `RATE_LIMIT_UPLOAD` / `RATE_LIMIT_GENERATE` | slowapi limits | `10/minute` / `5/minute` |

## Scripts

| Command | What it does |
|---|---|
| `make dev` | Build CSS and run uvicorn with reload |
| `make css-watch` | Rebuild Tailwind on template changes |
| `make test` | Unit + API-flow tests (pytest) |
| `make e2e` | Browser test on a live server: wizard upload → report → PDF → doctor approval (screenshots in `test-results/`) |
| `make check` | lint + typecheck + tests |
| `make seed` | Create demo users (development only) |
| `make sample-pdf` | Build a report from the test fixture and write `generated_pdfs/<id>.pdf` |
| `make lint` / `make format` | ruff |
| `make typecheck` | mypy (strict) |

## Documentation

- [`CLAUDE.md`](CLAUDE.md): project rules (read this first)
- [`docs/PRD.md`](docs/PRD.md): product requirements
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): pipeline, folders, data flow
- [`docs/specs/`](docs/specs): report template, extraction, rules engine, health score, AI, body map, doctor review, data model
- [`docs/DESIGN_SYSTEM.md`](docs/DESIGN_SYSTEM.md) · [`docs/SECURITY_PRIVACY.md`](docs/SECURITY_PRIVACY.md)

## Screenshots

| Wizard: review values | Smart report (web) | Doctor review |
|---|---|---|
| ![Wizard review](docs/screenshots/03-wizard-review.png) | ![Report](docs/screenshots/04-report-web.png) | ![Doctor](docs/screenshots/06-doctor-review.png) |

| PDF cover | PDF overview | PDF body map | PDF detail cards |
|---|---|---|---|
| ![Cover](docs/screenshots/pdf-cover.png) | ![Overview](docs/screenshots/pdf-overview.png) | ![Body map](docs/screenshots/pdf-bodymap.png) | ![Details](docs/screenshots/pdf-details.png) |

## Medical disclaimer

This report does not diagnose and does not replace a doctor. See section 17 of any generated report.
