# Spec — Rules Engine

Code: `src/app/services/rules/`. Pure, deterministic functions with no I/O, no randomness and no clock reads
(the report date is passed in). The output is a `RulesResult` Pydantic model stored on `Report.rules_snapshot`.

## 1. Analyte catalog (`src/app/data/analytes.json`)

```jsonc
{
  "code": "TSH",
  "displayName": "TSH (Ultrasensitive)",
  "synonyms": ["thyroid stimulating hormone", "tsh ultrasensitive", "s.tsh"],
  "group": "thyroid",                 // drives section 8 tables + section 4 organ cards
  "bodyRegion": "thyroid",            // key in bodymap/regions.py
  "defaultUnit": "µIU/mL",
  "unitAliases": ["uIU/ml", "mIU/L", "µIU/ml"],
  "unitConversions": [{"from": "mIU/L", "factor": 1.0, "offset": 0}],  // default = value × factor + offset
  "referenceRanges": [               // gender-split analytes also carry an "any" range = widest of M/F
    {"gender": "any", "ageMin": 0, "ageMax": 200, "low": 0.27, "high": 4.20}
  ],
  "borderlineLow": null, "borderlineHigh": null,  // optional explicit thresholds (override the % rule)
  "criticalLow": 0.01, "criticalHigh": 50,
  "plausibleMin": 0, "plausibleMax": 500,
  "direction": "both",                // "both" | "high_bad" | "low_bad" — which side gets flagged
  "qualitative": false,               // true → value_text only (urine dipstick etc.)
  "importance": 1.0,                  // health-score organ weight override (optional)
  "followUpTests": [{"when": ["HIGH"], "test": "Anti-TPO antibodies", "timing": "with next thyroid test",
                     "reason": "...", "skipIfPresent": ["ANTITPO"]}],
  "staticDescription": "...", "staticImpactHigh": "...", "staticImpactLow": "..."
}
```

Authored in `scripts/build_catalog.py` (compact, reviewable) → generated `src/app/data/analytes.json` (runtime source of truth).
Loaded and validated once at startup (`catalog.py`, Pydantic). An invalid catalog fails app startup and
`make test`. Required seed: full CBC, HbA1c, fasting glucose, lipid profile (TC, TG, HDL, LDL, VLDL,
non-HDL), liver (AST, ALT, AST:ALT, GGT, ALP, bilirubin T/D/I, total protein, albumin, globulin, A:G),
kidney (creatinine, eGFR, urea, BUN, uric acid, Na, K, Cl, Ca, P), thyroid (TSH, FT3, FT4, T3, T4), B12,
25-OH Vitamin D, iron studies, ferritin, hs-CRP, ApoA1/ApoB, urine routine basics.

## 2. Range selection

1. **Report range:** the range printed on the uploaded report (`ref_low`/`ref_high`), when parsed and plausible.
2. **Catalog range:** the first `referenceRanges` entry matching gender and age.
3. Neither → status `UNKNOWN` (shown as "No reference range", never counted as abnormal).
4. Value in a unit the catalog can't convert → catalog range is **not** used (wrong unit); the value is compared with the report range printed beside it (same unit; catalog critical limits not applied), else `UNKNOWN` + `unit_unknown` warning.
5. Count units as labs print them are recognised: `10³/µL`, `x 10³/µL`, `10*3/uL`, `10e3/uL`, `/cmm`.

Values are converted to `defaultUnit` (report range converted with the same factor); the original value/unit is kept for display.
Censored text values like `<0.5` are evaluated as 0.5 with a `censored_value` warning.

`range_source` (`"report"` | `"catalog"`) is stored per result and shown in sections 7 and 8.

## 3. Status logic (`status.py`)

Evaluated in this order for a numeric value `v` with range `[lo, hi]`:

| Status | Condition |
|---|---|
| `CRITICAL` | `v ≤ criticalLow` or `v ≥ criticalHigh` (catalog), regardless of range source |
| `HIGH` | `hi` set and `v > hi` and direction ≠ `low_bad` |
| `LOW` | `lo` set and `v < lo` and direction ≠ `high_bad` |
| `BORDERLINE` | inside range but at/near a flagged limit: catalog `borderlineHigh`/`borderlineLow` when set (e.g. HbA1c ≥ 5.6, eGFR ≤ 90), otherwise within `BORDERLINE_PCT` (default 10%) of the range width: `v ≥ hi − p·(hi−lo)` or `v ≤ lo + p·(hi−lo)`. For one-sided ranges use `p·limit`. Respects `direction` |
| `NORMAL` | otherwise |

- `direction` handles values where only one side matters (e.g. HDL: low is bad, high is fine → `low_bad`; a high HDL is NORMAL).
- **Out of range** = `HIGH | LOW | CRITICAL`. BORDERLINE shows amber but is **not** in the section 6 summary or counted by the body map as abnormal.
- Qualitative results: `Nil/Absent/Negative/Normal` → NORMAL; `Trace/+` → BORDERLINE; `++` and above / `Positive` → HIGH.
- Severity order (for sorting and worst-of): `CRITICAL > HIGH = LOW > BORDERLINE > NORMAL > UNKNOWN`.

### 3a. Doubtful numbers (engine 1.1.0)

- A value whose unit cannot be mapped (`unit_unknown`) and has no printed range, or that is outside the
  analyte's plausible range (`implausible_value`), gets status **UNKNOWN**, never NORMAL/HIGH/CRITICAL. The AI
  input lists it under `unverified`, never in `normalSummary`.
