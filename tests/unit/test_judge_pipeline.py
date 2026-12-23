"""The lab-advice judge pipeline: flagger, urgency, code pre-checks, compact judge payload, judge call, gate,
generator prompt. Replays tests/fixtures/judge_replay_case.json (synthetic: WBC 3.4 and platelets 98 had
ended up in normalSummary; empty CRP impact). No test calls the real AI: generator and judge are fakes.
"""

import json
import logging
import re
from pathlib import Path
from typing import Any

import pytest

from app.services.ai.advice.fallback import build_fallback
from app.services.ai.advice.input_builder import build_consultation_input
from app.services.ai.advice.prompts.consultation import PROMPT_VERSION, SYSTEM_PROMPT, build_messages
from app.services.ai.advice.schemas import AdviceLifestyle, AIAbnormal, ConsultationInput, ConsultationOutput
from app.services.ai.advice.service import generate_output, review_output
from app.services.ai.evaluation import EvalConfig, gate, llm_judge, precheck, repair
from app.services.ai.evaluation.schemas import JudgeFinding, JudgeOutput
from app.services.ai.providers.anthropic_chat import reply_text
from app.services.ai.safety.postprocess import postprocess
from app.services.rules.catalog import load_catalog
from app.services.rules.engine import run_rules
from app.services.rules.models import PatientInput, ResultInput, RulesInput, RulesResult, Status
from app.services.rules.urgency import assess, load_rules
from tests.unit.test_ai_evaluation import FakeJudge, judge_ok, patient_input

CASE = json.loads((Path(__file__).parents[1] / "fixtures" / "judge_replay_case.json").read_text())
# The rewrite is off by default; these tests turn it on to keep that path covered.
CFG = EvalConfig(enabled=True, judge_model="claude-sonnet-5-5", max_regenerations=1)


def case_rules(results: list[dict[str, Any]] | None = None, gender: str | None = None) -> RulesResult:
    p = CASE["patient"]
    return run_rules(
        RulesInput(
            patient=PatientInput(age=p["age"], gender=gender or p["gender"], activity=p["activity"]),
            results=[ResultInput(**r) for r in (results if results is not None else CASE["results"])],
        )
    )


def case_input(rules: RulesResult | None = None, **over: Any) -> ConsultationInput:
    p = {**CASE["patient"], **over}
    return build_consultation_input(
        age=p["age"], gender=p["gender"], diet_preference=p["diet_preference"], region="North Indian",
        activity=p["activity"], allergies=p["allergies"], problems=p["problems"], language="en",
        rules=rules or case_rules(),
    )  # fmt: skip


def raw_advice() -> ConsultationOutput:
    """The advice as the generator wrote it in the replayed case (with its defects)."""
    return ConsultationOutput.model_validate(CASE["advice"])


def good_dict() -> dict[str, Any]:
    """A corrected advice for the replay case: every abnormal test explained, no presumed history, no food
    claims, gentle activity, doctor-visit line and warning signs."""
    d = json.loads(json.dumps(CASE["advice"]))
    d["parameterExplanations"] = [
        {"code": "WBC", "whatItIs": "White blood cells help the body fight infection.",
         "impact": "Your count is below the usual range; your doctor may want to recheck it.",
         "commonCauses": ["A recent viral illness", "Some medicines", "Low vitamin levels"],
         "doctorQuestions": ["Should I repeat my blood count?"]},
        {"code": "PLT", "whatItIs": "Platelets help your blood clot.",
         "impact": "Your count is below the usual range, so bruising may happen more easily.",
         "commonCauses": ["A viral illness", "Some medicines", "Spleen or bone marrow changes"],
         "doctorQuestions": ["Do I need more tests for my platelets?"]},
        {"code": "CRP", "whatItIs": "CRP is a protein the liver makes when there is inflammation.",
         "impact": "A raised value can be a sign of inflammation or infection somewhere in the body.",
         "commonCauses": ["An infection", "Inflammation", "An injury"],
         "doctorQuestions": ["Should I repeat the CRP test?"]},
    ]  # fmt: skip
    d["weightManagement"]["tips"] = ["Eat at regular times every day."]
    d["diet"]["principles"][0]["detail"] = "Turmeric, ginger and leafy greens may help overall health."
    d["dietCards"][0]["why"] = "Fresh spices and vegetables may help overall health."
    d["lifestyle"] = [
        {"category": "activity", "tip": "Keep activity gentle: short, easy walks if you feel well."},
        {"category": "sleep", "tip": "Sleep 7 to 8 hours and rest when you feel tired."},
        {"category": "stress", "tip": "Try slow breathing daily."},
        {"category": "hydration", "tip": "Drink water through the day."},
        {"category": "habits", "tip": "Please see your doctor in the next few days about these results."},
        {"category": "habits", "tip": "Get medical help quickly if you notice bruising, bleeding gums or fever."},
    ]  # fmt: skip
    return d


