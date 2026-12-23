# Spec — Extraction Pipeline

Code: `src/app/services/extraction/`. Output: unconfirmed `LabResult` rows. The user must review and confirm
them in wizard step 4 before anything is built from them.

## 1. Intake (`routers/upload.py`)

- Accept `application/pdf`, `image/jpeg`, `image/png`. Check the **magic bytes** too, not just the extension or MIME header.
- Max `MAX_UPLOAD_MB` (15) per file. Reject encrypted PDFs with a friendly message.
- sha256 the plaintext, then Fernet-encrypt and store it (`storage/`). Duplicate sha256 within the same report → reuse.
- Each file carries `is_current` (current vs previous) and an optional user-entered `sample_date`.

## 2. Text extraction (`pdf_text.py`)

- `pdfplumber` per page, `extract_text(layout=True)` to keep columns aligned; also try `extract_tables()`.
- **Text-layer check:** if a page yields < 40 non-whitespace characters, OCR that page.

## 3. OCR fallback (`ocr.py`)

- PDF page → image with `pypdfium2` at 300 DPI. Images go straight in.
- Pillow preprocessing: EXIF transpose → grayscale → autocontrast → upscale to ≥ 2000 px width when smaller → light sharpen.
- `pytesseract.image_to_data(lang="eng", config="--psm 6")`. Keep word confidences. Lines with mean
  confidence < 60 are flagged `low_confidence` and highlighted in step 4.
- OCR runs in a worker thread (`run_in_threadpool`), with a 60 s per-page timeout.
- Requires Tesseract **and its English data** (`tesseract-data-eng` on Arch/Manjaro, `tesseract-ocr-eng` on Debian).
  If the data lives elsewhere, set `TESSDATA_DIR`. If OCR is unavailable the user sees a clear message and can type
  values manually in step 4; text PDFs still work.
- Known OCR misreads are tolerated: `HbAic`/`HbAlc` → HbA1c (catalog synonyms), `pIU/mL` → `µIU/mL` (unit canonicaliser).

## 4. Row parsing (`parser.py`)

Line regex, tolerant of spacing and of `H`/`L`/`*` flags:

```
^(?P<name>[A-Za-z][A-Za-z0-9 ,()/:%.\-+]*?)\s{1,}
 (?P<flag>[HL*]\s+)?(?P<value><?>?\s?-?\d+(?:[.,]\d+)?)\s*(?P<flag2>[HL*])?\s*
 (?P<unit>[a-zA-Zµμ/%^0-9.\s]{1,15})?\s*
 (?P<range>(?:<|>|≤|≥)\s?\d+(?:\.\d+)?|\d+(?:\.\d+)?\s?[-–to]+\s?\d+(?:\.\d+)?)?$
```

- Commas as decimal separators are normalised to dots. The thousands separator in counts (e.g. `2,50,000`) is removed.
- Qualitative values (`Nil`, `Absent`, `Trace`, `Positive`, `+`, `++`) go to `value_text`.
- Reference ranges are parsed into `ref_low`/`ref_high`. One-sided `<200` → `ref_high=200`; `>40` → `ref_low=40`.
- **Sample date:** first match of `(Collected|Sample|Collection)\s*(Date|On)?\s*[:\-]?\s*<date>` (DD/MM/YYYY,
  DD-MMM-YYYY). The labels `Test date`, `Date of test`, `Tested on` and `Report date` also count. A label
  on a line that says previous/earlier/last/before is skipped. Otherwise use the user-entered date.
  Otherwise null (step 4 requires it for previous reports).
- **Previous date:** `find_previous_date` reads `Previous test`, `Earlier report`, `Last test`, … followed by a date.

### 4a. Previous results inside one document (`parse_lines`, `history.py`)

- **Previous-result column.** A table header (starts with Test/Investigation/Parameter, no digits) that
  names a `Before`/`Previous`/`Last result` column switches on compare mode until the next header. In
  compare mode the first standalone number left after the value, unit and range is `prev_value`; numbers
  in brackets (absolute counts, e.g. `62.0 % (4.25) 56.2 %`) are skipped.
- **Merged reports.** If a file has two or more current-test date labels with different dates, it is split
  at those labels. For each test the newest dated result is current, and older ones are previous.
