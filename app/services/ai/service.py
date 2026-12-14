"""Consultation lifecycle: input → cache → AI (Anthropic Claude) or fallback → postprocess → guard → save.

Rendering and PDF export never call this; only report generation and "Regenerate advice" do.
"""

import contextvars
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

from pydantic import BaseModel

from app.ai_evaluation import EvaluationResult, evaluate_output, load_config
from app.config import get_settings
from app.db import Session
from app.models import Consultation, Report
from app.services.ai import usage
from app.services.ai.client import ChatClient, call_json
from app.services.ai.fallback import build_fallback
from app.services.ai.guard import guard_advice
from app.services.ai.input_builder import build_consultation_input, input_hash
from app.services.ai.postprocess import postprocess
from app.services.ai.prompts.consultation import PROMPT_VERSION, build_messages
from app.services.ai.providers import Purpose, provider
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


def review_output(
    inp: ConsultationInput,
    goal: str,
    output: ConsultationOutput,
    is_fallback: bool,
    hits: list[str],
    *,
    judge: ChatClient | None,
    report_key: str,
    generator_model: str,
    input_hash_value: str,
) -> tuple[ConsultationOutput, bool, list[str], EvaluationResult | None]:
    """The gate in front of the patient: AI advice is used only when the independent evaluation approves it.

    A static fallback is already reviewed content, so it is not evaluated. Any AI advice that is not
    approved (FAIL, HUMAN_REVIEW, REGENERATE, or an evaluation that could not run) is replaced by the
    fallback, and the evaluation is kept with the consultation for the doctor.
    """
    if is_fallback:
        return output, True, hits, None
    result = evaluate_output(
        inp,
        output,
        judge=judge,
        report_key=report_key,
        generator_model=generator_model,
        input_hash=input_hash_value,
    )
    if result.approved:
        return output, False, hits, result
    fallback, _, fallback_hits, _ = generate_output(inp, goal, None)
    return fallback, True, fallback_hits, result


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
    # Each worker runs in a copy of this context, so the dev-only AI inspector can show its call live.
    contexts = [contextvars.copy_context() for _ in jobs]
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        results = list(
            pool.map(
                lambda ctx, job: ctx.run(call_json, client, build_messages(inp, job[0], job[1]), job[0]),
                contexts,
                jobs,
            )
        )
    for (part, _codes), r in zip(jobs, results, strict=True):
        usage.record("consultation", part.__name__, r)  # here, not in the workers: they lack the ledger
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


_clients: dict[tuple[object, ...], ChatClient] = {}
_clients_lock = threading.Lock()


def default_client(purpose: Purpose = "consultation") -> ChatClient | None:
    """The configured AI provider, or None (→ built-in reader + static fallback advice).

    `extract` (reading values) is short and needs no reasoning; `consultation` writes the long advice
    JSON and gets a longer timeout so it finishes instead of timing out into the fallback.
    """
    s = get_settings()
    if not s.ai_enabled:
        return None
    # One client per purpose and configuration, reused across reports: its HTTP connection pool stays
    # open, so a report does not pay new TLS handshakes for each of its parallel requests. The client is
    # thread-safe (token counts and the inspector's last response are kept per thread).
    key = (
        purpose, s.ai_provider, s.anthropic_model, s.ai_judge_model, s.anthropic_effort,
        s.anthropic_extract_effort, s.anthropic_max_tokens, s.anthropic_timeout_seconds,
        s.anthropic_consultation_timeout_seconds, s.ai_judge_timeout_seconds,
        hash(s.anthropic_api_key.get_secret_value()) if s.anthropic_api_key else None,
    )  # fmt: skip
    with _clients_lock:
        cached = _clients.get(key)
        if cached is not None:
            return cached
        try:
            client = provider(s).build(s, purpose)
        except Exception as e:
            log.warning("ai.client_init_failed", extra={"error": type(e).__name__})
            return None
        client.purpose = purpose  # type: ignore[attr-defined]  # labels its calls in the AI inspector
        _clients[key] = client
        return client


def active_consultation(db: Session, report_id: str) -> Consultation | None:
    return db.first(Consultation, order="-created_at", report_id=report_id, is_active=True)


def _shared_advice(db: Session, h: str, *, evaluated: bool, patient_id: str) -> Consultation | None:
    """Latest AI advice (not fallback, not doctor-edited) for exactly this input hash, from another report
    of the SAME patient (e.g. the same file uploaded again). Never another patient's advice: one patient's
    clinical interpretation is not reused for anyone else, even when the de-identified input matches.

    The hash covers the prompt version, the model and the whole de-identified input, so a hit is the
    same advice the AI would be asked to write again. With the evaluation on, only advice it approved
    (decision PASS) is reused.
    """
    extra: dict[str, Any] = {"evaluation_decision": "PASS"} if evaluated else {}
    candidates = db.find(
        Consultation,
        order="-created_at",
        limit=20,
        input_hash=h,
        prompt_version=PROMPT_VERSION,
        is_fallback=False,
        doctor_edited=False,
        **extra,
    )
    for c in candidates:
        other = db.get(Report, c.report_id)
        if other is not None and other.patient_id == patient_id:
            return c
    return None


def get_or_create_consultation(
    db: Session,
    report: Report,
    rules: RulesResult,
    *,
    force: bool = False,
    client: ChatClient | None = None,
    use_default_client: bool = True,
    judge: ChatClient | None = None,
) -> Consultation:
    inp = consultation_input_for(report, rules)
    s = get_settings()
    cfg = load_config()
    if client is None and use_default_client:
        client = default_client()
    model_name = s.ai_model if client is not None else FALLBACK_MODEL
    # With the evaluation on, the hash covers its version too: advice made without it is never reused.
    evaluated = cfg.enabled and client is not None
    h = input_hash(inp, f"{model_name}|eval={cfg.version}" if evaluated else model_name)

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
    shared = (
        None
        if force or client is None
        else _shared_advice(db, h, evaluated=evaluated, patient_id=report.patient_id)
    )
    evaluation: dict[str, Any] | None = None
    decision: str | None = None
    if shared is not None:
        # The same de-identified input was already answered for another report (e.g. the same file
        # uploaded again): reuse that advice instead of waiting for the AI again.
        log.info("ai.consultation.cache_hit", extra={"scope": "shared"})
        note(advice_cache="shared", ai_model=model_name)
        output = ConsultationOutput.model_validate(shared.output)
        is_fallback, hits = False, ["cached"] if shared.guard_triggered else []
        evaluation, decision = shared.evaluation, shared.evaluation_decision
    else:
        note(advice_cache="miss", ai_model=model_name if client is not None else FALLBACK_MODEL)
        judge_client = judge
        if evaluated and judge_client is None and use_default_client:
            judge_client = default_client("judge")
        with usage.track(report.id) as ai_calls:
            output, is_fallback, hits, _ = generate_output(inp, goal, client)
            if evaluated:
                output, is_fallback, hits, result = review_output(
                    inp,
                    goal,
                    output,
                    is_fallback,
                    hits,
                    judge=judge_client,
                    report_key=report.id,
                    generator_model=model_name,
                    input_hash_value=h,
                )
                if result is not None:
                    if result.judge_call is not None:
                        usage.record("judge", None, result.judge_call)
                    evaluation = result.evaluation.model_dump(mode="json") if result.evaluation else None
                    decision = result.decision.decision
        usage.save(db, report.id, ai_calls)
    for c in db.find(Consultation, report_id=report.id, is_active=True):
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
        evaluation_decision=decision,
        evaluation=evaluation,
    )
    db.add(cons)
    db.flush()
    return cons
