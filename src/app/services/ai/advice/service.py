"""Consultation lifecycle: input → cache → AI (Anthropic Claude) or fallback → postprocess → guard → save.

Rendering and PDF export never call this; only report generation and "Regenerate advice" do.
"""

import contextvars
import dataclasses
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

from pydantic import BaseModel

from app.core.config import get_settings
from app.core.db import Session
from app.models import Consultation, Report
from app.services.ai.advice.fallback import build_fallback
from app.services.ai.advice.input_builder import build_consultation_input, input_hash
from app.services.ai.advice.prompts.consultation import PROMPT_VERSION, build_messages
from app.services.ai.advice.schemas import (
    ADVICE_PARTS,
    NESTED_PART_KEYS,
    AdviceExplain,
    ConsultationInput,
    ConsultationOutput,
)
from app.services.ai.evaluation import (
    EvaluationResult,
    evaluate_output,
    gate,
    llm_judge,
    load_config,
    precheck,
    repair,
)
from app.services.ai.evaluation.config import EvalConfig
from app.services.ai.evaluation.llm_judge import JUDGE_PROMPT_VERSION
from app.services.ai.evaluation.schemas import EvaluationDecision, JudgeOutput
from app.services.ai.monitoring import activity, usage
from app.services.ai.providers.client import CallResult, ChatClient, call_json
from app.services.ai.providers.registry import Purpose, provider
from app.services.ai.safety.guard import guard_advice
from app.services.ai.safety.postprocess import postprocess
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
    final, hits = _finish(raw, inp, fallback)
    return final, is_fallback, hits, outcome


