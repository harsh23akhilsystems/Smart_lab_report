# Spec — Roles, Doctor Review and Medicine Safety

## Roles

| Role | Can |
|---|---|
| `patient` | Create/view/delete **own** reports, upload, confirm values, download own PDF |
| `staff` | All patient actions for any patient of the clinic; regenerate advice; cannot prescribe or approve |
| `doctor` | View the review queue and any report; write prescriptions; edit diet/lifestyle text; approve & sign; regenerate advice |
| `admin` | Manage users and roles, view audit logs, delete reports. Cannot prescribe unless also a doctor (separate account) |

Auth: session cookie (Starlette `SessionMiddleware`, signed with `SECRET_KEY`, `httponly`, `secure` in prod,
`samesite=lax`), argon2 password hashes (`pwdlib`). Each route declares `Depends(require_role(...))`, and
object-level checks (`ensure_can_view(report, user)`) run on every report-scoped route. CSRF token on all
form POSTs.

## Report status machine

```
DRAFT ──extract──▶ EXTRACTED ──generate──▶ GENERATED ──(auto)──▶ AWAITING_DOCTOR_REVIEW ──approve──▶ DOCTOR_APPROVED
   ▲                    │                                                   ▲                              │
   └── re-upload ───────┘                       edit values / regenerate ───┘◀── doctor "reopen" ───────────┘
```

- `GENERATED` is transient. The generate action moves straight to `AWAITING_DOCTOR_REVIEW` after saving.
- Changing confirmed values after generation re-runs the rules and returns the report to `AWAITING_DOCTOR_REVIEW`, clearing approval (audit-logged).
- Only a `doctor` can transition into `DOCTOR_APPROVED`, or reopen from it.

## Doctor Dashboard (`/doctor`)

**Queue:** reports in `AWAITING_DOCTOR_REVIEW`, oldest first, with patient age/gender, out-of-range count, health score and problems.

**Review page** (`/doctor/reports/{id}`), single column:
1. Patient summary: age, gender, BMI, pregnancy flag, problems, **current medicines** (doctor/staff only).
2. Out-of-range table (same data as section 6) and a link to the full patient report preview.
3. **AI clinical considerations** panel, labelled with a badge: **"AI-generated, for clinician review only"**. Read-only.
4. **Prescription form** (structured, repeatable rows):
   `medicine` (text), `dose` (text), `frequency` (select: OD/BD/TDS/QID/HS/SOS/weekly/custom),
   `duration` (text), `timing_with_food` (select: empty stomach / before food / with food / after food / bedtime / n/a),
   `instructions` (text). Plus **drug–food caution** (textarea), e.g. "Take thyroid tablet empty stomach, 30–60 min before breakfast."
5. **Advice editor:** diet principles, meal plan, eat/avoid and lifestyle tips are editable. Saving creates a new
   active `Consultation` with `doctor_edited=True`. Form parsing, the medicine-guard warnings and the changed-field
   list live in `app/services/ai/doctor_edit.py`; the route only saves and audits.
6. **Approve & Sign:** confirmation modal → stores doctor name, registration number, `signed_at`, signature
   image (uploaded once on the doctor profile, PNG ≤ 500 KB) → status `DOCTOR_APPROVED`.

## Patient report: no prescription section

Section 14 "Doctor's Prescription" was removed from the patient report at the owner's request (2026-12-03).
The doctor can still save and sign a prescription (audited). The patient report never shows medicines; only
the drug–food caution appears in the diet section as "From your doctor". The disclaimer says the report
gives no medicine advice and not to start, stop or change any medicine on one's own.

## Medicine safety rules (mandatory)

1. The AI never names medicines, drugs or supplement doses in patient-facing text (prompt rule + guard; see `ai-consultation.md` §6).
2. Medicines are never shown in the patient report.
3. `doctorOnlyConsiderations` and current medicines are **never** passed into patient template contexts. Enforced by building
   the patient context from an allow-list (`report/context.py::build_patient_context`) and by a test that renders the patient
   report and asserts none of those strings appear.
4. Doctor-edited patient text still runs through the guard. Hits are shown to the doctor as warnings; doctors may override.

## Audit trail (`AuditLog`)

| Action | When | Diff |
|---|---|---|
| `prescription.create/update/delete` | any prescription row change | before/after item fields |
| `prescription.caution_update` | caution text change | before/after |
| `consultation.doctor_edit` | doctor saves advice | changed field paths |
| `consultation.regenerate` | regenerate advice | old/new consultation IDs |
| `report.approve` / `report.reopen` | status change | status before/after |
| `report.values_changed` | confirmed values edited after generation | analyte codes changed |
| `report.delete` | deletion | report ID only |

Each row stores `actor_id`, a UTC timestamp, the entity and the diff. Audit rows are append-only: there is no
update or delete route, and they are kept when a report is deleted (with PHI-free diffs).
