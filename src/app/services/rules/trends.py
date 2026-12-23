"""Trend direction and meaning. See docs/specs/rules-engine.md §4."""

from datetime import date

from app.services.rules.catalog import Analyte
from app.services.rules.models import HistoryPoint, Trend

STABLE_PCT = 0.05
MAX_PREVIOUS_SHOWN = 2
MAX_HISTORY_POINTS = 6


def _sort_key(p: tuple[date | None, float]) -> date:
    return p[0] or date.min


def _outside(a: Analyte, v: float, lo: float | None, hi: float | None) -> float:
    """How far a value sits outside its range on the side(s) that matter (0 = in range)."""
    d = 0.0
    if hi is not None and a.direction != "low_bad" and v > hi:
        d = v - hi
    if lo is not None and a.direction != "high_bad" and v < lo:
        d = lo - v
    return d


def compute_trend(
    a: Analyte,
    current: float | None,
    current_date: date | None,
    previous: list[tuple[date | None, float]],
    lo: float | None,
    hi: float | None,
) -> Trend:
    prev_sorted = sorted(previous, key=_sort_key, reverse=True)  # newest first
    prev_vals = [v for _, v in prev_sorted]
    history_prev = list(reversed(prev_sorted[: MAX_HISTORY_POINTS - 1]))
    history = [HistoryPoint(date=d, value=v) for d, v in history_prev]
    if current is not None:
        history.append(HistoryPoint(date=current_date, value=current))

    if current is None or not prev_vals:
        return Trend(
            direction="none",
            meaning="none",
            previous=prev_vals[:MAX_PREVIOUS_SHOWN],
            history=history,
        )

    last = prev_vals[0]
    rel = abs(current - last) / max(abs(last), 1e-9)
    direction = "stable" if rel < STABLE_PCT else ("up" if current > last else "down")

    if lo is None and hi is None:
        meaning = "none"
    else:
        d_now, d_prev = _outside(a, current, lo, hi), _outside(a, last, lo, hi)
        if d_now == 0 and d_prev == 0:
            meaning = "in_range"
        elif d_now < d_prev:
            meaning = "improving"
        elif d_now > d_prev:
            meaning = "worsening"
        else:
            meaning = "unchanged"

    return Trend(
        direction=direction,
        meaning=meaning,
        previous=prev_vals[:MAX_PREVIOUS_SHOWN],
        history=history,
    )
