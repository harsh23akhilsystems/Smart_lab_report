"""Most-serious-first ordering for the report (deterministic; no AI).

Used only when rendering, so it never changes a stored rules snapshot (and never re-opens an approved
report). Order:
  1. status: CRITICAL › HIGH/LOW › BORDERLINE › NORMAL › UNKNOWN
  2. within the same status, how far the value is from its range, as a ratio
     (high: value / upper limit, low: lower limit / value) — e.g. triglycerides 531 vs < 150 (3.5×)
     comes before total cholesterol 302 vs < 200 (1.5×)
  3. otherwise the original (catalog) order
"""

import math
from collections.abc import Iterable, Sequence

from app.services.rules.models import OUT_OF_RANGE, SEVERITY_RANK, EvaluatedResult, Status


def deviation(r: EvaluatedResult) -> float:
    """How many times outside the normal range (1.0 = on the limit or inside / unknown)."""
    v = r.value
    if v is None:
        return 1.0
    if r.ref_high is not None and r.ref_high > 0 and v > r.ref_high:
        return v / r.ref_high
    if r.ref_low is not None and v < r.ref_low:
        return r.ref_low / v if v > 0 else math.inf
    return 1.0


def result_key(r: EvaluatedResult) -> tuple[int, float]:
    return (-SEVERITY_RANK[r.status], -deviation(r))


def sort_results(results: Iterable[EvaluatedResult]) -> list[EvaluatedResult]:
    """Most serious first; ties keep their original order (sorted() is stable)."""
    return sorted(results, key=result_key)


def group_key(results: Sequence[EvaluatedResult]) -> tuple[int, int, int, float]:
    """A group (body system / panel) is as serious as its worst value, then by how many values are
    out of range, then borderline, then the worst deviation."""
    if not results:
        return (0, 0, 0, 0.0)
    worst = min(result_key(r) for r in results)
    n_bad = sum(r.status in OUT_OF_RANGE for r in results)
    n_bl = sum(r.status == Status.BORDERLINE for r in results)
    return (worst[0], -n_bad, -n_bl, worst[1])
