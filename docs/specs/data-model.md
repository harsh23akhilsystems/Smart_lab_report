# Spec — Data Model

MongoDB is the only database (`MONGODB_URL` / `MONGODB_DB`). Models are keyword-only dataclasses in
`src/app/models/__init__.py`, one kind each (`@model("reports")`) in the database `smart_lab_report`, one collection per kind
(`src/app/core/connections/app_db.py`). `src/app/core/db.py` maps them to documents (`_id` = the model's `id`, a 32-char hex UUID;
enums stored as their value; `date` as ISO text; timestamps UTC) and provides the session: changes stay in memory
until `commit()`, reads see the session's own unsaved changes, one Python object per document per session, links
(`report.patient`, `report.results`, …) read through the session in insertion order (`_seq`).
Indexes and unique keys (`users.email`, `reports.public_ref`) are created on start-up (`ensure_indexes`).

Uploaded files are **not stored**: they are read in memory and only the values are saved (`lab_results`).
There are no file, chunk, prescription, audit or ETL kinds (removed 2026-12-08; their data was deleted after a
backup).

```mermaid
erDiagram
    User ||--o{ Patient : owns
    Patient ||--o{ Report : has
    Report ||--o{ LabResult : has
    Report ||--o{ Consultation : has
```

## Kinds

### `users`
| Column | Type | Notes |
|---|---|---|
| id | str(32) PK | |
| email | str unique | |
| password_hash | str | argon2 |
| name | str | |
| role | enum `patient/staff/doctor/admin` | |
| registration_no | str? | doctors |
| hospital_ids | list[str] | hospitals a staff member or doctor works for (see `hospitals.md`) |
| created_at | datetime | |

### `patients`
id, owner_user_id → users, name, age, gender, height_cm, weight_kg, waist_cm?, phone?, email?,
diet_preference (`veg/nonveg/eggetarian/vegan`), region?, allergies (JSON list), is_pregnant, **consent_at** (required before upload), created_at.

### `reports`
| Column | Type | Notes |
|---|---|---|
| id | str(32) PK | internal |
| public_ref | str unique | shown on cover, e.g. `AGL-2026-000123` |
| patient_id | FK | |
| status | enum | `DRAFT → EXTRACTED → GENERATED → AWAITING_DOCTOR_REVIEW → DOCTOR_APPROVED` |
| package_name | str? | |
| problems | JSON list | problem codes from step 2 |
| problems_other | text? | free text, **not sent to AI** |
| current_medicines | text? | doctor/staff only, **not sent to AI** |
| activity_level | str | sedentary/light/moderate/active |
| language | str | `en` / `hi` |
| rules_snapshot | JSON? | `RulesResult`, frozen at generation |
| generated_at | datetime? | first generation |
| approved_at | datetime? | doctor approval → cover line **Consultation: Yes** (cleared on reopen) |
| downloaded_at | datetime? | first PDF download → cover line **Downloaded: Yes** |
| hospital_id | str? | hospital the report is for; `None` = standard branding (`hospitals.md`) |
| branding_snapshot | JSON? | the hospital's details copied at generation |
| print_template / print_template_at | JSON? / datetime? | the printing format of the last download |
| created_at / updated_at | datetime | |

### `lab_results`
id, report_id, analyte_code? (null = unmatched), raw_name, value?, value_text?, unit?, ref_low?, ref_high?,
ref_text?, sample_date?, source (`pdf_text/ocr/ai_structured/manual`), confirmed, is_current (False = previous report),
low_confidence, warnings (JSON list), row_order.

### `consultations`
id, report_id, output (JSON `ConsultationOutput`), input_hash (sha256 of de-identified input), model, prompt_version,
is_fallback, guard_triggered, doctor_edited, is_active, created_at. At most one active row per report.

### `ai_activity`
id, report_id, record (JSON `ActivityRecord`, `src/app/routers/api/schemas.py`), created_at. One row per AI step (advice
generation, quality review) for the staff "Request & Response" panel: our own typed input, the checked result, two
checks and a simple error. Built field by field, never from the provider's request or answer. Blocked advice is not
stored. Deleted with the report. Reports without rows get them rebuilt on reading (`src/app/services/ai/monitoring/activity.py`).

### `ai_usage`
id, report_id? (kept after the report is deleted, so tokens stay counted),
purpose (`consultation|extract|structure`), part?, provider, model, outcome, requests, input_tokens,
output_tokens, cached_input_tokens, latency_ms, created_at, request_id? (the `requestId` the client saw), provider_ids,
prompt_version?. Server-side only, never in a response. Counts only, no prompts or output.
See `docs/specs/ai-consultation.md` §9.

### `report_trace` (derived view)
One readable document per report (`_id` = report id), rebuilt by `make mongo-sync` (`scripts/mongo_sync.py`) from the
kinds above, plus latency entries written live by the app. Never holds password hashes. See the mongodb-tracing skill.

### Hospitals
`hospitals`, `hospital_labs`, `hospital_branding`, `hospital_accreditations`, `hospital_assets` and
`report_templates`: see `docs/specs/hospitals.md`.

## Deletion

Deleting a report hard-deletes its lab results, consultations and activity records. `ai_usage` rows stay. Deleting a patient cascades
to all their reports.

## Schema changes

- No migrations: add the field with a default to the model; documents saved before simply get that default
  when loaded. Renaming or removing a field needs a one-off script that updates the documents.
- A new query pattern used often → add an index in `src/app/core/db.py` `ensure_indexes()`.
- Update this doc in the same change.
