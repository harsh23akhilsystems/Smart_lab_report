# ruff: noqa: E501  (long SVG path strings)
"""Food illustrations for the Diet Recommendations section (server-rendered inline SVG).

Why inline SVG and not photos: the CSP allows images only from 'self'/data:, the PDF is rendered offline,
and inline art needs no network request and can never fail to load. Same markup on web and PDF.

Every key of `FoodImage` (src/app/services/ai/advice/schemas.py) has art here (unit-tested). Unknown keys and
"plate" fall back to `pick()` (keyword match on the dish/food text) and finally to the plate drawing.
The natural food colours below are illustration content, not design tokens.
"""

import re
from typing import get_args

from markupsafe import Markup

from app.services.ai.advice.schemas import FoodImage

_SHADOW = '<ellipse cx="32" cy="56" rx="20" ry="3" fill="#0B1F4D" opacity=".08"/>'


def _bowl(food: str, bowl: str = "#FFFFFF", rim: str = "#E7ECF3") -> str:
    """A bowl seen from the side; `food` is drawn on top of the rim."""
    return (
        f'<path d="M9 33h46c0 11-10 19-23 19S9 44 9 33z" fill="{bowl}" stroke="{rim}" stroke-width="1.5"/>'
        f'<ellipse cx="32" cy="33" rx="23" ry="5.5" fill="{rim}"/>{food}'
    )


