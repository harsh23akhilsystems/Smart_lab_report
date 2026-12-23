"""The "Request & Response" records of a report's AI steps, for staff and admins.

A record is built field by field into app.routers.api.schemas.ActivityRecord (an allowlist) from OUR typed
input, the final checked advice and the public review. The provider's request or answer is never copied, so
there is nothing to strip. Free text is cleaned as well: people are masked and words about our internals
are hidden.

AI advice that was blocked is not stored and not shown: the record says why it was not used. Reports from
before this existed get their records rebuilt from the saved data (`rebuilt: true`), without an AI call.
"""

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from app.core.db import Session
from app.core.logging_setup import MASK, mask
from app.core.request_context import request_id
from app.models import AIActivity, Consultation, Report
from app.routers.api import schemas as api
from app.routers.api.envelope import ErrorCode
from app.routers.api.serializer import to_review
from app.services.ai.advice.input_builder import _range
from app.services.ai.advice.schemas import ConsultationInput, ConsultationOutput, PatientAdvice
from app.services.ai.evaluation import EvaluationResult, precheck
from app.services.ai.evaluation.repair import static_texts
from app.services.ai.evaluation.schemas import AIResponseEvaluation, SafetyFinding
from app.services.ai.providers.client import CallResult
from app.services.rules.models import RulesResult

log = logging.getLogger(__name__)
MAX_RECORDS = 50  # newest kept in one answer

Step = Literal["Advice generation", "Quality review"]
STANDARD = "The report shows the reviewed standard text."
NOT_WRITTEN = f"The advice could not be written. {STANDARD}"
CHECKS_FAILED = f"The advice did not pass the automatic checks, so it was not used. {STANDARD}"
NOT_APPROVED = f"The quality review did not approve the advice, so it was not used. {STANDARD}"
NOT_REVIEWED = f"The advice could not be reviewed, so it was not used. {STANDARD}"
REVIEW_FAILED = "Review failed"


@dataclass
class _Draft:
    """One step as it happened: facts only, no content except our own evaluation."""

    step: Step
    started_at: datetime
    duration_ms: int | None
    attempt: int
    format_valid: bool | None
    failure: str | None = None  # error type of the call, never its text
    evaluation: AIResponseEvaluation | None = None


_steps: ContextVar[list[_Draft] | None] = ContextVar("ai_activity_steps", default=None)


def now() -> datetime:
    return datetime.now(UTC)


def _since(started: datetime) -> int:
    return int((now() - started).total_seconds() * 1000)


@contextmanager
def collect() -> Iterator[list[_Draft]]:
    steps: list[_Draft] = []
    token = _steps.set(steps)
    try:
        yield steps
    finally:
        _steps.reset(token)


def advice(started: datetime, results: list[CallResult]) -> None:
    """The parallel parts of one advice, as one step."""
    steps = _steps.get()
    if steps is None:
        return
    failure = next((r.error or r.outcome for r in results if r.value is None), None)
    steps.append(
        _Draft(
            "Advice generation", started, _since(started), max(r.attempts for r in results),
            _format_valid(failure), failure,
        )
    )  # fmt: skip


def review(started: datetime, result: EvaluationResult) -> None:
    steps = _steps.get()
    if steps is None:
        return
    call, ev = result.judge_call, result.evaluation
    failure = _unavailable(ev)
    steps.append(
        _Draft(
            "Quality review", started, _since(started), call.attempts if call else 1,
            _format_valid(failure), failure, None if failure else ev,
        )
    )  # fmt: skip


def _findings(ev: AIResponseEvaluation) -> list[SafetyFinding]:
    return [*ev.safety_findings, *ev.hallucination_findings]


def _unavailable(ev: AIResponseEvaluation | None) -> str | None:
    """Why there is no usable review (an error type), or None when there is one."""
    if ev is None:
        return "record_invalid"
    for f in ev.safety_findings:
        if f.category == "evaluation_unavailable":
            return (f.evidence or ["unknown"])[0]
    return None


def _format_valid(failure: str | None) -> bool | None:
    if failure is None:
        return True
    return False if failure.startswith("invalid_output") else None  # no answer: nothing to check