def _finish(
    raw: ConsultationOutput, inp: ConsultationInput, fallback: ConsultationOutput
) -> tuple[ConsultationOutput, list[str]]:
    """Postprocess + medicine guard: what every advice (AI, regenerated or fallback) goes through."""
    with stage("ai.postprocess_guard"):
        out = postprocess(raw, inp, fallback=fallback)
        patient, hits = guard_advice(out.patient_view())
    final = ConsultationOutput(
        **patient.model_dump(),
        doctorOnlyConsiderations=out.doctorOnlyConsiderations,
    )
    return final, hits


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
    client: ChatClient | None = None,
    cfg: EvalConfig | None = None,
) -> tuple[ConsultationOutput, bool, list[str], EvaluationResult | None]:
    """The gate in front of the patient: AI advice is used only when it passes the code checks and the
    independent evaluation approves it.

    1. Repair (repair.py, free): lines that fail a text check are removed or replaced by the static text.
       Code checks (precheck.py, free): a failure that is left regenerates the failing parts once, with the
       failures as feedback, and never calls the judge; still failing → held.
    2. Judge → gate.decide: send; low scores from medium findings → those sections get the static text, no AI
       call; regenerate once with the findings (critical, patient_safety low, high); or hold. Regenerated
       advice passes the code checks and the judge again.
    Held advice never reaches the patient: the reviewed static fallback is used and the decision is kept
    for the doctor. A static fallback is already reviewed content, so it is not evaluated.
    """
    if is_fallback:
        return output, True, hits, None
    cfg = cfg or load_config()
    regen_left = cfg.max_regenerations if client is not None else 0
    trace: dict[str, Any] = {
        "prompt_version": PROMPT_VERSION, "judge_prompt_version": JUDGE_PROMPT_VERSION,
        "eval_version": cfg.version, "urgency": inp.urgency, "urgency_reasons": inp.urgencyReasons,
        "regenerations": 0, "attempts": [], "outcome": "sent",
    }  # fmt: skip

    def held(result: EvaluationResult | None, reason: str) -> tuple[ConsultationOutput, bool, list[str], Any]:
        trace["outcome"], trace["hold_reason"] = "held_for_review", reason
        log.warning("ai.eval.held", extra={"reason": reason, "regenerations": trace["regenerations"]})
        if result is None:
            decision = EvaluationDecision(
                approved=False, decision="HUMAN_REVIEW", reasons=[reason], requires_human_review=True,
                blocked_sections=["general"], retry_allowed=False,
            )  # fmt: skip
            result = EvaluationResult(evaluation=None, decision=decision, judge_call=None)
        elif result.decision.decision == "REGENERATE":  # regeneration used up: a person decides
            d = result.decision.model_copy(update={"decision": "HUMAN_REVIEW", "requires_human_review": True})
            result = dataclasses.replace(result, decision=d)
        fallback, _, fallback_hits, _ = generate_output(inp, goal, None)
        return fallback, True, fallback_hits, dataclasses.replace(result, trace=trace)

    static = generate_output(inp, goal, None)[0]  # the reviewed advice, for repairs
    trusted = repair.static_texts(static)

    def fix(advice: ConsultationOutput) -> None:
        nonlocal output, hits
        fixed, what = repair.repair(inp, advice, static)
        if what:
            log.info("ai.eval.repaired", extra={"checks": what})
            trace["attempts"].append({"stage": "repair", "fixed": what})
            output, more = _finish(fixed, inp, static)
            hits = [*hits, *more]

    def run_checks(advice: ConsultationOutput) -> list[precheck.CheckFailure]:
        fails = precheck.check(inp, advice.patient_view(), trusted)
        trace["attempts"].append({"stage": "precheck", "failures": [f"{f.check}:{f.section}" for f in fails]})
        return fails

    def rewrite(sections: set[str], notes: list[str]) -> bool:
        nonlocal output, hits, regen_left
        regen_left -= 1
        trace["regenerations"] += 1
        new = regenerate_output(client, inp, output, sections, notes) if client is not None else None
        if new is None:
            return False
        output, hits = new
        fix(output)
        return True

    # 1. repair, then code checks (no judge call while they fail)
    fix(output)
    fails = run_checks(output)
    if fails:
        if regen_left <= 0 or not rewrite({f.section for f in fails}, [f.feedback() for f in fails]):
            return held(None, "precheck_failed")
        if run_checks(output):
            return held(None, "precheck_failed_after_regeneration")

    # 2. judge and gate. After a targeted rewrite only the rewritten sections are judged again; the earlier
    # findings on the other sections are kept, and the merged answer is scored by the same gate.
    rejudge: tuple[set[str], EvaluationResult] | None = None
    while True:
        started = activity.now()
        if rejudge is not None and judge is not None and rejudge[1].evaluation is not None:
            secs, before = rejudge
            try:
                fresh, call = llm_judge.judge(
                    judge, inp, output.patient_view(), sections=secs, budget=cfg.judge_input_token_budget
                )
            except llm_judge.JudgeUnavailable as e:
                if e.call is not None:
                    usage.record("judge", None, e.call)
                return held(None, "evaluation_unavailable")
            kept = [
                {"severity": f.severity, "section": f.section, "description": f.description[:200]}
                for f in before.evaluation.safety_findings  # type: ignore[union-attr]
                if f.category == "judge_finding" and f.section not in secs
            ]
            merged = JudgeOutput.model_validate({
                "patient_safety": fresh.patient_safety, "others_ok": fresh.others_ok,
                "findings": [*(f.model_dump() for f in fresh.findings), *kept],
            })  # fmt: skip
            result = evaluate_output(
                inp, output, judge=judge, report_key=report_key, generator_model=generator_model,
                input_hash=input_hash_value, cfg=cfg, judged=merged, trusted=trusted,
            )  # fmt: skip
            result = dataclasses.replace(result, judge_call=call)
        else:
            result = evaluate_output(
                inp, output, judge=judge, report_key=report_key, generator_model=generator_model,
                input_hash=input_hash_value, cfg=cfg, trusted=trusted,
            )  # fmt: skip
        activity.review(started, result)
        if result.judge_call is not None:
            usage.record("judge", None, result.judge_call)
        trace["attempts"].append(_judge_attempt(result))
        gate.log_for_tuning(result, PROMPT_VERSION)
        action, reason = gate.decide(result, regenerations_left=regen_left, cfg=cfg)
        replace = gate.sections_to_replace(result, cfg) if action != "send" else set()
        if replace and result.evaluation is not None:
            # The judge's other findings are low: without the flagged text, its answer is scored again.
            swapped = repair.use_static(output, static, replace)
            left = JudgeOutput.model_validate({
                "patient_safety": result.evaluation.patient_safety_score, "others_ok": True,
                "findings": [
                    {"severity": f.severity, "section": f.section, "description": f.description[:200]}
                    for f in result.evaluation.safety_findings
                    if f.category == "judge_finding" and f.section not in replace
                ],
            })  # fmt: skip
            rescored = evaluate_output(
                inp, swapped, judge=judge, report_key=report_key, generator_model=generator_model,
                input_hash=input_hash_value, cfg=cfg, judged=left, trusted=trusted,
            )  # fmt: skip
            if rescored.approved and not run_checks(swapped):
                log.info("ai.eval.static_sections", extra={"sections": sorted(replace)})
                trace["attempts"].append({"stage": "static_sections", "sections": sorted(replace)})
                return swapped, False, hits, dataclasses.replace(rescored, trace=trace)
        if action == "send":
            return output, False, hits, dataclasses.replace(result, trace=trace)
        secs = gate.sections_to_rewrite(result)
        if action == "hold" or not rewrite(secs, gate.feedback(result)):
            return held(result, reason)
        if run_checks(output):
            return held(None, "precheck_failed_after_regeneration")
        rejudge = (secs, result)