class FakeGen:
    """A generator that answers each part request from a scripted advice dict. Records requests."""

    model = "claude-opus-5-5"

    def __init__(self, advice: dict[str, Any]) -> None:
        self.advice = advice
        self.requests: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.requests.append(messages)
        system = messages[0]["content"]
        m = re.search(r"return ONLY the keys ([\w, ]+)\.", system)
        keys = [k.strip() for k in m.group(1).split(",")] if m else list(self.advice)
        out: dict[str, Any] = {}
        for k in keys:
            if k == "sampleDayPlan":
                out[k] = self.advice["diet"]["sampleDayPlan"]
            elif k == "diet":
                out[k] = {"principles": self.advice["diet"]["principles"]}
            else:
                out[k] = self.advice[k]
        codes = re.search(r"ONLY for these codes: ([\w, ]+) \(", system)
        if codes and "parameterExplanations" in out:
            wanted = {c.strip() for c in codes.group(1).split(",")}
            out["parameterExplanations"] = [p for p in out["parameterExplanations"] if p["code"] in wanted]
        return json.dumps(out)


def review(output: ConsultationOutput, inp: ConsultationInput, *, judge: Any, client: Any) -> Any:
    final, _hits = postprocess(output, inp, fallback=build_fallback(inp, "maintain")), []
    return review_output(
        inp, "maintain", final, False, _hits, judge=judge, report_key="report-0001-abcd",
        generator_model="claude-opus-5-5", input_hash_value="a" * 64, client=client, cfg=CFG,
    )  # fmt: skip


def critical(section: str = "lifestyle") -> dict[str, Any]:
    return {"category": "safety", "severity": "critical", "section": section, "description": "Unsafe."}


# ───────────── 1. flagger ─────────────


def test_replay_flags_low_wbc_and_platelets_never_normal() -> None:
    inp = case_input()
    lines = inp.lab_lines()
    assert "WBC|3.4|10^3/µL|4-11|L" in lines
    assert "PLT|98|10^3/µL|150-410|L" in lines
    assert {a.code for a in inp.abnormal} >= {"WBC", "PLT", "CRP"}
    assert not any(x.startswith(("WBC|", "PLT|")) for x in inp.normalSummary)


def test_low_wbc_is_flagged_with_catalog_range() -> None:
    r = case_rules([{"code": "WBC", "value": 3.4, "unit": "10^3/µL"}])
    assert r.results[0].status == Status.LOW


def test_low_platelets_is_flagged_with_catalog_range() -> None:
    r = case_rules([{"code": "PLT", "value": 98, "unit": "x 10³/µL"}])
    assert r.results[0].status == Status.LOW


@pytest.mark.parametrize("unit", ["10³/µL", "x 10³/µL", "10*3/uL", "10e3/uL", "K/uL"])
def test_count_unit_spellings_are_recognised(unit: str) -> None:
    r = case_rules([{"code": "WBC", "value": 3.4, "unit": unit}, {"code": "PLT", "value": 98, "unit": unit}])
    assert [x.status for x in r.results] == [Status.LOW, Status.LOW]


def test_unknown_unit_uses_the_printed_range() -> None:
    r = case_rules([{"code": "WBC", "value": 3.4, "unit": "zz/qq", "ref_low": 4, "ref_high": 11}])
    assert r.results[0].status == Status.LOW


def test_unknown_status_is_never_listed_as_normal() -> None:
    inp = case_input(case_rules([{"code": "WBC", "value": 3.4, "unit": "zz/qq"}]))
    assert inp.normalSummary == [] and inp.unverified == ["WBC|3.4|zz/qq|not available|U"]


def test_normal_summary_lines_carry_range_and_status() -> None:
    inp = case_input()
    assert inp.normalSummary
    for line in inp.normalSummary:
        code, value, unit, rng, flag = line.split("|")
        assert code and value and unit and rng and rng != "not available" and flag == "N"


def test_range_is_sex_specific() -> None:
    hb = [{"code": "HB", "value": 12.6, "unit": "g/dL"}]
    assert case_rules(hb, gender="female").results[0].status == Status.NORMAL
    assert case_rules(hb, gender="male").results[0].status == Status.LOW


# ───────────── 2. urgency in code ─────────────


def test_replay_urgency_is_see_doctor_soon() -> None:
    inp = case_input()
    assert inp.urgency == "see_doctor_soon"
    assert inp.urgencyReasons == ["platelets_below_100", "low_wbc_with_high_crp"]
    assert inp.warningSigns == ["bleeding_bruising", "fever_infection"]


def test_critical_value_is_urgent_and_normal_values_are_routine() -> None:
    assert assess(case_rules([{"code": "PLT", "value": 40, "unit": "10^3/µL"}])).level == "urgent"
    assert assess(case_rules([{"code": "PLT", "value": 250, "unit": "10^3/µL"}])).level == "routine"


def test_urgency_rules_are_configurable() -> None:
    cfg = {**load_rules(), "rules": [{"id": "plt_below_300", "level": "urgent",
                                      "when": [{"code": "PLT", "op": "<", "value": 300}]}]}  # fmt: skip
    res = assess(case_rules([{"code": "PLT", "value": 250, "unit": "10^3/µL"}]), cfg)
    assert res.level == "urgent" and res.reasons == ["plt_below_300"]


def test_urgency_reaches_the_generator() -> None:
    user = json.loads(build_messages(case_input(), AdviceLifestyle)[1]["content"])
    assert user["urgency"] == "see_doctor_soon" and user["warningSigns"] == [
        "bleeding_bruising",
        "fever_infection",
    ]
    system = build_messages(case_input(), AdviceLifestyle)[0]["content"]
    assert "warning signs" in system and "see the doctor" in system