# ───────────── building the allowlisted record ─────────────

_INTERNAL = re.compile(r"\S*(?:model|token|usage|msg_|claude|anthropic|openai|prompt|http)\S*", re.I)


def _clean(text: str, person: list[str]) -> str:
    text = mask(text)
    for word in person:
        text = re.sub(rf"\b{re.escape(word)}\b", MASK, text, flags=re.I)
    return _INTERNAL.sub("[hidden]", text)


def _clean_all(v: Any, person: list[str]) -> Any:
    if isinstance(v, str):
        return _clean(v, person)
    if isinstance(v, list):
        return [_clean_all(x, person) for x in v]
    return {k: _clean_all(x, person) for k, x in v.items()} if isinstance(v, dict) else v


def _person(report: Report) -> list[str]:
    """The words of the patient's name ("Patient <number>" is the placeholder of an import without names)."""
    words = re.findall(r"[^\W_]{3,}", report.patient.name)
    return [w for w in words if w.lower() != "patient"]


def _request(
    report: Report, rules: RulesResult, inp: ConsultationInput, person: list[str]
) -> api.ActivityRequest:
    p = inp.patient
    dates = [r.sample_date for r in rules.results if r.sample_date]
    return api.ActivityRequest(
        patient=api.ActivityPatient(
            age=p.age,
            sex=p.gender,
            diet_preference=p.dietPreference,
            activity=p.activity,
            allergies=[_clean(a, person) for a in p.allergies],
        ),
        labs=[
            api.ActivityLab(
                code=r.code,
                value=r.value if r.value is not None else _clean(r.value_text or "", person),
                unit=r.unit,
                range=_range(r.ref_low, r.ref_high),
                status=r.status.value,
            )
            for r in rules.results
        ],
        language=inp.language,
        report_date=max(dates) if dates else None,
        urgency=inp.urgency,
    )


def _review_record(d: _Draft, request: api.ActivityRequest, person: list[str]) -> api.ActivityRecord:
    result = error = None
    numbers: bool | None = None
    if d.evaluation is not None:
        result = api.Review.model_validate(_clean_all(to_review(d.evaluation).model_dump(), person))
        numbers = not any(f.category == "wrong_number" for f in _findings(d.evaluation))
    else:
        error = _error(d, REVIEW_FAILED)
    return _record(d, request, result, numbers, error)


def _error(d: _Draft, text: str) -> api.ActivityError:
    """A simple message. `failure` only picks the words; it is never shown."""
    failure = d.failure or ""
    if "Timeout" in failure:
        text, code = f"{text.rstrip('.')}: no answer in time.", ErrorCode.SERVICE_UNAVAILABLE
    elif failure.startswith("invalid_output"):
        code = ErrorCode.PROCESSING_FAILED
    else:
        code = ErrorCode.SERVICE_UNAVAILABLE
    if d.attempt > 1:
        text = f"{text.rstrip('.')}, retried once."
    return api.ActivityError(code=code, message=text if text.endswith(".") else f"{text}.")


def _record(
    d: _Draft,
    request: api.ActivityRequest,
    result: PatientAdvice | api.Review | None,
    numbers: bool | None,
    error: api.ActivityError | None,
) -> api.ActivityRecord:
    return api.ActivityRecord(
        request_id=request_id(),
        step=d.step,
        status="failed" if error else "success",
        started_at=d.started_at,
        duration_ms=d.duration_ms,
        attempt=d.attempt,
        request=request,
        response=api.ActivityResponse(
            result=result,
            checks=api.ActivityChecks(format_valid=d.format_valid, numbers_match_data=numbers),
        ),
        error=error,
    )