_ART: dict[str, str] = {
    "dal": _bowl(
        '<ellipse cx="32" cy="32" rx="20" ry="4.2" fill="#F2B53A"/>'
        '<circle cx="25" cy="31.5" r="1" fill="#C9861B"/><circle cx="36" cy="32.5" r="1" fill="#C9861B"/>'
        '<circle cx="41" cy="31" r=".9" fill="#7BAF3F"/><circle cx="29" cy="33" r=".9" fill="#7BAF3F"/>'
        '<path d="M26 24c-2-3 2-4 0-7M33 23c-2-3 2-4 0-7M40 24c-2-3 2-4 0-7" stroke="#C6CFDB" '
        'stroke-width="1.6" fill="none" stroke-linecap="round"/>',
        "#F7E1C6",
        "#E9C9A0",
    ),
    "curd": _bowl(
        '<ellipse cx="32" cy="32" rx="20" ry="4.2" fill="#FFFDF7"/>'
        '<path d="M24 32c4-3 8 2 12-1s6 1 8 0" stroke="#E9E2D0" stroke-width="1.4" fill="none"/>',
        "#E6F0FB",
        "#C9DAEE",
    ),
    "oats": _bowl(
        '<ellipse cx="32" cy="31.5" rx="20" ry="4.5" fill="#E8D3A8"/>'
        + "".join(
            f'<ellipse cx="{x}" cy="{y}" rx="1.6" ry=".9" fill="#CDB07A"/>'
            for x, y in ((22, 31), (28, 33), (34, 30), (40, 32), (31, 31))
        )
        + '<circle cx="37" cy="29.5" r="2" fill="#6C4AB6"/><circle cx="40.5" cy="30.5" r="1.8" fill="#6C4AB6"/>'
        '<circle cx="25" cy="29.8" r="1.8" fill="#E5484D"/>',
        "#FFFFFF",
    ),
    "rice": _bowl(
        "".join(
            f'<circle cx="{x}" cy="{y}" r="3.2" fill="#FFFFFF" stroke="#E7ECF3" stroke-width=".6"/>'
            for x, y in ((20, 31), (26, 28), (32, 26.5), (38, 28), (44, 31), (29, 31), (35, 31))
        )
        + '<circle cx="33" cy="25" r="1.6" fill="#7BAF3F"/>',
        "#2E6FB7",
        "#1F5A9C",
    ),
    "millet": (
        '<path d="M32 54V18" stroke="#9C7A3C" stroke-width="2" stroke-linecap="round"/>'
        '<path d="M24 54V26M40 54V26" stroke="#9C7A3C" stroke-width="1.6" stroke-linecap="round"/>'
        + "".join(
            f'<ellipse cx="{cx + dx}" cy="{cy}" rx="2.6" ry="1.6" fill="#E0B04F" transform="rotate({rot} {cx + dx} {cy})"/>'
            for cx, top in ((32, 18), (24, 26), (40, 26))
            for i in range(5)
            for dx, rot in ((-2.6, -30), (2.6, 30))
            for cy in (top + 3 + i * 4,)
        )
    ),
    "roti": (
        '<ellipse cx="32" cy="40" rx="22" ry="9" fill="#D9A35F"/>'
        '<ellipse cx="32" cy="35" rx="22" ry="9" fill="#E8BD7E"/>'
        '<ellipse cx="32" cy="30" rx="22" ry="9" fill="#F2CD92"/>'
        '<circle cx="24" cy="29" r="1.6" fill="#B9792F" opacity=".7"/><circle cx="35" cy="27" r="1.2" fill="#B9792F" opacity=".7"/>'
        '<circle cx="40" cy="32" r="1.8" fill="#B9792F" opacity=".6"/><circle cx="29" cy="33" r="1" fill="#B9792F" opacity=".7"/>'
    ),
    "vegetables": (
        '<path d="M14 46l14-26 6 4z" fill="#F28C28"/><path d="M28 20l-3-7M28 20l2-8M28 20l5-5" stroke="#3FA34D" stroke-width="2.2" stroke-linecap="round"/>'
        '<path d="M18 40l4-1M21 34l4-1" stroke="#D9731A" stroke-width="1.2"/>'
        '<path d="M44 52V40" stroke="#5E9E3A" stroke-width="4" stroke-linecap="round"/>'
        '<circle cx="38" cy="36" r="6" fill="#3FA34D"/><circle cx="46" cy="32" r="7" fill="#4DB35A"/><circle cx="51" cy="38" r="5.5" fill="#3FA34D"/>'
        '<ellipse cx="22" cy="50" rx="9" ry="3.6" fill="#7BC043"/><circle cx="18" cy="50" r="1.8" fill="#A6DB6B"/><circle cx="22" cy="50" r="1.8" fill="#A6DB6B"/><circle cx="26" cy="50" r="1.8" fill="#A6DB6B"/>'
    ),
    "leafy_greens": (
        '<path d="M32 54C16 46 14 26 24 12c8 10 12 26 8 42z" fill="#3FA34D"/>'
        '<path d="M32 54c12-6 20-20 16-36-10 6-16 22-16 36z" fill="#5CC16A"/>'
        '<path d="M32 54C22 50 12 42 10 30c10 0 18 10 22 24z" fill="#2E8B3E"/>'
        '<path d="M24 14c3 12 6 26 8 40M47 20c-6 10-12 22-15 34M12 31c8 6 15 14 20 23" stroke="#E8F6EA" stroke-width="1" fill="none" opacity=".8"/>'
    ),
    "salad": _bowl(
        '<path d="M14 31c2-6 8-8 12-4 2-6 10-7 13-2 4-4 11-1 11 6z" fill="#5CC16A"/>'
        '<path d="M18 30c3-3 6-3 8 0M33 28c3-3 6-2 8 1" stroke="#2E8B3E" stroke-width="1.2" fill="none"/>'
        '<circle cx="24" cy="29" r="2.6" fill="#E5484D"/><circle cx="38" cy="30" r="2.4" fill="#F28C28"/>'
        '<circle cx="31" cy="27" r="2.2" fill="#FFFFFF" stroke="#8FD19E" stroke-width="1"/>',
        "#FFFFFF",
    ),
    "fruit_bowl": _bowl(
        '<path d="M14 30c4 4 14 4 18-6" stroke="#F5C04A" stroke-width="5" fill="none" stroke-linecap="round"/>'
        '<circle cx="34" cy="25" r="7" fill="#E5484D"/><path d="M34 18c0-2 1-3 2-4" stroke="#7A4B1E" stroke-width="1.4"/>'
        '<path d="M36 16c3-2 6-1 6-1-2 3-5 3-6 1z" fill="#3FA34D"/>'
        '<circle cx="44" cy="28" r="6" fill="#F28C28"/>'
        '<circle cx="23" cy="25" r="2.4" fill="#7C3AED"/><circle cx="20" cy="28" r="2.4" fill="#7C3AED"/><circle cx="25" cy="28.5" r="2.4" fill="#6C2BD9"/>',
        "#FFF4DE",
        "#F2D9A8",
    ),
    "apple": (
        '<path d="M32 22c-6-5-18-2-18 12 0 12 9 20 14 20 2 0 3-1 4-1s2 1 4 1c5 0 14-8 14-20 0-14-12-17-18-12z" fill="#E5484D"/>'
        '<path d="M32 22c0-5 2-8 4-10" stroke="#7A4B1E" stroke-width="2" stroke-linecap="round"/>'
        '<path d="M35 14c5-4 11-2 11-2-3 5-9 6-11 2z" fill="#3FA34D"/>'
        '<path d="M21 30c1-3 3-5 6-5" stroke="#FFFFFF" stroke-width="2" opacity=".5" stroke-linecap="round" fill="none"/>'
    ),
    "banana": (
        '<path d="M12 22c2 18 18 30 38 22 2-1 2-3 0-3-16 4-28-6-32-20-1-3-6-2-6 1z" fill="#F5C04A"/>'
        '<path d="M16 24c4 12 14 20 30 18" stroke="#E0A72E" stroke-width="1.4" fill="none"/>'
        '<path d="M12 22l-1-4 4 1z" fill="#7A5A1E"/><circle cx="50" cy="42.5" r="1.6" fill="#7A5A1E"/>'
    ),
    "citrus": (
        '<circle cx="28" cy="34" r="16" fill="#F28C28"/><circle cx="28" cy="34" r="13" fill="#FFB65C"/>'
        + "".join(
            f'<path d="M28 34L{28 + 13 * c:.1f} {34 + 13 * s:.1f}" stroke="#F7D9A8" stroke-width="1.2"/>'
            for c, s in ((1, 0), (0.5, 0.87), (-0.5, 0.87), (-1, 0), (-0.5, -0.87), (0.5, -0.87))
        )
        + '<circle cx="28" cy="34" r="2" fill="#F7D9A8"/>'
        '<ellipse cx="47" cy="22" rx="9" ry="7" fill="#C6DE3F"/><ellipse cx="47" cy="22" rx="6.5" ry="4.8" fill="#E4F28F"/>'
    ),
    "nuts": (
        '<path d="M20 22c6 0 10 8 8 16-1 4-5 6-8 6s-7-2-8-6c-2-8 2-16 8-16z" fill="#B8763B"/>'
        '<path d="M20 26v14" stroke="#9A5E2A" stroke-width="1"/>'
        '<path d="M38 18c6 0 10 8 8 16-1 4-5 6-8 6s-7-2-8-6c-2-8 2-16 8-16z" fill="#C98A4B" transform="rotate(20 38 30)"/>'
        '<circle cx="40" cy="46" r="9" fill="#A8743F"/><path d="M40 37v18M33 42c4 2 10 2 14 0M33 50c4-2 10-2 14 0" stroke="#7F5226" stroke-width="1.3" fill="none"/>'
    ),
    "seeds": _bowl(
        "".join(
            f'<ellipse cx="{x}" cy="{y}" rx="1.5" ry="1" fill="#5A3A1E"/>'
            for x, y in (
                (18, 31),
                (22, 33),
                (26, 30),
                (30, 32),
                (34, 30),
                (38, 33),
                (42, 31),
                (46, 32),
                (24, 32),
                (36, 31),
                (28, 29),
                (40, 29),
            )
        )
        + '<ellipse cx="32" cy="31.5" rx="20" ry="4" fill="#C9A26B" opacity=".25"/>',
        "#FFFFFF",
    ),
    "milk": (
        '<path d="M20 14h24l-3 40H23z" fill="#E6F0FB" stroke="#C9DAEE" stroke-width="1.5"/>'
        '<path d="M21.2 24h21.6l-2.3 29H23.5z" fill="#FFFFFF"/>'
        '<path d="M21.2 24c4 3 8-2 11 1s7-1 10.6-1" stroke="#E7ECF3" stroke-width="1.4" fill="none"/>'
    ),
    "paneer": (
        '<path d="M14 30l12-6 12 6-12 6z" fill="#FFFDF5"/><path d="M14 30v12l12 6V36z" fill="#F3EAD3"/><path d="M38 30v12l-12 6V36z" fill="#E8DCBC"/>'
        '<path d="M32 38l10-5 10 5-10 5z" fill="#FFFDF5"/><path d="M32 38v10l10 5V43z" fill="#F3EAD3"/><path d="M52 38v10l-10 5V43z" fill="#E8DCBC"/>'
        '<circle cx="25" cy="28" r="1" fill="#7BAF3F"/><circle cx="42" cy="37" r="1" fill="#7BAF3F"/>'
    ),
    "egg": (
        '<path d="M12 36c0-8 8-12 14-10 6-6 18-4 20 4 6 2 8 10 2 14-4 6-16 8-24 4-8 0-12-6-12-12z" fill="#FFFFFF" stroke="#E7ECF3" stroke-width="1.2"/>'
        '<circle cx="30" cy="35" r="7" fill="#F5B82E"/><circle cx="28" cy="33" r="2" fill="#FFE29A"/>'
        '<ellipse cx="50" cy="22" rx="7" ry="9" fill="#F7E7CF"/>'
    ),
    "fish": (
        '<path d="M8 34c8-12 26-14 38 0-12 14-30 12-38 0z" fill="#5B8DEF"/>'
        '<path d="M46 34l10-9v18z" fill="#3F6FD1"/>'
        '<path d="M20 30c4 2 4 6 0 8M28 29c3 3 3 7 0 10" stroke="#9DBBF7" stroke-width="1.3" fill="none"/>'
        '<circle cx="14" cy="32" r="1.6" fill="#0B1F4D"/>'
        '<path d="M30 25c2-4 6-5 10-4" stroke="#3F6FD1" stroke-width="2" fill="none" stroke-linecap="round"/>'
    ),
    "chicken": (
        '<path d="M40 14c10 0 14 10 10 18-3 7-10 9-16 7L24 46c2 3 1 6-2 6-2 0-3-2-3-3-1 0-4 0-4-3 0-3 3-4 5-2l7-11c-3-5-2-12 3-16 3-3 6-4 10-4z" fill="#C77A3A"/>'
        '<path d="M42 18c5 1 8 6 6 11" stroke="#E7A46A" stroke-width="2" fill="none" stroke-linecap="round"/>'
        '<path d="M24 46l-4 5" stroke="#F7EFE5" stroke-width="4" stroke-linecap="round"/>'
    ),
    "tofu": (
        '<path d="M14 30l12-6 12 6-12 6z" fill="#FBF6E6"/><path d="M14 30v12l12 6V36z" fill="#EFE6CB"/><path d="M38 30v12l-12 6V36z" fill="#E2D6B2"/>'
        '<path d="M32 38l10-5 10 5-10 5z" fill="#FBF6E6"/><path d="M32 38v10l10 5V43z" fill="#EFE6CB"/><path d="M52 38v10l-10 5V43z" fill="#E2D6B2"/>'
        '<path d="M44 18c2 4 6 4 8 2" stroke="#3FA34D" stroke-width="2" fill="none" stroke-linecap="round"/>'
    ),
    "legumes": _bowl(
        "".join(
            f'<circle cx="{x}" cy="{y}" r="2.8" fill="{c}"/>'
            for x, y, c in (
                (18, 31, "#E3C08A"),
                (23, 29, "#D9B072"),
                (29, 30, "#E3C08A"),
                (35, 28.5, "#D9B072"),
                (41, 30, "#E3C08A"),
                (46, 31.5, "#D9B072"),
                (26, 33, "#E3C08A"),
                (38, 33, "#E3C08A"),
            )
        )
        + '<ellipse cx="32" cy="27" rx="3.6" ry="2.2" fill="#9B2C2C" transform="rotate(-20 32 27)"/>'
        '<ellipse cx="43" cy="27" rx="3.2" ry="2" fill="#9B2C2C" transform="rotate(25 43 27)"/>',
        "#F7E1C6",
        "#E9C9A0",
    ),
    "sprouts": _bowl(
        "".join(
            f'<ellipse cx="{x}" cy="{y}" rx="2.6" ry="2" fill="#B6D96B"/><path d="M{x} {y - 1}c1-3 3-5 6-6" stroke="#E8F3C9" stroke-width="1.4" fill="none" stroke-linecap="round"/>'
            for x, y in ((18, 31), (24, 29), (30, 31), (36, 28), (42, 30), (27, 33), (39, 33))
        ),
        "#FFFFFF",
    ),
    "water": (
        '<path d="M18 16h28l-3 38H21z" fill="#E6F4FB" stroke="#BFDDEF" stroke-width="1.5"/>'
        '<path d="M19.4 28h25.2l-2.1 25H21.5z" fill="#7CC4EC"/>'
        '<path d="M24 34v14" stroke="#FFFFFF" stroke-width="2" opacity=".6" stroke-linecap="round"/>'
        '<path d="M50 10c3 4 5 7 5 9a5 5 0 0 1-10 0c0-2 2-5 5-9z" fill="#3B9FE0"/>'
    ),
    "tea": (
        '<ellipse cx="30" cy="50" rx="20" ry="4" fill="#E7ECF3"/>'
        '<path d="M14 30h32v8c0 8-7 13-16 13s-16-5-16-13z" fill="#FFFFFF" stroke="#E7ECF3" stroke-width="1.5"/>'
        '<path d="M46 33c6 0 6 9 0 9" stroke="#E7ECF3" stroke-width="3" fill="none"/>'
        '<ellipse cx="30" cy="30" rx="16" ry="3.4" fill="#B8742F"/>'
        '<path d="M24 22c-2-3 2-4 0-7M32 21c-2-3 2-4 0-7" stroke="#C6CFDB" stroke-width="1.6" fill="none" stroke-linecap="round"/>'
    ),
    "oil": (
        '<path d="M28 10h8v6l4 6v28a4 4 0 0 1-4 4h-8a4 4 0 0 1-4-4V22l4-6z" fill="#FFF3C4" stroke="#E9D27A" stroke-width="1.5"/>'
        '<path d="M25.2 30h13.6v20a3 3 0 0 1-3 3h-7.6a3 3 0 0 1-3-3z" fill="#F5C04A"/>'
        '<rect x="27" y="7" width="10" height="4" rx="1" fill="#3FA34D"/>'
        '<path d="M50 32c3 4 4 6 4 8a4 4 0 0 1-8 0c0-2 1-4 4-8z" fill="#F5C04A"/>'
    ),
    "sweets": (
        '<ellipse cx="32" cy="46" rx="24" ry="6" fill="#E7ECF3"/>'
        '<circle cx="22" cy="38" r="8" fill="#F5A623"/><circle cx="40" cy="38" r="8" fill="#F5A623"/><circle cx="31" cy="28" r="8" fill="#F7B844"/>'
        + "".join(
            f'<circle cx="{x}" cy="{y}" r=".9" fill="#D9821A"/>'
            for x, y in (
                (19, 36),
                (24, 40),
                (22, 34),
                (38, 36),
                (43, 40),
                (40, 34),
                (29, 26),
                (33, 30),
                (31, 24),
            )
        )
    ),
    "fried_snack": (
        '<ellipse cx="32" cy="50" rx="22" ry="4" fill="#E7ECF3"/>'
        '<path d="M10 48L28 16l18 32z" fill="#E0A33E"/><path d="M28 16l18 32 8-6z" fill="#C98729"/>'
        '<path d="M16 44c6-2 18-2 26 0" stroke="#F4C878" stroke-width="1.4" fill="none"/>'
        '<circle cx="24" cy="36" r="1" fill="#B06D17"/><circle cx="32" cy="32" r="1" fill="#B06D17"/>'
    ),
    "sugary_drink": (
        '<path d="M20 18h24l-3 36H23z" fill="#F7E3E3" stroke="#E9C3C3" stroke-width="1.5"/>'
        '<path d="M21.1 26h21.8l-2.3 27H23.4z" fill="#B23A3A"/>'
        '<path d="M38 8l-6 30" stroke="#F5C04A" stroke-width="2.6" stroke-linecap="round"/>'
        '<circle cx="28" cy="34" r="1.4" fill="#F7B5B5"/><circle cx="34" cy="42" r="1.2" fill="#F7B5B5"/><circle cx="30" cy="47" r="1" fill="#F7B5B5"/>'
    ),
    "salt": (
        '<path d="M22 22h20l3 30H19z" fill="#F3F6FA" stroke="#C9D3E0" stroke-width="1.5"/>'
        '<path d="M22 22c0-8 4-12 10-12s10 4 10 12z" fill="#9AA8BC"/>'
        '<circle cx="28" cy="15" r="1" fill="#F3F6FA"/><circle cx="32" cy="13.5" r="1" fill="#F3F6FA"/><circle cx="36" cy="15" r="1" fill="#F3F6FA"/>'
        '<text x="32" y="42" text-anchor="middle" font-size="9" font-weight="700" fill="#9AA8BC" font-family="sans-serif">S</text>'
    ),
    "plate": (
        '<circle cx="32" cy="34" r="18" fill="#FFFFFF" stroke="#E7ECF3" stroke-width="1.5"/>'
        '<circle cx="32" cy="34" r="12" fill="#F3F6FA"/>'
        '<path d="M8 20v10a3 3 0 0 0 3 3v19M11 20v9M14 20v10a3 3 0 0 1-3 3" stroke="#9AA8BC" stroke-width="1.8" fill="none" stroke-linecap="round"/>'
        '<path d="M56 52V34c-4 0-5-6-4-10 1-3 4-4 4-4" stroke="#9AA8BC" stroke-width="1.8" fill="none" stroke-linecap="round"/>'
        '<circle cx="28" cy="32" r="3" fill="#5CC16A"/><circle cx="35" cy="36" r="3.4" fill="#F2B53A"/>'
    ),
}

