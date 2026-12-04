"""Deterministic follow-up test suggestions. See docs/specs/rules-engine.md §6.

Single-analyte rules come from the catalog (followUpTests). Combination rules are coded below.
Order: single-analyte rules in catalog order of the triggering analyte, then combination rules.
"""

from app.services.rules.catalog import Analyte
from app.services.rules.models import EvaluatedResult, FollowUp, Status

_HIGHISH = {Status.HIGH, Status.CRITICAL}
_LOWISH = {Status.LOW, Status.CRITICAL}


def suggest_followups(results: list[EvaluatedResult], catalog: dict[str, Analyte]) -> list[FollowUp]:
    present = {r.code for r in results}
    status = {r.code: r.status for r in results}
    out: dict[str, FollowUp] = {}

    def add(test: str, timing: str, reason: str, code: str, skip_if: list[str] | None = None) -> None:
        if skip_if and any(c in present for c in skip_if):
            return
        if test in out:
            if code not in out[test].linked:
                out[test].linked.append(code)
            return
        out[test] = FollowUp(test=test, timing=timing, reason=reason, linked=[code])

    for r in results:  # results arrive in catalog order
        states = {r.status.value, *_critical_side(r)}  # a CRITICAL value also counts as HIGH/LOW
        for rule in catalog[r.code].followUpTests:
            if states & set(rule.when):
                add(rule.test, rule.timing, rule.reason, r.code, rule.skipIfPresent)

    # ── combination rules ──
    if status.get("TG") in _HIGHISH and status.get("LDL") in _HIGHISH:
        reason = "High triglycerides with high LDL: these help your doctor judge heart risk."
        add("Apolipoprotein B (ApoB)", "with next lipid test", reason, "LDL", ["APOB"])
        add("hs-CRP", "with next lipid test", reason, "TG", ["HSCRP"])

    if status.get("TSH") in _HIGHISH and status.get("FT4") in _LOWISH:
        for f in out.values():
            if "TSH" in f.linked:
                f.priority = True
                if "FT4" not in f.linked:
                    f.linked.append("FT4")

    # ── critical values: always a priority recheck, never a routine "in 3 months" ──
    for r in results:
        if r.status != Status.CRITICAL:
            continue
        linked = [f for f in out.values() if r.code in f.linked]
        if not linked:
            name = catalog[r.code].displayName
            add(f"Repeat {name}", CRITICAL_TIMING, CRITICAL_REASON, r.code)
            linked = [out[f"Repeat {name}"]]
        for f in linked:
            f.priority = True
            f.timing = CRITICAL_TIMING

    return sorted(out.values(), key=lambda f: not f.priority)  # priority first, order kept otherwise


CRITICAL_TIMING = "As soon as your doctor advises"
CRITICAL_REASON = "This value is far outside the usual range, so your doctor may want to recheck it soon."


def _critical_side(r: EvaluatedResult) -> set[str]:
    if r.status != Status.CRITICAL or r.value is None:
        return set()
    if r.ref_low is not None and r.value < r.ref_low:
        return {"LOW"}
    if r.ref_high is not None and r.value > r.ref_high:
        return {"HIGH"}
    return set()