def _build(
    report: Report,
    rules: RulesResult,
    inp: ConsultationInput,
    output: ConsultationOutput,
    is_fallback: bool,
    evaluation: dict[str, Any] | None,
    steps: list[_Draft],
) -> list[api.ActivityRecord]:
    person = _person(report)
    request = _request(report, rules, inp, person)
    gate: dict[str, Any] = (evaluation or {}).get("gate") or {}
    last_advice = max((i for i, d in enumerate(steps) if d.step == "Advice generation"), default=-1)
    out: list[api.ActivityRecord] = []
    for i, d in enumerate(steps):
        if d.step == "Quality review":
            out.append(_review_record(d, request, person))
        elif d.failure:
            out.append(_record(d, request, None, None, _error(d, NOT_WRITTEN)))
        elif i != last_advice or is_fallback:  # blocked AI text is never stored or shown
            reason = str(gate.get("hold_reason") or "")
            text = NOT_APPROVED
            if reason.startswith("precheck"):
                text = CHECKS_FAILED
            elif reason == "evaluation_unavailable":
                text = NOT_REVIEWED
            error = api.ActivityError(code=ErrorCode.PROCESSING_FAILED, message=text)
            out.append(_record(d, request, None, _numbers_ok(gate), error))
        else:
            view = output.patient_view()
            fails = precheck.check(inp, view, static_texts(_static(inp)))
            result = PatientAdvice.model_validate(_clean_all(view.model_dump(), person))
            out.append(
                _record(d, request, result, not any(f.check == "number_not_in_data" for f in fails), None)
            )
    return out


def _static(inp: ConsultationInput) -> ConsultationOutput:
    from app.services.ai.advice.service import generate_output

    return generate_output(inp, "maintain", None)[0]


def _numbers_ok(gate: dict[str, Any]) -> bool | None:
    """From the last code checks of advice that was not used."""
    runs = [a for a in gate.get("attempts") or [] if a.get("stage") == "precheck"]
    if not runs:
        return None
    return not any(str(f).startswith("number_not_in_data") for f in runs[-1].get("failures") or [])


def save(
    db: Session,
    report: Report,
    rules: RulesResult,
    inp: ConsultationInput,
    output: ConsultationOutput,
    is_fallback: bool,
    evaluation: dict[str, Any] | None,
    steps: list[_Draft],
) -> None:
    """Adds this run's records to the session (saved with the advice). Never stops a report."""
    try:
        records = _build(report, rules, inp, output, is_fallback, evaluation, steps)
    except Exception as e:
        log.warning("ai.activity_failed", extra={"error": type(e).__name__})
        return
    for r in records:
        db.add(AIActivity(report_id=report.id, record=r.model_dump(mode="json", by_alias=True)))


# ───────────── reading ─────────────


def records_for(db: Session, report: Report) -> list[api.ActivityRecord]:
    """Stored records, oldest first. A record is validated again, so only allowlisted fields can leave."""
    rows = db.find(AIActivity, order="-created_at", limit=MAX_RECORDS, report_id=report.id)
    if rows:
        return [api.ActivityRecord.model_validate(r.record) for r in reversed(rows)]
    return _rebuild(db, report)


def _rebuild(db: Session, report: Report) -> list[api.ActivityRecord]:
    """For reports without records: from the latest AI advice and its review. Uses the patient details of
    today. Empty when the AI wrote nothing (switched off or not reachable)."""
    from app.services.ai.advice.service import consultation_input_for

    found = db.find(Consultation, order="-created_at", report_id=report.id, doctor_edited=False)
    cons = found[0] if found else None
    if cons is None or report.rules_snapshot is None or (cons.is_fallback and cons.evaluation is None):
        return []
    rules = RulesResult.model_validate(report.rules_snapshot)
    steps = [_Draft("Advice generation", cons.created_at, None, 1, True)]
    raw = {k: v for k, v in (cons.evaluation or {}).items() if k != "gate"}
    if raw:
        ev = AIResponseEvaluation.model_validate(raw)
        failure = _unavailable(ev)
        steps.append(
            _Draft(
                "Quality review", ev.evaluation_timestamp, None, 1,
                _format_valid(failure), failure, None if failure else ev,
            )
        )  # fmt: skip
    records = _build(
        report,
        rules,
        consultation_input_for(report, rules),
        ConsultationOutput.model_validate(cons.output),
        cons.is_fallback,
        cons.evaluation,
        steps,
    )
    return [r.model_copy(update={"request_id": None, "rebuilt": True}) for r in records]