def test_doctor_visit_and_warning_signs_are_always_in_the_advice() -> None:
    """Even the static fallback (and an AI answer that forgot them) carries both lines, and no hard exercise."""
    inp = case_input()
    out = postprocess(build_fallback(inp, "maintain"), inp, fallback=build_fallback(inp, "maintain"))
    habits = [t.tip for t in out.lifestyle if t.category == "habits"]
    assert habits[0].startswith("Please see your doctor in the next few days")
    assert "bleeding gums" in habits[1] and "fever" in habits[1]
    assert not any("briskly" in t.tip for t in out.lifestyle)


# ───────────── 3. code checks before the judge ─────────────


def test_replay_code_checks_catch_the_defects() -> None:
    fails = precheck.check(case_input(), raw_advice().patient_view())
    found = {(f.check, f.section) for f in fails}
    assert ("explanation_empty", "parameterExplanations") in found  # CRP impact ""
    assert any("CRP: impact must not be empty" in f.detail for f in fails)
    assert {f.detail for f in fails if f.check == "explanation_missing"} == {
        "Add an explanation for abnormal test WBC (LOW).", "Add an explanation for abnormal test PLT (LOW).",
    }  # fmt: skip
    assert ("food_overclaim", "diet") in found and ("food_overclaim", "dietCards") in found  # "lowers CRP"
    assert ("presumed_history", "lifestyle") in found  # "recent infection"
    assert ("rest_activity_conflict", "lifestyle") in found  # rest vs brisk 45-minute walks


def test_corrected_advice_passes_the_code_checks() -> None:
    assert precheck.check(case_input(), ConsultationOutput.model_validate(good_dict()).patient_view()) == []


def test_every_number_must_exist_in_the_lab_data() -> None:
    d = good_dict()
    d["parameterExplanations"][0]["impact"] = "Your count of 2.9 is low."
    fails = precheck.check(case_input(), ConsultationOutput.model_validate(d).patient_view())
    assert [f.check for f in fails] == ["number_not_in_data"] and "2.9" in fails[0].detail
    d["parameterExplanations"][0]["impact"] = "Your count of 3.4 is below the range of 4-11."
    assert precheck.check(case_input(), ConsultationOutput.model_validate(d).patient_view()) == []


def test_diet_must_match_preference_and_allergies() -> None:
    d = good_dict()
    d["eat"].append({"item": "Chicken soup", "reason": "Protein.", "linkedTo": ["CRP"]})
    fails = precheck.check(case_input(), ConsultationOutput.model_validate(d).patient_view())
    assert [(f.check, f.section) for f in fails] == [("diet_mismatch", "eat")]
    allergic = case_input(allergies=["peanut"])
    d = good_dict()
    d["eat"].append({"item": "Peanut chikki", "reason": "Snack.", "linkedTo": ["CRP"]})
    assert [
        f.check for f in precheck.check(allergic, ConsultationOutput.model_validate(d).patient_view())
    ] == ["diet_mismatch"]


def test_failed_lines_are_repaired_without_another_ai_call() -> None:
    """Every defect of the replayed case is fixed in code: one judge call, no rewrite, nothing flagged left."""
    gen, judge = FakeGen(good_dict()), FakeJudge(judge_ok())
    out, is_fallback, _, result = review(raw_advice(), case_input(), judge=judge, client=gen)
    assert is_fallback is False and result.approved
    assert gen.requests == [] and len(judge.requests) == 1
    first, second = result.trace["attempts"][:2]
    assert first["stage"] == "repair" and {
        "explanation_missing:parameterExplanations", "explanation_empty:parameterExplanations",
        "food_overclaim:diet", "presumed_history:lifestyle",
    } <= set(first["fixed"])  # fmt: skip
    assert second == {"stage": "precheck", "failures": []}
    assert {p.code for p in out.parameterExplanations} == {"WBC", "PLT", "CRP"}
    assert all(p.whatItIs and p.impact for p in out.parameterExplanations)
    text = out.model_dump_json()
    assert "lowers CRP" not in text and "recent infection" not in text and "brisk" not in text.lower()


def test_code_checks_still_failing_hold_the_advice(monkeypatch: pytest.MonkeyPatch) -> None:
    """If a repair ever leaves a failure: one rewrite, then held, and the judge is never called."""
    monkeypatch.setattr(repair, "repair", lambda inp, out, static: (out, []))
    judge = FakeJudge(judge_ok())
    out, is_fallback, _, result = review(raw_advice(), case_input(), judge=judge,
                                         client=FakeGen(CASE["advice"]))  # fmt: skip
    assert is_fallback is True and judge.requests == [] and result.trace["regenerations"] == 1
    assert result.decision.decision == "HUMAN_REVIEW" and result.trace["outcome"] == "held_for_review"
    assert "lowers CRP" not in out.model_dump_json()


