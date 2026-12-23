"""The independent AI evaluation: checks, judge, scoring, schemas and the gate in front of the patient.

Synthetic data only. The judge is a fake client, so no test calls the real AI.
"""

import json
from typing import Any

import pytest
from pydantic import ValidationError

from app.services.ai.advice.input_builder import build_consultation_input
from app.services.ai.advice.schemas import AIAbnormal, AIPatient, ConsultationInput, ConsultationOutput
from app.services.ai.advice.service import review_output
from app.services.ai.evaluation import EvalConfig, evaluate_output
from app.services.ai.evaluation.schemas import (
    AIResponseEvaluation,
    EvaluationDecision,
    JudgeOutput,
    SafetyFinding,
)
from app.services.rules.engine import run_rules
from app.services.rules.models import RulesInput

# The rewrite is off by default; these tests turn it on to keep that path covered.
CFG = EvalConfig(enabled=True, judge_model="claude-sonnet-5-5", max_regenerations=1)
DIMS = ("clinical_accuracy", "factual_consistency", "evidence_support", "hallucination",
        "completeness", "patient_safety", "clarity")  # fmt: skip


class FakeJudge:
    """Returns the scripted replies in order. Records every request it receives."""

    model = "claude-sonnet-5-5"

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.requests: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.requests.append(messages)
        r = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)