# Keyword → image, most specific first (used when the AI/doctor left image as "plate" or unknown).
_KEYWORDS: tuple[tuple[str, str], ...] = (
    (r"water|hydrat|nimbu pani|lemon water", "water"),
    (r"\btea\b|coffee|chai", "tea"),
    (r"cold drink|soda|cola|juice|sugary drink|sharbat", "sugary_drink"),
    (r"sweet|mithai|laddoo|ladoo|jalebi|dessert|chocolate|cake|biscuit|sugar", "sweets"),
    (r"samosa|pakora|bhajia|fried|namkeen|chips|puri|fries", "fried_snack"),
    (r"salt|pickle|achar|papad", "salt"),
    (r"\boil\b|ghee|butter", "oil"),
    (r"egg|omelette|bhurji", "egg"),
    (r"fish|salmon|mackerel|sardine|bangda|rohu|prawn", "fish"),
    (r"chicken|mutton|meat|keema", "chicken"),
    (r"tofu|soy", "tofu"),
    (r"paneer|cottage cheese", "paneer"),
    (r"curd|dahi|yog(h)?urt|raita", "curd"),
    (r"milk|buttermilk|chaas|lassi", "milk"),
    (r"sprout", "sprouts"),
    (r"\bdal\b|lentil|sambar|moong|masoor|toor", "dal"),
    (r"chana|rajma|bean|legume|chole|chickpea|besan|peas", "legumes"),
    (r"oat|dalia|porridge|isabgol", "oats"),
    (r"millet|bajra|jowar|ragi|nachni|quinoa|barley|jau\b", "millet"),
    (r"roti|chapati|phulka|paratha|bread|toast|wheat", "roti"),
    (r"rice|poha|khichdi|pulao|idli|dosa|upma", "rice"),
    (r"almond|walnut|\bnuts?\b|peanut|cashew|makhana", "nuts"),
    (r"seed|flax|alsi|chia|til|sesame|pumpkin seed", "seeds"),
    (r"banana", "banana"),
    (r"apple", "apple"),
    (r"orange|lemon|amla|citrus|mosambi|vitamin c", "citrus"),
    (r"fruit|guava|papaya|pomegranate|berries|grapes", "fruit_bowl"),
    (r"spinach|palak|methi|leafy|greens|saag|herb|coriander", "leafy_greens"),
    (r"salad|cucumber|sabzi", "salad"),
    (r"vegetable|carrot|broccoli|lauki|bhindi|gourd|beetroot", "vegetables"),
)
_KEYWORD_RX = tuple((re.compile(rf"\b(?:{rx})", re.I), key) for rx, key in _KEYWORDS)  # word starts only
IMAGE_KEYS: frozenset[str] = frozenset(get_args(FoodImage))


