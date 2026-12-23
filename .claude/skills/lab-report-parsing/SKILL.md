---
name: lab-report-parsing
description: Use when a lab report format isn't parsed correctly, when adding a new analyte or synonym to src/app/data/analytes.json, or when changing unit conversions or reference ranges. Covers the extraction → parse → normalise steps and the tests that guard them.
---

# Lab report parsing

Specs: `docs/specs/extraction-pipeline.md`, `docs/specs/rules-engine.md` §1–3.
Code: `src/app/services/extraction/`, `src/app/data/analytes.json`, `src/app/services/rules/catalog.py`.

## A. Add a synonym (a lab prints a known test under a new name)

1. Find the analyte in `src/app/data/analytes.json` by `code`.
2. Add the new name to `synonyms`, **lower-case, without method suffixes** (the normaliser strips `(CLIA)`, `, serum`, etc.).
3. Make sure the synonym isn't already used by another analyte: run `uv run pytest tests/unit/test_catalog.py` (it checks synonym uniqueness).
4. Add a case to `tests/unit/test_normalize.py::SYNONYM_CASES`: `("raw printed name", "CODE")`.

## B. Add a new analyte

Use `/new-analyte` (`.claude/commands/new-analyte.md`). In short:
1. Add a full catalog entry. Every field in the rules-engine spec §1 is required, including `direction`,
   `bodyRegion` (must exist in `src/app/services/bodymap/regions.py`), `plausibleMin/Max`, and the three `static*` fallback texts.
2. Cite the reference-range source in the PR description (lab kit insert, guideline).
3. If it needs a combination follow-up rule, add a function to `COMBINATION_RULES` in `src/app/services/rules/followup.py` **and** the table in `rules-engine.md` §6.
4. Run the medical-safety checklist on the `static*` texts (skill `medical-safety-review`).

## C. Support a new lab report layout

1. Get a sample and **anonymise it first**: replace the name, phone, IDs, address and doctor names. Never commit real PHI.
2. Save it as `tests/fixtures/reports/<lab>-<layout>.pdf` (or `.png`) and write the expected rows to `…/<lab>-<layout>.expected.json`.
3. Run `uv run pytest tests/unit/test_parser.py -k <lab>` to see what fails.
4. Fix in this order of preference:
   - a unit alias or synonym (catalog)
   - a tolerant tweak to the row regex in `parser.py`, with a test for the new line shape **and** the old ones
   - layout-specific pre-processing (e.g. merging wrapped names) in `parser.py::preprocess_lines`
5. Don't add AI structuring for something the regex can reasonably handle. The AI reader (`src/app/services/ai/reading/extract_values.py`, any provider) only fills what the parser missed: it is told the codes already read, its numbers must appear in the source text, and its reading is cached.
6. If OCR quality is the problem, adjust preprocessing in `src/app/services/extraction/pipeline.py` (`_prep` / `ocr_lines`: DPI, threshold), not the parser.

## D. Units and conversions

- Add every spelling variant to `unitAliases`. Conversions go in `unitConversions` as `{from, factor}` where `value_in_default = value × factor`.
- Add a round-trip test in `tests/unit/test_extraction.py`.

## Checklist

- [ ] No real patient data in fixtures (name, phone, IDs, address, doctor names)
- [ ] Catalog validates at startup (`uv run python -c "import app.services.rules.catalog as c; c.load_catalog()"`)
- [ ] Synonyms are unique across analytes
- [ ] `bodyRegion` exists in `REGIONS`; `group` is a known group
- [ ] Reference ranges cite a source; gender/age splits where clinically relevant
- [ ] Status direction (`both`/`high_bad`/`low_bad`) is correct
- [ ] Parser tests cover the new line shape and still pass for the existing fixtures
- [ ] `make lint typecheck test` passes
- [ ] Specs updated if behaviour changed