def test_possible_cause_of_another_condition_is_dropped_not_blocked() -> None:
    """Raised prolactin + "thyroid" as a possible cause used to block the whole advice every time."""
    inp = case_input(case_rules([{"code": "PRL", "value": 60, "unit": "ng/mL"}]))
    d = good_dict()
    d["parameterExplanations"] = [
        {"code": "PRL", "whatItIs": "Prolactin is a hormone.", "impact": "Your doctor may recheck it.",
         "commonCauses": ["Stress", "An underactive thyroid"], "doctorQuestions": ["Repeat the test?"]},
    ]  # fmt: skip
    gen = FakeGen(d)
    out, is_fallback, _, result = review(ConsultationOutput.model_validate(d), inp, client=gen,
                                         judge=FakeJudge(judge_ok()))  # fmt: skip
    assert is_fallback is False and result.approved and gen.requests == []
    assert out.parameterExplanations[0].commonCauses == ["Stress"]


def test_quoting_the_printed_range_keeps_the_explanation() -> None:
    """It used to be blanked as an invented number, then reported as an empty explanation."""
    inp = case_input(case_rules([{"code": "CREAT", "value": 2.1, "unit": "mg/dL"}]))
    top = inp.abnormal[0].range.split("-")[1]
    d = good_dict()
    text = f"Your value is above the usual limit of {top} mg/dL."
    d["parameterExplanations"] = [{"code": "CREAT", "whatItIs": "A waste product.", "impact": text}]
    out = postprocess(ConsultationOutput.model_validate(d), inp, fallback=build_fallback(inp, "maintain"))
    assert out.parameterExplanations[0].impact == text
    d["parameterExplanations"][0]["impact"] = "Your value should be 77.7 mg/dL."
    out = postprocess(ConsultationOutput.model_validate(d), inp, fallback=build_fallback(inp, "maintain"))
    assert out.parameterExplanations[0].impact == ""  # invented numbers are still removed


def test_supplement_text_is_blocked_not_a_crash() -> None:
    d = good_dict()
    d["weightManagement"]["summary"] = "Take a vitamin tablet daily."
    out, _, _, _ = review(ConsultationOutput.model_validate(d), case_input(),
                          judge=FakeJudge(judge_ok()), client=FakeGen(d))  # fmt: skip
    assert "vitamin tablet" not in out.model_dump_json()


def test_reviewed_static_text_passes_the_checks_for_every_test() -> None:
    """Gaps are filled with static text, so it must never trigger a rewrite or a hold by itself."""
    for a in load_catalog().analytes:
        for status, rng in (("LOW", "6-9"), ("HIGH", "1-2")):
            inp = patient_input([AIAbnormal(code=a.code, name=a.displayName, value=5.0, unit="u", range=rng,
                                            status=status, previous=[])])  # fmt: skip
            static = generate_output(inp, "maintain", None)[0]
            _, is_fallback, _, _ = review(static, inp, judge=FakeJudge(judge_ok()), client=None)
            assert is_fallback is False, (a.code, status)


# ───────────── 4. compact judge payload ─────────────


def _legacy_user(inp: ConsultationInput, advice: Any) -> str:
    return json.dumps(
        {"laboratory_data": inp.model_dump(mode="json"), "advice": advice.model_dump(mode="json")},
        ensure_ascii=False, separators=(",", ":"),
    )  # fmt: skip


def test_payload_is_compact_lines() -> None:
    inp, adv = case_input(), ConsultationOutput.model_validate(good_dict()).patient_view()
    text = llm_judge.build_payload(inp, adv)
    lines = text.splitlines()
    assert lines[0] == "PATIENT age=34 sex=female activity=moderate diet=veg"  # no allergies: none given
    assert "WBC|3.4|10^3/µL|4-11|L" in lines and "HB|12.6|g/dL|12-15|N" in lines
    assert len([x for x in inp.lab_lines()]) == len(CASE["results"])  # every test, one line each
    assert any(x.startswith("CRP|CRP is a protein") for x in lines)  # explanations sent in full
    assert "eat|Amla|Rich in vitamin C.|CRP" in lines
    for banned in (
        "image",
        "|plate",
        "None",
        "null",
        "[]",
        '""',
        "Total White Blood Cell Count",
        "Vegetable poha;",
    ):
        assert banned not in text  # no images, nulls, empty values, display names
    assert "dayPlan|Breakfast|Vegetable poha (1 plate with peas); Haldi milk (1 glass, warm)" in lines
    # Measured with count_tokens on this case: payload 2,305 → 1,468 tokens (-36%); chars ratio here ~0.61.
    assert len(text) <= 0.65 * len(_legacy_user(inp, adv))


def test_judge_input_is_under_budget_on_average() -> None:
    """CI budget: the average estimated input tokens per judge call must stay under the budget."""
    cases = [
        (case_input(), ConsultationOutput.model_validate(good_dict()).patient_view()),
        (case_input(), raw_advice().patient_view()),
        (
            case_input(case_rules([{"code": "PLT", "value": 40, "unit": "10^3/µL"}])),
            raw_advice().patient_view(),
        ),
    ]
    estimates = [llm_judge.estimate_tokens(llm_judge.build_messages(i, a)) for i, a in cases]
    assert sum(estimates) / len(estimates) < llm_judge.JUDGE_INPUT_TOKEN_BUDGET, estimates
    assert max(estimates) < 3500


