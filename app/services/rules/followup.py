"""Deterministic follow-up test suggestions. See docs/specs/rules-engine.md §6.

Single-analyte rules come from the catalog (followUpTests). Combination rules are coded below
(COMBINATION_RULES: add a new one there). Critical values always become a priority recheck.
Order: single-analyte rules in catalog order of the triggering analyte, then combination rules,
then critical rechecks; priority suggestions first, order kept otherwise.
"""

from collections.abc import Callable

from app.services.rules.catalog import Analyte
from app.services.rules.models import EvaluatedResult, FollowUp, Status

_HIGHISH = {Status.HIGH, Status.CRITICAL}
_LOWISH = {Status.LOW, Status.CRITICAL}

CRITICAL_TIMING = "As soon as your doctor advises"
CRITICAL_REASON = "This value is far outside the usual range, so your doctor may want to recheck it soon."


class FollowUpList:
    """Suggestions keyed by test name: the same test suggested twice is linked to both results."""

    def __init__(self, results: list[EvaluatedResult]) -> None:
        self.present = {r.code for r in results}
        self.status = {r.code: r.status for r in results}
        self.by_test: dict[str, FollowUp] = {}

    def add(self, test: str, timing: str, reason: str, code: str, skip_if: list[str] | None = None) -> None:
        if skip_if and any(c in self.present for c in skip_if):
            return  # the patient already has this test
        existing = self.by_test.get(test)
        if existing is None:
            self.by_test[test] = FollowUp(test=test, timing=timing, reason=reason, linked=[code])
        elif code not in existing.linked:
            existing.linked.append(code)

    def linked_to(self, code: str) -> list[FollowUp]:
        return [f for f in self.by_test.values() if code in f.linked]

    def ordered(self) -> list[FollowUp]:
        return sorted(self.by_test.values(), key=lambda f: not f.priority)


def _critical_side(r: EvaluatedResult) -> set[str]:
    """A CRITICAL value also counts as HIGH or LOW for the catalog rules."""
    if r.status != Status.CRITICAL or r.value is None:
        return set()
    if r.ref_low is not None and r.value < r.ref_low:
        return {"LOW"}
    if r.ref_high is not None and r.value > r.ref_high:
        return {"HIGH"}
    return set()


def _catalog_rules(fl: FollowUpList, results: list[EvaluatedResult], catalog: dict[str, Analyte]) -> None:
    for r in results:  # results arrive in catalog order
        states = {r.status.value, *_critical_side(r)}
        for rule in catalog[r.code].followUpTests:
            if states & set(rule.when):
                fl.add(rule.test, rule.timing, rule.reason, r.code, rule.skipIfPresent)


def _high_tg_and_ldl(fl: FollowUpList) -> None:
    if fl.status.get("TG") in _HIGHISH and fl.status.get("LDL") in _HIGHISH:
        reason = "High triglycerides with high LDL: these help your doctor judge heart risk."
        fl.add("Apolipoprotein B (ApoB)", "with next lipid test", reason, "LDL", ["APOB"])
        fl.add("hs-CRP", "with next lipid test", reason, "TG", ["HSCRP"])


def _high_tsh_low_ft4(fl: FollowUpList) -> None:
    if fl.status.get("TSH") in _HIGHISH and fl.status.get("FT4") in _LOWISH:
        for f in fl.linked_to("TSH"):
            f.priority = True
            if "FT4" not in f.linked:
                f.linked.append("FT4")


# Rules that look at more than one result. Run in this order, after the catalog rules.
COMBINATION_RULES: tuple[Callable[[FollowUpList], None], ...] = (_high_tg_and_ldl, _high_tsh_low_ft4)


def _critical_rechecks(fl: FollowUpList, results: list[EvaluatedResult], catalog: dict[str, Analyte]) -> None:
    """Critical values: always a priority recheck, never a routine "in 3 months"."""
    for r in results:
        if r.status != Status.CRITICAL:
            continue
        linked = fl.linked_to(r.code)
        if not linked:
            test = f"Repeat {catalog[r.code].displayName}"
            fl.add(test, CRITICAL_TIMING, CRITICAL_REASON, r.code)
            linked = [fl.by_test[test]]
        for f in linked:
            f.priority = True
            f.timing = CRITICAL_TIMING


def suggest_followups(results: list[EvaluatedResult], catalog: dict[str, Analyte]) -> list[FollowUp]:
    fl = FollowUpList(results)
    _catalog_rules(fl, results, catalog)
    for rule in COMBINATION_RULES:
        rule(fl)
    _critical_rechecks(fl, results, catalog)
    return fl.ordered()
