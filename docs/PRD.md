# PRD — Augastam Lab Report

**Tagline:** "Your lab report, explained."
**Status:** v1 in build · **Stack:** Python / FastAPI (see `ARCHITECTURE.md`)

## 1. Problem

Ordinary lab reports are dense tables that patients can't read. Patients don't know which values matter,
how they're trending, or what to do next. Clinics spend time re-explaining the same results.

## 2. Users

| Role | Needs |
|---|---|
| **Patient** | Understand results, see trends, get safe diet and lifestyle guidance, download a PDF |
| **Staff** | Create reports for walk-in patients, upload files, fix OCR mistakes |
| **Doctor** | Review values and AI clinical considerations, write and sign the prescription, edit the advice |
| **Admin** | Manage users and roles, retention, audit |

## 3. Product summary

A patient or staff member enters patient details and current health problems, then uploads one or more
lab reports (current and previous). They confirm the extracted values and receive an 18-section Smart Report:

- Colour-coded results and an out-of-range summary
- Trend charts against previous reports
- An interactive body map with annotated problem points
- Diet, nutrients, foods to eat and avoid, weight management and lifestyle guidance
- A doctor-reviewed prescription section (filled only after a doctor signs)
- Suggested follow-up tests, references and a disclaimer
- A downloadable PDF identical to the web view

## 4. Core principle: fixed structure, AI only for consultation

1. **Fixed layout.** Every report has the same 17 sections in the same order and design (Weight Management only when height and weight are known; the prescription section was removed). The layout is
   code (Jinja2 templates). The AI never generates HTML, layout, order or styling.
2. **Deterministic numbers.** Extraction, range matching, status, trend direction, BMI, calorie target,
   health score and follow-up tests are plain Python. The AI never produces or alters a number.
3. **AI for consultation text only:** explanations, diet, nutrients, foods, lifestyle, weight guidance,
   doctor-facing considerations.
4. **Strict JSON.** Output is validated against the Pydantic `ConsultationOutput` model. On failure,
   retry once with the error; if it fails again, use static fallback content.
5. **Same input → same report.** Temperature ≤ 0.2. AI output is cached per report and only replaced
   by an explicit "Regenerate advice".

## 5. User flow

### 5.1 Wizard (home page)

**Step 1: Patient details.** Name, age, gender, height (cm), weight (kg), waist (cm, optional),
phone/email (optional), diet preference (Veg / Non-veg / Eggetarian / Vegan), region/cuisine, known
allergies, pregnancy status (female only). If pregnant, show a notice that the guidance does not apply
(consistent with the disclaimer). Consent checkbox before continuing.

**Step 2: Health problems.** Multi-select chips: Thyroid, Diabetes / high sugar, High cholesterol, High BP,
Weight gain, Weight loss goal, Fatigue / tiredness, Hair fall, Joint pain, Acidity / digestion, Fatty liver,
Kidney concern, Anaemia, Vitamin deficiency, PCOS, Sleep problems, Stress, Other (free text). Also:
current medicines (free text, doctor-only visibility) and activity level (Sedentary / Light / Moderate / Active).

**Step 3: Upload.** Drag-and-drop PDF/JPG/PNG, max 15 MB each, multiple files (mark current vs previous,
sample date). Upload progress bar.

**Step 4: Review extracted values.** Editable table: test name, value, unit, reference range, sample date,
plus match status against the analyte catalog. The user corrects OCR mistakes and clicks **Generate Smart Report**.

### 5.2 Processing pipeline

Upload → text extraction (pdfplumber) → OCR fallback (Tesseract) → parse rows (regex, then optional
de-identified Groq structuring, JSON only) → normalise to the analyte catalog (synonyms, units) → user
confirmation (step 4) → deterministic rules engine → Groq consultation (strict JSON) → save → render the
fixed template → export the PDF.

### 5.3 Doctor review

After generation the status is `AWAITING_DOCTOR_REVIEW`. The doctor opens the dashboard and sees values,
problems, current medicines and the AI clinical considerations. The doctor writes a structured prescription
(medicine, dose, frequency, duration, instructions, timing with food), plus a drug–food caution. The doctor
may edit the diet and lifestyle text, then clicks **Approve & Sign** (name, registration number, date,
signature image). The status becomes `DOCTOR_APPROVED`. The prescription stays in the Doctor Dashboard; the patient report
shows no medicines (section removed), only the drug–food caution in the diet section.

## 6. Medicine safety rules (mandatory)

- The AI never names medicines, drugs or supplement doses in patient-facing text. A post-validation guard
  strips any that slip through and logs the trigger.
- The patient report never lists medicines (the prescription section was removed). The disclaimer says the
  report gives no medicine advice and not to start, stop or change any medicine on one's own.
- AI clinical considerations are shown only in the Doctor Dashboard, labelled *"AI-generated, for clinician review only"*.
- Every prescription change is audit-logged (timestamp, doctor ID, diff).

## 7. The report: 17 fixed sections

See `specs/report-template.md` for fields and empty states.
1 Cover · 2 How to read · 3 Contents · 4 Health score & overview · 5 Body map · 6 Out-of-range summary ·
7 Out-of-range details · 8 Detailed results · 9 Weight management · 10 Diet · 11 Key nutrients ·
12 Eat / Avoid · 13 Lifestyle · 14 Doctor's prescription · 15 Follow-up tests · 16 References ·
17 Disclaimer · 18 Back cover.

## 8. Non-functional requirements

- **Privacy:** PHI encrypted at rest, HTTPS, role-based access on every route, consent recorded,
  deletion supported, PII stripped before any AI call, no PHI or secrets in logs.
- **Reliability:** the report generates even when Groq is down (fallback text).
- **Accessibility:** WCAG AA contrast; status is never shown by colour alone.
- **Languages:** English and an optional Hindi toggle for patient-facing text.
- **Performance targets:** text-PDF extraction under 5 s; OCR under 30 s per page; PDF export under 15 s.

## 9. Acceptance criteria

- [ ] Uploading the same report twice produces an identical layout and identical flags.
- [ ] All 17 sections appear in the same order (Weight Management only with height and weight).
- [ ] Every number in the report comes from the extracted and confirmed data, never from AI text.
- [ ] No medicine names or doses appear in the patient report unless entered by a doctor.
- [ ] The body map highlights exactly the regions with abnormal values.
- [ ] If Groq is down or returns invalid JSON, the report still generates using fallback text.
- [ ] The PDF matches the web view and has correct page numbers.
- [ ] The Groq key is never sent to the browser.
- [ ] Unit tests pass for the fixture; the e2e test passes for upload → PDF.

## 10. Build phases

1. Setup and docs
2. Analyte catalog and rules engine (+ fixture tests)
3. Front-page wizard
4. Extraction pipeline
5. Fixed report template (fallback text, no AI)
6. Body map
7. Groq consultation
8. Doctor dashboard and prescription
9. PDF export
10. Polish and QA

## 11. Out of scope (v1)

Payments, lab ordering and booking, EMR integrations, native mobile apps, and any AI-suggested medicine.