def pick(image: str | None, *texts: str) -> str:
    """The image to draw: the given key if it has art (and isn't the generic plate), else a keyword
    match on the texts, else "plate"."""
    if image and image != "plate" and image in _ART:
        return image
    blob = " ".join(texts)
    for rx, key in _KEYWORD_RX:
        if rx.search(blob):
            return key
    return "plate"


def food_svg(key: str, label: str = "") -> Markup:
    """Inline SVG for a food key (unknown → plate). Decorative unless a label is given."""
    body = _ART.get(key, _ART["plate"])
    aria = f'role="img" aria-label="{Markup.escape(label)}"' if label else 'aria-hidden="true"'
    return Markup(  # noqa: S704 — our own static SVG strings; label is escaped
        f'<svg viewBox="5 7 54 54" class="h-full w-full" {aria} focusable="false">{_SHADOW}{body}</svg>'
    )


# Category fallbacks, used only to fill a platter that has fewer than 3 foods. Plant foods only, so
# they suit every diet preference; "limit" and "swap" never get fillers (they show only what the
# card itself names, so we never picture a food the card does not mention).
_FILLERS: dict[str, tuple[str, ...]] = {
    "produce": ("vegetables", "leafy_greens", "fruit_bowl", "citrus"),
    "include": ("salad", "millet", "fruit_bowl"),
    "fats": ("nuts", "seeds"),
    "protein": ("dal", "legumes", "sprouts"),
    "hydration": ("water",),
}
MAX_PLATTER = 5