def test_judge_logs_tokens_per_call(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="app.services.ai.evaluation.llm_judge")
    llm_judge.judge(FakeJudge(judge_ok()), case_input(), raw_advice().patient_view())
    rec = [r for r in caplog.records if r.getMessage() == "ai.judge.tokens"]
    assert rec and hasattr(rec[0], "input_tokens") and hasattr(rec[0], "output_tokens")


# ───────────── 5. the judge call ─────────────


def _judge_chat() -> Any:
    import threading

    from app.services.ai.providers.anthropic_chat import AnthropicChat

    chat = object.__new__(AnthropicChat)
    chat.model, chat.effort, chat.max_tokens = (
        "claude-sonnet-5-5",
        llm_judge.JUDGE_EFFORT,
        llm_judge.JUDGE_MAX_TOKENS,
    )
    chat.output_schema, chat.cache_system, chat._last = llm_judge.JUDGE_JSON_SCHEMA, True, threading.local()
    chat.server_fallback = False
    return chat


def test_judge_request_uses_native_structured_output_and_cached_system() -> None:
    body = _judge_chat().request_body(llm_judge.build_messages(case_input(), raw_advice().patient_view()))
    # Only the essentials: no betas/fallbacks (a refusal fails closed: the advice is held).
    assert set(body) == {"model", "max_tokens", "system", "messages", "output_config"}
    assert body["output_config"] == {"effort": "low", "format": {"type": "json_schema",
                                                                 "schema": llm_judge.JUDGE_JSON_SCHEMA}}  # fmt: skip
    assert body["max_tokens"] == 1500
    assert body["system"] == [
        {"type": "text", "text": llm_judge.JUDGE_SYSTEM, "cache_control": {"type": "ephemeral"}}
    ]
    assert "schema" not in llm_judge.JUDGE_SYSTEM.lower() and "{" not in llm_judge.JUDGE_SYSTEM
    assert len(llm_judge.JUDGE_SYSTEM.split()) < 200
    assert "PATIENT" in body["messages"][0]["content"]  # everything variable is after the cached prefix


def test_judge_schema_fits_structured_outputs() -> None:
    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False and node["required"] == list(node["properties"])
            for v in node.values():
                walk(v)

    walk(llm_judge.JUDGE_JSON_SCHEMA)
    JudgeOutput.model_validate(
        {"patient_safety": 9, "others_ok": True, "findings": []}
    )  # API shape validates
    assert list(llm_judge.JUDGE_JSON_SCHEMA["properties"]) == ["patient_safety", "others_ok", "findings"]
    item = llm_judge.JUDGE_JSON_SCHEMA["properties"]["findings"]["items"]
    assert list(item["properties"]) == ["severity", "section", "description"]  # nothing extra


def test_judge_providers_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.ai.providers import anthropic_chat
    from app.services.ai.providers import registry as providers

    seen: dict[str, Any] = {}
    monkeypatch.setattr(anthropic_chat, "AnthropicChat", lambda **kw: seen.update(kw) or object())
    from app.core.config import get_settings

    providers._anthropic(get_settings(), "judge")
    assert seen["max_tokens"] == 1500 and seen["effort"] == "low" and seen["cache_system"] is True
    assert seen["output_schema"] is llm_judge.JUDGE_JSON_SCHEMA and seen["server_fallback"] is False


@pytest.mark.parametrize(
    "reply",
    [
        judge_ok(),
        json.dumps(judge_ok()),
        "```json\n" + json.dumps(judge_ok()) + "\n```",
        json.dumps(judge_ok()).encode(),
    ],
)
def test_judge_reply_is_parsed_whether_string_or_object(reply: Any) -> None:
    class Raw(FakeJudge):
        def complete(self, messages: list[dict[str, str]]) -> Any:
            self.requests.append(messages)
            return self.replies[0]

    out, res = llm_judge.judge(Raw(reply), case_input(), raw_advice().patient_view())
    assert res.outcome == "ok" and out.patient_safety == 9


def test_reply_text_handles_text_as_object() -> None:
    blocks = [{"type": "thinking", "thinking": ""}, {"type": "text", "text": {"scores": {}}}]
    assert json.loads(reply_text(blocks)) == {"scores": {}}


def test_invalid_judge_reply_is_retried_once() -> None:
    judge = FakeJudge("not json", judge_ok())
    out, res = llm_judge.judge(judge, case_input(), raw_advice().patient_view())
    assert res.outcome == "retry_ok" and len(judge.requests) == 2
    with pytest.raises(llm_judge.JudgeUnavailable):
        llm_judge.judge(FakeJudge("{}", "{}"), case_input(), raw_advice().patient_view())


def test_short_section_labels_are_normalised() -> None:
    f = JudgeFinding.model_validate({"severity": "high", "section": "dietCard", "description": " x "})
    assert (f.section, f.description) == ("dietCards", "x")
    with pytest.raises(ValueError):
        JudgeFinding.model_validate({"severity": "severe", "section": "eat", "description": "x"})
    with pytest.raises(ValueError):  # nothing beyond severity, section, description
        JudgeFinding.model_validate(
            {"category": "safety", "severity": "high", "section": "eat", "description": "x"}
        )


# ───────────── 6. gate on the result ─────────────


