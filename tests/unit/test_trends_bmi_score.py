from datetime import date

from app.services.rules.bmi import weight_plan
from app.services.rules.catalog import load_catalog
from app.services.rules.models import (
    EvaluatedResult,
    PatientInput,
    Status,
    Trend,
)
from app.services.rules.score import health_score
from app.services.rules.trends import compute_trend

CAT = load_catalog().by_code()
D1, D2, D3 = date(2025, 11, 1), date(2026, 5, 1), date(2026, 11, 1)


def test_trend_worsening_up() -> None:
    t = compute_trend(CAT["TSH"], 13.4, D3, [(D2, 10.8)], 0.27, 4.2)
    assert (t.direction, t.meaning, t.previous) == ("up", "worsening", [10.8])
    assert [p.value for p in t.history] == [10.8, 13.4]


def test_trend_improving_and_ordering() -> None:
    t = compute_trend(CAT["VITD"], 20.3, D3, [(D1, 5.0), (D2, 7.29)], 30, 100)
    assert t.direction == "up" and t.meaning == "improving"
    assert t.previous == [7.29, 5.0]  # newest first
    assert [p.date for p in t.history] == [D1, D2, D3]  # oldest → newest


def test_trend_stable_and_none() -> None:
    assert compute_trend(CAT["TC"], 302, D3, [(D2, 292)], None, 200).direction == "stable"
    assert compute_trend(CAT["TC"], 302, D3, [], None, 200).direction == "none"
    assert compute_trend(CAT["TC"], 150, D3, [(D2, 120)], None, 200).meaning == "in_range"


def test_weight_plan_fixture_patient() -> None:
    w = weight_plan(
        PatientInput(age=70, gender="female", height_cm=152, weight_kg=62.6, waist_cm=92, activity="light")
    )
    assert w.bmi == 27.1 and w.bmi_band == "Obese"
    assert (w.ideal_weight_min, w.ideal_weight_max) == (42.7, 52.9)
    assert w.waist_risk == "Increased risk"
    assert w.bmr == 1065 and w.tdee == 1464
    assert w.target_kcal == 1200  # TDEE − 500 floored at 1200 for women
    assert w.goal == "lose"


def test_weight_plan_bands() -> None:
    base = dict(age=30, gender="male", height_cm=175, activity="moderate")
    assert weight_plan(PatientInput(weight_kg=55, **base)).bmi_band == "Underweight"  # type: ignore[arg-type]
    assert weight_plan(PatientInput(weight_kg=65, **base)).bmi_band == "Normal"  # type: ignore[arg-type]
    assert weight_plan(PatientInput(weight_kg=72, **base)).bmi_band == "Overweight"  # type: ignore[arg-type]
    n = weight_plan(PatientInput(weight_kg=65, **base))  # type: ignore[arg-type]
    assert n.goal == "maintain" and n.target_kcal % 50 == 0 and n.waist_risk is None


def _ev(code: str, group: str, status: Status) -> EvaluatedResult:
    return EvaluatedResult(
        code=code,
        display_name=code,
        group=group,
        body_region="blood",
        value=1.0,
        value_text=None,
        unit="",
        original_value=1.0,
        original_unit=None,
        ref_low=None,
        ref_high=None,
        range_source="catalog",
        status=status,
        sample_date=None,
        trend=Trend(direction="none", meaning="none", previous=[], history=[]),
        warnings=[],
    )


def test_score_all_normal_is_100() -> None:
    s = health_score([_ev("HB", "cbc", Status.NORMAL)], {})
    assert s.score == 100 and s.band == "good" and s.deductions == []


def test_score_group_cap() -> None:
    many = [_ev(f"X{i}", "lipid", Status.CRITICAL) for i in range(10)]
    s = health_score(many, {})
    assert s.score == 75 and s.deductions[0].capped == 25


def test_score_clamped_at_zero() -> None:
    groups = ["kidney", "lipid", "diabetes", "liver", "cardiac_risk"]
    rs = [_ev(f"{g}{i}", g, Status.CRITICAL) for g in groups for i in range(3)]
    assert health_score(rs, {}).score == 0
