"""Body map (medical illustration), test categories, 3-value comparison and the adaptive table of contents."""

from datetime import date

import pytest

from app.i18n import translator
from app.services.bodymap import anatomy, illustrated
from app.services.bodymap.categories import CATEGORIES, CATEGORY_BY_CODE, category_states
from app.services.bodymap.illustrated import render_body_map
from app.services.bodymap.stage import STATE_COLOR
from app.services.pdf.export import _MARKER
from app.services.report import svg_charts
from app.services.report.context import _build_toc
from app.services.rules.catalog import load_catalog
from app.services.rules.engine import run_rules
from app.services.rules.models import RulesInput


def test_every_catalog_test_belongs_to_exactly_one_category() -> None:
    codes = [c for cat in CATEGORIES for c in cat.codes]
    assert len(codes) == len(set(codes)), "a test is in two categories"
    # Tests in the "other" group (e.g. prolactin) are listed under "Other Tests", not on the body map.
    on_body = {a.code for a in load_catalog().analytes if a.group != "other"}
    assert on_body == set(codes)
    assert all(cat.organ in anatomy.ORGANS for cat in CATEGORIES)  # every category links to real anatomy
    required = {
        "thyroid",
        "liver",
        "kidney",
        "urine",
        "b12",
        "vitd",
        "glucose",
        "hba1c",
        "lipid",
        "cbc",
        "hscrp",
    }
    assert required <= {c.key for c in CATEGORIES}


def test_categories_follow_real_results(sample_input: RulesInput) -> None:
    rules = run_rules(sample_input)
    states = {s.key: s for s in category_states(rules.results)}
    expected_red = {CATEGORY_BY_CODE[c] for c in rules.out_of_range}
    red = {k for k, s in states.items() if s.state in ("abnormal", "critical")}
    assert red == expected_red == {"lipid", "liver", "thyroid", "vitd", "cbc"}
    assert states["hba1c"].state == "normal" and states["kidney"].state == "normal"
    assert states["urine"].state == "not_tested" and states["hscrp"].state == "not_tested"
    assert states["thyroid"].abnormal == 2 and states["thyroid"].tested == 2


@pytest.mark.parametrize("gender", ["male", "female", "other"])
def test_body_map_svg(sample_input: RulesInput, gender: str) -> None:
    states = category_states(run_rules(sample_input).results)
    svg = str(render_body_map(states, gender, interactive=True))
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")
    assert 'class="bm-illustration"' in svg and "BodyParts3D" in svg  # the illustration, credited (CC BY 4.0)
    assert svg.count('data-cat="') == len(CATEGORIES)  # every category is clickable
    assert svg.count('data-hl="') == len(CATEGORIES) and svg.count('data-link="') == len(CATEGORIES)
    assert 'data-hl="thyroid"' in svg and "Not in report" in svg and "2 of 2 outside range" in svg
    for s in states:  # status colour + text label, never colour alone
        assert STATE_COLOR[s.state] in svg
    assert "<script" not in svg.lower() and "onload" not in svg.lower()
    assert "hb-float" not in svg and "bm-twinkle" not in svg  # no hologram figure or backdrop
    static = str(render_body_map(states, gender, interactive=False))
    assert 'data-cat="' not in static and 'role="button"' not in static
    assert svg == str(render_body_map(states, gender, interactive=True))  # deterministic


def test_real_anatomy_assets_and_anchors() -> None:
    assert anatomy.available() and anatomy.illustration_path().exists()
    for organ in anatomy.ORGANS:  # every category organ has an anchor inside the frame
        x, y = anatomy.anchors()[organ]
        assert 0 <= x <= 400 and 0 <= y <= 700, organ


def test_untested_organs_stay_neutral() -> None:
    # visual honesty: nothing is drawn in a status colour unless that body system was tested
    assert "url(#bmi-abnormal)" not in illustrated.illustration("male", {}, STATE_COLOR)
    assert "url(#bmi-abnormal)" in illustrated.illustration("male", {"liver": "abnormal"}, STATE_COLOR)


def test_compare_shows_at_most_three_latest_values() -> None:
    pts = [
        (date(2025, 1, 1), 5.0),
        (date(2025, 6, 1), 8.1),
        (date(2025, 11, 1), 10.8),
        (date(2026, 5, 1), 13.4),
    ]
    svg = str(svg_charts.compare_bars(pts, 0.27, 4.2, "uIU/mL"))
    assert "Last 3 results: 8.1, 10.8, 13.4" in svg and ">5<" not in svg
    assert str(svg_charts.compare_bars(pts[:1], 0.27, 4.2)) == ""  # nothing to compare


def test_toc_adapts_to_report(sample_input: RulesInput) -> None:
    rules = run_rules(sample_input)
    t = translator("en")
    toc = _build_toc(
        t,
        rules,
        [("lipid", [r for r in rules.results if r.group == "lipid"])],
        [],
        {"overview": 4, "g:lipid": 12},
    )
    by = {e["key"]: e for e in toc}
    assert [e["key"] for e in toc][:2] == ["how_to_read", "overview"]  # contents itself is section 2
    assert by["overview"]["note"] == "4 of 14 values in range" and by["overview"]["page"] == 4
    assert "prescription" not in by  # section removed from the report
    assert by["detailed_results"]["children"][0]["page"] == 12
    assert by["oor_summary"]["note"] == "10 values to review"


def test_print_markers_parse() -> None:
    keys = [m.groups() for m in _MARKER.finditer("x[[S04]]y[[B:AST_ALT]]z[[G:cardiac_risk]]")]
    assert keys == [("04", None, None), (None, "AST_ALT", None), (None, None, "cardiac_risk")]
