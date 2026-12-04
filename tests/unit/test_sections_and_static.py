from pathlib import Path

from app.services.ai.guard import scan_paths
from app.services.report.sections import SECTIONS

TEMPLATES = Path(__file__).parents[2] / "app" / "templates"
EXPECTED = [
    "cover",
    "contents",
    "how_to_read",
    "overview",
    "body_map",
    "oor_summary",
    "oor_details",
    "detailed_results",
    "weight",
    "diet",
    "nutrients",
    "eat_avoid",
    "lifestyle",
    "followups",
    "references",
    "disclaimer",
    "back_cover",
]


def test_sections_in_fixed_order() -> None:
    assert [s.key for s in SECTIONS] == EXPECTED  # "prescription" removed at the owner's request
    assert [s.number for s in SECTIONS] == [*range(1, 14), *range(15, 19)]  # template file numbers


def test_weight_section_only_with_height_and_weight() -> None:
    from app.services.report.sections import sections_for

    with_w = sections_for(has_height_weight=True)
    without = sections_for(has_height_weight=False)
    assert "weight" in [s.key for s in with_w] and "weight" not in [s.key for s in without]
    for shown in (with_w, without):  # numbers run 1, 2, 3 … with no gap; templates keep their file
        assert [s.number for s in shown] == list(range(1, len(shown) + 1))
        assert all((TEMPLATES / s.template).is_file() for s in shown)
    assert next(s for s in without if s.key == "diet").number == 9


def test_every_section_has_a_template() -> None:
    for s in SECTIONS:
        assert (TEMPLATES / s.template).is_file(), s.template


def test_static_patient_text_has_no_medicines() -> None:
    root = Path(__file__).parents[2]
    hits = scan_paths(
        [
            str(root / "content" / "fallbacks"),
            str(root / "app" / "i18n"),
            str(root / "app" / "data" / "analytes.json"),
        ]
    )
    assert hits == [], hits


def test_hindi_has_pending_prescription_text() -> None:
    import json

    hi = json.loads((Path(__file__).parents[2] / "app" / "i18n" / "hi.json").read_text())
    en = json.loads((Path(__file__).parents[2] / "app" / "i18n" / "en.json").read_text())
    assert en["rx.pending"] == (
        "Your doctor will add medicine advice here after reviewing your report. "
        "Please do not start, stop or change any medicine on your own."
    )
    assert hi["rx.pending"]
