"""Redesigned report visuals: honest zones, right visual per test type, no patient-facing score."""

from app.i18n import translator
from app.services.report import svg_charts
from app.services.report.visuals import group_visual, interpretation, short_name
from app.services.rules.catalog import load_catalog
from app.services.rules.engine import run_rules
from app.services.rules.models import RulesInput, Status
from app.services.rules.status import numeric_status, zone_bounds

CAT = load_catalog().by_code()


def _zone_at(lo: float | None, hi: float | None, code: str, v: float) -> str:
    """Colour of the zone containing v, according to the zone builder."""
    a = CAT[code]
    bl_lo, bl_hi = zone_bounds(a, lo, hi, 0.10)
    a0, b0 = svg_charts._domain(v, lo, hi)
    for z0, z1, col in svg_charts._zones(
        a0, b0, lo, hi, bl_lo, bl_hi, a.direction != "high_bad", a.direction != "low_bad"
    ):
        if z0 <= v < z1 or (v == z1 == b0):
            return col
    raise AssertionError("value outside every zone")


EXPECT = {
    Status.NORMAL: "success",
    Status.BORDERLINE: "amber",
    Status.HIGH: "alert",
    Status.LOW: "alert",
}


def test_zone_colour_always_matches_status() -> None:
    cases = [
        ("TSH", [0.1, 0.5, 2.0, 3.9, 4.3, 13.4]),
        ("TC", [120, 185, 199, 250, 302]),
        ("HDL", [30, 52, 67, 120]),
        ("HBA1C", [3.5, 5.0, 5.6, 6.5]),
        ("MCHC", [29.9, 31.7, 33, 34.4, 36]),
    ]
    for code, values in cases:
        rr = CAT[code].range_for("female", 50)
        assert rr is not None
        for v in values:
            st = numeric_status(CAT[code], v, rr.low, rr.high, 0.10)
            if st == Status.CRITICAL:
                continue
            assert EXPECT[st] in _zone_at(rr.low, rr.high, code, v), (code, v, st)


def test_zone_scale_marks_exact_value() -> None:
    svg = str(svg_charts.zone_scale(13.4, 0.27, 4.2, "HIGH", "µIU/mL"))
    assert ">13.4<" in svg and 'aria-label="Your value 13.4 µIU/mL' in svg


def test_svg_ids_are_deterministic() -> None:
    assert str(svg_charts.zone_scale(5, 1, 10, "NORMAL")) == str(svg_charts.zone_scale(5, 1, 10, "NORMAL"))


def test_range_ring_counts() -> None:
    svg = str(svg_charts.range_ring(4, 0, 10))
    assert ">4<" in svg and "of 14 in range" in svg


def test_group_visual_per_category(sample_input: RulesInput) -> None:
    rules = run_rules(sample_input)
    groups: dict[str, list] = {}  # type: ignore[type-arg]
    for r in rules.results:
        groups.setdefault(r.group, []).append(r)
    assert "Lipid profile" in str(group_visual("lipid", groups["lipid"], CAT))
    assert "signal from the brain" in str(group_visual("thyroid", groups["thyroid"], CAT))
    assert "minimum healthy level" in str(group_visual("vitamins", groups["vitamins"], CAT))
    assert "Panel results" in str(group_visual("cbc", groups["cbc"], CAT))


def test_interpretation_sentence(sample_input: RulesInput) -> None:
    by = {r.code: r for r in run_rules(sample_input).results}
    t = translator("en")
    s = interpretation(by["TSH"], t)
    assert s.startswith("Your TSH (Ultrasensitive) result is above the healthy range")
    assert "gone up since your last test" in s
    assert "within the healthy range" in interpretation(by["HDL"], t)


def test_short_name() -> None:
    assert short_name("Mean Corpuscular Haemoglobin Concentration (MCHC)") == "MCHC"
    assert short_name("HbA1c (Glycated Haemoglobin)") == "HbA1c"
    assert short_name("TSH") == "TSH"


def test_patient_report_has_no_health_score() -> None:
    """The 0–100 index is not clinically validated, so the patient overview must not show it."""
    from app.web import templates

    src = templates.env.loader.get_source(templates.env, "report/sections/04_overview.html")[0]  # type: ignore[union-attr]
    assert "health_score" not in src
