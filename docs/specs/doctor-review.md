# Spec — Roles, Doctor Review and Medicine Safety

## Roles

| Role | Can |
|---|---|
| `patient` | Create/view/delete **own** reports, upload, confirm values, download own PDF |
| `staff` | All patient actions for any patient of the clinic; regenerate advice; cannot approve |
| `doctor` | View the review queue and any report; edit diet/lifestyle text; approve; reopen; regenerate advice |
| `admin` | Manage users and roles, delete reports |

Auth: session cookie (Starlette `SessionMiddleware`, signed with `SECRET_KEY`, `httponly`, `secure` in prod,
`samesite=lax`), argon2 password hashes (`pwdlib`). Each route declares `Depends(require_role(...))`, and
object-level checks (`ensure_can_view(report, user)`) run on every report-scoped route. CSRF token on all
form POSTs.

## Report status machine

```
DRAFT ──upload──▶ EXTRACTED ──generate──▶ GENERATED ──(auto)──▶ AWAITING_DOCTOR_REVIEW ──approve──▶ DOCTOR_APPROVED
                                                  ▲                                                    │
                       edit values / regenerate ──┘◀──────────────── doctor "reopen" ───────────────────┘
```

- `GENERATED` is transient. The generate action moves straight to `AWAITING_DOCTOR_REVIEW` after saving.
- Changing confirmed values after generation re-runs the rules and returns the report to `AWAITING_DOCTOR_REVIEW`, clearing approval.
- Only a `doctor` can transition into `DOCTOR_APPROVED`, or reopen from it.

## Doctor Dashboard (`/doctor`)

**Queue:** reports in `AWAITING_DOCTOR_REVIEW`, oldest first, with patient age/gender, out-of-range count, health score and problems.

**Review page** (`/doctor/reports/{id}`), single column:
1. Patient summary: age, gender, BMI, pregnancy flag, problems, **current medicines** (doctor/staff only).
2. Out-of-range table (same data as section 6) and a link to the full patient report preview.
3. **AI clinical considerations** panel, labelled with a badge: **"AI-generated, for clinician review only"**. Read-only.
4. **Advice editor:** diet principles, meal plan, eat/avoid and lifestyle tips are editable. Saving creates a new
   active `Consultation` with `doctor_edited=True`. Form parsing, the medicine-guard warnings and the changed-field
   list live in `src/app/services/ai/advice/doctor_edit.py`; the route only saves.
5. **Approve:** confirmation → stores `approved_at` and the doctor's name and registration number on the profile
   → status `DOCTOR_APPROVED`. The patient report then shows **Consultation: Yes**.
   **Reopen** clears `approved_at` → **Consultation: No** until approved again.

## Patient report cover lines

- **Downloaded: Yes/No.** Yes once a PDF has been downloaded (`downloaded_at`, set on the first download, before the file is rendered).
- **Consultation: Yes/No.** Yes when a doctor has reviewed and approved the report (`status = DOCTOR_APPROVED`).

## Prescriptions and audit log: removed

Prescriptions, signatures and the audit log were removed at the owner's request (2026-12-08). The app keeps no
prescription data and writes no audit rows. The patient report never shows medicines, and the disclaimer says
not to start, stop or change any medicine on one's own.

## Medicine safety rules (mandatory)

1. The AI never names medicines, drugs or supplement doses in patient-facing text (prompt rule + guard; see `ai-consultation.md` §6).
2. Medicines are never shown in the patient report.
3. `doctorOnlyConsiderations` and current medicines are **never** passed into patient template contexts. Enforced by building
   the patient context from an allow-list (`report/context.py::build_patient_context`) and by a test that renders the patient
   report and asserts none of those strings appear.
4. Doctor-edited patient text still runs through the guard. Hits are shown to the doctor as warnings; doctors may override.
