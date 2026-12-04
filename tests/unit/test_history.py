"""Previous results printed in the same document → previous LabResults (trend data)."""

from datetime import date

from app.services.extraction.history import read_document
from app.services.extraction.parser import find_previous_date, find_sample_date, parse_lines
from app.services.extraction.patient_info import extract_patient_info

COMPARE = """Lab Report Summary
Patient Ms. Test Person
Age / Gender 52 years / Female
Test date 10 Oct 2026
Previous test 05 Apr 2026
Test Now (Oct Before (Apr Normal Status Trend
2026) 2026) range
TSH 9.1 µIU/mL 6.2 0.27 – 4.20 High Up
Test Now Before Normal range Status
Total cholesterol 240 mg/dL 210 below 200 High
Neutrophils 60.0 % (4.10) 55.0 % 40 – 80 % Normal
eGFR 90 mL/min/1.73m² 95 above 59 Normal
Hemoglobin 12.1 g/dL 12.4 12.0 – 15.0 Normal
"""


def _lines(text: str) -> list[str]:
    return text.splitlines()


def test_name_without_colon_and_title() -> None:
    info = extract_patient_info(COMPARE)
    assert (info.name, info.age, info.gender) == ("Test Person", 52, "female")


def test_name_label_words_are_not_names() -> None:
    assert extract_patient_info("Patient details\nAge: 40 years").name is None


def test_test_date_and_previous_date() -> None:
    assert find_sample_date(COMPARE) == date(2026, 10, 10)
    assert find_previous_date(COMPARE) == date(2026, 4, 5)
    assert find_sample_date("Previous test date: 01/02/2026\nCollected on 03/04/2026") == date(2026, 4, 3)


def test_previous_column_values() -> None:
    rows = [r for _, r in parse_lines([(ln, None) for ln in _lines(COMPARE)]) if r]
    got = {r.raw_name: (r.value, r.unit, r.prev_value) for r in rows}
    assert got["TSH"] == (9.1, "µIU/mL", 6.2)
    assert got["Total cholesterol"] == (240.0, "mg/dL", 210.0)
    assert got["Neutrophils"] == (60.0, "%", 55.0)  # bracketed absolute count skipped
    assert got["eGFR"][2] == 95.0


def test_no_previous_without_previous_column() -> None:
    text = "Test Result Unit Range\nTSH 9.1 µIU/mL 6.2 - 8.0"
    rows = [r for _, r in parse_lines([(ln, None) for ln in _lines(text)]) if r]
    assert rows[0].prev_value is None


def test_read_document_compare_table() -> None:
    doc = read_document(_lines(COMPARE))
    assert doc.sample_date == date(2026, 10, 10)
    assert doc.current["TSH"][0].value == 9.1
    prev = {p.code: (p.value, p.sample_date) for p in doc.previous}
    assert prev["TSH"] == (6.2, date(2026, 4, 5))
    assert prev["HB"] == (12.4, date(2026, 4, 5))


def test_read_document_merged_reports_newest_is_current() -> None:
    text = (
        "Sample collected on 01/03/2026\nTSH 4.0 µIU/mL 0.27 - 4.20\nHemoglobin 13.0 g/dL 12 - 15\n"
        "Sample collected on 01/09/2026\nTSH 7.5 µIU/mL 0.27 - 4.20\n"
    )
    doc = read_document(_lines(text))
    assert doc.sample_date == date(2026, 9, 1)
    assert doc.current["TSH"] == (doc.current["TSH"][0], date(2026, 9, 1))
    assert doc.current["TSH"][0].value == 7.5
    assert [(p.code, p.value, p.sample_date) for p in doc.previous] == [("TSH", 4.0, date(2026, 3, 1))]
    # only in the older report → still shown, with its own date
    assert doc.current["HB"][1] == date(2026, 3, 1)
