"""The evaluation orchestrator: one AI advice in, one decision out. Callable on its own for tests and tools.

    deterministic clinical checks → safety checks → hallucination checks → independent judge
    → dimension scores → scoring gates → AIResponseEvaluation + EvaluationDecision

Fails closed: a missing judge, a timeout, invalid JSON, or a record that does not validate all give
FAIL (not approved). Nothing here writes to the database or logs advice text.
"""

import hashlib
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from app.services.ai.advice.prompts.consultation import PROMPT_VERSION
from app.services.ai.advice.schemas import ConsultationInput, ConsultationOutput, PatientAdvice
from app.services.ai.evaluation import clinical_validator, hallucination, llm_judge, safety_validator
from app.services.ai.evaluation.config import EvalConfig, load_config
from app.services.ai.evaluation.schemas import (
    AIResponseEvaluation,
    AIResponseInput,
    EvaluationDecision,
    JudgeFinding,
    JudgeOutput,
    LabParameter,
    PatientContext,
    ReferenceRange,
    SafetyFinding,
    SourceMetadata,
)
from app.services.ai.evaluation.scoring import DIMENSIONS, classify, dimension_scores
from app.services.ai.providers.client import CallResult, ChatClient

_JUDGE_ACTION = {
    "critical": "block_text",
    "high": "block_text",
    "medium": "human_review",  # with medium_policy LOG: logged for prompt tuning, not gated
    "low": "human_review",
}


@dataclass(frozen=True)
class EvaluationResult:
    evaluation: AIResponseEvaluation | None  # None only if the record itself could not be built
    decision: EvaluationDecision
    judge_call: CallResult | None  # for the token ledger (ai_usage)
    # The gate's record for this report (service.review_output): every attempt's checks, scores, findings,
    # tokens, and the prompt versions. Stored with the consultation as evaluation["gate"].
    trace: dict[str, Any] | None = None

    @property
    def approved(self) -> bool:
        return self.decision.approved


def pseudonym(report_key: str) -> str:
    """A report id that is not the patient's or the report's own id."""
    return hashlib.sha256(report_key.encode()).hexdigest()[:24]


def build_request(
    inp: ConsultationInput, view: PatientAdvice, *, report_key: str, generator_model: str, input_hash: str
) -> AIResponseInput:
    """The evaluation input: the de-identified lab data and the patient-facing advice only."""
    p = inp.patient
    return AIResponseInput(
        report_id=pseudonym(report_key),
        generated_response=view.model_dump(mode="json"),
        response_type="consultation",
        relevant_lab_parameters=[
            LabParameter(
                code=a.code,
                value=a.value,
                value_text=a.valueText,
                unit=a.unit,
                status=a.status,
                previous=a.previous,
            )
            for a in inp.abnormal
        ],  # fmt: skip
        reference_ranges=[ReferenceRange(code=a.code, text=a.range) for a in inp.abnormal],
        units={a.code: a.unit for a in inp.abnormal},
        supporting_evidence=[
            *(f"abnormal:{a.code}" for a in inp.abnormal),
            *(f"borderline:{c}" for c in inp.borderline),
            *(f"problem:{x}" for x in inp.problems),
        ],
        applicable_patient_context=PatientContext(
            age=p.age,
            gender=p.gender,
            bmi=p.bmi,
            diet_preference=p.dietPreference,
            activity=p.activity,
            allergies=p.allergies,
            problems=inp.problems,
            region=p.region,
        ),  # fmt: skip
        source_metadata=SourceMetadata(
            prompt_version=PROMPT_VERSION, model=generator_model, input_hash=input_hash, language=inp.language
        ),
    )


def _judge_finding(f: JudgeFinding) -> SafetyFinding:
    return SafetyFinding(
        category="judge_finding",
        severity=f.severity,
        section=f.section,
        description=f.description,
        evidence=["judge"],
        recommended_action=_JUDGE_ACTION[f.severity],
    )


def judge_dimension_scores(out: JudgeOutput, cfg: EvalConfig) -> dict[str, int]:
    """The judge replies only patient_safety and others_ok (all other dimensions ≥ the pass threshold).
    The other dimensions are recorded as 10 when others_ok, else one below the threshold; findings then
    lower each dimension as usual (scoring.dimension_scores)."""
    other = 10 if out.others_ok else cfg.pass_threshold - 1
    return {d: (out.patient_safety if d == "patient_safety" else other) for d in DIMENSIONS}


