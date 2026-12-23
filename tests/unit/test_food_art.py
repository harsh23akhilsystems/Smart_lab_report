"""Food illustrations for section 10: every schema image key has art; fallbacks never fail."""

from typing import get_args

from app.services.ai.advice.schemas import FoodImage
from app.services.report.food_art import _ART, food_svg, pick


def test_every_image_key_has_art() -> None:
    assert set(get_args(FoodImage)) <= set(_ART)


def test_pick_uses_key_then_keywords_then_plate() -> None:
    assert pick("dal", "anything") == "dal"
    assert pick("plate", "Moong dal chilla") == "dal"  # generic plate → keyword
    assert pick(None, "Roasted chana") == "legumes"
    assert pick("no_such_key", "Glass of water") == "water"
    assert pick(None, "Something unknown") == "plate"


def test_food_svg_is_inline_and_safe() -> None:
    svg = food_svg("unknown-key", label='<b>"x"</b>')
    assert svg.startswith("<svg") and "<b>" not in svg and "http" not in svg  # no network, escaped


def test_doctor_card_lines_parse() -> None:
    from app.services.ai.advice.doctor_edit import diet_cards_from_form

    text = (
        "swap :: Swap white rice for millets :: Slower sugar rise :: Ragi, Jowar :: White rice\n"
        "weird :: Eat dal daily :: Protein and fibre :: Dal\n"
        "bad line without parts\n"
    )
    cards = diet_cards_from_form(text, {}, {})
    assert [c["category"] for c in cards] == ["swap", "include"]  # unknown category → include
    assert cards[0]["swapFrom"] == "White rice" and cards[0]["foods"] == ["Ragi", "Jowar"]
    assert cards[1]["swapFrom"] == "" and cards[1]["image"] == "plate"


def test_platter_shows_several_foods_from_the_card() -> None:
    from app.services.report.food_art import pick_all, platter_keys, platter_svg

    keys = platter_keys(None, ["Oats", "Barley", "Beans"], "Add soluble-fibre foods", category="include")
    assert keys[:2] == ["oats", "millet"] and "legumes" in keys
    svg = str(platter_svg(keys))
    assert svg.count("<svg") == len(keys) + 1  # one picture per food on one round platter
    # limit/swap cards never get filler foods the card does not name
    assert platter_keys(None, ["Sweets"], "Limit sweets", category="limit") == ["sweets"]
    # names only: the advice note is not passed, so "butter" is not drawn
    assert "oil" not in pick_all(None, "Vegetable oats")
    assert len(platter_keys(None, list("abcdefg"), "dal rice roti egg fish chicken", category="x")) <= 5