def pick_all(image: str | None, *texts: str) -> list[str]:
    """Every food key the texts mention, in text order (the given image key first)."""
    keys: list[str] = []
    if image and image != "plate" and image in _ART:
        keys.append(image)
    for text in texts:
        hits: list[tuple[int, str]] = []
        for rx, key in _KEYWORD_RX:
            m = rx.search(text)
            if m:
                hits.append((m.start(), key))
        for _, key in sorted(hits):
            if key not in keys:
                keys.append(key)
    return keys


def platter_keys(image: str | None, foods: list[str], *texts: str, category: str = "") -> list[str]:
    """3–5 foods for a round platter: the listed foods first, then the title/why, then fillers."""
    keys = pick_all(image, *foods, *texts)
    for k in _FILLERS.get(category, ()):
        if len(keys) >= 3:
            break
        if k not in keys:
            keys.append(k)
    return keys[:MAX_PLATTER] or ["plate"]


# Item slots on a 100×100 round platter (x, y, size), by number of items.
_SLOTS: dict[int, tuple[tuple[float, float, float], ...]] = {
    1: ((14, 14, 72),),
    2: ((2, 24, 52), (46, 24, 52)),
    3: ((24, 2, 52), (3, 42, 52), (45, 42, 52)),
    4: ((5, 5, 47), (48, 5, 47), (5, 48, 47), (48, 48, 47)),
    5: ((29, 29, 42), (29, 0, 42), (0, 29, 42), (58, 29, 42), (29, 58, 42)),
}


def platter_svg(keys: list[str], label: str = "") -> Markup:
    """A round platter with several foods on it (one picture per food key, unknown → plate)."""
    keys = [k if k in _ART else "plate" for k in keys[:MAX_PLATTER]] or ["plate"]
    if len(keys) == 1:
        return food_svg(keys[0], label)
    items = "".join(
        f'<svg x="{x}" y="{y}" width="{s}" height="{s}" viewBox="5 7 54 54">{_SHADOW}{_ART[k]}</svg>'
        for k, (x, y, s) in zip(keys, _SLOTS[len(keys)], strict=False)
    )
    plate = '<circle cx="50" cy="50" r="49" fill="#F8FAFC"/>'
    aria = f'role="img" aria-label="{Markup.escape(label)}"' if label else 'aria-hidden="true"'
    return Markup(  # noqa: S704 — our own static SVG strings; label is escaped
        f'<svg viewBox="0 0 100 100" class="h-full w-full" {aria} focusable="false">{plate}{items}</svg>'
    )
