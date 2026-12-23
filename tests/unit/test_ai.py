import json
from typing import Any

from app.services.ai.advice.fallback import build_fallback
from app.services.ai.advice.input_builder import build_consultation_input, input_hash
from app.services.ai.advice.schemas import (
    ADVICE_PARTS,
    MEAL_SLOTS,
    NESTED_PART_KEYS,
    ConsultationInput,
    ConsultationOutput,
    Diet,
)
from app.services.ai.advice.service import generate_output
from app.services.ai.providers.client import call_json
from app.services.ai.safety.guard import SAFE_SUPPLEMENT_SENTENCE, guard_advice, has_medicine
from app.services.ai.safety.postprocess import postprocess, trim_words
from app.services.rules.engine import run_rules
from app.services.rules.models import RulesInput


class FakeClient:
    def __init__(self, *responses: Any) -> None:
        self.responses = list(responses)
        self.calls = 0

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.calls += 1
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)


def _inp(
    sample_input: RulesInput, diet: str = "veg", allergies: list[str] | None = None
) -> ConsultationInput:
    return build_consultation_input(
        age=70,
        gender="female",
        diet_preference=diet,
        region="North Indian",
        activity="light",
        allergies=allergies or [],
        problems=["thyroid", "high_cholesterol"],
        language="en",
        rules=run_rules(sample_input),
    )


def _valid(inp: ConsultationInput) -> dict[str, Any]:
    codes = [a.code for a in inp.abnormal]
    return {
        "parameterExplanations": [
            {
                "code": c,
                "whatItIs": f"About {c}.",
                "impact": "May be linked to health effects.",
                "commonCauses": ["Diet"],
                "doctorQuestions": ["Should I repeat this test?"],
            }
            for c in codes
        ],
        "weightManagement": {"summary": "Lose weight slowly.", "tips": ["Walk daily."]},
        "diet": {
            "principles": [
                {"title": "Fibre", "detail": "Eat oats and dal.", "linkedTo": ["TC", "LDL"]},
                {"title": "Fish twice a week", "detail": "Eat fish curry.", "linkedTo": ["TG"]},
            ],
            "sampleDayPlan": [
                {"meal": "breakfast", "items": ["Oats upma", "Boiled egg"]},
                {"meal": "Dinner", "items": ["Roti", "Dal"]},
                {
                    "meal": "Lunch",
                    "items": [],
                    "dishes": [
                        {"name": "Millet roti with dal", "note": "2 rotis, 1 bowl dal", "image": "roti"},
                        {"name": "Grilled fish", "note": "Less oil", "image": "fish"},
                    ],
                },
            ],
        },
        "dietCards": [
            {
                "category": "include",
                "title": "Start the day with oats",
                "why": "Soluble fibre may help lower cholesterol.",
                "foods": ["Oats", "Dalia", "Fish curry"],
                "image": "oats",
                "linkedTo": ["LDL"],
            },
            {
                "category": "swap",
                "title": "Swap fried snacks for roasted chana",
                "why": "Less fat may help triglycerides.",
                "foods": ["Roasted chana"],
                "swapFrom": "Samosa",
                "image": "legumes",
                "linkedTo": ["TG"],
            },
            {
                "category": "limit",
                "title": "Limit sweets and fried chicken",
                "why": "Sugar and fat may raise triglycerides.",
                "foods": ["Mithai", "Fried chicken"],
                "image": "sweets",
                "linkedTo": ["TG"],
            },
            {
                "category": "fats",
                "title": "Add peanuts daily",
                "why": "Healthy fats.",
                "foods": ["Peanuts"],
                "image": "nuts",
                "linkedTo": ["TG"],
            },
            {
                "category": "produce",
                "title": "Eat more fruit",
                "why": "Unlinked advice.",
                "foods": ["Guava"],
                "image": "fruit_bowl",
                "linkedTo": ["XYZ"],
            },
        ],
        "nutrients": [
            {
                "nutrient": "Fibre",
                "why": "Helps cholesterol.",
                "foodSources": ["Oats", "Chicken"],
                "linkedTo": ["LDL"],
            }
        ],
        "eat": [
            {"item": "Oats", "reason": "Fibre.", "linkedTo": ["LDL"]},
            {"item": "Peanut chikki", "reason": "Healthy fats.", "linkedTo": ["TG"]},
            {"item": "Unlinked food", "reason": "No reason.", "linkedTo": ["XYZ"]},
        ],
        "avoid": [{"item": "Sweets", "reason": "Raise TG.", "linkedTo": ["TG"]}],
        "lifestyle": [{"category": "activity", "tip": "Walk 30 minutes."}],
        "doctorOnlyConsiderations": [
            {"point": "TSH high with low FT4 on two reports.", "linkedTo": ["TSH", "FT4"]}
        ],
    }


