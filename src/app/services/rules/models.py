"""Input and output models for the rules engine. See docs/specs/rules-engine.md §7."""

import enum
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Status(enum.StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    LOW = "LOW"
    BORDERLINE = "BORDERLINE"
    NORMAL = "NORMAL"
    UNKNOWN = "UNKNOWN"


SEVERITY_RANK: dict[Status, int] = {
    Status.CRITICAL: 5,
    Status.HIGH: 4,
    Status.LOW: 4,
    Status.BORDERLINE: 3,
    Status.NORMAL: 2,
    Status.UNKNOWN: 1,
}
OUT_OF_RANGE: frozenset[Status] = frozenset({Status.CRITICAL, Status.HIGH, Status.LOW})


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ───────────── inputs ─────────────


class PatientInput(_M):
    age: int | None = Field(default=None, ge=0, le=120)
    gender: Literal["male", "female", "other", "unknown"]
    height_cm: float | None = Field(default=None, gt=50, lt=260)
    weight_kg: float | None = Field(default=None, gt=10, lt=400)
    waist_cm: float | None = Field(default=None, gt=30, lt=250)
    activity: Literal["sedentary", "light", "moderate", "active"] = "sedentary"


class ResultInput(_M):
    code: str
    value: float | None = None
    value_text: str | None = None
    unit: str | None = None
    ref_low: float | None = None
    ref_high: float | None = None
    sample_date: date | None = None
    is_current: bool = True


class RulesInput(_M):
    patient: PatientInput
    results: list[ResultInput]


# ───────────── outputs ─────────────


class HistoryPoint(_M):
    date: date | None
    value: float


class Trend(_M):
    direction: Literal["up", "down", "stable", "none"]
    meaning: Literal["improving", "worsening", "in_range", "unchanged", "none"]
    previous: list[float]  # newest first, max 2 (section 6)
    history: list[HistoryPoint]  # oldest → newest incl. current, max 6 (section 7 chart)


class EvaluatedResult(_M):
    code: str
    display_name: str
    group: str
    body_region: str
    value: float | None
    value_text: str | None
    unit: str
    original_value: float | None
    original_unit: str | None
    ref_low: float | None
    ref_high: float | None
    range_source: Literal["report", "catalog", "none"]
    status: Status
    sample_date: date | None
    trend: Trend
    warnings: list[str]


class OrganCard(_M):
    key: str
    label: str
    status: Status | Literal["not_tested"]
    tested: int
    abnormal: int
    borderline: int


class RegionStatus(_M):
    key: str
    label: str
    state: Literal["critical", "attention", "borderline", "normal", "untested"]
    count: int
    codes: list[str]


class ScoreDeduction(_M):
    group: str
    raw: float
    weighted: float
    capped: float


class HealthScore(_M):
    score: int
    band: Literal["good", "fair", "attention", "prompt"]
    label: str
    deductions: list[ScoreDeduction]


class WeightPlan(_M):
    bmi: float
    bmi_band: Literal["Underweight", "Normal", "Overweight", "Obese"]
    ideal_weight_min: float
    ideal_weight_max: float
    waist_risk: Literal["Increased risk", "Low risk"] | None
    bmr: int
    tdee: int
    target_kcal: int
    weekly_goal: str
    goal: Literal["lose", "gain", "maintain"]


class FollowUp(_M):
    test: str
    timing: str
    reason: str
    linked: list[str]
    priority: bool = False


class RulesResult(_M):
    engine_version: str
    results: list[EvaluatedResult]
    out_of_range: list[str]
    organ_systems: list[OrganCard]
    body_regions: list[RegionStatus]
    health_score: HealthScore
    weight: WeightPlan | None  # None when height, weight or age is not provided
    followups: list[FollowUp]