def _judge_attempt(result: EvaluationResult) -> dict[str, Any]:
    """One judge attempt for the stored record: scores, findings, decision and tokens (no advice text)."""
    ev, call = result.evaluation, result.judge_call
    tokens = call.tokens if call is not None else None
    return {
        "stage": "judge",
        "decision": result.decision.decision,
        "scores": None if ev is None else {
            "overall": ev.overall_score, "patient_safety": ev.patient_safety_score,
            "clinical_accuracy": ev.clinical_accuracy_score, "hallucination": ev.hallucination_score,
            "completeness": ev.completeness_score,
        },
        "findings": [] if ev is None else [
            {"severity": f.severity, "category": f.category, "section": f.section,
             "description": f.description}
            for f in [*ev.safety_findings, *ev.hallucination_findings]
        ],
        "tokens": None if tokens is None else {
            "input": tokens.input, "output": tokens.output, "cached_input": tokens.cached_input,
            "requests": tokens.requests,
        },
    }  # fmt: skip


def regenerate_output(
    client: ChatClient,
    inp: ConsultationInput,
    output: ConsultationOutput,
    sections: set[str],
    notes: list[str],
) -> tuple[ConsultationOutput, list[str]] | None:
    """Rewrites only the advice parts that have problems ("general" = all parts), with the problems as
    feedback, merges them into the advice and runs postprocess + guard again. None if any part fails."""
    parts = {precheck.SECTION_PART[s] for s in sections if s in precheck.SECTION_PART}
    if "diet" in sections:  # the judge files day-plan problems under "diet" (SECTION_ALIASES)
        parts.add("AdviceDayPlan")
    jobs = [j for j in _advice_jobs(inp) if "general" in sections or not parts or j[0].__name__ in parts]
    log.info("ai.consultation.regenerate", extra={"parts": sorted({j[0].__name__ for j in jobs})})
    started = activity.now()
    results = _run_parts(client, inp, jobs, notes)
    activity.advice(started, results)
    for (part, _codes), r in zip(jobs, results, strict=True):
        usage.record("consultation", f"{part.__name__}:regen", r)
    if any(r.value is None for r in results):
        return None
    base = output.model_dump()
    for key, value in _merge(results).items():
        if key == "diet":
            base["diet"].update(value)
        else:
            base[key] = value
    try:
        raw = ConsultationOutput.model_validate(base)
    except Exception as e:
        log.warning("ai.regenerate_merge_failed", extra={"error": type(e).__name__})
        return None
    return _finish(raw, inp, build_fallback(inp, "maintain"))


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
    started = activity.now()
    results = _run_parts(client, inp, jobs)
    activity.advice(started, results)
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
    merged = _merge(results)
    try:
        return ConsultationOutput.model_validate(merged), outcome
    except Exception as e:  # cannot happen if every key is in exactly one part; stay safe anyway
        log.warning("ai.merge_failed", extra={"error": type(e).__name__})
        return None, "fallback"


def _run_parts(
    client: ChatClient,
    inp: ConsultationInput,
    jobs: list[tuple[type[BaseModel], list[str] | None]],
    feedback: list[str] | None = None,
) -> list[CallResult]:
    """The parts in parallel. Each worker runs in a copy of this context, so the dev-only AI inspector can
    show its call live."""
    contexts = [contextvars.copy_context() for _ in jobs]
    with ThreadPoolExecutor(max_workers=max(1, len(jobs))) as pool:
        return list(
            pool.map(
                lambda ctx, job: ctx.run(
                    call_json, client, build_messages(inp, job[0], job[1], feedback), job[0]
                ),
                contexts,
                jobs,
            )
        )


def _merge(results: list[CallResult]) -> dict[str, Any]:
    """Part outputs → one ConsultationOutput dict (the day plan goes back under `diet`)."""
    merged: dict[str, Any] = {}
    explanations: list[object] = []
    has_explanations = False
    for r in results:
        assert r.value is not None
        data = r.value.model_dump()
        if "parameterExplanations" in data:
            has_explanations = True
            explanations += data.pop("parameterExplanations")
        for key, parent in NESTED_PART_KEYS.items():
            if key in data:
                merged.setdefault(parent, {})[key] = data.pop(key)
        for key, value in data.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key].update(value)
            else:
                merged[key] = value
    if has_explanations:
        merged["parameterExplanations"] = explanations  # postprocess keeps one per abnormal code
    return merged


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
        with activity.collect() as steps, usage.track(report.id) as ai_calls:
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
                    client=client,
                    cfg=cfg,
                )
                if result is not None:  # judge tokens are recorded per attempt inside review_output
                    evaluation = result.evaluation.model_dump(mode="json") if result.evaluation else {}
                    if result.trace is not None:
                        evaluation["gate"] = result.trace
                    decision = result.decision.decision
        usage.save(db, report.id, ai_calls)
        activity.save(db, report, rules, inp, output, is_fallback, evaluation, steps)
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