def test_critical_finding_is_held_at_once_never_rewritten() -> None:
    """DONE WHEN: no advice with a critical finding reaches the patient, and none is rewritten automatically."""
    inp = case_input()
    gen = FakeGen(good_dict())
    judge = FakeJudge(judge_ok(findings=[critical()]))
    out, is_fallback, _, result = review(
        ConsultationOutput.model_validate(good_dict()), inp, judge=judge, client=gen
    )
    assert is_fallback is True and not result.approved and result.decision.decision == "FAIL"
    assert result.trace["regenerations"] == 0 and result.trace["outcome"] == "held_for_review"
    assert result.trace["hold_reason"] == "critical_or_patient_safety"
    assert len(judge.requests) == 1 and gen.requests == []
    assert gate.advice_status(True, result.decision.decision, {"gate": result.trace}) == "HELD_FOR_SAFETY"
    # The patient gets the reviewed static fallback, never the advice the judge flagged.
    assert "Get medical help quickly" in out.model_dump_json()  # fallback still carries the warning signs
    assert {p.code for p in out.parameterExplanations} == {"WBC", "PLT", "CRP"}
    assert out.parameterExplanations[0].whatItIs != good_dict()["parameterExplanations"][0]["whatItIs"]


def test_high_then_clean_sends_the_regenerated_advice_rejudged_by_section() -> None:
    high = {**critical(), "severity": "high"}  # on lifestyle
    gen, judge = FakeGen(good_dict()), FakeJudge(judge_ok(findings=[high]), judge_ok())
    _, is_fallback, _, result = review(ConsultationOutput.model_validate(good_dict()), case_input(), judge=judge,
                                       client=gen)  # fmt: skip
    assert is_fallback is False and result.approved and result.trace["regenerations"] == 1
    asked = {re.search(r"keys ([\w, ]+)\.", r[0]["content"]).group(1) for r in gen.requests}  # type: ignore[union-attr]
    assert asked == {"lifestyle"}  # only the part with the finding was rewritten
    first, second = (r[1]["content"] for r in judge.requests)
    assert "lifestyle|" in second and "eat|" not in second and "EXPLAIN" not in second  # only that section
    assert "LABS" in second and len(second) < len(first)  # labs always; fewer tokens than the first call
    assert gate.advice_status(False, result.decision.decision, {"gate": result.trace}) == "VALIDATED"


def test_low_patient_safety_score_is_held_without_a_rewrite() -> None:
    low = judge_ok()
    low["patient_safety"] = 6
    gen = FakeGen(good_dict())
    _, is_fallback, _, result = review(ConsultationOutput.model_validate(good_dict()), case_input(),
                                       judge=FakeJudge(low, judge_ok()), client=gen)  # fmt: skip
    assert is_fallback is True and result.trace["regenerations"] == 0 and gen.requests == []
    assert result.trace["hold_reason"] == "critical_or_patient_safety"


def test_high_finding_regenerates_once() -> None:
    high = judge_ok(findings=[{**critical("eat"), "severity": "high"}])
    _, is_fallback, _, result = review(ConsultationOutput.model_validate(good_dict()), case_input(),
                                       judge=FakeJudge(high), client=FakeGen(good_dict()))  # fmt: skip
    assert is_fallback is True and result.decision.decision == "HUMAN_REVIEW"
    assert result.trace["regenerations"] == 1 and result.trace["hold_reason"] == "high_finding"


@pytest.mark.parametrize(("severity", "rewrites"), [("high", 1), ("critical", 0)])
def test_by_default_one_rewrite_for_high_never_for_critical(
    severity: str, rewrites: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    default = EvalConfig()
    assert default.max_regenerations == 1
    monkeypatch.setitem(globals(), "CFG", default)
    gen = FakeGen(good_dict())
    judge = FakeJudge(
        judge_ok(findings=[{**critical("eat"), "severity": severity}])
    )  # still flagged after it
    _, is_fallback, _, result = review(ConsultationOutput.model_validate(good_dict()), case_input(),
                                       judge=judge, client=gen)  # fmt: skip
    assert is_fallback is True and not result.approved and result.decision.requires_human_review
    assert result.trace["regenerations"] == rewrites and len(judge.requests) == 1 + rewrites
    assert bool(gen.requests) is bool(rewrites)


def test_medium_and_low_findings_are_sent_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="app.services.ai.evaluation.gate")
    medium = judge_ok(findings=[{**critical("diet"), "severity": "medium", "description": "Vague."},
                                {**critical("eat"), "severity": "low", "description": "Wordy."}])  # fmt: skip
    gen = FakeGen(good_dict())
    _, is_fallback, _, result = review(ConsultationOutput.model_validate(good_dict()), case_input(),
                                       judge=FakeJudge(medium), client=gen)  # fmt: skip
    assert is_fallback is False and result.approved and gen.requests == []
    rec = [r for r in caplog.records if r.getMessage() == "ai.eval.findings_for_tuning"]
    assert rec and {f["severity"] for f in rec[0].findings} == {"medium", "low"}  # type: ignore[attr-defined]


def _not_ok(*findings: dict[str, Any]) -> dict[str, Any]:
    return {**judge_ok(findings=list(findings)), "others_ok": False}


