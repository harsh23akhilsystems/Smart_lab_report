"""Curated real photographs for the Lifestyle Recommendations cards (section 13).

One reusable photo per lifestyle category (`LifestyleCategory`): `app/static/img/lifestyle/<cat>.webp`,
480×480, built by `scripts/build_diet_photos.py --set lifestyle` from licensed originals listed in
`assets/lifestyle-photos/CREDITS.md`. Same rules as the diet photos (`diet_photos.py`): static files,
never generated per report; web uses the URL (lazy-loaded), print/PDF embeds a data: URI. A category
without a photo file keeps the current card (icon badge only), so a report always renders.
"""

import base64
from functools import lru_cache
from pathlib import Path

from app.config import BASE_DIR

PHOTO_DIR = BASE_DIR / "app" / "static" / "img" / "lifestyle"
URL_PREFIX = "/static/img/lifestyle/"
SIZE = 480

# What each photo shows (alt text, and the brief for choosing it). Calm, everyday, suitable for
# adults of any age; no brands, no text, no medicines, no extreme fitness.
SHOWS: dict[str, str] = {
    "activity": "Adults walking briskly together in a green park in the morning",
    "sleep": "A calm, dim bedroom with a neatly made bed and a person resting",
    "stress": "A person sitting cross-legged doing slow breathing or meditation",
    "hydration": "A glass and a jug of plain water with lemon slices on a table",
    "sunlight": "A person enjoying gentle morning sunlight outdoors",
    "habits": "A simple daily routine: home-cooked meal, water bottle and walking shoes",
}


def _file(cat: str) -> Path:
    return PHOTO_DIR / f"{cat}.webp"


@lru_cache(maxsize=16)
def _data_uri(cat: str) -> str:
    return "data:image/webp;base64," + base64.b64encode(_file(cat).read_bytes()).decode("ascii")


def photo(cat: str, *, embed: bool) -> dict[str, str | int] | None:
    """{src, alt, size} for an <img>, or None if this category has no photo file."""
    if cat not in SHOWS or not _file(cat).is_file():
        return None
    src = _data_uri(cat) if embed else f"{URL_PREFIX}{cat}.webp"
    return {"src": src, "alt": SHOWS[cat], "size": SIZE}
