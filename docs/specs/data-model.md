# Spec — Data Model

SQLAlchemy 2 (typed `Mapped[...]`) in `app/models/__init__.py`, migrated with Alembic (`render_as_batch=True` for SQLite).
SQLite in development, PostgreSQL in production. IDs are 32-char hex UUIDs. Timestamps are UTC.

```mermaid
erDiagram
    User ||--o{ Patient : owns
    Patient ||--o{ Report : has
    Report ||--o{ UploadedFile : has
    Report ||--o{ LabResult : has
    UploadedFile ||--o{ LabResult : "extracted from"
    Report ||--o{ Consultation : has
    Report ||--o{ Prescription : has
    User ||--o{ Prescription : signs
    User ||--o{ AuditLog : performs
```

## Tables

### `users`
| Column | Type | Notes |
|---|---|---|
| id | str(32) PK | |
| email | str unique | |
| password_hash | str | argon2 |
| name | str | |
| role | enum `patient/staff/doctor/admin` | |
| registration_no | str? | doctors |
| signature_path | str? | encrypted storage key, doctors |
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
| generated_at / approved_at | datetime? | first generation; doctor approval |
| created_at / updated_at | datetime | |

### `uploaded_files`
id, report_id, original_name, mime_type, size_bytes, storage_key (encrypted blob), sha256, sample_date?,
is_current (False = previous report used for trends), extraction_method (`pdf_text/ocr`), created_at.

### `lab_results`
id, report_id, file_id?, analyte_code? (null = unmatched), raw_name, value?, value_text?, unit?, ref_low?, ref_high?,
ref_text?, sample_date?, source (`pdf_text/ocr/ai_structured/manual`), confirmed, is_current (False = previous report),
low_confidence, warnings (JSON list), row_order.

### `consultations`
id, report_id, output (JSON `ConsultationOutput`), input_hash (sha256 of de-identified input), model, prompt_version,
is_fallback, guard_triggered, doctor_edited, is_active, created_at. At most one active row per report.

### `ai_usage`
id, report_id? (plain indexed column, not a foreign key: tokens stay counted after a report is deleted),
purpose (`consultation|extract|structure`), part?, provider, model, outcome, requests, input_tokens,
output_tokens, cached_input_tokens, latency_ms, created_at. Counts only, no prompts or output.
See `docs/specs/ai-consultation.md` §9.

### `prescriptions`
id, report_id, doctor_id → users, items (JSON list of `{medicine, dose, frequency, duration, timing_with_food, instructions}`),
drug_food_caution?, doctor_name, registration_no, signature_path, signed_at?, created_at.

### `audit_logs`
id, actor_id?, action, entity_type, entity_id, diff (JSON, PHI-minimal), created_at. Append-only.

## Deletion

Deleting a report hard-deletes its files (storage + rows), lab results, consultations and prescriptions.
Audit log and `ai_usage` rows stay. Deleting a patient cascades to all their reports.

## Migrations

- After model changes: `uv run alembic revision --autogenerate -m "<msg>"`, review the script, `make migrate`.
- Update this doc in the same change.