- A count typed without a unit for an analyte measured in `10^3/µL` (WBC, platelets) that is only
  plausible after ÷1000 is treated as per-µL (`unit_assumed` warning): "WBC 24500" → 24.5.
- When a printed range was converted and rounded for display, the value is compared at the same rounding,
  so a value exactly on the printed limit is not flagged.

### 3b. Urgency (`urgency.py`)

`routine | see_doctor_soon | urgent` from `src/app/data/urgency_rules.json` (all conditions of a rule must hold;
`op`/`value` in the catalog unit, or `status`); any CRITICAL result → urgent; the highest level wins. Rules carry
warning-sign keys; the patient text for both lines is in the same file (en, hi).

## 4. Trends (`trends.py`)

- History = the same analyte from previous files, ordered by `sample_date` (newest first), converted to the same unit. Max 2 previous values shown in section 6, up to 6 points in the section 7 chart.
- Direction compares current against the most recent previous value: `|Δ| / max(|prev|, ε) < 5%` → `→` (stable); otherwise `↑` / `↓`.
- Trend **meaning** (improving/worsening) = whether the move goes toward the range midpoint. Shown as text, never colour only.

## 5. BMI and weight (`bmi.py`), Asian-Indian cut-offs

| BMI | Band |
|---|---|
| < 18.5 | Underweight |
| 18.5 – 22.9 | Normal |
| 23.0 – 24.9 | Overweight |
| ≥ 25.0 | Obese |

- Ideal weight range = BMI 18.5–22.9 × height².
- Waist risk: men ≥ 90 cm, women ≥ 80 cm → "Increased risk".
- BMR (Mifflin-St Jeor): men `10w + 6.25h − 5a + 5`; women `10w + 6.25h − 5a − 161`.
- TDEE = BMR × activity factor (sedentary 1.2, light 1.375, moderate 1.55, active 1.725).
- Target: BMI ≥ 23 → TDEE − 500 kcal, floor 1200 (women) / 1500 (men); BMI < 18.5 → TDEE + 300; else TDEE. Round to nearest 50.
- Weekly goal: lose 0.5 kg / gain 0.25 kg / maintain.

## 6. Follow-up mapping (`followup.py`)

Single-analyte rules come from catalog `followUpTests`. Combination rules are functions in `followup.py`, listed in
`COMBINATION_RULES` (add a new one there; `FollowUpList.add` merges duplicates). Critical values always become a
priority recheck (`_critical_rechecks`). The table below shows what the catalog and combination rules suggest:

| Trigger | Suggest |
|---|---|
| TSH HIGH | Anti-TPO antibodies; repeat TSH + FT4 in 6–8 weeks |
| TSH HIGH and FT4 LOW | (as above), flagged priority |
| TG HIGH and LDL HIGH | Repeat lipid profile in 3 months; ApoB; hs-CRP |
| LDL HIGH (alone) | Repeat lipid profile in 3 months |
| Vitamin D LOW | Recheck 25-OH Vitamin D in 3 months |
| B12 LOW | Recheck B12 in 3 months; homocysteine |
| HbA1c BORDERLINE/HIGH or fasting glucose HIGH | Repeat HbA1c in 3 months; fasting + PP glucose |
| Hb LOW or MCHC/MCV LOW | Iron studies + ferritin (if not done) |
| ALT/AST/GGT HIGH | Repeat LFT in 4–6 weeks; ultrasound abdomen (discuss with doctor) |
| Creatinine HIGH or eGFR LOW | Repeat KFT; urine albumin-creatinine ratio |

Duplicates are merged (linked codes combined) and suggestions for tests already in the package are skipped (`skipIfPresent`).
Output order is fixed: single-analyte rules in catalog order of the triggering analyte, then combination rules, then
critical rechecks; priority suggestions are moved first (stable). Note shown: "Consult your doctor before booking any test."

- A CRITICAL value also triggers the catalog rules for its side (HIGH or LOW). Every follow-up linked to a
  CRITICAL value is marked priority with timing "As soon as your doctor advises"; if none exists, a
  "Repeat <test>" follow-up is added. Priority follow-ups are listed first.

## 7. Engine output (`engine.py`)

```python
class RulesResult(BaseModel):
    results: list[EvaluatedResult]          # every confirmed result with status, range_source, trend
    out_of_range: list[str]                 # analyte codes, severity-sorted
    organ_systems: list[OrganCard]          # fixed order, "not_tested" allowed
    body_regions: dict[str, RegionStatus]   # every region key → worst status / "untested"
    health_score: HealthScore               # see health-score.md
    weight: WeightPlan
    followups: list[FollowUp]
    engine_version: str
```

Same input → byte-identical JSON (values rounded to 4 dp; display formatting is the template's job). A test asserts this.

## 8. Fixture expectations (`tests/fixtures/sample-report.json`)

Anonymised 70-year-old female. With catalog ranges, `out_of_range` must contain exactly:
TC 302, TG 531, LDL 184, VLDL 106, non-HDL 235, AST:ALT 1.54, TSH 13.4, FT4 0.90, Vitamin D 50.7 nmol/L, MCHC 29.9.
HDL 67, HbA1c 5.5, creatinine 0.70 and B12 408 are present and **NORMAL**.
*(Confirmed with the product owner on 2026-12-01.)* Expected health score: **45**. Covered by `tests/unit/test_engine_fixture.py`.
