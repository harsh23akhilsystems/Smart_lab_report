"""Curated real-food photographs for the Diet Recommendations cards (section 10).

One reusable photo per recommendation theme: a single overhead shot with several real ingredients.
Photos are static files (`app/static/img/diet/<key>.webp`, 480×480, built by
`scripts/build_diet_photos.py` from licensed originals listed in `assets/diet-photos/CREDITS.md`).
Nothing is generated when a report opens.

The theme is chosen deterministically from the card's category plus its title and food chips; the AI
never picks a photo. A card whose theme has no photo file (or no matching theme at all) keeps the
inline food platter drawing, so a report always renders.

Web: `<img src="/static/...">`, lazy-loaded. Print/PDF: the PDF is rendered from HTML with no server
(`pdf/export.py`), so the same photo is embedded as a data: URI (allowed by the CSP `img-src data:`).
"""

import base64
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.config import BASE_DIR

PHOTO_DIR = BASE_DIR / "app" / "static" / "img" / "diet"
URL_PREFIX = "/static/img/diet/"
SIZE = 480  # px, square; shown as a circle


@dataclass(frozen=True)
class Theme:
    key: str
    shows: str  # what the photograph contains (alt text; also the brief for choosing the photo)
    keywords: str  # regex on the card title + food chips (word starts)
    dairy: bool = False  # photo shows milk products → vegan patients get `<key>_vegan.webp` or none


# Order matters: the first theme whose keywords match wins (most specific first).
THEMES: tuple[Theme, ...] = (
    Theme("hydration", "Glasses of water with lemon, mint and cucumber", r"water|hydrat|fluid|nimbu pani"),
    Theme("limit_salt", "Salt, pickles, papad and salty packaged snacks", r"salt|sodium|pickle|achar|papad"),
    Theme(
        "limit_fried",
        "Samosas, pakoras, chips and other fried snacks",
        r"fried|deep.?fr|samosa|pakor|bhujia|chips|namkeen|fries|bakery|packaged snack",
    ),
    Theme(
        "limit_sugar",
        "Indian sweets, sugar cubes, biscuits and sweet drinks",
        r"sugar|sweet|mithai|jalebi|dessert|soft drink|cola|biscuit|cake|chocolate",
    ),
    Theme(
        "iron",
        "Lentils, chickpeas, sesame seeds, jaggery and leafy greens",
        r"iron|haemoglobin|hemoglobin|anaemi|anemi",
    ),
    Theme(
        "calcium_vitd",
        "Milk, curd, paneer, mushrooms and sesame seeds",
        r"vitamin d|calcium|bone|dairy|milk|curd|dahi|paneer|mushroom",
        dairy=True,
    ),
    Theme("b12", "Curd, milk, paneer and fortified cereal", r"b12|b 12|cobalamin", dairy=True),
    Theme(
        "healthy_fats",
        "Almonds, walnuts, flax seeds, mustard oil and avocado",
        r"fats?\b|oils?\b|omega|nuts?\b|almond|walnut|flax|seeds?\b",
    ),
    Theme(
        "protein",
        "Paneer, tofu, chickpeas, lentils and beans",
        r"protein|paneer|tofu|chana|chickpea|rajma|soy|sprout|lentil|dal\b",
        dairy=True,
    ),
    Theme(
        "fibre",
        "Oats, barley, beans, isabgol, nuts and seeds",
        r"fib(re|er)|oat|barley|isabgol|psyllium|bran|soluble",
    ),
    Theme(
        "whole_grains",
        "Whole wheat, oats, brown rice, millets and quinoa",
        r"grain|millet|bajra|jowar|ragi|brown rice|quinoa|whole.?wheat|refined|maida|white bread",
    ),
    Theme("fruits", "Apple, guava, orange, papaya and berries", r"fruit|apple|guava|orange|papaya|berr|amla"),
    Theme(
        "vegetables",
        "Carrots, broccoli, peas, spinach, gourds and other vegetables",
        r"vegetable|veg\b|sabzi|greens|spinach|palak|gourd|lauki|carrot|broccoli|salad|plate",
    ),
)
_BY_KEY = {t.key: t for t in THEMES}
_RX = tuple((re.compile(rf"\b(?:{t.keywords})", re.I), t) for t in THEMES)

# Themes allowed per card category. "limit" cards only ever show foods to limit, and food-to-eat
# cards never show foods to limit, so a photo cannot contradict its card.
_LIMIT = ("limit_salt", "limit_fried", "limit_sugar")
_ALLOWED: dict[str, tuple[str, ...]] = {
    "limit": _LIMIT,
    "hydration": ("hydration",),
    "produce": ("fruits", "vegetables", "fibre", "iron"),
    "protein": ("protein", "calcium_vitd", "b12", "iron"),
    "fats": ("healthy_fats",),
    "swap": ("whole_grains", "fibre", "healthy_fats", "fruits", "vegetables", "protein"),
    "include": tuple(t.key for t in THEMES if t.key not in _LIMIT),
}
# Category default when no keyword matches.
_DEFAULT = {"produce": "vegetables", "protein": "protein", "fats": "healthy_fats", "hydration": "hydration"}


def theme_for(category: str, title: str, foods: list[str]) -> str | None:
    """The photo theme for a card, or None (then the inline drawing is shown)."""
    allowed = _ALLOWED.get(category, ())
    for text in (title, " ".join(foods)):  # swapFrom is never read: the photo shows what to eat
        for rx, t in _RX:
            if t.key in allowed and rx.search(text):
                return t.key
    return _DEFAULT.get(category)


def _file(key: str) -> Path:
    return PHOTO_DIR / f"{key}.webp"


@lru_cache(maxsize=32)
def _data_uri(key: str) -> str:
    raw = _file(key).read_bytes()
    return "data:image/webp;base64," + base64.b64encode(raw).decode("ascii")


def photo(key: str | None, *, embed: bool, diet: str = "veg") -> dict[str, str | int] | None:
    """{src, alt, size} for an <img>, or None if there is no photo file for this theme.

    Photos are vegetarian (no meat, fish or egg) so they suit every non-vegan preference. A theme
    that shows dairy uses its `_vegan` variant for vegan patients, or no photo if there is none.
    """
    if key is None or key not in _BY_KEY:
        return None
    theme = _BY_KEY[key]
    alt = theme.shows
    if diet == "vegan" and theme.dairy:
        key = f"{key}_vegan"
        alt = "Plant foods: " + ", ".join(
            w for w in theme.shows.replace(" and ", ", ").split(", ") if not _DAIRY.search(w)
        )
    if not _file(key).is_file():
        return None
    src = _data_uri(key) if embed else f"{URL_PREFIX}{key}.webp"
    return {"src": src, "alt": alt, "size": SIZE}


_DAIRY = re.compile(r"milk|curd|paneer|cheese|ghee|butter|yog", re.I)