def test_valid_output_ok(sample_input: RulesInput) -> None:
    inp = _inp(sample_input)
    res = call_json(FakeClient(_valid(inp)), [], ConsultationOutput)
    assert res.outcome == "ok" and isinstance(res.value, ConsultationOutput)


def test_invalid_then_valid_uses_corrective_retry(sample_input: RulesInput) -> None:
    inp = _inp(sample_input)
    client = FakeClient({"bad": True}, _valid(inp))
    res = call_json(client, [{"role": "user", "content": "x"}], ConsultationOutput)
    assert res.outcome == "retry_ok" and client.calls == 2


def test_invalid_twice_falls_back(sample_input: RulesInput) -> None:
    client = FakeClient("not json", {"still": "bad"})
    assert call_json(client, [], ConsultationOutput).outcome == "fallback"


def test_transport_down_falls_back(sample_input: RulesInput) -> None:
    client = FakeClient(TimeoutError(), TimeoutError())
    assert call_json(client, [], ConsultationOutput).outcome == "fallback"


class PartClient:
    """Answers each parallel advice part with only the keys that part asks for."""

    def __init__(self, full: dict[str, Any], bad_part: str | None = None) -> None:
        self.full = full
        self.bad_part = bad_part
        self.parts: list[str] = []

    def complete(self, messages: list[dict[str, str]]) -> str:
        system = messages[0]["content"]
        part = next(p for p in ADVICE_PARTS if f"return ONLY the keys {', '.join(p.model_fields)}" in system)
        self.parts.append(part.__name__)
        if part.__name__ == self.bad_part:
            return "not json"
        return json.dumps({k: _part_value(self.full, part, k) for k in part.model_fields})


def _part_value(full: dict[str, Any], part: type[Any], key: str) -> Any:
    """What a well-behaved model returns for one key of one part (nested parts take a slice)."""
    if key in NESTED_PART_KEYS:
        return full[NESTED_PART_KEYS[key]][key]
    if key == "diet":  # the diet part writes only the principles; the day plan is its own part
        return {k: full["diet"][k] for k in part.model_fields["diet"].annotation.model_fields}
    return full[key]


def test_advice_parts_cover_every_key_once() -> None:
    keys = [k for p in ADVICE_PARTS for k in p.model_fields if k not in NESTED_PART_KEYS]
    assert sorted(keys) == sorted(ConsultationOutput.model_fields) and len(keys) == len(set(keys))
    # diet is split: principles in one part, the day plan in another; together they cover Diet
    diet_keys = {
        k
        for p in ADVICE_PARTS
        if "diet" in p.model_fields
        for k in p.model_fields["diet"].annotation.model_fields
    }
    assert diet_keys | {k for k, parent in NESTED_PART_KEYS.items() if parent == "diet"} == set(
        Diet.model_fields
    )