- Previous values become `LabResult(is_current=False)` with the previous date (or null), so the rules
  engine computes trends and the report draws trend charts. A previous point is never dated on or after
  the current test. Quick upload: `quick.py`; wizard: `extract` in `src/app/routers/api/v1/reports.py`.

### 4b. Number and range rules (QA fixes)

- Ranges accept Indian thousands and comma decimals (`1,50,000 - 4,10,000`, `12,0 - 15,0`); `0,93` is a decimal.
- A number followed by `- <number>` is a range, never the result ("Hb 13-17 g/dL 14.2" → 14.2, range 13–17).
  `a-b /hpf` microscopy is kept as text with the upper end as the value.
- Numbers that are part of a test name (`25 OH`, `25 Hydroxy`) are skipped.
- Several ranges, or labelled ones (M/F, adult/child, deficiency/insufficiency, prediabetic…), are ignored:
  the catalog range for the patient's age and sex is used.
- `++`, `+`, `2+` are qualitative grades. Units may continue after a space (`lakh/cu mm`, `mL/min/1.73 m²`).
- Dates: DD/MM/YYYY, DD/MM/YY, YYYY-MM-DD, YYYY/M/D, 12th March 2026, Mar 12, 2026.
- Same test twice with different numbers: the value further outside its range is kept, with a
  `conflicting_values` warning (stored on the result).
- Quick upload refuses a file with two different patient names. Control and bidi characters are removed.

### Optional AI structuring

Used only for lines the regex could not parse that still contain a number:
1. Pass the text through `deidentify.py` (below). **No raw text reaches the AI without it.**
2. Ask for JSON `{"rows":[{"name","value","unit","range"}]}` only. Temperature 0. Validated by Pydantic.
3. Each row must match a catalog analyte (step 5). Unmatched AI rows are dropped, never shown as results.
4. Rows get `source=ai_structured` and a badge in step 4.

## 5. Normalisation (`normalize.py`)

- **Name matching:** lower-case, strip punctuation and method suffixes (`(CLIA)`, `, serum`, `- HPLC`), then exact match on
  `code`/`displayName`/`synonyms`, then token-set ratio ≥ 0.92 (stdlib `difflib`). No match → `analyte_code=None`,
  shown in step 4 as "Unrecognised — choose analyte or ignore".
- **Units:** canonicalise spelling (`uIU/ml`, `µIU/mL`, `mIU/L` → `µIU/mL`), then convert to `defaultUnit` with the catalog
  `unitConversions` factor (e.g. Vitamin D nmol/L ↔ ng/mL ÷ 2.496; glucose mmol/L × 18.016). The original
  value and unit are kept for display under the converted value.
- **Sanity limits:** a value outside the catalog `plausibleMin/Max` is flagged "check this value" in step 4. It is never auto-corrected.
- **Duplicates:** the same analyte twice in one file → keep the one with a reference range. Ties → keep the first and warn.

## 6. De-identification (`deidentify.py`)

Applied to any text that leaves the server:
- Drop lines matching header labels: `name|patient|mr\.|mrs\.|ms\.|age/sex|mobile|phone|email|address|uhid|lab ?id|
  sample ?id|barcode|ref(\.|erred)? by|dr\.`.
- Mask phone numbers (`(\+91[\s-]?)?[6-9]\d{9}`), emails and 6-digit PIN codes.
- Mask the step-1 patient name tokens (case-insensitive, ≥ 3 letters) wherever they appear.
- A unit test feeds a header-rich sample and asserts no PII remains.


QA additions: header labels are also removed when they appear mid-line (patient name, DOB, Aadhaar, ABHA,
report/lab/sample ID, address, referred by, phone, email); unlabelled address lines (flat, road, nagar,
sector…) without a lab unit are dropped; Aadhaar, landline, international numbers, spaced PIN codes,
IDs with 5+ digits and "Dr <Name>" are masked. Quick upload sends the typed text to the AI unsplit, so a
comma-separated address stays one line and is removed whole.

## 7. Output contract to step 4

```python
class ExtractedRow(BaseModel):
    id: str; file_id: str; raw_name: str; analyte_code: str | None
    value: float | None; value_text: str | None; unit: str | None
    ref_low: float | None; ref_high: float | None; ref_text: str | None
    sample_date: date | None; source: ResultSource; low_confidence: bool; warnings: list[str]
```

Step 4 save (`PUT /api/v1/reports/{id}/results`) re-validates every row and sets `confirmed=True`. Only confirmed rows feed the rules engine.
