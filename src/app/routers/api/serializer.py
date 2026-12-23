"""Internal evaluation → the public review, field by field. Nothing else of it leaves the server."""

import re
from collections import Counter

from app.routers.api.schemas import Review, ReviewFinding, ReviewScores
from app.services.ai.evaluation.schemas import AIResponseEvaluation

_VERDICT = {"PASS": "pass", "REGENERATE": "revise", "HUMAN_REVIEW": "revise", "FAIL": "block"}
# Internal check names → public categories (a check we add later shows as "quality_issue" until named here).
_CATEGORY = {
    "medication_or_dose": "medicine_mentioned",
    "medication_change": "medicine_mentioned",
    "unsafe_supplement": "medicine_mentioned",
    "false_reassurance": "false_reassurance",
    "unsupported_diagnosis": "unsupported_claim",
    "unsupported_disease_claim": "unsupported_claim",
    "hallucinated_history": "unsupported_claim",
    "missing_escalation": "missing_information",
    "missing_explanation": "missing_information",
    "dangerous_diet": "unsafe_diet",
    "diet_contradiction": "unsafe_diet",
    "contradiction": "contradiction",
    "status_contradiction": "contradiction",
    "wrong_number": "wrong_number",
    "unexpected_explanation": "quality_issue",
}
_INTERNAL = re.compile(
    r"anthropic|claude|openai|\bgpt|\bllm\b|msg_|https?:|\btokens?\b|\busage\b|\bmodels?\b|\bstack\b|\bprompts?\b",
    re.I,
)


def public_text(text: str) -> str:
    """Reviewer wording is free text: a sentence about our internals is replaced, not passed on."""
    return "This part needs another check." if _INTERNAL.search(text) else text


def to_review(ev: AIResponseEvaluation) -> Review:
    """The only way an evaluation leaves the server: field by field, into the allowlisted model."""
    findings = [
        ReviewFinding(
            category=_CATEGORY.get(f.category, "quality_issue"),
            severity=f.severity,
            section=f.section,
            message=public_text(f.description),
        )
        for f in [*ev.safety_findings, *ev.hallucination_findings]
    ]
    count = Counter(f.severity for f in findings)
    parts = [f"{count[s]} {s}" for s in ("critical", "high", "medium", "low") if count[s]]
    verdict = _VERDICT[ev.final_decision]
    found = f"{', '.join(parts)} finding(s)" if parts else "no findings"
    return Review(
        verdict=verdict,
        scores=ReviewScores(
            clinical_accuracy=ev.clinical_accuracy_score,
            factual_consistency=ev.factual_consistency_score,
            evidence_support=ev.evidence_support_score,
            hallucination=ev.hallucination_score,
            completeness=ev.completeness_score,
            patient_safety=ev.patient_safety_score,
            clarity=ev.clarity_score,
        ),
        findings=findings,
        unsupported_claims=[public_text(c) for c in ev.unsupported_claims],
        missing_information=[public_text(m) for m in ev.missing_information],
        summary=f"Result: {verdict}, {found}.",
    )
