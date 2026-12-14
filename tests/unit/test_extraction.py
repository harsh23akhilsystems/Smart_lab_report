from pathlib import Path

import pytest

from app.services.extraction.deidentify import deidentify
from app.services.extraction.normalize import match_code
from app.services.extraction.parser import find_sample_date, parse_line
from app.services.extraction.pipeline import ExtractionError, extract, sniff_kind

REPORTS = Path(__file__).parents[1] / "fixtures" / "reports"


@pytest.mark.parametrize(
    ("line", "name", "value", "unit", "lo", "hi"),
    [
        ("Cholesterol Total 302 mg/dL <200", "Cholesterol Total", 302, "mg/dL", None, 200),
        ("Triglycerides H 531 mg/dL < 150", "Triglycerides", 531, "mg/dL", None, 150),
        ("HDL Cholesterol 67 mg/dL >50", "HDL Cholesterol", 67, "mg/dL", 50, None),
        (
            "TSH Ultrasensitive 13.4 H µIU/mL 0.27 - 4.20",
            "TSH Ultrasensitive",
            13.4,
            "µIU/mL",
            0.27,
            4.2,
        ),
        (
            "Vitamin D Total (25-OH) 50.7 nmol/L 75 - 250",
            "Vitamin D Total (25-OH)",
            50.7,
            "nmol/L",
            75,
            250,
        ),
        (
            "Platelet Count 2,50,000 /cumm 150000 - 410000",
            "Platelet Count",
            250000,
            "/cumm",
            150000,
            410000,
        ),
        ("Vitamin B12 408 pg/mL 197 – 771", "Vitamin B12", 408, "pg/mL", 197, 771),
        ("eGFR 78 mL/min/1.73m2 >60", "eGFR", 78, "mL/min/1.73m2", 60, None),
    ],
)
def test_parse_line(
    line: str, name: str, value: float, unit: str, lo: float | None, hi: float | None
) -> None:
    r = parse_line(line)
    assert r is not None
    assert (r.raw_name, r.value, r.unit, r.ref_low, r.ref_high) == (name, value, unit, lo, hi)


def test_parse_qualitative_and_censored() -> None:
    q = parse_line("Urine Protein Nil Nil")
    assert q is not None and q.value_text == "Nil" and q.value is None
    c = parse_line("hs-CRP <0.5 mg/L <3")
    assert c is not None and c.value == 0.5 and c.value_text == "<0.5" and "censored_value" in c.warnings


@pytest.mark.parametrize(
    "line", ["Age : 70 Years", "Patient Name: Sample Person", "Page 1 of 2", "Mobile 9876543210"]
)
def test_noise_lines_skipped(line: str) -> None:
    assert parse_line(line) is None


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("SGOT", "AST"),
        ("S.G.P.T.", None),
        ("Haemoglobin (Hb)", "HB"),
        ("Cholesterol Total", "TC"),
        ("Total Cholesterol", "TC"),
        ("Free T4, Serum", "FT4"),
        ("HbAic", "HBA1C"),
        ("Glucose", None),
        ("Prolactin", "PRL"),
        ("Serum Prolactin", "PRL"),
        ("C-Reactive Protein (CRP)", "CRP"),  # standard CRP, not the heart-risk hs-CRP
        ("CRP, Serum", "CRP"),
        ("hs-CRP", "HSCRP"),
        ("High Sensitivity CRP", "HSCRP"),
    ],
)
def test_match_code(raw: str, code: str | None) -> None:
    assert match_code(raw) == code


def test_sample_date() -> None:
    assert str(find_sample_date("Sample Collected On: 20/11/2026 09:15")) == "2026-11-20"
    assert str(find_sample_date("Collection Date : 05-Mar-2026")) == "2026-03-05"


def test_extract_text_pdf_fixture() -> None:
    res = extract((REPORTS / "sample-lab.pdf").read_bytes())
    codes = {r.code for r in res.rows}
    assert res.method == "pdf_text"
    assert str(res.sample_date) == "2026-11-20"
    assert {
        "TC",
        "TG",
        "HDL",
        "LDL",
        "VLDL",
        "NONHDL",
        "AST_ALT",
        "TSH",
        "FT4",
        "VITD",
        "MCHC",
        "HBA1C",
        "CREAT",
        "B12",
    } <= codes
    tsh = next(r for r in res.rows if r.code == "TSH")
    assert (tsh.row.value, tsh.row.ref_low, tsh.row.ref_high) == (13.4, 0.27, 4.2)
    # header lines with PII never become rows
    assert not any("Patient" in r.row.raw_name or "Mobile" in r.row.raw_name for r in res.rows)


def test_extract_rejects_unknown_type() -> None:
    assert sniff_kind(b"GIF89a....") is None
    with pytest.raises(ExtractionError):
        extract(b"not a pdf")


def test_deidentify_removes_pii() -> None:
    text = (
        "Patient Name: Sunita Verma\nAge/Sex: 70 Y / F\nMobile: +91 98765 43210\n"
        "Email: sunita@example.com\nLab ID: LAB1234567\nAddress: 12 MG Road 110001\n"
        "Ref. By: Dr. Gupta\nTSH 13.4 µIU/mL 0.27-4.20\nNote for Sunita: fasting sample"
    )
    out = deidentify(text, "Sunita Verma")
    for pii in ("Sunita", "Verma", "98765", "sunita@example.com", "LAB1234567", "110001", "Gupta"):
        assert pii not in out, pii
    assert "TSH 13.4" in out


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Patient Name: Sample Patient A Age/Sex: 70 Y / F Mobile: 9000000000",
            ("Sample Patient A", 70, "female"),
        ),
        ("Name : Mr. RAVI KUMAR SHARMA   Age : 45 Years   Sex : Male", ("Ravi Kumar Sharma", 45, "male")),
        (
            "Patient: Mrs. Sunita Verma | Age/Gender: 62 Yrs/Female | UHID 1234",
            ("Sunita Verma", 62, "female"),
        ),
        ("Name: Anil\nAge: 38 Y\nGender: M", ("Anil", 38, "male")),
        ("TSH 13.4\nLDL 184", (None, None, None)),
    ],
)
def test_patient_info_from_header(text: str, expected: tuple) -> None:  # type: ignore[type-arg]
    from app.services.extraction.patient_info import extract_patient_info

    i = extract_patient_info(text)
    assert (i.name, i.age, i.gender) == expected


@pytest.mark.parametrize(
    "line",
    [
        "Platelet Count 2,45,000 /cumm 150000 - 410000",
        "Platelets 245000 /cumm",
        "Platelet count 245000 cells/µL",
        "Platelets 1.5 lakh /cumm 150000-410000",
    ],
)
def test_deidentify_keeps_six_digit_lab_counts(line: str) -> None:
    """Regression: 6-digit platelet counts and ranges were masked as postcodes, so the AI reader's correct
    values were then dropped as "not in the report"."""
    assert deidentify(line, None) == line


@pytest.mark.parametrize(
    ("line", "pin"),
    [
        ("Pin: 560034", "560034"),
        ("TSH 13.4 mg 560034", "560034"),  # a lab line, but not a count or a range
        ("Flat 12, Shanti Nagar, Pune 411001 Hb 12 g/dL", "411001"),  # an address with a lab value
        ("Address: 12 MG Road 110001", "110001"),
    ],
)
def test_deidentify_still_masks_postcodes(line: str, pin: str) -> None:
    assert pin not in deidentify(line, None)