def test_advice_written_in_parallel_parts(sample_input: RulesInput) -> None:
    inp = _inp(sample_input)
    client = PartClient(_valid(inp))
    out, is_fb, _hits, outcome = generate_output(inp, "lose", client)
    assert not is_fb and outcome == "ok"
    assert set(client.parts) == {p.__name__ for p in ADVICE_PARTS}
    n_explain_calls = client.parts.count("AdviceExplain")
    assert n_explain_calls == (2 if len(inp.abnormal) >= 4 else 1)  # long part split by code
    assert out.doctorOnlyConsiderations  # kept for the doctor dashboard
    assert {p.code for p in out.parameterExplanations} == {a.code for a in inp.abnormal}
    # diet principles and the day plan come from two parts and are merged back into one diet
    full = ConsultationOutput.model_validate(_valid(inp))
    assert [d.title for d in out.diet.principles] == [d.title for d in full.diet.principles][
        : len(out.diet.principles)
    ]
    assert out.diet.principles and len(out.diet.sampleDayPlan) == len(MEAL_SLOTS)
    assert out.lifestyle and out.nutrients  # split parts still arrive


def test_each_part_gets_only_its_own_notes(sample_input: RulesInput) -> None:
    from app.services.ai.advice.prompts.consultation import build_messages
    from app.services.ai.advice.schemas import AdviceDayPlan, AdviceFoods

    inp = _inp(sample_input)
    foods = build_messages(inp, AdviceFoods)[0]["content"]
    plan = build_messages(inp, AdviceDayPlan)[0]["content"]
    full = build_messages(inp)[0]["content"]
    assert "dietCards:" not in foods and "sampleDayPlan uses" not in foods and "eat and avoid" in foods
    assert "sampleDayPlan uses" in plan and "leave items empty" in plan
    assert all(s in full for s in ("dietCards:", "sampleDayPlan uses", "lifestyle.category", "doctorOnly"))
    assert all("linkedTo may only contain" in m for m in (foods, plan, full))
    assert all("potassium-rich foods" in m for m in (foods, plan, full))  # kidney safety rule everywhere


def test_one_failed_part_means_full_fallback(sample_input: RulesInput) -> None:
    inp = _inp(sample_input)
    client = PartClient(_valid(inp), bad_part="AdviceFoods")
    _out, is_fb, _hits, outcome = generate_output(inp, "lose", client)
    assert is_fb and outcome == "fallback"  # never a mix of AI and static advice


def test_timeout_is_not_retried() -> None:
    client = FakeClient(TimeoutError(), "{}")
    assert call_json(client, [], ConsultationOutput).outcome == "fallback"
    assert client.calls == 1  # a retry would only double the wait


def test_connection_error_is_retried_once() -> None:
    client = FakeClient(ConnectionError(), "not json", "still not json")
    assert call_json(client, [], ConsultationOutput).outcome == "fallback"
    assert client.calls == 3  # transport retry, then one corrective retry


def test_generate_output_never_fails(sample_input: RulesInput) -> None:
    inp = _inp(sample_input)
    out, is_fb, _hits, outcome = generate_output(inp, "lose", FakeClient(TimeoutError(), TimeoutError()))
    assert is_fb and outcome == "fallback"
    assert {p.code for p in out.parameterExplanations} == {a.code for a in inp.abnormal}
    assert [m.meal for m in out.diet.sampleDayPlan] == list(MEAL_SLOTS)


def test_postprocess_filters(sample_input: RulesInput) -> None:
    inp = _inp(sample_input, diet="veg", allergies=["peanut"])
    out = postprocess(
        ConsultationOutput.model_validate(_valid(inp)), inp, fallback=build_fallback(inp, "lose")
    )
    eat = [e.item for e in out.eat]
    assert "Oats" in eat
    assert "Peanut chikki" not in eat  # allergy
    assert "Unlinked food" not in eat  # linkedTo not an abnormal code
    assert all("Fish" not in p.title for p in out.diet.principles)  # veg
    assert out.nutrients[0].foodSources == ["Oats"]  # chicken removed for veg
    breakfast = next(m for m in out.diet.sampleDayPlan if m.meal == "Breakfast")
    assert breakfast.items == ["Oats upma"]  # egg removed for veg; slot name normalised
    assert [m.meal for m in out.diet.sampleDayPlan] == list(MEAL_SLOTS)  # missing slots from fallback
    cats = [t.category for t in out.lifestyle]
    assert cats == sorted(set(cats), key=cats.index) and "sleep" in cats  # filled from fallback
    lunch = next(m for m in out.diet.sampleDayPlan if m.meal == "Lunch")
    assert [d.name for d in lunch.dishes] == ["Millet roti with dal"]  # fish dish removed for veg
    assert lunch.items == ["Millet roti with dal"]


