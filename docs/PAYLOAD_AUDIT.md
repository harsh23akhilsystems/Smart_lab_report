# API payload audit — Smart Lab Report

Date: 2026-12-16. Code: branch `api-v1-envelope`, commit `6b9703f`. **No code was changed.**

How it was checked: the code was read, then suspected problems were tried in a test run with a temporary
database, a fake AI and synthetic people. Each finding says **Proven** (seen in the run) or **Read** (seen in
the code only). The real AI was not called.

## 1. Result

The outer layer is sound: one response format, strict request models, generic errors, no provider details, and
numbers and flags are always calculated by the server. The problems are behind it, in what happens to the data
**after** it is accepted.

| # | Priority | Problem | Evidence |
|---|---|---|---|
| P0-1 | Critical | An approved report can be changed and stays approved | Proven |
| P0-2 | Critical | `region` and `allergies` are free text and go to the AI as typed | Proven |
| P0-3 | High | A patient name can stay in the text sent to the AI reader | Proven |
| P0-4 | High | Quick report records consent that the server never received | Proven |
| P0-5 | High | Deleting a report leaves its `report_trace` copy | Proven |
| P0-6 | High | Height 50, weight 10 or waist 30 is accepted, then generate fails with a 500 | Proven |
| P1-1 | High | The doctor is not told that AI advice was blocked | Proven |
| P1-2 | High | Blocked AI drafts are not stored | Proven |
| P1-3 | High | Approval does not record who approved, or which advice | Proven |
| P1-4 | High | Six of the seven review scores are not real measurements | Proven |
| P1-5 | Medium | Saving step 4 loses where a value came from | Proven |
| P1-6 | Medium | Quick report skips the human check and mislabels scanned values | Read |
| P1-7 | Medium | `/reviews` does not run the same checks as a real report | Read |
| P2 | Medium / low | Naming, paging, dates, trace ids and versions: section 4 | Mixed |

## 2. How data moves

```text
Browser (React home, wizard.js, quick.js)          API client (X-API-Key)
        | camelCase JSON or form                          |
        v                                                 v
  FastAPI /api/v1  -- strict request model --> envelope {requestId, status, data|error, meta}
        |
        +-- upload --> pipeline.extract (PDF text, else OCR) --> ParsedRow
        |                    `-- lines not understood --> deidentify() --> AI reader --> rows
        v
  MongoDB: patients, reports, lab_results (snake_case)
        |
        v
  run_rules(RulesInput) --> RulesResult --> reports.rules_snapshot     <- every number and flag
        |
        v
  build_consultation_input() --> ConsultationInput (age, sex, BMI, diet, region, allergies, values)
        |
        v
  AI writer: 7-8 parallel parts --> merged ConsultationOutput --> postprocess --> medicine guard
        |
        v
  repair + code checks --> AI judge (JudgeOutput) --> AIResponseEvaluation --> gate: send or hold
        |                                                              hold = standard text is used
        v
  MongoDB: consultations (advice + evaluation), ai_usage (model, tokens, requestId)
        |
        v
  Jinja report page / PDF (patient allow-list)        doctor page --> approve --> reports.status
