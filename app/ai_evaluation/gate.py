"""What happens to advice after the judge: send it, regenerate it once, or hold it for human review.

    critical finding, or patient_safety < safety_threshold → regenerate once with the findings; still → hold
    high finding                                            → regenerate once; still → hold
    any dimension below pass_threshold                      → the sections with medium findings get the
                                                              reviewed static text (no AI call); if that does
                                                              not settle it → regenerate once; still → hold
    any of these with a finding on "general" (whole report)  → hold at once, no rewrite
    judge unavailable (timeout, invalid reply)              → hold (regenerating cannot fix the judge)
    medium / low findings only                              → send; the findings are logged for prompt tuning

"Regenerate" needs max_regenerations = 1; with the default 0 those cases are held at once.
"Hold" = the AI advice never reaches the patient (the reviewed static fallback is shown) and the consultation
is stored with decision HUMAN_REVIEW. Pure functions: the service runs the loop.
"""

import logging
from typing import Literal

from app.ai_evaluation.config import EvalConfig
from app.ai_evaluation.evaluator import EvaluationResult
from app.ai_evaluation.schemas import SafetyFinding

log = logging.getLogger(__name__)
GateAction = Literal["send", "regenerate", "hold"]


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
        reason = "critical_or_patient_safety"
    elif "high" in severities:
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