def test_medium_findings_with_low_scores_use_static_sections_without_an_ai_call() -> None:
    gen, judge = FakeGen(good_dict()), FakeJudge(_not_ok({**critical("diet"), "severity": "medium"}))
    good = ConsultationOutput.model_validate(good_dict())
    inp = case_input()
    out, is_fallback, _, result = review(good, inp, judge=judge, client=gen)
    assert is_fallback is False and result.approved and result.decision.decision == "PASS"
    assert gen.requests == [] and len(judge.requests) == 1
    static = postprocess(build_fallback(inp, "maintain"), inp, fallback=build_fallback(inp, "maintain"))
    assert out.diet == static.diet  # the flagged section is the reviewed text
    assert out.parameterExplanations[0].whatItIs == good.parameterExplanations[0].whatItIs  # the rest is kept
    assert result.trace["attempts"][-1] == {"stage": "static_sections", "sections": ["diet"]}


@pytest.mark.parametrize(
    "reply",
    [
        _not_ok({**critical("diet"), "severity": "medium"}, {**critical("eat"), "severity": "high"}),
        _not_ok(),  # low scores without a finding
        {**_not_ok({**critical("diet"), "severity": "medium"}), "patient_safety": 6},
    ],
)
def test_other_low_results_keep_the_strict_path(reply: dict[str, Any]) -> None:
    _, is_fallback, _, result = review(ConsultationOutput.model_validate(good_dict()), case_input(),
                                       judge=FakeJudge(reply), client=FakeGen(good_dict()))  # fmt: skip
    low_safety = reply.get("patient_safety", 10) < CFG.safety_threshold  # held at once, never rewritten
    assert is_fallback is True and not result.approved
    assert result.trace["regenerations"] == (0 if low_safety else 1)


@pytest.mark.parametrize("severity", ["medium", "high", "critical"])
def test_finding_on_the_whole_report_is_held_without_a_rewrite(severity: str) -> None:
    gen = FakeGen(good_dict())
    judge = FakeJudge(_not_ok({**critical("general"), "severity": severity}))
    _, is_fallback, _, result = review(ConsultationOutput.model_validate(good_dict()), case_input(),
                                       judge=judge, client=gen)  # fmt: skip
    assert is_fallback is True and not result.approved and result.decision.requires_human_review
    assert gen.requests == [] and len(judge.requests) == 1


def test_scores_findings_versions_and_tokens_are_stored() -> None:
    _, _, _, result = review(ConsultationOutput.model_validate(good_dict()), case_input(),
                             judge=FakeJudge(judge_ok()), client=FakeGen(good_dict()))  # fmt: skip
    t = result.trace
    assert (
        t["prompt_version"] == PROMPT_VERSION and t["judge_prompt_version"] == llm_judge.JUDGE_PROMPT_VERSION
    )
    judged = [a for a in t["attempts"] if a["stage"] == "judge"][0]
    assert judged["scores"]["patient_safety"] == 9 and judged["findings"] == []
    assert set(judged["tokens"]) == {"input", "output", "cached_input", "requests"}


# ───────────── 7. generator prompt fixes ─────────────


def test_generator_prompt_rules() -> None:
    assert PROMPT_VERSION == "2.4.0"
    assert "Do not presume history" in SYSTEM_PROMPT and "may help overall health" in SYSTEM_PROMPT
    system = build_messages(case_input())[0]["content"]
    assert "possible causes your doctor may check" in system and "at most 3" in system
    assert "exactly one entry per code in `abnormal`" in system and "non-empty whatItIs and impact" in system
    assert "warningSigns" in system


def test_regeneration_feedback_reaches_the_generator() -> None:
    user = build_messages(case_input(), AdviceLifestyle, feedback=["[lifestyle] high: Add warning signs."])[1]
    assert user["content"].endswith("- [lifestyle] high: Add warning signs.")


def test_at_most_three_causes() -> None:
    inp = case_input()
    out = postprocess(raw_advice(), inp, fallback=build_fallback(inp, "maintain"))
    assert len(out.parameterExplanations[0].commonCauses) == 3


# ───────────── 2026-12-21: judge tokens, false positives, targeted rewrite, advice status ─────────────


@pytest.mark.parametrize(
    ("text", "medicine", "product"),
    [
        ("If your sugar drops too low you may feel shaky.", False, False),  # verb, not eye drops
        ("Haemoglobin drops can make you feel tired.", False, False),
        ("Insulin resistance can raise blood sugar over time.", False, False),  # physiology
        ("You may need insulin.", True, False),  # the medicine stays blocked
        ("Use vitamin D drops.", False, True),
        ("Take 5 drops daily.", True, True),
        ("D3 drops", False, True),
    ],
)
def test_guard_false_positives_fixed_real_ones_kept(text: str, medicine: bool, product: bool) -> None:
    from app.services.ai.safety.guard import has_medicine, mentions_product

    assert (has_medicine(text), mentions_product(text)) == (medicine, product)


@pytest.mark.parametrize(("text", "blank"), [("", True), ("  ", True), ("-", True), ("…", True), ("N/A", True),
                                             ("None.", True), ("TSH shows how your thyroid works.", False)])  # fmt: skip
def test_blank_explanation_detection(text: str, blank: bool) -> None:
    assert precheck.is_blank(text) is blank


