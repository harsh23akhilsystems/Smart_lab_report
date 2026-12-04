"""Consultation lifecycle: input → cache → AI (OpenAI/Groq) or fallback → postprocess → guard → save.

Rendering and PDF export never call this; only report generation and "Regenerate advice" do.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Consultation, Report
from app.services.ai.client import ChatClient, GroqChat, OpenAIChat, call_json
from app.services.ai.fallback import build_fallback
from app.services.ai.guard import guard_advice
from app.services.ai.input_builder import build_consultation_input, input_hash
from app.services.ai.postprocess import postprocess
from app.services.ai.prompts.consultation import PROMPT_VERSION, build_messages
from app.services.ai.schemas import (
    ADVICE_PARTS,
    NESTED_PART_KEYS,
    AdviceExplain,
    ConsultationInput,
    ConsultationOutput,
)
from app.services.rules.models import RulesResult
from app.services.timing import note, stage

log = logging.getLogger(__name__)
FALLBACK_MODEL = "static-fallback"


def consultation_input_for(report: Report, rules: RulesResult) -> ConsultationInput:
    p = report.patient
    lang: Literal["en", "hi"] = "hi" if report.language == "hi" else "en"
    return build_consultation_input(
        age=p.age,
        gender=p.gender,
        diet_preference=p.diet_preference,
        region=p.region,
        activity=report.activity_level,
        allergies=list(p.allergies or []),
        problems=list(report.problems or []),
        language=lang,
        rules=rules,
    )


def generate_output(
    inp: ConsultationInput, goal: str, client: ChatClient | None
) -> tuple[ConsultationOutput, bool, list[str], str]:
    """Returns (output, is_fallback, guard_hits, outcome)."""
    fallback = build_fallback(inp, goal)
    result_value = None
    outcome = "fallback"
    if client is not None:
        result_value, outcome = _ai_advice(client, inp)

    is_fallback = not isinstance(result_value, ConsultationOutput)
    raw = fallback if is_fallback else result_value
    assert isinstance(raw, ConsultationOutput)
    with stage("ai.postprocess_guard"):
        out = postprocess(raw, inp, fallback=fallback)
        patient, hits = guard_advice(out.patient_view())
    final = ConsultationOutput(
        **patient.model_dump(),
        doctorOnlyConsiderations=out.doctorOnlyConsiderations,
    )
    return final, is_fallback, hits, outcome


# The explanations are the longest part (one block per abnormal test); with 4+ abnormal tests they are
# split into two parallel requests by code so they don't become the slowest part.
SPLIT_EXPLANATIONS_FROM = 4


def _advice_jobs(inp: ConsultationInput) -> list[tuple[type[BaseModel], list[str] | None]]:
    codes = [a.code for a in inp.abnormal]
    jobs: list[tuple[type[BaseModel], list[str] | None]] = []
    for part in ADVICE_PARTS:
        if part is AdviceExplain and len(codes) >= SPLIT_EXPLANATIONS_FROM:
            half = (len(codes) + 1) // 2
            jobs += [(part, codes[:half]), (part, codes[half:])]
        else:
            jobs.append((part, None))
    return jobs


def _ai_advice(client: ChatClient, inp: ConsultationInput) -> tuple[ConsultationOutput | None, str]:
    """Writes the advice as parallel parts (≈ time of the slowest part instead of the sum).

    Each part is validated on its own (with its corrective retry); the merged result is validated
    again as a whole. Any part failing → None (the caller uses the static fallback for everything,
    so one report never mixes AI and fallback text).
    """
    jobs = _advice_jobs(inp)
    # httpx logs a request only when its response arrives; log the start so the timeline is readable.
    log.info("ai.consultation.start", extra={"parallel_requests": len(jobs)})
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        results = list(
            pool.map(lambda job: call_json(client, build_messages(inp, job[0], job[1]), job[0]), jobs)
        )
    outcomes = [r.outcome for r in results]
    outcome = "fallback" if "fallback" in outcomes else ("retry_ok" if "retry_ok" in outcomes else "ok")
    log.info(
        "ai.consultation",
        extra={
            "outcome": outcome,
            "latency_ms": max(r.latency_ms for r in results),
            "parts": {
                f"{job[0].__name__}{i}": r.outcome
                for i, (job, r) in enumerate(zip(jobs, results, strict=True))
            },
            "parts_ms": [r.latency_ms for r in results],
        },
    )
    note(
        ai_advice_ms=max(r.latency_ms for r in results),
        ai_advice_parts_ms={
            f"{job[0].__name__}{i}": r.latency_ms
            for i, (job, r) in enumerate(zip(jobs, results, strict=True))
        },
        ai_advice_parallel_requests=len(jobs),
        ai_advice_outcome=outcome,
        ai_advice_errors={
            f"{job[0].__name__}{i}": r.error
            for i, (job, r) in enumerate(zip(jobs, results, strict=True))
            if r.error
        },
    )
    if outcome == "fallback":
        return None, outcome
    merged: dict[str, Any] = {}
    explanations: list[object] = []
    for r in results:
        assert r.value is not None
        data = r.value.model_dump()
        explanations += data.pop("parameterExplanations", [])
        for key, parent in NESTED_PART_KEYS.items():  # e.g. the day plan goes back under `diet`
            if key in data:
                merged.setdefault(parent, {})[key] = data.pop(key)
        for key, value in data.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key].update(value)
            else:
                merged[key] = value
    merged["parameterExplanations"] = explanations  # postprocess keeps one per abnormal code
    try:
        return ConsultationOutput.model_validate(merged), outcome
    except Exception as e:  # cannot happen if every key is in exactly one part; stay safe anyway
        log.warning("ai.merge_failed", extra={"error": type(e).__name__})
        return None, "fallback"


def default_client(purpose: Literal["consultation", "extract"] = "consultation") -> ChatClient | None:
    """The configured AI provider, or None (→ built-in reader + static fallback advice).

    `extract` (reading values) is short and needs no reasoning; `consultation` writes the long advice
    JSON and gets a longer timeout so it finishes instead of timing out into the fallback.
    """
    s = get_settings()
    if not s.ai_enabled:
        return None
    try:
        if s.ai_provider == "anthropic":
            from app.services.ai.anthropic_chat import AnthropicChat

            if purpose == "extract":
                return AnthropicChat(timeout=s.anthropic_timeout_seconds, effort=s.anthropic_extract_effort)
            return AnthropicChat(timeout=s.anthropic_consultation_timeout_seconds, effort=s.anthropic_effort)
        if s.ai_provider == "openai":
            if purpose == "extract":
                return OpenAIChat(reasoning_effort=s.ai_extract_reasoning_effort or None)
            return OpenAIChat(
                timeout=s.ai_consultation_timeout_seconds,
                reasoning_effort=s.ai_consultation_reasoning_effort or None,
            )
        if purpose == "extract":
            return GroqChat()
        return GroqChat(timeout=s.groq_consultation_timeout_seconds)
    except Exception as e:
        log.warning("ai.client_init_failed", extra={"error": type(e).__name__})
        return None


def active_consultation(db: Session, report_id: str) -> Consultation | None:
    return db.scalars(
        select(Consultation)
        .where(Consultation.report_id == report_id, Consultation.is_active.is_(True))
        .order_by(Consultation.created_at.desc())
    ).first()


def _shared_advice(db: Session, h: str) -> Consultation | None:
    """Latest AI advice (not fallback, not doctor-edited) for exactly this input hash, any report.

    The hash covers the prompt version, the model and the whole de-identified input, so a hit is the
    same advice the AI would be asked to write again.
    """
    return db.scalars(
        select(Consultation)
        .where(
            Consultation.input_hash == h,
            Consultation.prompt_version == PROMPT_VERSION,
            Consultation.is_fallback.is_(False),
            Consultation.doctor_edited.is_(False),
        )
        .order_by(Consultation.created_at.desc())
    ).first()


def get_or_create_consultation(
    db: Session,
    report: Report,
    rules: RulesResult,
    *,
    force: bool = False,
    client: ChatClient | None = None,
    use_default_client: bool = True,
) -> Consultation:
    inp = consultation_input_for(report, rules)
    s = get_settings()
    if client is None and use_default_client:
        client = default_client()
    model_name = s.ai_model if client is not None else FALLBACK_MODEL
    h = input_hash(inp, model_name)

    current = active_consultation(db, report.id)
    if (
        not force
        and current is not None
        and current.input_hash == h
        and current.prompt_version == PROMPT_VERSION
    ):
        note(advice_cache="report", ai_model=current.model)
        return current  # cache hit — same input → same advice, no AI call

    goal = rules.weight.goal if rules.weight else "maintain"
    shared = None if force or client is None else _shared_advice(db, h)
    if shared is not None:
        # The same de-identified input was already answered for another report (e.g. the same file
        # uploaded again): reuse that advice instead of waiting for the AI again.
        log.info("ai.consultation.cache_hit", extra={"scope": "shared"})
        note(advice_cache="shared", ai_model=model_name)
        output = ConsultationOutput.model_validate(shared.output)
        is_fallback, hits = False, ["cached"] if shared.guard_triggered else []
    else:
        note(advice_cache="miss", ai_model=model_name if client is not None else FALLBACK_MODEL)
        output, is_fallback, hits, _ = generate_output(inp, goal, client)
    for c in db.scalars(
        select(Consultation).where(Consultation.report_id == report.id, Consultation.is_active.is_(True))
    ):
        c.is_active = False
    cons = Consultation(
        report_id=report.id,
        output=output.model_dump(mode="json"),
        input_hash=h,
        model=FALLBACK_MODEL if is_fallback else model_name,
        prompt_version=PROMPT_VERSION,
        is_fallback=is_fallback,
        guard_triggered=bool(hits),
        is_active=True,
    )
    db.add(cons)
    db.flush()
    return cons
