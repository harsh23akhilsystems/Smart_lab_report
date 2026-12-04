"""Curated real-food photos for the diet cards (report/diet_photos.py)."""

from pathlib import Path

import pytest
from PIL import Image

from app.services.report import diet_photos as dp


@pytest.mark.parametrize(
    ("category", "title", "foods", "theme"),
    [
        ("include", "Add soluble-fibre foods", ["Oats", "Barley", "Beans"], "fibre"),
        ("include", "Include vitamin D foods", ["Fortified milk", "Mushrooms"], "calcium_vitd"),
        ("produce", "Fill half your plate vegetables", ["Gourds", "Carrots"], "vegetables"),
        ("fats", "Choose healthier cooking fats", ["Mustard oil", "Nuts"], "healthy_fats"),
        ("protein", "Add a protein at each meal", ["Dal", "Chana"], "protein"),
        ("swap", "Swap refined grains", ["Oats", "Millets"], "whole_grains"),
        ("limit", "Limit sugary foods and drinks", ["Sweets", "Jalebi"], "limit_sugar"),
        ("limit", "Limit fried and packaged snacks", ["Bhujia", "Chips"], "limit_fried"),
        ("limit", "Cut down on salt", ["Pickle", "Papad"], "limit_salt"),
        ("hydration", "Drink water through the day", [], "hydration"),
    ],
)
def test_theme_for(category: str, title: str, foods: list[str], theme: str) -> None:
    assert dp.theme_for(category, title, foods) == theme


def test_limit_cards_never_get_a_food_to_eat_photo() -> None:
    assert dp.theme_for("limit", "Limit refined flour", ["Maida"]) is None
    assert dp.theme_for("include", "Eat less sugar", []) not in ("limit_sugar", "limit_fried", "limit_salt")


def test_no_photo_file_means_drawing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dp, "PHOTO_DIR", tmp_path)
    assert dp.photo("fibre", embed=False) is None


def test_photo_web_url_print_data_uri_and_vegan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dp, "PHOTO_DIR", tmp_path)
    dp._data_uri.cache_clear()
    for key in ("fibre", "protein"):
        Image.new("RGB", (8, 8), (200, 180, 140)).save(tmp_path / f"{key}.webp", "WEBP")
    web = dp.photo("fibre", embed=False)
    assert web is not None and web["src"] == "/static/img/diet/fibre.webp" and "Oats" in str(web["alt"])
    pdf = dp.photo("fibre", embed=True)
    assert pdf is not None and str(pdf["src"]).startswith("data:image/webp;base64,")
    # protein photo shows paneer: vegan patients need a _vegan variant, else no photo
    assert dp.photo("protein", embed=False, diet="veg") is not None
    assert dp.photo("protein", embed=False, diet="vegan") is None
    Image.new("RGB", (8, 8)).save(tmp_path / "protein_vegan.webp", "WEBP")
    vegan = dp.photo("protein", embed=False, diet="vegan")
    assert vegan is not None and "paneer" not in str(vegan["alt"]).lower()
    dp._data_uri.cache_clear()


def test_build_script_square_webp(tmp_path: Path) -> None:
    from scripts.build_diet_photos import build_one

    src = tmp_path / "x.jpg"
    Image.new("RGB", (1200, 800), (240, 230, 210)).save(src)
    build_one(src, tmp_path / "x.webp")
    with Image.open(tmp_path / "x.webp") as im:
        assert im.format == "WEBP" and im.size == (dp.SIZE, dp.SIZE)
