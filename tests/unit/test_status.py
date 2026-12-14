import pytest

from app.services.rules.catalog import load_catalog
from app.services.rules.models import Status
from app.services.rules.status import numeric_status, parse_censored, qualitative_status

CAT = load_catalog().by_code()
P = 0.10


def st(code: str, v: float, gender: str = "female", age: int = 40) -> Status:
    a = CAT[code]
    rr = a.range_for(gender, age)
    assert rr is not None
    return numeric_status(a, v, rr.low, rr.high, P)


@pytest.mark.parametrize(
    ("code", "value", "expected"),
    [
        ("TSH", 2.0, Status.NORMAL),
        ("TSH", 13.4, Status.HIGH),
        ("TSH", 0.1, Status.LOW),
        ("TSH", 3.9, Status.BORDERLINE),  # within 10% of width below 4.20
        ("TSH", 120, Status.CRITICAL),
        ("TC", 150, Status.NORMAL),
        ("TC", 190, Status.BORDERLINE),  # one-sided: ≥ 200 − 10% of 200
        ("TC", 302, Status.HIGH),
        ("HDL", 67, Status.NORMAL),  # high HDL is not flagged (low_bad)
        ("HDL", 120, Status.NORMAL),
        ("HDL", 53, Status.BORDERLINE),
        ("HDL", 45, Status.LOW),  # female limit 50
        ("HBA1C", 5.5, Status.NORMAL),
        ("HBA1C", 5.6, Status.BORDERLINE),  # explicit borderlineHigh
        ("HBA1C", 6.1, Status.HIGH),
        ("HBA1C", 3.5, Status.NORMAL),  # high_bad: low values not flagged
        ("TG", 531, Status.HIGH),
        ("TG", 1200, Status.CRITICAL),
        ("EGFR", 95, Status.NORMAL),
        ("EGFR", 75, Status.BORDERLINE),
        ("EGFR", 50, Status.LOW),
        ("EGFR", 10, Status.CRITICAL),
        ("MCHC", 29.9, Status.LOW),
        ("K", 6.5, Status.CRITICAL),
        ("PRL", 12, Status.NORMAL),  # female 4.79–23.3 ng/mL
        ("PRL", 22.5, Status.BORDERLINE),
        ("PRL", 87, Status.HIGH),
        ("PRL", 2.0, Status.NORMAL),  # high_bad: low values not flagged
        ("CRP", 2.0, Status.NORMAL),  # < 5 mg/L
        ("CRP", 4.8, Status.BORDERLINE),
        ("CRP", 24, Status.HIGH),
    ],
)
def test_numeric_status(code: str, value: float, expected: Status) -> None:
    assert st(code, value) == expected


def test_gender_specific_range() -> None:
    assert st("HB", 12.5, "female") == Status.NORMAL
    assert st("HB", 12.5, "male") == Status.LOW


def test_prolactin_gender_specific_range() -> None:
    assert st("PRL", 20, "female") == Status.NORMAL
    assert st("PRL", 20, "male") == Status.HIGH  # male 4.04–15.2 ng/mL


def test_other_gender_uses_widest_range() -> None:
    assert st("HB", 13.5, "other") == Status.NORMAL  # range 12–17 (widest of M/F)
    assert st("HB", 12.5, "other") == Status.BORDERLINE
    assert st("HB", 16.5, "other") != Status.HIGH


def test_no_range_is_unknown() -> None:
    assert numeric_status(CAT["AST_ALT"], 2.0, None, None, P) == Status.UNKNOWN


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Nil", Status.NORMAL),
        ("Absent", Status.NORMAL),
        ("Trace", Status.BORDERLINE),
        ("+", Status.BORDERLINE),
        ("++", Status.HIGH),
        ("Positive", Status.HIGH),
        ("cloudy", Status.UNKNOWN),
        (None, Status.UNKNOWN),
    ],
)
def test_qualitative(text: str | None, expected: Status) -> None:
    assert qualitative_status(text) == expected


def test_censored_values() -> None:
    assert parse_censored("<0.5") == 0.5
    assert parse_censored(">= 100") == 100
    assert parse_censored("Nil") is None