def test_diet_cards_filtered(sample_input: RulesInput) -> None:
    inp = _inp(sample_input, diet="veg", allergies=["peanut"])
    out = postprocess(ConsultationOutput.model_validate(_valid(inp)), inp)
    by_title = {c.title: c for c in out.dietCards}
    assert by_title["Start the day with oats"].foods == ["Oats", "Dalia"]  # fish removed for veg
    assert "Add peanuts daily" not in by_title  # allergy
    assert "Eat more fruit" not in by_title  # not linked to a validated abnormal result
    assert by_title["Limit sweets and fried chicken"].foods == ["Mithai", "Fried chicken"]  # limit: kept
    assert by_title["Swap fried snacks for roasted chana"].swapFrom == "Samosa"
    order = [c.category for c in out.dietCards]
    assert order == ["include", "swap", "limit"]  # fixed display order


def test_kidney_results_switch_off_protein_and_fluid_cards(sample_input: RulesInput) -> None:
    from app.services.ai.advice.schemas import AIAbnormal
    from app.services.ai.safety.postprocess import doctor_guided_diet

    inp = _inp(sample_input)
    inp = inp.model_copy(
        update={
            "abnormal": [
                *inp.abnormal,
                AIAbnormal(
                    code="CREAT",
                    name="Creatinine",
                    value=2.1,
                    unit="mg/dL",
                    range="0.6-1.2",
                    status="HIGH",
                    previous=[],
                ),
            ]
        }
    )
    assert doctor_guided_diet(inp)
    data = _valid(inp)
    data["dietCards"] += [
        {
            "category": "protein",
            "title": "Eat more dal",
            "why": "Protein helps.",
            "foods": ["Dal"],
            "image": "dal",
            "linkedTo": ["CREAT"],
        },
        {
            "category": "hydration",
            "title": "Drink 3 litres of water",
            "why": "Flush kidneys.",
            "foods": ["Water"],
            "image": "water",
            "linkedTo": ["CREAT"],
        },
        {
            "category": "produce",
            "title": "Eat bananas",
            "why": "Good fruit.",
            "foods": ["Banana", "Apple"],
            "image": "banana",
            "linkedTo": ["CREAT"],
        },
    ]
    out = postprocess(ConsultationOutput.model_validate(data), inp, fallback=build_fallback(inp, "lose"))
    cats = {c.category for c in out.dietCards}
    assert "protein" not in cats and "hydration" not in cats  # doctor decides these
    bananas = next(c for c in out.dietCards if c.title == "Eat bananas")
    assert bananas.foods == ["Apple"]  # potassium-rich food removed


def test_fallback_has_linked_diet_cards_and_five_meals(sample_input: RulesInput) -> None:
    inp = _inp(sample_input)
    fb = build_fallback(inp, "lose")
    out = postprocess(fb, inp, fallback=fb)
    assert out.dietCards and all(c.linkedTo for c in out.dietCards)
    assert "limit" in {c.category for c in out.dietCards}  # never crowded out by the 8-card cap
    assert [m.meal for m in out.diet.sampleDayPlan] == list(MEAL_SLOTS)
    assert all(m.dishes for m in out.diet.sampleDayPlan)


def test_guard_covers_diet_cards_and_dishes(sample_input: RulesInput) -> None:
    from app.services.ai.safety.guard import guard_advice

    inp = _inp(sample_input)
    data = _valid(inp)
    data["dietCards"][0]["why"] = "Take metformin 500 mg daily."
    data["diet"]["sampleDayPlan"][2]["dishes"][0]["note"] = "With atorvastatin 10 mg"
    advice, hits = guard_advice(ConsultationOutput.model_validate(data).patient_view())
    assert "dietCards[0]" in hits and all("metformin" not in c.why.lower() for c in advice.dietCards)
    assert any("dishes" in h for h in hits)


