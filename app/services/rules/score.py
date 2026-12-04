"""Deterministic health score. Formula and worked example: docs/specs/health-score.md."""

from app.services.rules.bmi import round_half_up
from app.services.rules.models import EvaluatedResult, HealthScore, ScoreDeduction, Status

SEVERITY_POINTS: dict[Status, float] = {
    Status.BORDERLINE: 2.0,
    Status.HIGH: 6.0,
    Status.LOW: 6.0,
    Status.CRITICAL: 15.0,
}

GROUP_WEIGHTS: dict[str, float] = {
    "kidney": 1.3,
    "lipid": 1.2,
    "diabetes": 1.2,
    "liver": 1.2,
    "cardiac_risk": 1.2,
    "electrolytes": 1.1,
    "thyroid": 1.0,
    "cbc": 1.0,
    "vitamins": 0.8,
    "iron": 0.8,
    "inflammation": 0.8,
    "urine": 0.6,
    "other": 0.6,
}
GROUP_ORDER: tuple[str, ...] = tuple(GROUP_WEIGHTS)
CAP_PER_GROUP = 25.0

BANDS: tuple[tuple[int, str, str], ...] = (
    (85, "good", "Good"),
    (70, "fair", "Fair: some values need attention"),
    (50, "attention", "Needs attention"),
    (0, "prompt", "Needs prompt medical review"),
)


def health_score(results: list[EvaluatedResult], importance: dict[str, float | None]) -> HealthScore:
    raw: dict[str, float] = {}
    weighted: dict[str, float] = {}
    for r in results:
        pts = SEVERITY_POINTS.get(r.status, 0.0)
        if pts == 0:
            continue
        w = importance.get(r.code) or GROUP_WEIGHTS.get(r.group, 0.6)
        raw[r.group] = raw.get(r.group, 0.0) + pts
        weighted[r.group] = weighted.get(r.group, 0.0) + pts * w

    deductions = [
        ScoreDeduction(
            group=g,
            raw=round(raw[g], 2),
            weighted=round(weighted[g], 2),
            capped=round(min(CAP_PER_GROUP, weighted[g]), 2),
        )
        for g in GROUP_ORDER
        if g in raw
    ]
    total = sum(min(CAP_PER_GROUP, weighted[g]) for g in raw)
    score = int(max(0, min(100, round_half_up(100 - total))))
    band, label = next((b, lbl) for lo, b, lbl in BANDS if score >= lo)
    return HealthScore(score=score, band=band, label=label, deductions=deductions)
