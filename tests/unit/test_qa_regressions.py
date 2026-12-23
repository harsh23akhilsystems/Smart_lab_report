"""Regressions found by the multi-patient QA run (extraction, rules, diet safety, guard, privacy)."""

from datetime import date
from typing import Any

import pytest

from app.schemas import ResultRowIn
from app.services.ai.safety.guard import has_medicine, mentions_product
from app.services.ai.safety.postprocess import _allergen
from app.services.extraction.deidentify import deidentify
from app.services.extraction.normalize import match_code, normalize_rows
from app.services.extraction.parser import _first_date, parse_line
from app.services.extraction.patient_info import extract_patient_info, patient_names
from app.services.quick import QuickError, typed_lines


@pytest.mark.parametrize(
    ("line", "value", "lo", "hi"),
    [
        ("Platelet Count 2,80,000 /cumm 1,50,000 - 4,10,000", 280000, 150000, 410000),
        ("Total Leucocyte Count 6,400 cells/cumm 4,000 - 10,000", 6400, 4000, 10000),
        ("Hemoglobin 8,2 g/dL 12,0 - 15,0", 8.2, 12.0, 15.0),
        ("Free T4 0,9 ng/dL 0,8 - 1,8", 0.9, 0.8, 1.8),
        ("Vitamin D Total 25 Hydroxy 9.2 ng/mL 30-100", 9.2, 30, 100),
        ("Haemoglobin 13-17 g/dL 14.2", 14.2, 13, 17),
        ("TSH 13.4 µIU/mL 0.27 – 4.20", 13.4, 0.27, 4.2),
    ],
)
def test_values_and_ranges(line: str, value: float, lo: float, hi: float) -> None:
    r = parse_line(line)
    assert r is not None and (r.value, r.ref_low, r.ref_high) == (value, lo, hi)


def test_number_in_name_is_not_the_value() -> None:
    r = parse_line("Vitamin D 25 OH 12 ng/mL")
    assert r is not None and r.value == 12 and r.unit == "ng/mL"


def test_sex_split_or_tiered_ranges_fall_back_to_catalog() -> None:
    for line in (
        "Hemoglobin 12.5 g/dL M 13.0-17.0 F 12.0-15.0",
        "Vitamin D 45 ng/mL Deficiency <20 Insufficiency: 20-30 Sufficiency 30-100",
    ):
        r = parse_line(line)
        assert r is not None and r.ref_low is None and r.ref_high is None, line


def test_urine_grades_and_hpf_ranges() -> None:
    for line, text in (("Urine Glucose ++", "++"), ("Urine Glucose 2+", "2+"), ("Urine Ketones +", "+")):
        r = parse_line(line)
        assert r is not None and r.value is None and r.value_text == text
    r = parse_line("Urine RBC 8-10 /hpf")
    assert r is not None and (r.value, r.value_text, r.unit) == (10, "8-10", "/hpf")


def test_spaced_units() -> None:
    assert parse_line("Platelet count 2.1 lakh/cu mm 1.5-4.1").unit == "lakh/cu mm"  # type: ignore[union-attr]
    assert parse_line("eGFR 93 mL/min/1.73 m² > 90").unit == "mL/min/1.73 m²"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("text", "d"),
    [
        ("Mar 12, 2026", date(2026, 3, 12)),
        ("12/03/26", date(2026, 3, 12)),
        ("2026/03/12", date(2026, 3, 12)),
        ("12th March 2026", date(2026, 3, 12)),
        ("2026-3-7", date(2026, 3, 7)),
    ],
)
def test_date_formats(text: str, d: date) -> None:
    assert _first_date(text) == d


def test_patient_details() -> None:
    info = extract_patient_info("Name: Baby X\nAge : 6 Months\nGender Male")
    assert info.age is None and info.gender == "male"  # 6 months is not 6 years
    assert patient_names("Name: Alpha One\nHb 15\nName: Beta Two\nHb 9") == {"alpha one", "beta two"}
    assert patient_names("Patient Name: Ravi Kumar\nName: RAVI KUMAR\nPatient Ms. Ravi") == {"ravi kumar"}


def test_two_patients_in_one_file_are_refused() -> None:
    from app.core.db import SessionLocal
    from app.services.quick import build_quick_report

    from .test_varied_patients import _user

    with SessionLocal() as db, pytest.raises(QuickError, match="more than one person"):
        build_quick_report(
            db,
            _user(db),
            details={},
            file=None,
            text="Name: Alpha One\nHemoglobin 15 g/dL\nName: Beta Two\nHemoglobin 9 g/dL",
            client=None,
        )


def test_long_and_slash_names() -> None:
    assert match_code("25-Hydroxy Cholecalciferol") == "VITD"
    assert match_code("Low Density Lipoprotein Cholesterol Direct") == "LDL"
    assert match_code("SGPT/ALT") == "ALT"
    assert match_code("BUN/Creatinine ratio") == "BUN_CREAT"  # never split into BUN


