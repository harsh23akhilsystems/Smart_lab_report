"""How soon the patient should see a doctor: routine | see_doctor_soon | urgent. Deterministic, no AI.

Rules live in src/app/data/urgency_rules.json (configurable, reviewed text). Any CRITICAL result is urgent.
The level, the rule ids that fired and the warning signs are passed to the advice generator and the judge;
the patient-facing lines come from the same file (`urgency_lines`).
"""

import json
import operator
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from app.services.rules.models import RulesResult, Status

Urgency = Literal["routine", "see_doctor_soon", "urgent"]
URGENCY_RANK: dict[str, int] = {"routine": 0, "see_doctor_soon": 1, "urgent": 2}
RULES_PATH = Path(__file__).resolve().parents[2] / "data" / "urgency_rules.json"
_OPS: dict[str, Callable[[float, float], bool]] = {
    "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
}  # fmt: skip


class UrgencyResult(BaseModel):
    level: Urgency = "routine"
    reasons: list[str] = []  # rule ids, e.g. "platelets_below_100", "critical:PLT"
    warning_signs: list[str] = []  # sign keys, e.g. "bleeding_bruising"


@lru_cache(maxsize=1)
def load_rules(path: Path = RULES_PATH) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _holds(cond: dict[str, Any], by_code: dict[str, Any]) -> bool:
    r = by_code.get(cond["code"])
    if r is None:
        return False
    if "status" in cond:
        return r.status.value in cond["status"]
    # A value in an unrecognised unit cannot be compared with a threshold in the catalog unit.
    if r.value is None or "unit_unknown" in r.warnings:
        return False
    return _OPS[cond["op"]](r.value, float(cond["value"]))


def assess(rules: RulesResult, config: dict[str, Any] | None = None) -> UrgencyResult:
    cfg = config or load_rules()
    by_code = {r.code: r for r in rules.results}
    level: Urgency = "routine"
    reasons: list[str] = []
    signs: list[str] = []

    def bump(new: Urgency, reason: str, new_signs: list[str]) -> None:
        nonlocal level
        if URGENCY_RANK[new] > URGENCY_RANK[level]:
            level = new
        reasons.append(reason)
        signs.extend(s for s in new_signs if s not in signs)

    for rule in cfg["rules"]:
        if rule["when"] and all(_holds(c, by_code) for c in rule["when"]):
            bump(rule["level"], rule["id"], list(rule.get("warningSigns", [])))
    for r in rules.results:
        if r.status == Status.CRITICAL:
            bump("urgent", f"critical:{r.code}", list(cfg.get("criticalWarningSigns", [])))
    return UrgencyResult(level=level, reasons=reasons, warning_signs=signs)


def urgency_lines(level: str, signs: list[str], language: str) -> tuple[str, str] | None:
    """(doctor-visit line, warning-signs line) for the patient, or None when the level is routine."""
    if level == "routine":
        return None
    t = load_rules()["texts"]["hi" if language == "hi" else "en"]
    names = [t["signs"][s] for s in signs if s in t["signs"]] or [t["signs"]["feel_very_unwell"]]
    return t[level], f"{t['warningLead']}: {'; '.join(names)}."
