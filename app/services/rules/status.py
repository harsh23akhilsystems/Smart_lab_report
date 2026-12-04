"""Range selection and status logic. See docs/specs/rules-engine.md §2–3."""

import re
from typing import Literal

from app.services.rules.catalog import Analyte, Converted
from app.services.rules.models import Status

RangeSource = Literal["report", "catalog", "none"]

_NEG = {"nil", "absent", "negative", "neg", "normal", "not detected", "none", "-", "nad"}
_BORDER = {"trace", "+", "1+", "+-", "±", "traces"}
_POS = {"++", "+++", "++++", "2+", "3+", "4+", "positive", "present", "detected"}
_CENSORED = re.compile(r"^\s*([<>]=?)\s*(\d+(?:\.\d+)?)\s*$")


def select_range(
    a: Analyte,
    gender: str,
    age: float,
    report_low: float | None,
    report_high: float | None,
    conv: Converted,
) -> tuple[float | None, float | None, RangeSource]:
    """Prefer the range printed on the report (converted to the default unit); else the catalog."""
    if report_low is not None or report_high is not None:
        lo = report_low * conv.factor + conv.offset if report_low is not None else None
        hi = report_high * conv.factor + conv.offset if report_high is not None else None
        if (lo is None or hi is None or lo < hi) and conv.unit_known:
            if conv.converted:  # e.g. 75 nmol/L → 30.0 ng/mL, not 30.045
                return nice(lo), nice(hi), "report"
            return _r(lo), _r(hi), "report"
    if not conv.unit_known:
        # Value is in a unit we cannot map; catalog ranges would be in the wrong unit.
        return None, None, "none"
    rr = a.range_for(gender, age)
    if rr is None:
        return None, None, "none"
    return rr.low, rr.high, "catalog"


def nice(x: float | None) -> float | None:
    if x is None:
        return None
    return round(x, 1) if abs(x) >= 10 else round(x, 2)


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 4)


def numeric_status(a: Analyte, v: float, lo: float | None, hi: float | None, borderline_pct: float) -> Status:
    if a.criticalLow is not None and v <= a.criticalLow:
        return Status.CRITICAL
    if a.criticalHigh is not None and v >= a.criticalHigh:
        return Status.CRITICAL
    if lo is None and hi is None:
        return Status.UNKNOWN

    check_high = a.direction != "low_bad" and hi is not None
    check_low = a.direction != "high_bad" and lo is not None

    if check_high and hi is not None and v > hi:
        return Status.HIGH
    if check_low and lo is not None and v < lo:
        return Status.LOW
    if a.direction == "low_bad" and hi is not None and v > hi:
        return Status.NORMAL  # e.g. high HDL is not a problem
    if a.direction == "high_bad" and lo is not None and v < lo:
        return Status.NORMAL

    width = (hi - lo) if (lo is not None and hi is not None) else None
    if check_high and hi is not None:
        t = _borderline_high(a, lo, hi, width, borderline_pct)
        if v >= t:
            return Status.BORDERLINE
    if check_low and lo is not None:
        t = _borderline_low(a, lo, hi, width, borderline_pct)
        if v <= t:
            return Status.BORDERLINE
    return Status.NORMAL


def zone_bounds(
    a: Analyte, lo: float | None, hi: float | None, borderline_pct: float
) -> tuple[float | None, float | None]:
    """Borderline thresholds exactly as numeric_status uses them (for visual zones).

    Returns (borderline_low, borderline_high); None where that side is not flagged.
    """
    width = (hi - lo) if (lo is not None and hi is not None) else None
    bl_hi = (
        _borderline_high(a, lo, hi, width, borderline_pct)
        if a.direction != "low_bad" and hi is not None
        else None
    )
    bl_lo = (
        _borderline_low(a, lo, hi, width, borderline_pct)
        if a.direction != "high_bad" and lo is not None
        else None
    )
    return bl_lo, bl_hi


def _borderline_high(a: Analyte, lo: float | None, hi: float, width: float | None, p: float) -> float:
    if a.borderlineHigh is not None and (lo is None or lo <= a.borderlineHigh) and a.borderlineHigh <= hi:
        return a.borderlineHigh
    return hi - p * (width if width is not None else abs(hi))


def _borderline_low(a: Analyte, lo: float, hi: float | None, width: float | None, p: float) -> float:
    if a.borderlineLow is not None and lo <= a.borderlineLow and (hi is None or a.borderlineLow <= hi):
        return a.borderlineLow
    return lo + p * (width if width is not None else abs(lo))


def qualitative_status(text: str | None) -> Status:
    if text is None:
        return Status.UNKNOWN
    t = text.strip().lower()
    if t in _NEG:
        return Status.NORMAL
    if t in _BORDER:
        return Status.BORDERLINE
    if t in _POS:
        return Status.HIGH
    return Status.UNKNOWN


def parse_censored(text: str | None) -> float | None:
    """'<0.5' → 0.5 (used for status only; the original text is still shown)."""
    if not text:
        return None
    m = _CENSORED.match(text)
    return float(m.group(2)) if m else None
