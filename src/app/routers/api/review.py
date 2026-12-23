"""The review of AI advice: request → our rules engine → advice → independent review → allowlisted payload."""

from typing import Any

from app.core.config import get_settings
from app.core.db import Session
from app.core.request_context import request_id
from app.models import Consultation
from app.routers.api.envelope import ApiError, ErrorCode, ErrorDetail
from app.routers.api.schemas import Review, ReviewRequest
from app.routers.api.serializer import to_review
from app.services.ai.advice.input_builder import build_consultation_input, input_hash
from app.services.ai.advice.service import default_client, generate_output
from app.services.ai.evaluation import evaluate_output
from app.services.ai.evaluation.repair import static_texts
from app.services.ai.evaluation.schemas import AIResponseEvaluation
from app.services.ai.monitoring import usage
from app.services.extraction.parser import parse_range
from app.services.rules.catalog import load_catalog
from app.services.rules.engine import run_rules
from app.services.rules.models import PatientInput, ResultInput, RulesInput, RulesResult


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