def test_conflicting_duplicate_keeps_the_abnormal_value() -> None:
    rows = [parse_line("TSH 2.0 µIU/mL 0.27 - 4.20"), parse_line("TSH 13.4 µIU/mL 0.27 - 4.20")]
    out = normalize_rows([r for r in rows if r])
    assert len(out) == 1 and out[0][0].value == 13.4 and "conflicting_values" in out[0][0].warnings


def _rules(results: list[dict[str, Any]]) -> dict[str, Any]:
    from app.services.rules.engine import run_rules
    from app.services.rules.models import ResultInput, RulesInput

    inp = RulesInput.model_validate(
        {
            "patient": {"age": 40, "gender": "female"},
            "results": [ResultInput.model_validate({"is_current": True, **r}).model_dump() for r in results],
        }
    )
    return {r.code: r for r in run_rules(inp).results}


def test_unknown_unit_or_implausible_is_never_critical() -> None:
    from app.services.rules.models import Status

    got = _rules(
        [
            {"code": "FBS", "value": 5.6, "unit": "furlongs"},
            {"code": "WBC", "value": 24500, "unit": None},
            {"code": "PLT", "value": 2.5, "unit": "Lakhs"},
        ]
    )
    assert got["FBS"].status == Status.UNKNOWN
    assert got["WBC"].value == 24.5 and "unit_assumed" in got["WBC"].warnings  # per µL → 10^3/µL
    assert got["PLT"].value == 250 and got["PLT"].status == Status.NORMAL


def test_critical_values_get_priority_followups() -> None:
    from app.services.rules.catalog import load_catalog
    from app.services.rules.followup import CRITICAL_TIMING, suggest_followups

    got = _rules(
        [{"code": "K", "value": 6.8, "unit": "mmol/L"}, {"code": "HB", "value": 6.0, "unit": "g/dL"}]
    )
    fus = suggest_followups(list(got.values()), load_catalog().by_code())
    for code in ("K", "HB"):
        mine = [f for f in fus if code in f.linked]
        assert mine and all(f.priority and f.timing == CRITICAL_TIMING for f in mine), code


def test_allergen_other_names() -> None:
    assert _allergen("Groundnut chutney", ["peanut"])
    assert _allergen("Paneer tikka", ["milk"])
    assert _allergen("Atta roti", ["gluten"])
    assert not _allergen("Moong dal", ["peanut"])


def test_guard_catches_indian_and_hindi_forms() -> None:
    for t in ("मेटफॉर्मिन के बारे में पूछें", "Dolo 650", "Take 60K vitamin D weekly", "5 ml", "Livogen"):
        assert has_medicine(t), t
    assert mentions_product("आयरन की गोली") and mentions_product("D3 drops")
    for t in ("Walk 10k steps", "Eat dal and methi", "Use 2 teaspoons of oil"):
        assert not has_medicine(t), t


def test_deidentify_header_ids_and_addresses() -> None:
    text = (
        "City Diagnostics   Patient Name: Ravi Kumar\nDOB: 14/07/1991\n"
        "Report ID: LAB12345 Aadhaar 1234 5678 9012\nTel 02025678899  +44 20 7946 0958\n"
        "Flat 12, Shanti Nagar, Pune - 411 001\nRef. Dr. Kulkarni\n"
        "Hemoglobin 13.2 g/dL 13 - 17\nPlatelet count 183 thou/mm³ 150 – 410"
    )
    out = deidentify(text, "Ravi Kumar")
    for secret in (
        "Ravi",
        "1991",
        "LAB12345",
        "1234 5678",
        "02025678899",
        "7946",
        "Shanti",
        "411",
        "Kulkarni",
    ):
        assert secret not in out, secret
    assert "Hemoglobin 13.2 g/dL 13 - 17" in out and "150 – 410" in out


def test_results_api_rejects_nan_inf_and_control_chars() -> None:
    for bad in ("Infinity", "NaN"):
        with pytest.raises(ValueError):
            ResultRowIn.model_validate({"rawName": "LDL", "value": bad})
    assert ResultRowIn.model_validate({"rawName": "\x00TSH", "value": 3}).raw_name == "TSH"


def test_typed_lines_unchanged() -> None:
    assert typed_lines("TSH 13.4, LDL 184; Vitamin D 18 ng/mL") == [
        "TSH 13.4",
        "LDL 184",
        "Vitamin D 18 ng/mL",
    ]


def test_patient_friendly_wording_is_not_a_second_person() -> None:
    """'Patient-friendly' text is not a name; '(fictional)' after a name ends it."""
    text = (
        "patient-friendly summaries. It is not medical advice.\n"
        "Patient & sample details\n"
        "Patient name Aarav Sharma (fictional) Patient ID DEMO-APP-024\n"
        "Finding Patient-friendly explanation\n"
    )
    assert patient_names(text) == {"aarav sharma"}
    assert extract_patient_info(text).name == "Aarav Sharma"
    assert patient_names("Name - Ravi Kumar\nName: Ravi Kumar") == {"ravi kumar"}
