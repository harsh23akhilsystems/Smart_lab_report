"""Body map styles (web report switch): every style shows the same categories, links and colours."""

import pytest

from app.services.bodymap import anatomy, illustrated, mesh3d
from app.services.bodymap import styles as body_styles
from app.services.bodymap.categories import CATEGORIES, category_states
from app.services.bodymap.hologram import STATE_COLOR, organ_states, render_hologram
from app.services.rules.engine import run_rules
from app.services.rules.models import RulesInput

# 1×1 transparent PNG: the shared parts are tested without running VTK for every style.
_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


@pytest.fixture
def states(sample_input: RulesInput) -> list:  # type: ignore[type-arg]
    return category_states(run_rules(sample_input).results)


def test_style_keys() -> None:
    assert [s.key for s in body_styles.STYLES][0] == body_styles.DEFAULT == "hologram"
    assert {"hologram", "illustration", "linedrawing"} == body_styles.KEYS


def test_hologram_style_is_the_approved_map(states: list) -> None:  # type: ignore[type-arg]
    assert body_styles.render("hologram", states, "female") == render_hologram(states, "female", True)


@pytest.mark.parametrize("style", ["illustration", "linedrawing"])
@pytest.mark.parametrize("gender", ["male", "female"])
def test_every_style_keeps_categories_and_colours(
    style: str,
    gender: str,
    states: list,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[type-arg]
) -> None:
    monkeypatch.setattr(mesh3d, "render_png", lambda *a: _PNG)
    svg = str(body_styles.render(style, states, gender))
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")
    assert svg.count('data-cat="') == len(CATEGORIES)  # every category clickable
    assert svg.count('data-hl="') == len(CATEGORIES) and svg.count('data-link="') == len(CATEGORIES)
    for s in states:  # status colour + text label, never colour alone
        assert STATE_COLOR[s.state] in svg
    assert "<script" not in svg.lower() and "onload" not in svg.lower()
    static = str(body_styles.render(style, states, gender, interactive=False))
    assert 'data-cat="' not in static


def test_real_anatomy_assets_and_anchors() -> None:
    assert anatomy.available()
    for organ in anatomy.ORGANS:  # every category organ is a real mesh inside the frame
        pts, faces = anatomy.mesh(organ)
        assert len(pts) and len(faces) and faces.max() < len(pts)
        x, y = anatomy.anchors()[organ]
        assert 0 <= x <= 400 and 0 <= y <= 700, organ


def test_untested_organs_stay_neutral() -> None:
    # visual honesty: nothing is drawn in a status colour unless that body system was tested
    assert "url(#bmi-abnormal)" not in illustrated.illustration("male", {}, STATE_COLOR)
    assert "url(#bmi-abnormal)" in illustrated.illustration("male", {"liver": "abnormal"}, STATE_COLOR)
    assert mesh3d.organ_colour("liver", {}, STATE_COLOR) == (mesh3d.NEUTRAL, False)


def test_credits_are_drawn(states: list, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[type-arg]
    monkeypatch.setattr(mesh3d, "render_png", lambda *a: _PNG)
    for style in ("illustration", "linedrawing"):
        assert "BodyParts3D" in str(body_styles.render(style, states, "male"))  # CC BY 4.0


def test_unknown_style() -> None:
    with pytest.raises(ValueError):
        body_styles.render("nope", [], "male")


def test_line_drawing_renders_a_png(states: list) -> None:  # type: ignore[type-arg]
    png = mesh3d.render_png("linedrawing", "male", organ_states(states), STATE_COLOR)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = (int.from_bytes(png[i : i + 4], "big") for i in (16, 20))
    assert (w, h) == (mesh3d.FRAME_W * mesh3d.SCALE, mesh3d.FRAME_H * mesh3d.SCALE)
