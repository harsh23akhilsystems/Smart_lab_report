# Spec — Health Score (internal index, doctor-only)

> **Not shown to patients.** The formula below is deterministic and documented, but not clinically validated,
> so the patient report shows counts (in range / borderline / outside) instead. The doctor dashboard still
> shows the index as an internal triage aid. Decided in the Smart Lab Intelligence redesign (2026-12-02).

Code: `src/app/services/rules/score.py`. Deterministic, documented and explainable on the report.

## Formula

```
score = clamp( round( 100 − Σ_systems min(CAP, Σ_results severity_points × organ_weight) ), 0, 100 )
```

Only results with a known status count. `UNKNOWN` and `NORMAL` contribute 0.

### Severity points

| Status | Points |
|---|---|
| BORDERLINE | 2 |
| HIGH / LOW | 6 |
| CRITICAL | 15 |

### Organ weights (by catalog `group`; an analyte may override with `importance`)

| Group | Weight |
|---|---|
| kidney | 1.3 |
| lipid, diabetes, liver, cardiac_risk | 1.2 |
| thyroid, cbc | 1.0 |
| electrolytes | 1.1 |
| vitamins, iron, inflammation | 0.8 |
| urine, other | 0.6 |

### Per-system cap

`CAP = 25` points per group, so a single panel (e.g. five lipid values) cannot zero the score alone.

### Bands (shown with the score)

| Score | Label | Colour token |
|---|---|---|
| 85–100 | Good | success |
| 70–84 | Fair: some values need attention | amber |
| 50–69 | Needs attention | alert |
| 0–49 | Needs prompt medical review | critical |

Rounding is round-half-up on the final score. Intermediate values stay unrounded. Formula lives in `src/app/services/rules/score.py`.

## Worked example: the fixture patient

| Group | Results counted | Raw | × weight | Capped |
|---|---|---|---|---|
| lipid | TC H, TG H, LDL H, VLDL H, non-HDL H → 5 × 6 = 30 | 30 | 36.0 | **25** |
| liver | AST:ALT H → 6 | 6 | 7.2 | **7.2** |
| thyroid | TSH H, FT4 L → 12 | 12 | 12.0 | **12.0** |
| vitamins | Vitamin D L → 6 | 6 | 4.8 | **4.8** |
| cbc | MCHC L → 6 | 6 | 6.0 | **6.0** |
| **Total deduction** | | | | **55.0** |

Score = 100 − 55 = **45 → "Needs prompt medical review"**.

> Note: this assumes TG 531 is HIGH, not CRITICAL. The catalog `criticalHigh` for TG is 1000 mg/dL, so it stays HIGH.
> The test `test_fixture_health_score` pins this value. Changing weights means updating this table and the test together.

## Display

Doctor queue and review page only. It is not shown in the patient report or the PDF.