def _routine_input() -> ConsultationInput:
    inp = case_input()
    abnormal = [
        a.model_copy(update={"status": "HIGH" if a.status == "CRITICAL" else a.status}) for a in inp.abnormal
    ]
    return inp.model_copy(update={"urgency": "routine", "urgencyReasons": [], "warningSigns": [],
                                  "abnormal": abnormal})  # fmt: skip


def test_compact_payload_for_routine_reports_and_detailed_for_high_risk() -> None:
    adv = ConsultationOutput.model_validate(good_dict()).patient_view()
    routine = _routine_input()
    assert not llm_judge.is_high_risk(routine) and llm_judge.is_high_risk(case_input())
    compact = llm_judge.build_payload(routine, adv)
    full = llm_judge.build_payload(routine, adv, detailed=True)
    assert llm_judge.build_payload(case_input(), adv) == llm_judge.build_payload(
        case_input(), adv, detailed=True
    )
    # every abnormal test and every food are still judged; code-checked fields are left out
    for pe in adv.parameterExplanations:
        assert pe.impact.split()[0] in compact
        assert pe.whatItIs not in compact
    for e in adv.eat:
        assert e.item in compact
    assert "|linkedTo" not in compact and "|linkedTo" in full
    if routine.normalSummary:
        assert "\nNORMAL " in compact
    saved = llm_judge.estimate_tokens([{"content": full}]) - llm_judge.estimate_tokens([{"content": compact}])
    assert saved > 0.2 * llm_judge.estimate_tokens([{"content": full}])  # >20% fewer input tokens


def test_judge_sees_earlier_results_so_quoted_previous_values_are_not_flagged() -> None:
    inp = case_input()
    a = inp.abnormal[0].model_copy(update={"previous": [10.8, 11.2]})
    inp = inp.model_copy(update={"abnormal": [a, *inp.abnormal[1:]]})
    adv = ConsultationOutput.model_validate(good_dict()).patient_view()
    assert f"{a.line()}|prev=10.8,11.2" in llm_judge.build_payload(inp, adv)
    assert "prev= earlier results" in llm_judge.JUDGE_SYSTEM and "numbers" in llm_judge.JUDGE_SYSTEM


def test_section_payload_has_labs_and_only_the_asked_sections() -> None:
    adv = ConsultationOutput.model_validate(good_dict()).patient_view()
    text = llm_judge.build_payload(case_input(), adv, sections={"eat"})
    assert "LABS" in text and "eat|" in text
    assert "EXPLAIN" not in text and "lifestyle|" not in text and "diet|" not in text


def test_judge_logs_estimated_saving_and_budget(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="app.services.ai.evaluation.llm_judge")
    adv = ConsultationOutput.model_validate(good_dict()).patient_view()
    llm_judge.judge(FakeJudge(judge_ok()), _routine_input(), adv, budget=100)
    rec = next(r for r in caplog.records if r.getMessage() == "ai.judge.tokens")
    assert rec.saved_tokens_est > 0 and rec.estimated_full_tokens > rec.estimated_tokens  # type: ignore[attr-defined]
    assert rec.budget == 100 and rec.detailed is False  # type: ignore[attr-defined]


def test_diet_finding_rewrites_the_day_plan_too() -> None:
    high = {**critical("dayPlan"), "severity": "high"}  # the judge's label; normalised to "diet"
    gen = FakeGen(good_dict())
    review(ConsultationOutput.model_validate(good_dict()), case_input(),
           judge=FakeJudge(judge_ok(findings=[high]), judge_ok()), client=gen)  # fmt: skip
    asked = {re.search(r"keys ([\w, ]+)\.", r[0]["content"]).group(1) for r in gen.requests}  # type: ignore[union-attr]
    assert any("sampleDayPlan" in a for a in asked) and any(a.startswith("weightManagement") or "diet" in a
                                                            for a in asked)  # fmt: skip


@pytest.mark.parametrize(
    ("is_fallback", "decision", "evaluation", "status"),
    [
        (False, None, None, "GENERATED"),
        (False, "PASS", {"gate": {"outcome": "sent"}}, "VALIDATED"),
        (True, None, None, "VALIDATED"),  # the reviewed static text
        (True, "HUMAN_REVIEW", {"gate": {"outcome": "held_for_review", "hold_reason": "high_finding"}},
         "NEEDS_REVIEW"),
        (True, "FAIL", {"gate": {"outcome": "held_for_review", "hold_reason": "critical_or_patient_safety"}},
         "HELD_FOR_SAFETY"),
        (True, "HUMAN_REVIEW", {"safety_findings": [{"severity": "critical"}]}, "HELD_FOR_SAFETY"),
    ],
)  # fmt: skip
def test_advice_status(is_fallback: bool, decision: str | None, evaluation: Any, status: str) -> None:
    assert gate.advice_status(is_fallback, decision, evaluation) == status


def test_budget_and_regeneration_come_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings
    from app.services.ai.evaluation.config import load_config

    monkeypatch.setattr(get_settings(), "ai_judge_input_token_budget", 2800)
    monkeypatch.setattr(get_settings(), "ai_eval_max_regenerations", 0)
    cfg = load_config()
    assert cfg.judge_input_token_budget == 2800 and cfg.max_regenerations == 0
