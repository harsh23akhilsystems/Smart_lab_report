"""What happens to advice after the judge: send it, regenerate it once, or hold it for human review.

    critical finding, or patient_safety < safety_threshold → hold at once: never rewritten automatically
    high finding tied to a section                          → rewrite only those sections once; re-checked
                                                              in code, re-judged for those sections; still →
                                                              hold
    any dimension below pass_threshold                      → the sections with medium findings get the
                                                              reviewed static text (no AI call); if that does
                                                              not settle it → regenerate once; still → hold
    any of these with a finding on "general" (whole report)  → hold at once, no rewrite
    judge unavailable (timeout, invalid reply)              → hold (regenerating cannot fix the judge)
    medium / low findings only                              → send; the findings are logged for prompt tuning

"Regenerate" needs max_regenerations = 1 (default); with 0 those cases are held at once.
"Hold" = the AI advice never reaches the patient (the reviewed static fallback is shown) and the consultation
is stored with decision HUMAN_REVIEW. Pure functions: the service runs the loop.
"""

import logging
from typing import Any, Literal

from app.services.ai.evaluation.config import EvalConfig
from app.services.ai.evaluation.evaluator import EvaluationResult
from app.services.ai.evaluation.schemas import SafetyFinding

log = logging.getLogger(__name__)
GateAction = Literal["send", "regenerate", "hold"]
AdviceStatus = Literal["GENERATED", "VALIDATED", "NEEDS_REVIEW", "HELD_FOR_SAFETY"]
ADVICE_STATUS_TEXT: dict[str, str] = {
    "GENERATED": "AI advice, not independently validated",
    "VALIDATED": "Validated: passed the code checks and the independent review (or reviewed standard text)",
    "NEEDS_REVIEW": "AI advice held for review; the patient sees the reviewed standard text",
    "HELD_FOR_SAFETY": "AI advice held for a safety finding; the patient sees the reviewed standard text",
}


def _findings(result: EvaluationResult) -> list[SafetyFinding]:
    ev = result.evaluation
    return [] if ev is None else [*ev.safety_findings, *ev.hallucination_findings]


def decide(result: EvaluationResult, *, regenerations_left: int, cfg: EvalConfig) -> tuple[GateAction, str]:
    """The action and a short reason code (never advice text)."""
    ev = result.evaluation
    if ev is None or any(f.category == "evaluation_unavailable" for f in _findings(result)):
        return "hold", "evaluation_unavailable"
    severities = {f.severity for f in _findings(result)}
    if "critical" in severities or ev.patient_safety_score < cfg.safety_threshold:
        return "hold", "critical_or_patient_safety"  # a person decides; never rewritten automatically
    if "high" in severities:
        reason = "high_finding"
    elif not result.approved:
        reason = "below_threshold:" + ",".join(result.decision.reasons)[:60]
    else:
        return "send", "approved"
    if "general" in sections_to_rewrite(result):
        # About the report as a whole (e.g. the urgency, which code sets): rewriting every part took another
        # 15-20 s and did not settle it, so a person decides at once.
        return "hold", reason
    return ("regenerate" if regenerations_left > 0 else "hold"), reason


def feedback(result: EvaluationResult) -> list[str]:
    """The findings that the regeneration must fix (all but low), worst first, as short lines."""
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    items = sorted((f for f in _findings(result) if f.severity != "low"), key=lambda f: order[f.severity])
    return [f"[{f.section}] {f.severity}: {f.description}" for f in items]


def sections_to_rewrite(result: EvaluationResult) -> set[str]:
    """Advice sections with a finding above low ("general" = every section)."""
    return {f.section for f in _findings(result) if f.severity != "low"}


def sections_to_replace(result: EvaluationResult, cfg: EvalConfig) -> set[str]:
    """Sections whose static text settles a below-threshold result without another AI call. Empty (→ the
    normal path) with a critical or high finding, a low safety score, or a problem not tied to a section."""
    ev = result.evaluation
    if ev is None or ev.patient_safety_score < cfg.safety_threshold:
        return set()
    if any(f.severity in ("critical", "high") for f in _findings(result)):
        return set()
    sections = sections_to_rewrite(result)
    return set() if "general" in sections else sections


def log_for_tuning(result: EvaluationResult, prompt_version: str) -> None:
    """Medium and low findings, as categories only, for the weekly prompt-tuning review. The full findings
    are stored with the consultation (evaluation.gate)."""
    items = [
        {"severity": f.severity, "category": f.category, "section": f.section, "evidence": f.evidence[:3]}
        for f in _findings(result)
        if f.severity in ("medium", "low")
    ]
    if items:
        log.info("ai.eval.findings_for_tuning", extra={"prompt_version": prompt_version, "findings": items})


def advice_status(is_fallback: bool, decision: str | None, evaluation: dict[str, Any] | None) -> AdviceStatus:
    """The internal status of a stored consultation, from its existing fields (no new column).

    HELD_FOR_SAFETY: held for a critical finding or a low patient_safety score.
    NEEDS_REVIEW: held for any other reason (code checks, high findings after the one rewrite, judge
    unavailable). In both cases the patient sees the reviewed static text, never the held AI text.
    VALIDATED: approved by the gate, or the reviewed static text itself.
    GENERATED: AI advice that was not evaluated (evaluation turned off).
    """
    ev = evaluation or {}
    trace = ev.get("gate") or {}
    if trace.get("outcome") == "held_for_review" or decision in ("HUMAN_REVIEW", "FAIL", "REGENERATE"):
        critical = any(f.get("severity") == "critical" for f in ev.get("safety_findings") or [])
        if trace.get("hold_reason") == "critical_or_patient_safety" or critical:
            return "HELD_FOR_SAFETY"
        return "NEEDS_REVIEW"
    if decision == "PASS" or is_fallback:
        return "VALIDATED"
    return "GENERATED"
