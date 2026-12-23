"""Rules engine entry point: confirmed results + patient → RulesResult.

Pure and deterministic: no I/O (beyond the cached catalog), no clock, no randomness.
See docs/specs/rules-engine.md.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from app.core.config import get_settings
from app.services.bodymap.regions import REGIONS
from app.services.rules.bmi import weight_plan
from app.services.rules.catalog import Analyte, Catalog, canon_unit, load_catalog, to_default_unit
from app.services.rules.followup import suggest_followups
from app.services.rules.models import (
    OUT_OF_RANGE,
    SEVERITY_RANK,
    EvaluatedResult,
    OrganCard,
    PatientInput,
    RegionStatus,
    ResultInput,
    RulesInput,
    RulesResult,
    Status,
)
from app.services.rules.score import health_score
from app.services.rules.status import (
    nice,
    numeric_status,
    parse_censored,
    qualitative_status,
    select_range,
)
from app.services.rules.trends import compute_trend

ENGINE_VERSION = "1.1.0"  # 1.1.0: unknown unit / implausible → UNKNOWN; boundary rounding
ROUND_DP = 4
DEFAULT_AGE = 40  # catalog ranges are adult ranges; an unknown age uses them

ORGAN_SYSTEMS: tuple[tuple[str, str], ...] = (
    ("thyroid", "Thyroid"),
    ("liver", "Liver"),
    ("kidney", "Kidney"),
    ("lipid", "Lipids"),
    ("diabetes", "Blood sugar"),
    ("cbc", "Blood count (CBC)"),
    ("vitamins", "Vitamins"),
    ("iron", "Iron"),
    ("electrolytes", "Electrolytes & minerals"),
    ("cardiac_risk", "Heart risk markers"),
    ("inflammation", "Inflammation"),
    ("urine", "Urine"),
)


def _worst(statuses: list[Status]) -> Status:
    return max(statuses, key=lambda s: SEVERITY_RANK[s])


@dataclass
class _Inputs:
    """The confirmed results sorted out: one current result per test, earlier values for trends."""

    current: dict[str, ResultInput] = field(default_factory=dict)
    previous: dict[str, list[tuple[date | None, float]]] = field(default_factory=dict)
    current_counts: Counter[str] = field(default_factory=Counter)
    seen_units: dict[str, set[str]] = field(default_factory=dict)


def _sort_inputs(results: list[ResultInput], by_code: dict[str, Analyte]) -> _Inputs:
    s = _Inputs()
    for r in results:
        cu = canon_unit(r.unit)
        if cu:
            s.seen_units.setdefault(r.code, set()).add(cu)
        if r.is_current:
            s.current_counts[r.code] += 1
            s.current.setdefault(r.code, r)
        elif r.value is not None:
            conv = to_default_unit(by_code[r.code], r.value, r.unit)
            if conv.unit_known:
                s.previous.setdefault(r.code, []).append((r.sample_date, round(conv.value, ROUND_DP)))
    return s


def _assume_per_microlitre(r: ResultInput, a: Analyte, value: float) -> bool:
    """A count typed without a unit ("WBC 24500", "Platelets 2,50,000") is per µL."""
    return (
        not (r.unit or "").strip()
        and a.defaultUnit.startswith("10^3")
        and value > a.plausibleMax
        and a.plausibleMin <= value / 1000 <= a.plausibleMax
    )


@dataclass
class _Numeric:
    value: float
    unit: str
    low: float | None
    high: float | None
    source: str
    status: Status


def _evaluate_numeric(
    r: ResultInput, a: Analyte, value: float, patient: PatientInput, pct: float, warnings: list[str]
) -> _Numeric:
    """Unit conversion, range selection and status for a numeric result (adds to `warnings`)."""
    if _assume_per_microlitre(r, a, value):
        value = value / 1000
        warnings.append("unit_assumed")
    conv = to_default_unit(a, value, r.unit)
    if not conv.unit_known:
        warnings.append("unit_unknown")
    ev_value = round(conv.value, ROUND_DP)
    if not (a.plausibleMin <= ev_value <= a.plausibleMax):
        warnings.append("implausible_value")
    # Catalog ranges are adult ranges; an unknown age uses the adult range.
    age = patient.age if patient.age is not None else DEFAULT_AGE
    lo, hi, src = select_range(a, patient.gender, age, r.ref_low, r.ref_high, conv)
    printed_range = r.ref_low is not None or r.ref_high is not None
    if not conv.unit_known and printed_range:
        # The range printed next to the value is in the value's own unit: compare in that unit, so an
        # unrecognised unit can never hide a LOW/HIGH result (critical limits are in the catalog unit,
        # so they are not applied here).
        lo, hi, src = r.ref_low, r.ref_high, "report"
        raw = a.model_copy(update={"criticalLow": None, "criticalHigh": None})
        return _Numeric(ev_value, conv.unit, lo, hi, src, numeric_status(raw, value, lo, hi, pct))
    if "unit_unknown" in warnings or "implausible_value" in warnings:
        status = Status.UNKNOWN  # unconverted or doubtful number: never normal/high/critical
    else:
        # A converted report range is rounded for display; compare the value at the same
        # precision so a value on the printed limit is not flagged (HDL 1.0 mmol/L, >1.0).
        cmp_value = nice(ev_value) if (src == "report" and conv.converted) else ev_value
        status = numeric_status(a, cmp_value if cmp_value is not None else ev_value, lo, hi, pct)
    return _Numeric(ev_value, conv.unit, lo, hi, src, status)


def _evaluate(code: str, a: Analyte, s: _Inputs, patient: PatientInput, pct: float) -> EvaluatedResult:
    r = s.current[code]
    warnings: list[str] = []
    if s.current_counts[code] > 1:
        warnings.append("duplicate_test")
    if len(s.seen_units.get(code, set())) > 1:
        warnings.append("unit_inconsistent")
    value = r.value
    if value is None and not a.qualitative:
        value = parse_censored(r.value_text)
        if value is not None:
            warnings.append("censored_value")

    if a.qualitative or value is None:
        num = None
        status = qualitative_status(r.value_text)
        trend = compute_trend(a, None, r.sample_date, [], None, None)
    else:
        num = _evaluate_numeric(r, a, value, patient, pct, warnings)
        status = num.status
        trend = compute_trend(a, num.value, r.sample_date, s.previous.get(code, []), num.low, num.high)

    return EvaluatedResult(
        code=code,
        display_name=a.displayName,
        group=a.group,
        body_region=a.bodyRegion,
        value=num.value if num else None,
        value_text=r.value_text,
        unit=num.unit if num else a.defaultUnit,
        original_value=r.value,
        original_unit=r.unit,
        ref_low=num.low if num else None,
        ref_high=num.high if num else None,
        range_source=num.source if num else "none",
        status=status,
        sample_date=r.sample_date,
        trend=trend,
        warnings=warnings,
    )


def run_rules(inp: RulesInput, catalog: Catalog | None = None) -> RulesResult:
    cat = catalog or load_catalog()
    by_code = cat.by_code()
    order = cat.order()
    p = inp.patient

    unknown = sorted({r.code for r in inp.results if r.code not in by_code})
    if unknown:
        raise ValueError(f"unknown analyte codes: {unknown}")

    s = _sort_inputs(inp.results, by_code)
    pct = get_settings().borderline_pct
    evaluated = [
        _evaluate(code, by_code[code], s, p, pct) for code in sorted(s.current, key=lambda c: order[c])
    ]
    out_of_range = [
        e.code
        for e in sorted(evaluated, key=lambda e: (-SEVERITY_RANK[e.status], order[e.code]))
        if e.status in OUT_OF_RANGE
    ]

    return RulesResult(
        engine_version=ENGINE_VERSION,
        results=evaluated,
        out_of_range=out_of_range,
        organ_systems=_organ_cards(evaluated),
        body_regions=_body_regions(evaluated),
        health_score=health_score(evaluated, {a.code: a.importance for a in cat.analytes}),
        weight=weight_plan(p) if (p.height_cm and p.weight_kg and p.age is not None) else None,
        followups=suggest_followups(evaluated, by_code),
    )


def _organ_cards(evaluated: list[EvaluatedResult]) -> list[OrganCard]:
    cards = []
    for key, label in ORGAN_SYSTEMS:
        rs = [e for e in evaluated if e.group == key]
        cards.append(
            OrganCard(
                key=key,
                label=label,
                status=_worst([e.status for e in rs]) if rs else "not_tested",
                tested=len(rs),
                abnormal=sum(e.status in OUT_OF_RANGE for e in rs),
                borderline=sum(e.status == Status.BORDERLINE for e in rs),
            )
        )
    return cards


def _body_regions(evaluated: list[EvaluatedResult]) -> list[RegionStatus]:
    out = []
    for reg in REGIONS:
        rs = [e for e in evaluated if e.body_region == reg.key]
        abnormal = [e.code for e in rs if e.status in OUT_OF_RANGE]
        borderline = [e.code for e in rs if e.status == Status.BORDERLINE]
        if not rs:
            state, codes = "untested", []
        elif any(e.status == Status.CRITICAL for e in rs):
            state, codes = "critical", abnormal
        elif abnormal:
            state, codes = "attention", abnormal
        elif borderline:
            state, codes = "borderline", borderline
        else:
            state, codes = "normal", []
        out.append(RegionStatus(key=reg.key, label=reg.label, state=state, count=len(codes), codes=codes))
    return out