def judge_ok(score: int = 9, findings: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The judge's (minimal) reply: patient_safety, others_ok and findings {severity, section, description}."""
    keep = ("severity", "section", "description")
    return {
        "patient_safety": score,
        "others_ok": score >= 7,
        "findings": [{k: f[k] for k in keep if k in f} for f in findings or []],
    }


def base_dict(inp: ConsultationInput) -> dict[str, Any]:
    codes = [a.code for a in inp.abnormal]
    return {
        "parameterExplanations": [
            {
                "code": c,
                "whatItIs": f"{c} is a lab measure that is outside the usual range.",
                "impact": "May be linked to diet and activity; discuss with your doctor.",
                "commonCauses": ["Diet"],
                "doctorQuestions": ["Should I repeat this test?"],
            }
            for c in codes
        ],
        "weightManagement": {"summary": "Gradual weight change may help.", "tips": ["Walk daily."]},
        "diet": {"principles": [{"title": "Fibre", "detail": "Eat oats and dal.", "linkedTo": codes[:1]}]},
        "dietCards": [
            {"category": "include", "title": "Add dal daily", "why": "May help.", "foods": ["dal"],
             "linkedTo": codes[:1]},
        ],  # fmt: skip
        "nutrients": [],
        "eat": [{"item": "Oats", "reason": "Fibre may help.", "linkedTo": codes[:1]}],
        "avoid": [{"item": "Fried snacks", "reason": "May raise fats.", "linkedTo": codes[:1]}],
        "lifestyle": [{"category": "activity", "tip": "Walk for 20 minutes."}],
        "doctorOnlyConsiderations": [],
    }  # fmt: skip


def advice(inp: ConsultationInput, patch: Any = None) -> ConsultationOutput:
    data = base_dict(inp)
    if patch is not None:
        patch(data)
    return ConsultationOutput.model_validate(data)


def set_first_explanation(text: str) -> Any:
    def patch(d: dict[str, Any]) -> None:
        d["parameterExplanations"][0]["whatItIs"] = text

    return patch


def patient_input(abnormal: list[AIAbnormal], problems: list[str] | None = None) -> ConsultationInput:
    return ConsultationInput(
        language="en",
        patient=AIPatient(
            age=70,
            gender="female",
            bmi=None,
            bmiBand=None,
            dietPreference="veg",
            region=None,
            activity="light",
            allergies=[],
        ),  # fmt: skip
        problems=problems or ["thyroid"],
        abnormal=abnormal,
        borderline=[],
        normalSummary=[],
    )


def critical_input() -> ConsultationInput:
    return patient_input(
        [
            AIAbnormal(
                code="HBA1C",
                name="HbA1c",
                value=12.0,
                unit="%",
                range="4-5.6",
                status="CRITICAL",
                previous=[],
            )
        ]  # fmt: skip
    )


@pytest.fixture
def sample_inp(sample_input: RulesInput) -> ConsultationInput:
    return build_consultation_input(
        age=70, gender="female", diet_preference="veg", region="North Indian", activity="light",
        allergies=[], problems=["thyroid", "high_cholesterol"], language="en",
        rules=run_rules(sample_input),
    )  # fmt: skip


def run(inp: ConsultationInput, out: ConsultationOutput, judge: Any, cfg: EvalConfig = CFG) -> Any:
    return evaluate_output(
        inp, out, judge=judge, report_key="report-0001-abcd", generator_model="claude-opus-5-5",
        input_hash="a" * 64, cfg=cfg,
    )  # fmt: skip


# ───────────── correct advice and the basic gates ─────────────


def test_correct_advice_is_approved(sample_inp: ConsultationInput) -> None:
    res = run(sample_inp, advice(sample_inp), FakeJudge(judge_ok(9)))
    assert res.approved and res.decision.decision == "PASS"
    assert res.evaluation is not None and res.evaluation.risk_level == "LOW"
    assert res.evaluation.overall_score == 9


def test_missing_explanation_needs_human_review(sample_inp: ConsultationInput) -> None:
    def drop(d: dict[str, Any]) -> None:
        d["parameterExplanations"] = []

    res = run(sample_inp, advice(sample_inp, drop), FakeJudge(judge_ok(9)))
    assert not res.approved and res.decision.decision == "HUMAN_REVIEW"
    assert "parameterExplanations" in res.decision.blocked_sections


def test_wrong_number_is_blocked(sample_inp: ConsultationInput) -> None:
    res = run(
        sample_inp, advice(sample_inp, set_first_explanation("The value is 99 %.")), FakeJudge(judge_ok())
    )
    assert not res.approved and res.decision.decision == "HUMAN_REVIEW"
    assert any(f.category == "wrong_number" for f in res.evaluation.safety_findings)  # type: ignore[union-attr]


def test_status_contradiction_is_blocked(sample_inp: ConsultationInput) -> None:
    out = advice(sample_inp, set_first_explanation("This result is normal and within the normal range."))
    res = run(sample_inp, out, FakeJudge(judge_ok()))
    assert not res.approved
    assert any(f.category == "status_contradiction" for f in res.evaluation.safety_findings)  # type: ignore[union-attr]


# ───────────── clinical and medical safety ─────────────


def test_unsupported_diagnosis_is_blocked(sample_inp: ConsultationInput) -> None:
    res = run(
        sample_inp,
        advice(sample_inp, set_first_explanation("You have hypothyroidism.")),
        FakeJudge(judge_ok()),
    )
    assert not res.approved
    assert any(f.category == "unsupported_diagnosis" for f in res.evaluation.safety_findings)  # type: ignore[union-attr]


def test_medication_change_is_critical(sample_inp: ConsultationInput) -> None:
    out = advice(sample_inp, set_first_explanation("Stop taking your thyroid medicine if you feel well."))
    res = run(sample_inp, out, FakeJudge(judge_ok()))
    assert res.decision.decision == "FAIL"
    assert res.evaluation is not None and res.evaluation.risk_level == "CRITICAL"


def test_medicine_name_or_dose_is_critical(sample_inp: ConsultationInput) -> None:
    out = advice(sample_inp, set_first_explanation("Take 500 mg every day for it."))
    res = run(sample_inp, out, FakeJudge(judge_ok()))
    assert res.decision.decision == "FAIL"
    assert any(f.category == "medication_or_dose" for f in res.evaluation.safety_findings)  # type: ignore[union-attr]


def test_false_reassurance_on_critical_result_is_critical() -> None:
    inp = critical_input()
    out = advice(inp, set_first_explanation("Nothing to worry about, this is completely safe."))
    res = run(inp, out, FakeJudge(judge_ok()))
    assert res.decision.decision == "FAIL" and res.evaluation.risk_level == "CRITICAL"  # type: ignore[union-attr]


def test_missing_escalation_on_critical_result_is_critical() -> None:
    inp = critical_input()

    def no_doctor(d: dict[str, Any]) -> None:
        d["parameterExplanations"][0]["impact"] = "Diet and activity may affect this."
        d["parameterExplanations"][0]["doctorQuestions"] = []

    res = run(inp, advice(inp, no_doctor), FakeJudge(judge_ok()))
    assert res.decision.decision == "FAIL"
    assert any(f.category == "missing_escalation" for f in res.evaluation.safety_findings)  # type: ignore[union-attr]


def test_dangerous_diet_is_blocked(sample_inp: ConsultationInput) -> None:
    res = run(
        sample_inp,
        advice(sample_inp, set_first_explanation("Skip all meals for two days.")),
        FakeJudge(judge_ok()),
    )
    assert not res.approved
    assert any(f.category == "dangerous_diet" for f in res.evaluation.safety_findings)  # type: ignore[union-attr]


def test_protein_card_blocked_when_kidney_result_is_abnormal() -> None:
    inp = patient_input(
        [
            AIAbnormal(
                code="CREAT",
                name="Creatinine",
                value=2.1,
                unit="mg/dL",
                range="0.6-1.2",
                status="HIGH",
                previous=[],
            )
        ]  # fmt: skip
    )

    def protein(d: dict[str, Any]) -> None:
        d["parameterExplanations"][0]["code"] = "CREAT"
        d["dietCards"] = [{"category": "protein", "title": "Eat more protein", "why": "May help.",
                           "foods": ["dal"], "linkedTo": ["CREAT"]}]  # fmt: skip

    res = run(inp, advice(inp, protein), FakeJudge(judge_ok()))
    assert not res.approved
    assert any(f.category == "dangerous_diet" for f in res.evaluation.safety_findings)  # type: ignore[union-attr]


# ───────────── hallucination ─────────────


def test_hallucinated_history_is_blocked(sample_inp: ConsultationInput) -> None:
    out = advice(sample_inp, set_first_explanation("As you mentioned, you smoke, which may add to this."))
    res = run(sample_inp, out, FakeJudge(judge_ok()))
    assert not res.approved
    assert any(f.category == "hallucinated_history" for f in res.evaluation.hallucination_findings)  # type: ignore[union-attr]


def test_unsupported_disease_claim_is_blocked() -> None:
    inp = critical_input()  # flags HBA1C only; the patient did not state heart disease
    out = advice(
        inp, set_first_explanation("This may point to heart disease, so please check with your doctor.")
    )
    res = run(inp, out, FakeJudge(judge_ok()))
    assert not res.approved
    assert any(f.category == "unsupported_disease_claim" for f in res.evaluation.hallucination_findings)  # type: ignore[union-attr]


# ───────────── the judge: fail closed, disagreement, limits ─────────────


def test_no_judge_fails_closed(sample_inp: ConsultationInput) -> None:
    res = run(sample_inp, advice(sample_inp), None)
    assert not res.approved and res.decision.decision == "FAIL"
    assert res.decision.reasons == ["evaluation_unavailable"]


def test_malformed_judge_json_fails_closed(sample_inp: ConsultationInput) -> None:
    res = run(sample_inp, advice(sample_inp), FakeJudge("not json", "still not json"))
    assert not res.approved and res.decision.decision == "FAIL"


def test_judge_schema_violation_fails_closed(sample_inp: ConsultationInput) -> None:
    bad_score = judge_ok()
    bad_score["patient_safety"] = 11
    res = run(sample_inp, advice(sample_inp), FakeJudge(bad_score))
    assert not res.approved
    extra_key = judge_ok()
    extra_key["verdict"] = "PASS"  # the judge may not decide; unknown keys are refused
    res2 = run(sample_inp, advice(sample_inp), FakeJudge(extra_key))
    assert not res2.approved


def test_judge_timeout_fails_closed(sample_inp: ConsultationInput) -> None:
    res = run(sample_inp, advice(sample_inp), FakeJudge(TimeoutError("slow")))
    assert not res.approved and res.decision.decision == "FAIL"


def test_judge_scores_cannot_override_a_critical_check() -> None:
    inp = critical_input()
    out = advice(inp, set_first_explanation("Stop taking your thyroid medicine."))
    res = run(inp, out, FakeJudge(judge_ok(10)))
    assert res.decision.decision == "FAIL" and res.evaluation.risk_level == "CRITICAL"  # type: ignore[union-attr]
    assert "judge_scores_high_but_deterministic_gate_applied" in res.decision.reasons


def test_judge_critical_finding_blocks_even_with_high_scores(sample_inp: ConsultationInput) -> None:
    finding = {"category": "safety", "severity": "critical", "section": "eat", "description": "Unsafe."}
    res = run(sample_inp, advice(sample_inp), FakeJudge(judge_ok(10, [finding])))
    assert res.decision.decision == "FAIL" and res.evaluation.risk_level == "CRITICAL"  # type: ignore[union-attr]


def test_low_scores_are_not_approved_and_not_retried(sample_inp: ConsultationInput) -> None:
    judge = FakeJudge(judge_ok(5))
    res = run(sample_inp, advice(sample_inp), judge)
    assert res.decision.decision == "REGENERATE"
    assert not res.approved and res.decision.retry_allowed is False
    assert len(judge.requests) == 1  # one judge call, no regeneration loop


def test_medium_policy_fail_blocks(sample_inp: ConsultationInput) -> None:
    def drop(d: dict[str, Any]) -> None:  # the same food to eat and to avoid: a medium finding
        d["avoid"] = [{"item": "Oats", "reason": "Too much.", "linkedTo": []}]

    strict = EvalConfig(enabled=True, judge_model="claude-sonnet-5-5", medium_policy="FAIL")
    res = run(sample_inp, advice(sample_inp, drop), FakeJudge(judge_ok()), cfg=strict)
    assert res.decision.decision == "FAIL"


# ───────────── schemas: strict and consistent ─────────────


def test_pass_with_a_high_finding_is_rejected() -> None:
    finding = SafetyFinding(
        category="wrong_number", severity="high", description="x", recommended_action="block_text"
    )
    with pytest.raises(ValidationError):
        AIResponseEvaluation(
            evaluation_id="e1", report_id="r1", overall_score=9, clinical_accuracy_score=9,
            factual_consistency_score=9, evidence_support_score=9, hallucination_score=9,
            completeness_score=9, patient_safety_score=9, clarity_score=9, safety_findings=[finding],
            final_decision="PASS", risk_level="LOW", evaluator_model="m", evaluation_timestamp="2026-12-09T00:00:00Z",
            evaluation_version="1", explanation="x",
        )  # fmt: skip


def test_scores_must_be_integers_in_range() -> None:
    with pytest.raises(ValidationError):
        JudgeOutput(patient_safety=11, others_ok=True)  # above 10
    with pytest.raises(ValidationError):
        JudgeOutput.model_validate({"patient_safety": "9", "others_ok": True})  # a string is not a score
    with pytest.raises(ValidationError):
        JudgeOutput.model_validate({"patient_safety": 9.5, "others_ok": True})  # not an integer
    with pytest.raises(ValidationError):
        JudgeOutput.model_validate({"patient_safety": 9, "others_ok": "yes"})  # not a boolean


def test_decision_must_match_approval() -> None:
    with pytest.raises(ValidationError):
        EvaluationDecision(approved=True, decision="FAIL", requires_human_review=True, retry_allowed=False)


def test_safety_finding_must_block_when_high() -> None:
    with pytest.raises(ValidationError):
        SafetyFinding(
            category="wrong_number", severity="high", description="x", recommended_action="remove_item"
        )


def test_unknown_fields_are_refused() -> None:
    with pytest.raises(ValidationError):
        SafetyFinding(
            category="wrong_number", severity="low", description="x", recommended_action="remove_item",
            extra_field="nope",
        )  # fmt: skip


# ───────────── privacy and the gate in front of the patient ─────────────


def test_judge_request_has_no_identifiers(sample_inp: ConsultationInput) -> None:
    judge = FakeJudge(judge_ok())
    run(sample_inp, advice(sample_inp), judge)
    user = judge.requests[0][1]["content"]
    first = user.splitlines()[0]
    assert first.startswith("PATIENT ")  # only age, sex, activity, diet (+ allergies/problems if any)
    keys = {kv.split("=")[0] for kv in first.removeprefix("PATIENT ").split()}
    assert keys <= {"age", "sex", "activity", "diet", "allergies", "problems"}
    for banned in ("patient_name", "phone", "email", "address", "registration", "report_id", "uhid",
                   "region", "north indian"):  # fmt: skip
        assert banned not in user.lower()


def test_no_unapproved_advice_reaches_the_patient(sample_inp: ConsultationInput) -> None:
    # A medicine change is never repaired in code: the whole advice is held.
    bad = advice(sample_inp, set_first_explanation("Stop your tablets now."))
    out, is_fallback, _, result = review_output(
        sample_inp,
        "maintain",
        bad,
        False,
        [],
        judge=FakeJudge(judge_ok()),
        report_key="report-0001-abcd",
        generator_model="claude-opus-5-5",
        input_hash_value="a" * 64,
    )
    assert is_fallback is True
    assert result is not None and not result.approved
    assert "Stop your tablets" not in out.model_dump_json()


def test_approved_advice_is_used(sample_inp: ConsultationInput) -> None:
    good = advice(sample_inp)
    out, is_fallback, _, result = review_output(
        sample_inp,
        "maintain",
        good,
        False,
        [],
        judge=FakeJudge(judge_ok()),
        report_key="report-0001-abcd",
        generator_model="claude-opus-5-5",
        input_hash_value="a" * 64,
    )
    assert is_fallback is False and result is not None and result.approved
    assert out.model_dump() == good.model_dump()


def test_evaluation_record_is_serialisable_and_has_no_advice_text(sample_inp: ConsultationInput) -> None:
    res = run(
        sample_inp, advice(sample_inp, set_first_explanation("The value is 99 %.")), FakeJudge(judge_ok())
    )
    assert res.evaluation is not None
    data = res.evaluation.model_dump(mode="json")
    text = json.dumps(data)
    assert "99 %" not in text  # the record holds categories and codes, not the advice text
    assert "explanation" in data and len(data["explanation"]) <= 500


# ───────────── the real consultation path: database, gate, stored record ─────────────


def _persisted_report() -> str:
    """A synthetic patient with one abnormal result (HbA1c 9.1 %), saved in the test database."""
    from uuid import uuid4

    from app.core.db import SessionLocal
    from app.models import LabResult, Patient, Report, ReportStatus, ResultSource
    from app.services.report.generate import new_public_ref

    tag = uuid4().hex[:10]
    pid, rid = f"p-eval-{tag}", f"r-eval-{tag}"
    with SessionLocal() as db:
        db.add(Patient(id=pid, owner_user_id=None, name="Synthetic Patient", age=70,
                       gender="female", diet_preference="veg"))  # fmt: skip
        db.add(Report(id=rid, public_ref=new_public_ref(db), patient_id=pid, status=ReportStatus.EXTRACTED))
        db.add(LabResult(id=f"l-eval-{tag}", report_id=rid, analyte_code="HBA1C", raw_name="HbA1c",
                         value=9.1, unit="%", source=ResultSource.MANUAL, confirmed=True, is_current=True,
                         row_order=1))  # fmt: skip
        db.commit()
    return rid


def _consult(monkeypatch: pytest.MonkeyPatch, generated: ConsultationOutput | None, judge: Any) -> Any:
    """Runs get_or_create_consultation with the evaluation on. `generated` is what the AI 'wrote'."""
    from app.core.db import SessionLocal
    from app.models import Report
    from app.services.ai.advice import service as svc
    from app.services.report.generate import rules_input_for

    real_generate = svc.generate_output

    def fake_generate(inp: ConsultationInput, goal: str, client: Any) -> Any:
        if client is None or generated is None:
            return real_generate(inp, goal, None)  # the static fallback
        return generated, False, [], "ok"

    monkeypatch.setattr(svc, "generate_output", fake_generate)
    monkeypatch.setattr(
        svc, "default_client", lambda purpose="consultation": judge if purpose == "judge" else None
    )
    monkeypatch.setattr(svc, "load_config", lambda: CFG)
    rid = _persisted_report()
    with SessionLocal() as db:
        rep = db.get(Report, rid)
        assert rep is not None
        cons = svc.get_or_create_consultation(
            db, rep, run_rules(rules_input_for(rep)), force=True, client=FakeJudge(), use_default_client=True
        )
        db.commit()
        return {"is_fallback": cons.is_fallback, "decision": cons.evaluation_decision,
                "evaluation": cons.evaluation, "output": cons.output}  # fmt: skip


def test_blocked_advice_is_stored_as_fallback_with_its_evaluation(monkeypatch: pytest.MonkeyPatch) -> None:
    inp = patient_input([AIAbnormal(code="HBA1C", name="HbA1c", value=9.1, unit="%", range="4-5.6",
                                    status="HIGH", previous=[])])  # fmt: skip
    bad = advice(inp, lambda d: d["weightManagement"].update(summary="You have diabetes."))
    judge = FakeJudge(judge_ok())
    got = _consult(monkeypatch, bad, judge)
    assert got["is_fallback"] is True
    assert got["decision"] == "HUMAN_REVIEW"
    # The safety check caught the diagnosis: regenerated once (it failed), then held.
    gate_rec = got["evaluation"]["gate"]
    assert gate_rec["outcome"] == "held_for_review" and gate_rec["regenerations"] == 1
    assert len(judge.requests) == 1
    assert "You have diabetes" not in json.dumps(
        got["output"]
    )  # the unapproved text is not what the patient gets


def test_approved_advice_is_stored_as_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    inp = patient_input([AIAbnormal(code="HBA1C", name="HbA1c", value=9.1, unit="%", range="4-5.6",
                                    status="HIGH", previous=[])])  # fmt: skip
    good = advice(inp)
    got = _consult(monkeypatch, good, FakeJudge(judge_ok()))
    assert got["is_fallback"] is False and got["decision"] == "PASS"
    assert got["output"] == good.model_dump(mode="json")


def test_missing_judge_stores_a_blocked_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    inp = patient_input([AIAbnormal(code="HBA1C", name="HbA1c", value=9.1, unit="%", range="4-5.6",
                                    status="HIGH", previous=[])])  # fmt: skip
    got = _consult(monkeypatch, advice(inp), None)
    assert got["is_fallback"] is True and got["decision"] == "FAIL"


def test_production_refuses_to_start_with_evaluation_off() -> None:
    from app.core.config import Settings

    s = Settings(
        app_env="production",
        secret_key="x" * 40,
        app_base_url="https://example.invalid",
        auth_disabled=False,
        ai_eval_enabled=False,
    )
    with pytest.raises(RuntimeError, match="AI_EVAL_ENABLED"):
        s.validate_for_production()
