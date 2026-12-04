"""Most-serious-first ordering (rules/severity.py) and its use in the report context."""

from app.services.rules.models import EvaluatedResult, Status, Trend
from app.services.rules.severity import deviation, group_key, sort_results


def _r(
    code: str, value: float, lo: float | None, hi: float | None, status: Status, group: str = "lipid"
) -> EvaluatedResult:
    return EvaluatedResult(
        code=code,
        display_name=code,
        group=group,
        body_region="heart",
        value=value,
        value_text=None,
        unit="",
        original_value=value,
        original_unit=None,
        ref_low=lo,
        ref_high=hi,
        range_source="catalog",
        status=status,
        sample_date=None,
        trend=Trend(direction="none", meaning="none", previous=[], history=[]),
        warnings=[],
    )


def test_deviation_ratio() -> None:
    assert deviation(_r("TG", 531, None, 150, Status.HIGH)) == 531 / 150
    assert deviation(_r("VITD", 15, 30, 100, Status.LOW)) == 2.0
    assert deviation(_r("HDL", 67, 50, None, Status.NORMAL)) == 1.0


def test_sort_status_then_distance_then_original_order() -> None:
    rows = [
        _r("TC", 302, None, 200, Status.HIGH),  # 1.5x
        _r("MCHC", 29.9, 31.5, 34.5, Status.LOW),  # 1.05x
        _r("TG", 531, None, 150, Status.HIGH),  # 3.5x
        _r("K", 6.8, 3.5, 5.1, Status.CRITICAL),
        _r("A", 5.0, 1, 4, Status.BORDERLINE),
        _r("X", 2.0, 1, 4, Status.NORMAL),
        _r("Y", 3.0, 1, 4, Status.NORMAL),
    ]
    assert [r.code for r in sort_results(rows)] == ["K", "TG", "TC", "MCHC", "A", "X", "Y"]


def test_group_key_worst_first() -> None:
    lipids = [_r("TG", 531, None, 150, Status.HIGH), _r("TC", 302, None, 200, Status.HIGH)]
    cbc = [_r("MCHC", 29.9, 31.5, 34.5, Status.LOW, "cbc"), _r("HB", 14, 13, 17, Status.NORMAL, "cbc")]
    kidney = [_r("CR", 1.0, 0.7, 1.3, Status.NORMAL, "kidney")]
    groups = sorted([kidney, cbc, lipids], key=group_key)
    assert [g[0].group for g in groups] == ["lipid", "cbc", "kidney"]