```

Organisation (LIS) data enters separately: `LIS_RESULT` (read only) → `CleanRecord` → `patients`, `reports`,
`lab_results` with `confirmed=false`. The ETL never calls the AI.

### What each AI role receives and returns

There is no agent framework. There are four kinds of AI call, all through `call_json()` (validate, one
corrective retry, then a safe fallback).

| Role | Input | Output model | Unknown keys | Extra guard |
|---|---|---|---|---|
| Quick reader (`extract_values.py`) | De-identified report text, up to 12,000 characters | `_Out` → `_Item` (`test, code, value, unit, low, high`) | Ignored | The number must be printed in the report |
| Wizard line reader (`structure.py`) | De-identified lines, up to 80 | `_Rows` → `_Row` (`name, value, unit, range`) | Ignored | **No such number check**; a person confirms the rows |
| Advice writer (`service.py`) | `ConsultationInput` JSON, the same to every part | `AdviceExplain`, `AdviceDiet`, `AdviceDayPlan`, `AdviceDietCards`, `AdviceNutrients`, `AdviceLifestyle`, `AdviceFoods` → `ConsultationOutput` | Refused | Postprocess, medicine guard, code checks |
| Judge (`llm_judge.py`) | Short text lines: patient, urgency, labs, advice | `JudgeOutput` → `JudgeFinding` | Refused | The judge never sets the decision |

**Are the schemas consistent?** All four are validated, so malformed AI output never reaches a patient. They
are not uniform: two readers do the same job with different field names and different guards, the writer uses
camelCase and the judge snake_case, and the readers ignore unknown keys while the others refuse them.

## 3. Main problems

### P0-1. An approved report can be changed and stays approved (Proven)

After a doctor approved a report, the patient account changed the name, age and sex with
`PUT /reports/{id}`, then sent `{"rows": []}` to `PUT /reports/{id}/results`. Both returned 200. Afterwards:

| | |
|---|---|
| Status | `DOCTOR_APPROVED`, same `approved_at` |
| Values in the database | 0 (the stored snapshot still has 16) |
| Report page | Shows the **new** name and "Consultation: Yes" |

`generate_report` withdraws approval correctly, but only if someone presses generate. A doctor's own advice edit
also leaves the report approved.

**Fix:** any change to details or results of a generated report returns it to `AWAITING_DOCTOR_REVIEW` and
clears `approved_at`, in one shared function. Refuse an empty `rows` list. Show the patient details that were
approved, saved with the snapshot.

### P0-2. Free text reaches the AI (Proven)

`region` (60 characters) and `allergies` (40 each) are typed freely and copied into `ConsultationInput`. The run
sent this to the AI writer:

```json
{"region": "call 98765 43210", "allergies": ["ask asha verma 9876543210"]}
```

This breaks project Rule 3. `problemsOther` and `currentMedicines` were correctly **not** sent. The judge gets
allergies but not region. `POST /reviews` has the same gap for `allergies`.

**Fix:** map `region` to a fixed list. Match allergies to known foods and send only the matches; keep the typed
text for the doctor. If an allergy is not recognised, send only "other allergy: doctor to check", so safety
information is not silently lost.

### P0-3. A name can stay in the text for the AI reader (Proven)

`deidentify()` removes labelled lines and the name it is given. If the name typed in the form differs from the
printed one, an unlabelled line survives. With "Test Person" typed, this text would be sent:

```text
ASHA VERMA  34 Y / F
Collected: 12/03/2026 10:15
Attendant Ravi Verma
Sunrise Diagnostics, Pune
TSH 13.4 uIU/mL 0.4-4.0
```

**Fix:** send only lines that look like results (contain a number and a known test name or unit) instead of
removing known identifiers. Until then, mask both the typed and the printed names, and drop age/sex and date lines.

### P0-4. Consent is recorded but never received (Proven)

The quick form has a consent box. React checks it, then removes it before sending
(`QuickReportPage.tsx:46`), and the API has no consent field. `quick.py` still writes
`consent_at = now` for every request, including one from an API client that never mentioned consent.

**Fix:** require `consent=true` in the quick-report form and store the version of the consent text. Send it from
both forms in the same change.

### P0-5. Deleted reports leave a copy (Proven)

`delete_report` does not touch `report_trace`, which holds name, age, sex and values after `make mongo-sync`.
The copy goes away only when that command is run again. A successful response to an `Idempotency-Key` request
also stays in server memory for up to an hour.

**Fix:** delete the `report_trace` document in `delete_report`, and clear that user's idempotency entries. Better
still, stop copying the name into `report_trace`.

### P0-6. Limits that disagree (Proven)

| Field | `WizardDetails` allows | `PatientInput` (rules engine) allows | Result |
|---|---|---|---|
| `heightCm` | from 50 | above 50 | 50 → 500 on generate |
| `weightKg` | from 10 | above 10 | 10 → 500 |
| `waistCm` | from 30 | above 30 | 30 → 500 |
| `age` from the LIS | up to 130 | up to 120 | 121–130 is refused by the rules engine |

**Fix:** define each limit once (`Annotated` types such as `HeightCm`) and use it in all models.

### P1-1. The doctor does not see that advice was blocked (Proven)

When the judge blocked the advice, the doctor page showed no decision and said "AI was unavailable; standard
guidance was used". That is wrong: the AI answered and was blocked for safety.

**Fix:** show the decision and findings on the doctor page. If the code checks block the advice, the stored
record has no scores and `GET …/review` answers 404, so a blocked report looks like one that was never reviewed (Read).

### P1-2. Are AI drafts immutable? (Proven)

Partly. A regeneration or a doctor edit adds a new `consultations` row and keeps the old one. Two gaps:

- **A blocked draft is thrown away.** `output` then holds the standard text while `evaluation` describes the
  missing draft. `GET …/review` therefore reports on text that nobody can look up.
- A doctor's edit does not say which draft it came from or who wrote it, and has no evaluation.

**Fix:** see `ai_drafts` in section 7.

### P1-3. Approval and audit log (Proven)

| Needed | Stored today |
|---|---|
| Approved or not, and when | Yes: `status`, `approved_at` |
| Who approved | **No.** The specification (`doctor-review.md`) says it is stored |
| Which advice and which values were approved | **No** |
| History of approve and reopen | **No.** Reopen clears `approved_at` |
| Who edited, generated, viewed or deleted | **No** |

The audit log was removed at the owner's request (2026-12-08), so its absence is a decision and not a bug.
Recording the approver and the approved version can be done without bringing the full log back.

### P1-4. Review scores look more exact than they are (Proven)

The judge returns only `patient_safety` and one yes/no, `others_ok`. The other six scores are filled in: 10 for
yes, 6 for no, then lowered by findings. In the run, a critical "Unsafe diet" finding gave
`clinicalAccuracy: 1` but left `patientSafety: 9`, because every judge finding counts against clinical accuracy.
`missingInformation` is always empty, because nothing ever fills it.

**Fix:** either ask the judge for all seven scores (more tokens, a new judge prompt version), or keep the fields and
add `scoreSource: "measured" | "derived"` to each. Count judge findings against the right dimension.

### P1-5. Saving step 4 loses information (Proven)

`PUT …/results` deletes all rows and inserts new ones. In the run, 16 of 16 printed range texts were lost and no row
id survived, although the request sends `id`. `warnings` and `lowConfidence` are not saved either. An
unknown `analyteCode` silently became `null`, the client may set `source` freely, and a sample date in 2099 and
the same test twice were accepted.

**Fix:** update rows by `id`; keep `source`, `ref_text`, warnings and confidence from the server; return 400 for an
unknown code, a future date or a duplicate current test; record `edited_by_user` when a value differs.

### P1-6. Quick report trusts unchecked values (Read)

It saves every value with `confirmed=true` although nobody confirmed it. The source is always `pdf_text`, even for
a scanned photo read by OCR (`ReadFile.method` exists but is never used), and `low_confidence` is not passed on.

**Fix:** store the true source and confidence, and add `confirmation: "user" | "auto"`. Show low-confidence values to
the doctor.

### P1-7. `/reviews` is a different pipeline (Read)

A real report goes through repair, code checks and the gate before and after the judge. `POST /reviews` goes straight
to the judge, so the same values can get a different verdict. **Fix:** call `review_output()` in both.

## 4. Consistency, naming and unnecessary data

| # | Finding | Suggestion |
|---|---|---|
| P2-1 | `GET /reports` stops at 200 without saying so | Add `limit`, `cursor` and `nextCursor`; keep `reports` |
| P2-2 | `createdAt` is `2026-12-16T12:01:06.901000+00:00`, `meta.timestamp` is `2026-12-16T12:01:06Z` | One UTC format, typed as `datetime` in the schema |
| P2-3 | A doctor can list reports, but `GET /reports/{id}` gives 404 | Allow viewing; keep editing closed |
| P2-4 | `POST /reports` returns 200, upload returns 201 | Use 201 for both |
| P2-5 | The same idea has different names: `gender` / `sex`; `code` / `analyteCode` / `test`; `refLow`+`refHigh` / `range` / `low`+`high`; `value` / `valueText` / `value_text` | Standardise inside the code first. Public `v1` names stay until `v2` |
| P2-6 | `requestId` is stored only in `ai_usage`, not in `consultations`, `report_trace` or `reports` | Store it in all three |
| P2-7 | `ai_usage` has no prompt version for `structure` calls | Give that prompt a version |
| P2-8 | Advice has `prompt_version`, rules have `engine_version`, evaluations have `evaluation_version`, but stored documents have no `schema_version`, and `engine_version` is never compared | Add `schema_version` with a default of 1 |
| P2-9 | Confidence is only yes/no (`lowConfidence`). AI-read values have a warning but no confidence. `warnings` codes are not listed in the schema | Keep the OCR percentage; publish the warning codes as an enum |
| P2-10 | `AIResponseInput` copies all advice, labs and context, but only its `report_id` is used | Keep it as the validated judge input, or remove it |
| P2-11 | Duplicated: `MealPlan.items` and `dishes`; `borderline` and `borderlineSummary`; advice scores stored in both `evaluation` and `evaluation.gate` | Keep reading old documents; write one form |
| P2-12 | Every advice part receives the full patient input, 7–8 times per report | Send each part only what its rules use. Measure before and after: kidney and allergy data must stay in all diet parts |
| P2-13 | Upload returns every row of the report, not only the new file's | Return only new rows in `v2` |
| P2-14 | 429 and 503 have no `Retry-After`. Clients cannot tell which errors are worth retrying | Add the header |
| P2-15 | `PROCESSING_FAILED` covers unreadable file, two patients in one file and no values. Only the text differs | Add a stable `details[].issue` code |
| P2-16 | One save writes several documents without a transaction, and the last writer wins | Add a `version` number to `reports`; use a transaction where MongoDB is a replica set |
| P2-17 | `GET /reports/{id}/review` has no `riskLevel`, reviewed-at time or "needs a person" flag | Add as optional fields |

### Already good

- Unknown request fields are refused; a client's `status` gets a 400.
- The server calculates every flag and number. The AI cannot change them.
- Error answers do not repeat submitted values. Two small exceptions: a test name in a range error and the file name in an unreadable-upload error.
- Every AI answer is validated, retried once, then replaced by reviewed text.
- Doctor-only notes are dropped before the judge and before the patient page.
- Advice is never reused between two patients.
- Model, tokens, provider id and prompt version stay on the server.


## 5. Every JSON endpoint

All examples were captured from a test run of this code (temporary database, fake AI, synthetic people); long lists are cut. Common to all:

- **Headers in:** session cookie + `X-CSRF-Token`, or `X-API-Key`. Optional `Idempotency-Key` on POST.
- **Headers out:** `X-Request-Id` (same as `requestId`), `Cache-Control: no-store`.
- **Envelope:** `Success[T]` or `Failure` from `src/app/routers/api/envelope.py`.
- A 500 can happen anywhere and always has the same generic text.

### POST /api/v1/quick-report

| | |
|---|---|
| Sent by | React home screen (`frontend/src/lib/api.ts`), plain form (`quick.js`) |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | patient, staff, admin |
| Request schema | multipart form: `file`, `text`, `name`, `age`, `gender`, `heightCm`, `weightKg`, `dietPreference`, `problems` (no Pydantic model; `Form()` parameters) |
| Response schema | `QuickReport` |
| Error statuses | 400, 401, 403, 422, 429 |
| Data flow | Form → file read in memory → built-in parser → AI reader for what is missing (de-identified text) → `patients`, `reports`, `lab_results` → rules engine → AI writer → code checks → judge → `consultations`, `ai_usage` → `{url}` → browser opens `/report/{id}`. |

**Request** (multipart form)

```text
text=TSH 13.4\nLDL 184 mg/dL
```

**Success, 200**

```json
{
  "requestId": "req_c1ee099c307beb27",
  "status": "success",
  "data": {
    "url": "/report/48e3ec46ae32439c913d2363887bd51c",
    "found": 2,
    "readByAi": 0,
    "messages": [],
    "patient": {
      "name": "Patient",
      "age": null,
      "gender": "unknown"
    }
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:08Z"
  }
}
```

**Error, 422**

```json
{
  "requestId": "req_2b445646f57b6efa",
  "status": "error",
  "error": {
    "code": "PROCESSING_FAILED",
    "message": "No test values were found. Try a clearer file, or type values like “TSH 13.4” (one per line).",
    "details": []
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### GET /api/v1/catalog

| | |
|---|---|
| Sent by | Wizard step 4 |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | any signed-in user |
| Request schema | none |
| Response schema | `Catalog` → `Analyte` |
| Error statuses | 401, 429 |
| Data flow | `src/app/data/analytes.json` → response. No database, no AI. |

**Request:** no body.

**Success, 200**

```json
{
  "requestId": "req_8eb1ecd3aaea37b5",
  "status": "success",
  "data": {
    "analytes": [
      {
        "code": "HB",
        "name": "Haemoglobin",
        "unit": "g/dL",
        "group": "cbc",
        "qualitative": false
      },
      "… 81 more"
    ]
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:06Z"
  }
}
```

**Error, 401**

```json
{
  "requestId": "req_27d2f50086fbf82f",
  "status": "error",
  "error": {
    "code": "UNAUTHORIZED",
    "message": "Please sign in.",
    "details": []
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### GET /api/v1/problems

| | |
|---|---|
| Sent by | No screen calls it (pages get the list from Jinja); external clients |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | any signed-in user |
| Request schema | none |
| Response schema | `Problems` → `Problem` |
| Error statuses | 401, 429 |
| Data flow | Constant `PROBLEMS` → response. |

**Request:** no body.

**Success, 200**

```json
{
  "requestId": "req_428f27be1dc27bee",
  "status": "success",
  "data": {
    "problems": [
      {
        "code": "thyroid",
        "label": "Thyroid"
      },
      "… 17 more"
    ]
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:06Z"
  }
}
```

**Error, 401**

```json
{
  "requestId": "req_0c7a28effd654e2c",
  "status": "error",
  "error": {
    "code": "UNAUTHORIZED",
    "message": "Please sign in.",
    "details": []
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### POST /api/v1/reports

| | |
|---|---|
| Sent by | Wizard step 2 |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | patient, staff, admin |
| Request schema | `WizardDetails` |
| Response schema | `ReportCreated` |
| Error statuses | 400, 401, 403, 429 |
| Data flow | JSON → `WizardDetails` → `patients` + `reports` (status `DRAFT`) → id and reference. |

**Request**

```json
{
  "name": "Sample Patient A",
  "age": 70,
  "gender": "female",
  "heightCm": 152,
  "weightKg": 62.6,
  "waistCm": 92,
  "phone": "9000000000",
  "email": "sample@example.com",
  "dietPreference": "veg",
  "region": "North Indian",
  "allergies": [],
  "isPregnant": false,
  "consent": true,
  "language": "en",
  "packageName": "Full Body Checkup",
  "problems": [
    "thyroid",
    "… 1 more"
  ],
  "problemsOther": "",
  "currentMedicines": "(synthetic medicine list)",
  "activity": "light"
}
```

**Success, 200**

```json
{
  "requestId": "req_09b0b72cfef38236",
  "status": "success",
  "data": {
    "id": "53784348d86e41a79accbb626755589d",
    "publicRef": "AGL-2026-687302"
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:06Z"
  }
}
```

**Error, 400**

```json
{
  "requestId": "req_ab70354c45677fff",
  "status": "error",
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Some fields are invalid.",
    "details": [
      {
        "field": "age",
        "issue": "must be a whole number"
      },
      {
        "field": "status",
        "issue": "is not a known field"
      }
    ]
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### GET /api/v1/reports

| | |
|---|---|
| Sent by | External clients (the HTML list is `/reports`) |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | any signed-in user |
| Request schema | none |
| Response schema | `ReportList` → `ReportListItem` |
| Error statuses | 401, 429 |
| Data flow | `reports` (own ones for a patient; newest 200) → response. |

**Request:** no body.

**Success, 200**

```json
{
  "requestId": "req_d838de59cc180270",
  "status": "success",
  "data": {
    "reports": [
      {
        "id": "53784348d86e41a79accbb626755589d",
        "publicRef": "AGL-2026-687302",
        "status": "AWAITING_DOCTOR_REVIEW",
        "createdAt": "2026-12-16T12:01:06.901000+00:00"
      }
    ]
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:07Z"
  }
}
```

**Error, 401**

```json
{
  "requestId": "req_d40e4614bfaef954",
  "status": "error",
  "error": {
    "code": "UNAUTHORIZED",
    "message": "Please sign in.",
    "details": []
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### GET /api/v1/reports/{report_id}

| | |
|---|---|
| Sent by | Wizard, when a draft is resumed |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | owner, staff, admin (doctor gets 404, see P2-3) |
| Request schema | none |
| Response schema | `ReportDraft` → `ReportDetails`, `ResultRow` |
| Error statuses | 401, 404, 429 |
| Data flow | `patients` + `reports` + `lab_results` → response. |

**Request:** no body.

**Success, 200**

```json
{
  "requestId": "req_1ee2a14f4d56bbbf",
  "status": "success",
  "data": {
    "id": "53784348d86e41a79accbb626755589d",
    "status": "EXTRACTED",
    "details": {
      "name": "Sample Patient A",
      "age": 70,
      "gender": "female",
      "heightCm": 153.0,
      "weightKg": 62.6,
      "waistCm": 92.0,
      "phone": "9000000000",
      "email": "sample@example.com",
      "dietPreference": "veg",
      "region": "North Indian",
      "allergies": [],
      "isPregnant": false,
      "consent": true,
      "language": "en",
      "packageName": "Full Body Checkup",
      "problems": [
        "high_cholesterol",
        "… 1 more"
      ],
      "problemsOther": null,
      "currentMedicines": "(synthetic medicine list)",
      "activity": "light"
    },
    "rows": [
      {
        "id": "8b00c03bb598413b8e450be4b313d73e",
        "analyteCode": "HB",
        "rawName": "Haemoglobin (Hb)",
        "value": 12.6,
        "valueText": null,
        "unit": "g/dL",
        "refLow": 12.0,
        "refHigh": 15.0,
        "sampleDate": "2026-11-20",
        "isCurrent": true,
        "source": "pdf_text",
        "lowConfidence": false,
        "warnings": [],
        "confirmed": false
      },
      "… 16 more"
    ]
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:07Z"
  }
}
```

**Error, 404**

```json
{
  "requestId": "req_28f4f59ba804059f",
  "status": "error",
  "error": {
    "code": "NOT_FOUND",
    "message": "Not found.",
    "details": []
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### PUT /api/v1/reports/{report_id}

| | |
|---|---|
| Sent by | Wizard, when details are changed |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | owner, staff, admin |
| Request schema | `WizardDetails` |
| Response schema | `ReportSaved` |
| Error statuses | 400, 401, 403, 404, 429 |
| Data flow | JSON → overwrites `patients` and `reports` fields. Does not look at the report status (P0-1). |

**Request**

```json
{
  "name": "Sample Patient A",
  "age": 70,
  "gender": "female",
  "heightCm": 153,
  "weightKg": 62.6,
  "waistCm": 92,
  "phone": "9000000000",
  "email": "sample@example.com",
  "dietPreference": "veg",
  "region": "North Indian",
  "allergies": [],
  "isPregnant": false,
  "consent": true,
  "language": "en",
  "packageName": "Full Body Checkup",
  "problems": [
    "thyroid",
    "… 1 more"
  ],
  "problemsOther": "",
  "currentMedicines": "(synthetic medicine list)",
  "activity": "light"
}
```

**Success, 200**

```json
{
  "requestId": "req_e437c86515a16108",
  "status": "success",
  "data": {
    "id": "53784348d86e41a79accbb626755589d"
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:06Z"
  }
}
```

**Error, 400**

```json
{
  "requestId": "req_262a766822f9d841",
  "status": "error",
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Some fields are invalid.",
    "details": [
      {
        "field": "body",
        "issue": "Consent is required before uploading a report"
      }
    ]
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### POST /api/v1/reports/{report_id}/upload

| | |
|---|---|
| Sent by | Wizard step 3, once per file |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | owner, staff, admin |
| Request schema | multipart form: `file`, `isCurrent`, `sampleDate` |
| Response schema | `UploadResult` → `ResultRow` |
| Error statuses | 400, 401, 403, 404, 422, 429 |
| Data flow | File in memory → `pipeline.extract` → unread lines to the AI (de-identified) → `lab_results` with `confirmed=false` → status `EXTRACTED` → rows to check. |

**Request** (multipart form)

```text
file=<lab.pdf>
isCurrent=true        (optional, default true)
sampleDate=2026-11-20 (optional)
```

**Success, 201**

```json
{
  "requestId": "req_b4821a3ec3b7d129",
  "status": "success",
  "data": {
    "name": "lab.pdf",
    "found": 17,
    "messages": [],
    "rows": [
      {
        "id": "8b00c03bb598413b8e450be4b313d73e",
        "analyteCode": "HB",
        "rawName": "Haemoglobin (Hb)",
        "value": 12.6,
        "valueText": null,
        "unit": "g/dL",
        "refLow": 12.0,
        "refHigh": 15.0,
        "sampleDate": "2026-11-20",
        "isCurrent": true,
        "source": "pdf_text",
        "lowConfidence": false,
        "warnings": [],
        "confirmed": false
      },
      "… 16 more"
    ]
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:07Z"
  }
}
```

**Error, 400**

```json
{
  "requestId": "req_c1270e8af807983e",
  "status": "error",
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Please upload a PDF, JPG or PNG file.",
    "details": [
      {
        "field": "file",
        "issue": "Please upload a PDF, JPG or PNG file."
      }
    ]
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### PUT /api/v1/reports/{report_id}/results

| | |
|---|---|
| Sent by | Wizard step 4 |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | owner, staff, admin |
| Request schema | `ResultsIn` → `ResultRowIn` |
| Response schema | `ResultsSaved` |
| Error statuses | 400, 401, 403, 404, 429 |
| Data flow | JSON → deletes all `lab_results` of the report → inserts the rows with `confirmed=true`. |

**Request**

```json
{
  "rows": [
    {
      "id": "8b00c03bb598413b8e450be4b313d73e",
      "analyteCode": "HB",
      "rawName": "Haemoglobin (Hb)",
      "value": 12.6,
      "valueText": null,
      "unit": "g/dL",
      "refLow": 12.0,
      "refHigh": 15.0,
      "sampleDate": "2026-11-20",
      "isCurrent": true,
      "source": "manual"
    },
    "… 16 more"
  ]
}
```

**Success, 200**

```json
{
  "requestId": "req_85bb4fef7dedc75a",
  "status": "success",
  "data": {
    "saved": 17
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:07Z"
  }
}
```

**Error, 400**

```json
{
  "requestId": "req_6d6d8e506c4d8025",
  "status": "error",
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Some fields are invalid.",
    "details": [
      {
        "field": "rows[0].value",
        "issue": "must be a number"
      },
      {
        "field": "rows[0].status",
        "issue": "is not a known field"
      },
      {
        "field": "rows[1]",
        "issue": "LDL: range low must be below range high"
      }
    ]
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### POST /api/v1/reports/{report_id}/generate

| | |
|---|---|
| Sent by | Wizard, last step |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | owner, staff, admin |
| Request schema | none |
| Response schema | `ReportLink` |
| Error statuses | 401, 403, 404, 422, 429, 500 |
| Data flow | `lab_results` → `RulesInput` → `RulesResult` (saved as `rules_snapshot`) → `ConsultationInput` → AI → judge → `consultations` → status `AWAITING_DOCTOR_REVIEW`. |

**Request:** no body.

**Success, 200**

```json
{
  "requestId": "req_481755c923ccb7d8",
  "status": "success",
  "data": {
    "url": "/report/53784348d86e41a79accbb626755589d"
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:07Z"
  }
}
```

**Error, 422**

```json
{
  "requestId": "req_011fbf62f7bc6a53",
  "status": "error",
  "error": {
    "code": "PROCESSING_FAILED",
    "message": "Please confirm at least one current test result before generating.",
    "details": []
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### POST /api/v1/reports/{report_id}/regenerate-advice

| | |
|---|---|
| Sent by | External clients (the report page uses the form version) |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | staff, doctor, admin |
| Request schema | none |
| Response schema | `ReportLink` |
| Error statuses | 401, 403, 404, 422, 429 |
| Data flow | As generate, but skips the cache. The old advice row is kept with `is_active=false`. |

**Request:** no body.

**Success, 200**

```json
{
  "requestId": "req_bca76e84489df652",
  "status": "success",
  "data": {
    "url": "/report/9b2bcd9dafb7449ca1cc18292a1785b7"
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:08Z"
  }
}
```

**Error, 403**

```json
{
  "requestId": "req_30761b43f1aae8bb",
  "status": "error",
  "error": {
    "code": "FORBIDDEN",
    "message": "You do not have access to this page.",
    "details": []
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### DELETE /api/v1/reports/{report_id}

| | |
|---|---|
| Sent by | External clients (the report page uses the form version) |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | owner, staff, admin |
| Request schema | none |
| Response schema | `ReportDeleted` |
| Error statuses | 401, 403, 404, 429 |
| Data flow | Deletes `reports`, `lab_results`, `consultations`, and the patient when no report is left. `report_trace` stays (P0-5). |

**Request:** no body.

**Success, 200**

```json
{
  "requestId": "req_f8ae9a9eb5164e0b",
  "status": "success",
  "data": {
    "id": "48e3ec46ae32439c913d2363887bd51c",
    "deleted": true
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:08Z"
  }
}
```

**Error, 404**

```json
{
  "requestId": "req_c81bffc84c9bbfc7",
  "status": "error",
  "error": {
    "code": "NOT_FOUND",
    "message": "Not found.",
    "details": []
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### GET /api/v1/reports/{report_id}/review

| | |
|---|---|
| Sent by | External clients; no screen shows it |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | staff, doctor, admin |
| Request schema | none |
| Response schema | `ReviewData` → `Review`, `ReviewScores`, `ReviewFinding` |
| Error statuses | 401, 403, 404, 429 |
| Data flow | `consultations.evaluation` → `AIResponseEvaluation` → `to_review()` → response. |

**Request:** no body.

**Success, 200**

```json
{
  "requestId": "req_f06fcdc8e56b2c24",
  "status": "success",
  "data": {
    "review": {
      "verdict": "pass",
      "scores": {
        "clinicalAccuracy": 10,
        "factualConsistency": 10,
        "evidenceSupport": 10,
        "hallucination": 10,
        "completeness": 10,
        "patientSafety": 9,
        "clarity": 10
      },
      "findings": [],
      "unsupportedClaims": [],
      "missingInformation": [],
      "summary": "Result: pass, no findings."
    }
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:08Z"
  }
}
```

**Error, 404**

```json
{
  "requestId": "req_aabec75025ea002a",
  "status": "error",
  "error": {
    "code": "NOT_FOUND",
    "message": "Not found.",
    "details": []
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### POST /api/v1/reviews

| | |
|---|---|
| Sent by | External clients |
| Handled by | `src/app/routers/api/v1/reports.py` |
| Allowed roles | staff, doctor, admin |
| Request schema | `ReviewRequest` → `ReviewPatient`, `ReviewLab`, `ReviewOptions` |
| Response schema | `ReviewData` |
| Error statuses | 400, 401, 403, 429, 503 |
| Data flow | JSON → rules engine → AI writer → judge → response. Saves only `ai_usage`. |

**Request**

```json
{
  "patient": {
    "age": 34,
    "sex": "female",
    "dietPreference": "veg",
    "activity": "moderate",
    "allergies": []
  },
  "labs": [
    {
      "code": "WBC",
      "value": 3.4,
      "unit": "10^3/µL",
      "range": "4-11"
    },
    "… 2 more"
  ],
  "options": {
    "language": "en"
  }
}
```

**Success, 200**

```json
{
  "requestId": "req_efdbd7b2f0c79ddc",
  "status": "success",
  "data": {
    "review": {
      "verdict": "pass",
      "scores": {
        "clinicalAccuracy": 10,
        "factualConsistency": 10,
        "evidenceSupport": 10,
        "hallucination": 10,
        "completeness": 10,
        "patientSafety": 9,
        "clarity": 10
      },
      "findings": [],
      "unsupportedClaims": [],
      "missingInformation": [],
      "summary": "Result: pass, no findings."
    }
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:08Z"
  }
}
```

**Error, 503**

```json
{
  "requestId": "req_90055ee4abd9ace5",
  "status": "error",
  "error": {
    "code": "SERVICE_UNAVAILABLE",
    "message": "The service is temporarily unavailable. Please try again.",
    "details": []
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

**Error, 400 (validation error)**

```json
{
  "requestId": "req_6dc9dd3b98447f2d",
  "status": "error",
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Some fields are invalid.",
    "details": [
      {
        "field": "labs[0].value",
        "issue": "must be a number"
      }
    ]
  },
  "meta": {
    "apiVersion": "v1",
    "timestamp": "2026-12-16T12:01:54Z"
  }
}
```

### GET /healthz

Outside `/api/v1`, no sign-in, used by the container check. Schema: `Health`. Data:
`{"healthy": true}` in the normal envelope. It does not check MongoDB, so it can say healthy while the database is down.

## 6. Pages and forms (not part of the JSON API)

These answer with HTML, a redirect or a PDF. Errors are an HTML page in a browser, and the JSON error envelope
for a client that does not accept HTML. None has a Pydantic request model; "form" means plain form fields.

| Endpoint | Request | Success | Roles |
|---|---|---|---|
| `GET /`, `GET /reports` | `report`, `mode` (query, `/` only) | HTML | signed in (`/` also shows a public page) |
| `GET /login`, `GET /register` | `next` | HTML | public |
| `POST /login` | form `email, password, next` | 303; 400 page on a wrong password | public |
| `POST /register` | form `name, email, password` | 303; 400 page | public |
| `POST /logout`, `POST /switch-role` | form; `role` | 303 | signed in; `switch-role` only when sign-in is off |
| `POST /demo/sample-report` | – | 303 to the report | signed in |
| `GET /report/{id}`, `…/print`, `…/body-map` | `lang`, `style` | HTML / SVG | owner, staff, doctor, admin |
| `GET /report/{id}/download` → `GET /files/report/{token}` | signed 5-minute token | 303, then PDF | same user |
| `GET /report/{id}/ai-calls` | – | JSON **without** the envelope; raw AI calls; 404 unless `AI_INSPECTOR=true` in development | see code |
| `POST /api/reports/{id}/regenerate-advice` | form | 303 | staff, doctor, admin |
| `POST /api/reports/{id}/delete` | form | 303 | owner, staff, admin |
| `GET /doctor`, `GET /doctor/reports/{id}`, `GET /doctor/profile` | – | HTML | doctor |
| `POST /doctor/reports/{id}/advice` | form: one text box per section, lines split with `::` | 303 | doctor |
| `POST /doctor/reports/{id}/approve` | – | 303; 409 if not waiting | doctor with a registration number |
| `POST /doctor/reports/{id}/reopen` | – | 303; 409 if not approved | doctor |
| `POST /doctor/profile` | form `name, registration_no` | 303 | doctor |
| `GET /admin/parameters` | – | HTML, secrets hidden | admin |
| `GET /lis` | `q, page` | HTML | staff, doctor, admin |
| `POST /lis/orders/{order_id}/generate` | form `q, page` | 303 | staff, admin |
| `POST /lis/sync` | – | 303 | staff, admin |
| `GET /theme-preview`, `…/off` | `next` | 303 (development only) | – |

**Doctor approval flow:** doctor page → `POST …/approve` → `reports.status = DOCTOR_APPROVED`, `approved_at = now` →
303 to `/doctor?msg=Report+approved` → the patient page shows "Consultation: Yes". Wrong state, captured:

```json
{"status": "error", "error": {"code": "CONFLICT", "message": "Only approved reports can be reopened.", "details": []}}
```

(shortened: `requestId` and `meta` are also present). There is no JSON endpoint for approval or advice edits, so an external doctor app cannot be built on `/api/v1` yet.

## 7. Suggested target

Everything here can be added without changing existing documents or `v1` field names.

**Stored records (new optional fields, old documents keep working):**

```text
reports        + version, approved_by_user_id, approved_consultation_id, approved_snapshot_hash, schema_version
consultations  + request_id, parent_id, author ("ai" | "fallback" | "doctor"), author_user_id, schema_version
lab_results    + confirmation ("user" | "auto"), confidence, edited_by_user
ai_drafts      new: every AI draft, insert only, never updated: report_id, request_id, output, evaluation,
               prompt_version, model, created_at. Deleted with the report.
```

**Suggested approval record. This does not exist today:**

```json
{
  "reportId": "53784348d86e41a79accbb626755589d",
  "decision": "approved",
  "approvedBy": "<doctor user id>",
  "consultationId": "<the exact advice version>",
  "snapshotHash": "<hash of the approved values and patient details>",
  "at": "2026-12-16T12:01:07Z"
}
```

**Order of work:**

1. **Safety and privacy:** P0-1 to P0-6, each a small change with a test.
2. **Doctor's view of AI decisions:** P1-1, P1-2, P1-3.
3. **Data quality:** P1-4 to P1-7.
4. **Consistency:** P2, mostly optional fields. Renames wait for `/api/v2`.

`docs/openapi.yaml`, `docs/specs/data-model.md` and `docs/specs/doctor-review.md` must change together with the code.

**Decisions for the owner:**

1. Should editing an approved report withdraw approval automatically, or be blocked until a doctor reopens it?
   Suggested: withdraw automatically.
2. Should who-did-what records come back, at least for approve, reopen and edit? They were removed on request.
   Suggested: approval records only.
3. May blocked AI drafts be stored for the doctor? They can contain unsafe text, so never for patients.

## 8. Every Pydantic model

**Envelope, `src/app/routers/api/envelope.py`**

| Model | Purpose |
|---|---|
| `CamelModel` | Base: camelCase JSON, unknown fields refused |
| `Success[T]`, `Failure` | The two response shapes |
| `Meta`, `ErrorBody`, `ErrorDetail` | API version and time; error code and text; one invalid field |

**API responses and review request, `src/app/routers/api/schemas.py`**

| Model | Purpose |
|---|---|
| `Health` | Health check |
| `QuickReport`, `PatientSummary` | Result of the one-step report |
| `Analyte`, `Catalog` | Supported tests |
| `Problem`, `Problems` | Health problem choices |
| `ReportCreated`, `ReportSaved`, `ReportDeleted`, `ReportLink`, `ResultsSaved` | Short confirmations |
| `ReportListItem`, `ReportList` | Report list |
| `ReportDraft`, `ReportDetails`, `ResultRow` | A report as the wizard edits it |
| `UploadResult` | Rows after one upload |
| `ReviewRequest`, `ReviewPatient`, `ReviewLab`, `ReviewOptions` | Values to review; no name or contact fields |
| `ReviewData`, `Review`, `ReviewScores`, `ReviewFinding` | Public view of the evaluation |

**Wizard requests, `src/app/schemas/__init__.py`**

| Model | Purpose |
|---|---|
| `_In` | Base: camelCase, unknown fields refused, spaces trimmed |
| `WizardDetails` | Patient and health details (steps 1–2) |
| `ResultsIn`, `ResultRowIn` | Confirmed values (step 4) |

**Rules engine, `src/app/services/rules/`**

| Model | Purpose |
|---|---|
| `_M`, `_Strict` | Strict bases |
| `RulesInput`, `PatientInput`, `ResultInput` | Input |
| `RulesResult` | Full output, saved as `rules_snapshot` |
| `EvaluatedResult`, `Trend`, `HistoryPoint` | One test with status and history |
| `OrganCard`, `RegionStatus` | Organ cards and body map |
| `HealthScore`, `ScoreDeduction` | Doctor-only score |
| `WeightPlan`, `FollowUp` | BMI and calories; follow-up tests |
| `UrgencyResult` | How soon to see a doctor |
| `Catalog`, `Analyte`, `RefRange`, `UnitConversion`, `FollowUpRule`, `Converted` | The test catalogue and unit conversion |

The names `Analyte` and `Catalog` exist both here and in `src/app/routers/api/schemas.py` with different fields.

**AI input and advice, `src/app/services/ai/`**

| Model | Purpose |
|---|---|
| `_S` | Strict base |
| `ConsultationInput`, `AIPatient`, `AIAbnormal` | De-identified input for the writer |
| `ConsultationOutput` | Complete advice |
| `PatientAdvice` | The same without doctor-only notes |
| `ParameterExplanation`, `WeightManagement`, `Diet`, `DietPrinciple`, `MealPlan`, `Dish`, `DietCard`, `Nutrient`, `FoodItem`, `LifestyleTip`, `DoctorConsideration` | Sections of the advice |
| `AdviceExplain`, `AdviceDiet`, `DietPrinciples`, `AdviceDayPlan`, `AdviceDietCards`, `AdviceNutrients`, `AdviceLifestyle`, `AdviceFoods` | What each parallel call returns |
| `_Out`, `_Item` (`extract_values.py`); `_Rows`, `_Row` (`structure.py`) | What the two readers return |

**Evaluation, `src/app/services/ai/evaluation/`**

| Model | Purpose |
|---|---|
| `_Strict` | Strict base |
| `JudgeOutput`, `JudgeFinding` | The judge's answer |
| `AIResponseEvaluation` | Full record: scores, findings, decision, versions |
| `SafetyFinding` | One finding |
| `EvaluationDecision` | What the app does with it |
| `AIResponseInput`, `LabParameter`, `ReferenceRange`, `PatientContext`, `SourceMetadata` | Judge input record; mostly unused (P2-10) |
| `EvaluationDimension` | Defined; not used by the evaluator |
| `EvalConfig` | Thresholds |

**Settings**

| Model | Purpose |
|---|---|
| `Settings` (`src/app/core/config.py`) | App settings and secrets |
| `EtlConfig`, `FieldMap` (`src/app/integrations/etl/config.py`) | LIS connection and field mapping |

**Not Pydantic:** `User`, `Patient`, `Report`, `LabResult`, `Consultation` and `AIUsage` are dataclasses, one MongoDB
collection each. MongoDB documents are not validated when they are loaded. `ParsedRow`, `ExtractionResult`,
`PatientInfo` and `CleanRecord` are dataclasses too.

## 9. Not checked

Real AI answers, OCR of photos, load, live LIS data, and the data already in your database.
