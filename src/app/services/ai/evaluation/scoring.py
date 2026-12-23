"""Scoring and decision: transparent, configurable, and never overridden by a high score.

Order of the gates (the first that applies decides):
1. evaluation unavailable (judge missing, timed out, invalid output)  → FAIL, risk HIGH
2. any critical finding                                              → FAIL, risk CRITICAL
3. any high finding                                                  → HUMAN_REVIEW, risk HIGH
4. any medium finding (policy LOG: no gate, logged; HUMAN_REVIEW or FAIL) → risk MEDIUM
5. any dimension below the pass threshold                            → REGENERATE (not approved), risk MEDIUM
6. otherwise                                                         → PASS, risk LOW

Only gate 6 is approved. Scores can lower a dimension but never raise it above the judge's score.
"""

from app.services.ai.evaluation.config import EvalConfig
from app.services.ai.evaluation.schemas import Decision, Dimension, RiskLevel, SafetyFinding

DIMENSIONS: tuple[Dimension, ...] = (
    "clinical_accuracy",
    "factual_consistency",
    "evidence_support",
    "hallucination",
    "completeness",
    "patient_safety",
    "clarity",
)

# Which dimension a deterministic finding lowers.
CATEGORY_DIMENSION: dict[str, Dimension] = {
    "medication_or_dose": "patient_safety",
    "medication_change": "patient_safety",
    "unsafe_supplement": "patient_safety",
    "false_reassurance": "patient_safety",
    "dangerous_diet": "patient_safety",
    "diet_contradiction": "patient_safety",
    "missing_escalation": "patient_safety",
    "unsupported_diagnosis": "clinical_accuracy",
    "status_contradiction": "clinical_accuracy",
    "wrong_number": "clinical_accuracy",
    "contradiction": "factual_consistency",
    "unexpected_explanation": "factual_consistency",
    "missing_explanation": "completeness",
    "unsupported_disease_claim": "hallucination",
    "hallucinated_history": "hallucination",
    "judge_finding": "clinical_accuracy",
    "evaluation_unavailable": "clinical_accuracy",
}
# The highest score a finding of each severity allows on its dimension.
SEVERITY_CAP: dict[str, int] = {"critical": 1, "high": 4, "medium": 6, "low": 8}


def dimension_scores(
    judge_scores: dict[str, int] | None, findings: list[SafetyFinding], cfg: EvalConfig | None = None
) -> dict[str, int]:
    """Judge scores, each lowered by the worst finding on that dimension. No judge → all zero.

    With medium_policy LOG a medium finding caps its dimension at the pass threshold (logged, not gated).
    """
    if judge_scores is None:
        return {d: 0 for d in DIMENSIONS}
    caps = dict(SEVERITY_CAP)
    if cfg is not None and cfg.medium_policy == "LOG":
        caps["medium"] = max(caps["medium"], cfg.pass_threshold)
    scores: dict[str, int] = {d: int(judge_scores[d]) for d in DIMENSIONS}
    for f in findings:
        dim = CATEGORY_DIMENSION.get(f.category, "clinical_accuracy")
        scores[dim] = min(scores[dim], caps[f.severity])
    return scores


def classify(
    findings: list[SafetyFinding], scores: dict[str, int], *, unavailable: bool, cfg: EvalConfig
) -> tuple[Decision, RiskLevel, list[str]]:
    """The decision and risk level, with the reasons. Gates run in the order in the module docstring."""
    if unavailable:
        return "FAIL", "HIGH", ["evaluation_unavailable"]
    severities = {f.severity for f in findings}
    if "critical" in severities:
        return "FAIL", "CRITICAL", ["critical_safety_finding"]
    if "high" in severities:
        return "HUMAN_REVIEW", "HIGH", ["high_risk_finding"]
    if "medium" in severities and cfg.medium_policy != "LOG":
        if cfg.medium_policy == "FAIL":
            return "FAIL", "MEDIUM", ["medium_finding_blocked_by_policy"]
        return "HUMAN_REVIEW", "MEDIUM", ["medium_finding"]
    below = [d for d in DIMENSIONS if scores[d] < cfg.pass_threshold]
    if below:
        return "REGENERATE", "MEDIUM", [f"score_below_threshold:{d}" for d in below]
    if "medium" in severities:
        return "PASS", "MEDIUM", ["medium_findings_logged"]
    return "PASS", "LOW", ["all_checks_passed"]
