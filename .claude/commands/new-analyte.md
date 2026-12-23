---
description: Add an analyte to the catalog with tests (usage — /new-analyte <CODE> <display name>)
argument-hint: <CODE> <display name>
---

Add the analyte **$ARGUMENTS** to `src/app/data/analytes.json`, following the `lab-report-parsing` skill (section B).

1. Read `docs/specs/rules-engine.md` §1 for the required fields, and look at 2–3 existing entries in the same group for style.
2. Draft the full entry: `code`, `displayName`, `synonyms` (lower-case), `group`, `bodyRegion` (must exist in
   `src/app/services/bodymap/regions.py`), `defaultUnit`, `unitAliases`, `unitConversions`, `referenceRanges` (with gender/age
   splits if clinically relevant), `criticalLow`/`criticalHigh`, `plausibleMin`/`plausibleMax`, `direction`,
   `followUpTests`, `staticDescription`, `staticImpactHigh`, `staticImpactLow`.
3. **Show me the reference range and its source before writing it.** Don't guess clinical thresholds; ask if unsure.
4. Insert it in group order. Then add tests:
   - `tests/unit/test_catalog.py` already validates the schema and uniqueness. Run it.
   - Add a status test to `tests/unit/test_status.py`: one NORMAL, one HIGH/LOW and one BORDERLINE value.
   - Add a synonym case to `tests/unit/test_extraction.py` (normalisation / synonym tests).
   - If you added a combination follow-up rule, add a test in `tests/unit/test_engine_fixture.py` (follow-up rules).
5. Run the `medical-safety-review` checklist on the three `static*` texts.
6. Run `make lint typecheck test` and report the results.
7. If the body-map region mapping changed, update the table in `docs/specs/body-map.md`.
