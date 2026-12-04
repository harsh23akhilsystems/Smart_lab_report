"""BMI (Asian-Indian cut-offs), ideal weight, waist risk and calorie target.

See docs/specs/rules-engine.md §5.
"""

import math

from app.services.rules.models import PatientInput, WeightPlan

ACTIVITY_FACTOR = {"sedentary": 1.2, "light": 1.375, "moderate": 1.55, "active": 1.725}
WAIST_RISK_CM = {"male": 90.0, "female": 80.0, "other": 80.0, "unknown": 80.0}
KCAL_FLOOR = {"male": 1500, "female": 1200, "other": 1200, "unknown": 1200}


def round_half_up(x: float, step: float = 1.0) -> float:
    return math.floor(x / step + 0.5) * step


def bmi_band(bmi: float) -> str:
    if bmi < 18.5:
        return "Underweight"
    if bmi < 23.0:
        return "Normal"
    if bmi < 25.0:
        return "Overweight"
    return "Obese"


def bmr_mifflin(p: PatientInput) -> float:
    assert p.weight_kg is not None and p.height_cm is not None and p.age is not None
    base = 10 * p.weight_kg + 6.25 * p.height_cm - 5 * p.age
    return base + {"male": 5.0, "female": -161.0, "other": -78.0, "unknown": -78.0}[p.gender]


def weight_plan(p: PatientInput) -> WeightPlan:
    assert p.weight_kg is not None and p.height_cm is not None
    h_m = p.height_cm / 100
    bmi = round_half_up(p.weight_kg / (h_m * h_m), 0.1)
    bmi = round(bmi, 1)
    band = bmi_band(bmi)

    bmr = bmr_mifflin(p)
    tdee = bmr * ACTIVITY_FACTOR[p.activity]
    if band in ("Overweight", "Obese"):
        goal, target = "lose", max(tdee - 500, KCAL_FLOOR[p.gender])
        weekly = "Aim to lose about 0.5 kg per week"
    elif band == "Underweight":
        goal, target = "gain", tdee + 300
        weekly = "Aim to gain about 0.25 kg per week"
    else:
        goal, target = "maintain", tdee
        weekly = "Maintain your current weight"

    waist_risk = None
    if p.waist_cm is not None:
        waist_risk = "Increased risk" if p.waist_cm >= WAIST_RISK_CM[p.gender] else "Low risk"

    return WeightPlan(
        bmi=bmi,
        bmi_band=band,
        ideal_weight_min=round(18.5 * h_m * h_m, 1),
        ideal_weight_max=round(22.9 * h_m * h_m, 1),
        waist_risk=waist_risk,
        bmr=int(round_half_up(bmr)),
        tdee=int(round_half_up(tdee)),
        target_kcal=int(round_half_up(target, 50)),
        weekly_goal=weekly,
        goal=goal,
    )
