"""Fixture acceptance tests. Expected values: docs/specs/rules-engine.md §8, health-score.md."""

from typing import Any

from app.services.rules.engine import ORGAN_SYSTEMS, run_rules
from app.services.rules.models import OUT_OF_RANGE, RulesInput, Status


def test_flags_exactly_the_expected_out_of_range(
    sample_input: RulesInput, sample_fixture: dict[str, Any]
) -> None:
    res = run_rules(sample_input)
    assert set(res.out_of_range) == set(sample_fixture["expected"]["outOfRange"])
    assert len(res.out_of_range) == len(sample_fixture["expected"]["outOfRange"])


def test_expected_normals(sample_input: RulesInput, sample_fixture: dict[str, Any]) -> None:
    by = {r.code: r for r in run_rules(sample_input).results}
    for code in sample_fixture["expected"]["normal"]:
        assert by[code].status == Status.NORMAL, code


def test_every_result_is_evaluated_with_a_range(sample_input: RulesInput) -> None:
    res = run_rules(sample_input)
    assert len(res.results) == 14
    assert all(r.range_source == "catalog" and r.warnings == [] for r in res.results)


def test_specific_statuses_and_trends(sample_input: RulesInput) -> None:
    by = {r.code: r for r in run_rules(sample_input).results}
    assert by["TSH"].status == Status.HIGH and by["TSH"].trend.direction == "up"
    assert by["TSH"].trend.meaning == "worsening" and by["TSH"].trend.previous == [10.8]
    assert by["FT4"].status == Status.LOW and by["FT4"].trend.direction == "down"
    assert by["MCHC"].status == Status.LOW and by["MCHC"].trend.direction == "none"
    assert by["TC"].trend.direction == "stable"  # 292 → 302 is < 5%
    assert by["TG"].trend.direction == "up"


def test_vitamin_d_converted_from_nmol(sample_input: RulesInput) -> None:
    vd = {r.code: r for r in run_rules(sample_input).results}["VITD"]
    assert vd.unit == "ng/mL" and vd.value == 20.3104
    assert vd.original_value == 50.7 and vd.original_unit == "nmol/L"
    assert vd.status == Status.LOW
    assert vd.trend.direction == "up" and vd.trend.meaning == "improving"


def test_out_of_range_sorted_by_severity_then_catalog(sample_input: RulesInput) -> None:
    oor = run_rules(sample_input).out_of_range
    assert oor[:2] == ["MCHC", "TC"]  # all HIGH/LOW → catalog order (CBC before lipids)


def test_health_score_matches_spec(sample_input: RulesInput, sample_fixture: dict[str, Any]) -> None:
    hs = run_rules(sample_input).health_score
    assert hs.score == sample_fixture["expected"]["healthScore"] == 45
    assert hs.band == "prompt"
    assert {d.group: d.capped for d in hs.deductions} == {
        "lipid": 25.0,
        "liver": 7.2,
        "thyroid": 12.0,
        "cbc": 6.0,
        "vitamins": 4.8,
    }


def test_body_map_highlights_exactly_abnormal_regions(sample_input: RulesInput) -> None:
    res = run_rules(sample_input)
    by = {r.code: r for r in res.results}
    expected = {by[c].body_region for c in res.out_of_range}
    highlighted = {r.key for r in res.body_regions if r.state in ("critical", "attention")}
    assert highlighted == expected == {"heart", "liver", "thyroid", "bones_joints", "blood"}
    states = {r.key: r for r in res.body_regions}
    assert states["thyroid"].count == 2
    assert states["heart"].count == 5  # HDL is normal, so not counted
    assert states["kidneys"].state == "normal"
    assert states["pancreas"].state == "normal"
    assert states["brain_nerves"].state == "normal"
    assert states["lungs"].state == "untested"


def test_organ_cards_fixed_order_and_not_tested(sample_input: RulesInput) -> None:
    cards = run_rules(sample_input).organ_systems
    assert [c.key for c in cards] == [k for k, _ in ORGAN_SYSTEMS]
    by = {c.key: c for c in cards}
    assert by["lipid"].status == Status.HIGH and by["lipid"].abnormal == 5 and by["lipid"].tested == 6
    assert by["iron"].status == "not_tested"
    assert by["diabetes"].status == Status.NORMAL


def test_followups(sample_input: RulesInput) -> None:
    fus = {f.test: f for f in run_rules(sample_input).followups}
    assert "Anti-TPO antibodies" in fus
    assert fus["Repeat TSH with Free T4"].priority is True
    assert "Repeat lipid profile (fasting)" in fus
    assert set(fus["Repeat lipid profile (fasting)"].linked) == {"TC", "TG", "LDL"}
    assert "Apolipoprotein B (ApoB)" in fus and "hs-CRP" in fus
    assert "Recheck 25-OH Vitamin D" in fus
    assert "Iron studies with ferritin" in fus  # MCHC low, ferritin not in package
    assert "Repeat liver function tests" in fus
    assert not any("HbA1c" in t for t in fus)  # HbA1c normal
    assert not any("kidney" in t.lower() for t in fus)


def test_followup_skipped_when_test_already_done(sample_input: RulesInput) -> None:
    from app.services.rules.models import ResultInput

    inp = sample_input.model_copy(deep=True)
    inp.results.append(ResultInput(code="FERRITIN", value=80, unit="ng/mL"))
    inp.results.append(ResultInput(code="APOB", value=100, unit="mg/dL"))
    fus = {f.test for f in run_rules(inp).followups}
    assert "Iron studies with ferritin" not in fus
    assert "Apolipoprotein B (ApoB)" not in fus


def test_deterministic_output(sample_input: RulesInput) -> None:
    a = run_rules(sample_input).model_dump_json()
    b = run_rules(sample_input.model_copy(deep=True)).model_dump_json()
    assert a == b


def test_report_range_preferred_over_catalog(sample_input: RulesInput) -> None:
    inp = sample_input.model_copy(deep=True)
    for r in inp.results:
        if r.code == "AST_ALT" and r.is_current:
            r.ref_low, r.ref_high = 0.0, 2.0
    ev = {r.code: r for r in run_rules(inp).results}["AST_ALT"]
    assert ev.range_source == "report" and ev.status not in OUT_OF_RANGE


def test_unknown_code_rejected(sample_input: RulesInput) -> None:
    import pytest

    from app.services.rules.models import ResultInput

    inp = sample_input.model_copy(deep=True)
    inp.results.append(ResultInput(code="NOPE", value=1))
    with pytest.raises(ValueError, match="NOPE"):
        run_rules(inp)
