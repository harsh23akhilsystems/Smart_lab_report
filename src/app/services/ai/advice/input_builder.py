"""Builds the de-identified consultation input. See ai-consultation.md §2.

Takes typed values only. Never accepts ORM objects, names, contacts, IDs, free text or medicines.
"""

import hashlib
from typing import Literal

from app.services.ai.advice.prompts.consultation import PROMPT_VERSION
from app.services.ai.advice.schemas import AIAbnormal, AIPatient, ConsultationInput, status_flag
from app.services.rules.models import EvaluatedResult, RulesResult, Status
from app.services.rules.urgency import assess


def _fmt(v: float | None) -> str:
    if v is None:
        return ""
    return f"{v:g}"


def _range(lo: float | None, hi: float | None) -> str:
    if lo is None and hi is None:
        return "not available"
    if lo is None:
        return f"<{_fmt(hi)}"
    if hi is None:
        return f">{_fmt(lo)}"
    return f"{_fmt(lo)}-{_fmt(hi)}"


def build_consultation_input(
    *,
    age: int | None,
    gender: str,
    diet_preference: str,
    region: str | None,
    activity: str,
    allergies: list[str],
    problems: list[str],
    language: Literal["en", "hi"],
    rules: RulesResult,
) -> ConsultationInput:
    by_code = {r.code: r for r in rules.results}
    abnormal = [
        AIAbnormal(
            code=c,
            name=by_code[c].display_name,
            value=by_code[c].value,
            valueText=by_code[c].value_text if by_code[c].value is None else None,
            unit=by_code[c].unit,
            range=_range(by_code[c].ref_low, by_code[c].ref_high),
            status=by_code[c].status.value,
            previous=by_code[c].trend.previous,
        )
        for c in rules.out_of_range
    ]
    borderline = [r.code for r in rules.results if r.status == Status.BORDERLINE]
    urgency = assess(rules)
    return ConsultationInput(
        language=language,
        patient=AIPatient(
            age=age,
            gender=gender,
            bmi=rules.weight.bmi if rules.weight else None,
            bmiBand=rules.weight.bmi_band if rules.weight else None,
            dietPreference=diet_preference,
            region=region,
            activity=activity,
            allergies=sorted(a.strip().lower() for a in allergies if a.strip()),
        ),
        problems=sorted(set(problems)),
        abnormal=abnormal,
        borderline=borderline,
        normalSummary=_lines(rules, Status.NORMAL),
        borderlineSummary=_lines(rules, Status.BORDERLINE),
        unverified=_lines(rules, Status.UNKNOWN),
        urgency=urgency.level,
        urgencyReasons=urgency.reasons,
        warningSigns=urgency.warning_signs,
    )


def lab_line(r: EvaluatedResult) -> str:
    """ "WBC|3.4|10^3/µL|4-10|L": the status is the rules engine's, calculated in code from value vs the
    age/sex-specific range (or the range printed on the report)."""
    value = _fmt(r.value) or r.value_text or ""
    rng = _range(r.ref_low, r.ref_high)
    return f"{r.code}|{value}|{r.unit}|{rng}|{status_flag(r.status.value, r.value, rng)}"


def _lines(rules: RulesResult, status: Status) -> list[str]:
    """Only results with exactly this status: an UNKNOWN result is never listed as normal."""
    return [lab_line(r) for r in rules.results if r.status == status]


def input_hash(inp: ConsultationInput, model: str) -> str:
    payload = f"{PROMPT_VERSION}|{model}|{inp.model_dump_json()}"
    return hashlib.sha256(payload.encode()).hexdigest()
