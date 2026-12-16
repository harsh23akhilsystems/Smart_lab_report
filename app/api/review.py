"""The review of AI advice: request → our rules engine → advice → independent review → allowlisted payload."""

import re
from collections import Counter
from typing import Any

from app.ai_evaluation import evaluate_output
from app.ai_evaluation.repair import static_texts
from app.ai_evaluation.schemas import AIResponseEvaluation
from app.api.envelope import ApiError, ErrorCode, ErrorDetail
from app.api.schemas import Review, ReviewFinding, ReviewRequest, ReviewScores
from app.config import get_settings
from app.db import Session
from app.models import Consultation
from app.request_context import request_id
from app.services.ai import usage
from app.services.ai.input_builder import build_consultation_input, input_hash
from app.services.ai.service import default_client, generate_output
from app.services.extraction.parser import parse_range
from app.services.rules.catalog import load_catalog
from app.services.rules.engine import run_rules
from app.services.rules.models import PatientInput, ResultInput, RulesInput, RulesResult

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


def _public_text(text: str) -> str:
    """Reviewer wording is free text: a sentence about our internals is replaced, not passed on."""
    return "This part needs another check." if _INTERNAL.search(text) else text


def to_review(ev: AIResponseEvaluation) -> Review:
    """The only way an evaluation leaves the server: field by field, into the allowlisted model."""
    findings = [
        ReviewFinding(
            category=_CATEGORY.get(f.category, "quality_issue"),
            severity=f.severity,
            section=f.section,
            message=_public_text(f.description),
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
        unsupported_claims=[_public_text(c) for c in ev.unsupported_claims],
        missing_information=[_public_text(m) for m in ev.missing_information],
        summary=f"Result: {verdict}, {found}.",
    )


def stored_review(consultation: Consultation | None) -> Review:
    """The review saved with a report's advice. NOT_FOUND when the advice was never reviewed (e.g. AI off)."""
    raw: dict[str, Any] = dict((consultation.evaluation if consultation else None) or {})
    raw.pop("gate", None)
    if not raw:
        raise ApiError(ErrorCode.NOT_FOUND)
    ev = AIResponseEvaluation.model_validate(raw)
    if any(f.category == "evaluation_unavailable" for f in ev.safety_findings):
        raise ApiError(ErrorCode.NOT_FOUND)
    return to_review(ev)


def _rules(req: ReviewRequest) -> RulesResult:
    known = load_catalog().by_code()
    details: list[ErrorDetail] = []
    results: list[ResultInput] = []
    seen: set[str] = set()
    for i, lab in enumerate(req.labs):
        code = lab.code.strip().upper()
        low = high = None
        if code not in known:
            details.append(ErrorDetail(field=f"labs[{i}].code", issue="is not a supported test code"))
        elif code in seen:
            details.append(ErrorDetail(field=f"labs[{i}].code", issue="appears more than once"))
        if lab.range and lab.range.strip():
            low, high = parse_range(lab.range)[:2]
            if low is None and high is None:
                details.append(
                    ErrorDetail(field=f"labs[{i}].range", issue='must look like "4-11", "<6" or ">40"')
                )
        seen.add(code)
        results.append(ResultInput(code=code, value=lab.value, unit=lab.unit, ref_low=low, ref_high=high))
    if details:
        raise ApiError(ErrorCode.VALIDATION_ERROR, None, details)
    patient = PatientInput(age=req.patient.age, gender=req.patient.sex, activity=req.patient.activity)
    return run_rules(RulesInput(patient=patient, results=results))


def create_review(db: Session, req: ReviewRequest) -> Review:
    """SERVICE_UNAVAILABLE when the AI is off, fails or times out: a review is never invented."""
    rules = _rules(req)
    p = req.patient
    inp = build_consultation_input(
        age=p.age, gender=p.sex, diet_preference=p.diet_preference, region=None, activity=p.activity,
        allergies=p.allergies, problems=[], language=req.options.language, rules=rules,
    )  # fmt: skip
    writer, judge = default_client(), default_client("judge")
    if writer is None or judge is None:
        raise ApiError(ErrorCode.SERVICE_UNAVAILABLE)
    name = get_settings().ai_model
    with usage.track() as calls:
        advice, is_fallback, _hits, _outcome = generate_output(inp, "maintain", writer)
        result = None
        if not is_fallback:
            result = evaluate_output(
                inp, advice, judge=judge, report_key=request_id() or "review", generator_model=name,
                input_hash=input_hash(inp, name),
                trusted=static_texts(generate_output(inp, "maintain", None)[0]),
            )  # fmt: skip
            if result.judge_call is not None:
                usage.record("judge", None, result.judge_call)
    usage.save(db, None, calls)
    db.commit()
    ev = result.evaluation if result is not None else None
    if ev is None or any(f.category == "evaluation_unavailable" for f in ev.safety_findings):
        raise ApiError(ErrorCode.SERVICE_UNAVAILABLE)
    return to_review(ev)