def test_invented_numbers_removed(sample_input: RulesInput) -> None:
    inp = _inp(sample_input)
    data = _valid(inp)
    data["parameterExplanations"][0]["impact"] = "Your value of 999 mg/dL is very high."
    out = postprocess(ConsultationOutput.model_validate(data), inp)
    assert out.parameterExplanations[0].impact == ""  # blank → template uses static fallback text


def test_guard_strips_medicines_and_doses(sample_input: RulesInput) -> None:
    inp = _inp(sample_input)
    data = _valid(inp)
    data["weightManagement"]["tips"] = ["Take metformin 500 mg daily.", "Walk daily."]
    data["eat"].append(
        {"item": "Vitamin D supplement", "reason": "Take 60000 IU weekly.", "linkedTo": ["VITD"]}
    )
    data["weightManagement"]["summary"] = "A supplement may help."
    advice, hits = guard_advice(ConsultationOutput.model_validate(data).patient_view())
    text = advice.model_dump_json().lower()
    assert "metformin" not in text and "60000" not in text
    assert advice.weightManagement.tips == ["Walk daily."]
    assert advice.weightManagement.summary == SAFE_SUPPLEMENT_SENTENCE
    assert hits


def test_guard_allows_foods() -> None:
    for safe in (
        "Methi seeds soaked overnight",
        "Dal and rice",
        "Walk 30 minutes",
        "2 rotis with sabzi",
    ):
        assert not has_medicine(safe), safe
    for bad in (
        "Start atorvastatin",
        "Thyronorm 50 mcg",
        "1000 IU daily",
        "Take 2 tablets twice a day",
    ):
        assert has_medicine(bad), bad


def test_input_has_no_pii(sample_input: RulesInput, sample_fixture: dict[str, Any]) -> None:
    payload = _inp(sample_input).model_dump_json()
    p = sample_fixture["patient"]
    for pii in (p["name"], p["phone"], p["email"], "Sample Patient"):
        assert pii not in payload


def test_input_hash_stable(sample_input: RulesInput) -> None:
    assert input_hash(_inp(sample_input), "m") == input_hash(_inp(sample_input), "m")
    assert input_hash(_inp(sample_input), "m") != input_hash(_inp(sample_input, diet="vegan"), "m")


def test_fallback_is_safe_and_covers_all_conditions(sample_input: RulesInput) -> None:
    inp = _inp(sample_input)
    out = postprocess(build_fallback(inp, "lose"), inp, fallback=build_fallback(inp, "lose"))
    _, hits = guard_advice(out.patient_view())
    assert hits == []
    linked = {c for e in out.eat for c in e.linkedTo}
    assert {"TSH", "TC"} & linked and "TSH" in {c for e in out.eat + out.avoid for c in e.linkedTo}


def test_trim_words() -> None:
    assert trim_words("one two three", 5) == "one two three"
    assert len(trim_words(" ".join(["w"] * 40)).split()) <= 30


def test_explanations_split_by_code(sample_input: RulesInput) -> None:
    from app.services.ai.advice.prompts.consultation import build_messages
    from app.services.ai.advice.schemas import AdviceExplain
    from app.services.ai.advice.service import _advice_jobs

    inp = _inp(sample_input)
    codes = [a.code for a in inp.abnormal]
    jobs = [j for j in _advice_jobs(inp) if j[0] is AdviceExplain]
    if len(codes) >= 4:
        assert len(jobs) == 2 and (jobs[0][1] or []) + (jobs[1][1] or []) == codes
        system = build_messages(inp, AdviceExplain, jobs[0][1])[0]["content"]
        assert "ONLY for these codes: " + ", ".join(jobs[0][1] or []) in system
    else:
        assert len(jobs) == 1 and jobs[0][1] is None