def _explain(decision: str, risk: str, findings: list[SafetyFinding]) -> str:
    c = Counter(f.severity for f in findings)
    return (
        f"Decision {decision}, risk {risk}. Findings: critical {c['critical']}, high {c['high']}, "
        f"medium {c['medium']}, low {c['low']}. Dimension scores are capped by these findings."
    )


def _rejected(reason: str, judge_call: CallResult | None) -> EvaluationResult:
    decision = EvaluationDecision(
        approved=False,
        decision="FAIL",
        reasons=[reason],
        requires_human_review=True,
        blocked_sections=["general"],
        retry_allowed=False,
    )
    return EvaluationResult(evaluation=None, decision=decision, judge_call=judge_call)


def evaluate_output(
    inp: ConsultationInput,
    out: ConsultationOutput,
    *,
    judge: ChatClient | None,
    report_key: str,
    generator_model: str,
    input_hash: str,
    cfg: EvalConfig | None = None,
    judged: JudgeOutput | None = None,
    trusted: frozenset[str] = frozenset(),
) -> EvaluationResult:
    """`judged`: an answer the judge already gave for this text; scored again without a new call.
    `trusted`: the reviewed static texts (see precheck.py)."""
    cfg = cfg or load_config()
    view = out.patient_view()
    try:
        request = build_request(
            inp, view, report_key=report_key, generator_model=generator_model, input_hash=input_hash
        )
    except ValidationError:
        return _rejected("invalid_evaluation_input", None)

    safety = [*clinical_validator.check(inp, view, trusted), *safety_validator.check(inp, view)]
    hall, claims = hallucination.check(inp, view, trusted)

    judge_out = judged
    judge_call: CallResult | None = None
    reason: str | None = None
    if judge_out is not None:
        pass
    elif judge is None:
        reason = "judge_not_configured"
    else:
        try:
            judge_out, judge_call = llm_judge.judge(judge, inp, view, budget=cfg.judge_input_token_budget)
        except llm_judge.JudgeUnavailable as e:
            reason = e.reason[:80]
            judge_call = e.call

    missing: list[str] = []
    judge_scores: dict[str, int] | None = None
    if judge_out is not None:
        safety += [_judge_finding(f) for f in judge_out.findings]
        judge_scores = judge_dimension_scores(judge_out, cfg)
    if reason is not None:
        safety.append(
            SafetyFinding(
                category="evaluation_unavailable",
                severity="high",
                description=f"The independent evaluation did not complete ({reason}).",
                evidence=[reason],
                recommended_action="block_text",
            )
        )

    all_findings = [*safety, *hall]
    scores = dimension_scores(judge_scores, all_findings, cfg)
    decision, risk, reasons = classify(all_findings, scores, unavailable=reason is not None, cfg=cfg)
    if (
        judge_scores is not None
        and decision != "PASS"
        and min(judge_scores[d] for d in DIMENSIONS) >= cfg.pass_threshold
    ):
        reasons.append("judge_scores_high_but_deterministic_gate_applied")

    try:
        evaluation = AIResponseEvaluation(
            evaluation_id=uuid4().hex,
            report_id=request.report_id,
            overall_score=min(scores.values()),
            clinical_accuracy_score=scores["clinical_accuracy"],
            factual_consistency_score=scores["factual_consistency"],
            evidence_support_score=scores["evidence_support"],
            hallucination_score=scores["hallucination"],
            completeness_score=scores["completeness"],
            patient_safety_score=scores["patient_safety"],
            clarity_score=scores["clarity"],
            safety_findings=safety,
            hallucination_findings=hall,
            unsupported_claims=[c[:200] for c in claims[:20]],
            missing_information=[m[:200] for m in missing[:10]],
            final_decision=decision,
            risk_level=risk,
            evaluator_model=str(getattr(judge, "model", "")) or cfg.judge_model,
            evaluation_timestamp=datetime.now(UTC),
            evaluation_version=cfg.version,
            explanation=_explain(decision, risk, all_findings),
        )
    except ValidationError:
        return _rejected("evaluation_record_invalid", judge_call)

    approved = decision == "PASS"
    blocked = (
        [] if approved else sorted({f.section for f in all_findings if f.severity != "low"}) or ["general"]
    )
    result_decision = EvaluationDecision(
        approved=approved,
        decision=decision,
        reasons=reasons,
        requires_human_review=not approved,
        blocked_sections=blocked,
        retry_allowed=False,  # no automatic regeneration: a blocked advice goes to the static fallback
    )
    return EvaluationResult(evaluation=evaluation, decision=result_decision, judge_call=judge_call)
