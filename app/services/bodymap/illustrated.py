"""Medical illustration of the body map, styled with lxml: the one body map, on the web and in the PDF.

The real anatomy (BodyParts3D outlines, built by scripts/build_anatomy.py) as a layered SVG; lxml gives each
layer its look: shaded skin, ivory skeleton, muted vessels, organs with depth shading.

Colour rule (visual honesty): status colour only for tested body systems; everything
else neutral. The figure uses the body map frame (400 × 700 px), so the category lines meet the organs.
"""

import copy
from functools import lru_cache
from typing import Any

from markupsafe import Markup

from app.services.bodymap import anatomy
from app.services.bodymap.categories import CategoryState
from app.services.bodymap.stage import STATE_COLOR, organ_states, render_with_figure

_SVG_NS = "http://www.w3.org/2000/svg"
NEUTRAL = "#A3AEBE"
_RANK = {"critical": 4, "abnormal": 3, "borderline": 2, "normal": 1, "not_tested": 0}


def _gradients(colours: dict[str, str], prefix: str) -> str:
    """Skin shading plus one rounded (radial) gradient per status colour and for neutral."""
    stops = {**colours, "neutral": NEUTRAL}
    radial = "".join(
        f'<radialGradient id="{prefix}-{k}" cx="38%" cy="32%" r="75%">'
        f'<stop offset="0" stop-color="#FFFFFF" stop-opacity=".55"/>'
        f'<stop offset=".35" stop-color="{c}"/><stop offset="1" stop-color="{c}" stop-opacity=".85"/>'
        f"</radialGradient>"
        for k, c in stops.items()
    )
    return (
        f'<defs><linearGradient id="{prefix}-skin" x1="0" x2="1" y1="0" y2="0">'
        '<stop offset="0" stop-color="#B98A72"/><stop offset=".3" stop-color="#E7C3AB"/>'
        '<stop offset=".5" stop-color="#F1D3BE"/><stop offset=".7" stop-color="#E7C3AB"/>'
        '<stop offset="1" stop-color="#B98A72"/></linearGradient>'
        f'<radialGradient id="{prefix}-sheen" cx="50%" cy="30%" r="60%">'
        '<stop offset="0" stop-color="#FFFFFF" stop-opacity=".22"/>'
        '<stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/></radialGradient>'
        f'<filter id="{prefix}-shadow" x="-20%" y="-20%" width="140%" height="140%">'
        '<feDropShadow dx="0" dy="1.2" stdDeviation="1.2" flood-color="#1E0F0A" flood-opacity=".45"/>'
        "</filter>"
        f"{radial}</defs>"
    )


def _state_key(organ: str, organ_state: dict[str, str]) -> str:
    st = organ_state.get(organ, "not_tested")
    return "neutral" if st == "not_tested" else st


# ── medical illustration (real anatomy outlines) ────────────────────────────────────────────────────────
_CONTEXT_STYLE = {
    "veins": "fill:#AEB6CC;fill-opacity:.5;stroke:none",
    "arteries": "fill:#C9A9A9;fill-opacity:.55;stroke:none",
    "skeleton": "fill:#F4ECDD;fill-opacity:.62;stroke:#B5A58C;stroke-width:.3;stroke-opacity:.8",
    "lungs": "fill:#EBD6D6;fill-opacity:.42;stroke:#B79C9C;stroke-width:.25;stroke-opacity:.6",
    "trachea": "fill:#E8DACE;fill-opacity:.7;stroke:#A8917F;stroke-width:.3",
    "stomach": "fill:#E3CFC4;fill-opacity:.75;stroke:#A8877A;stroke-width:.3",
}


@lru_cache(maxsize=1)
def _illustration_tree() -> Any:
    import lxml.etree as ET

    return ET.parse(str(anatomy.illustration_path())).getroot()


def illustration(gender: str, organ_state: dict[str, str], colours: dict[str, str]) -> str:
    """The layered anatomy illustration as SVG markup (frame px). Same anatomy for every gender for now."""
    import lxml.etree as ET

    root = copy.deepcopy(_illustration_tree())
    p = "bmi"  # id prefix: the figure is inline in the page
    for el in root.iter(f"{{{_SVG_NS}}}path"):
        part = el.attrib.pop("id")
        el.set("data-part", part)
        if part == "skin":
            el.set("style", f"fill:url(#{p}-skin);stroke:#8A5A45;stroke-width:.9;stroke-opacity:.75")
        elif part in _CONTEXT_STYLE:
            el.set("style", _CONTEXT_STYLE[part])
        else:
            key = _state_key(part, organ_state)
            tested = key != "neutral"
            el.set(
                "style",
                f"fill:url(#{p}-{key});fill-opacity:{1 if tested else 0.7};"
                f"stroke:{'#3B0D0D' if tested else '#64748B'};stroke-width:.45;stroke-opacity:.8",
            )
            if tested:
                el.set("filter", f"url(#{p}-shadow)")
    sheen = f'<path d="{_skin_d(root)}" style="fill:url(#{p}-sheen);stroke:none" pointer-events="none"/>'
    body = "".join(ET.tostring(c, encoding="unicode") for c in root if isinstance(c.tag, str))
    skin_end = body.index("/>") + 2  # the sheen goes right above the skin
    return f'<g class="bm-illustration">{_gradients(colours, p)}{body[:skin_end]}{sheen}{body[skin_end:]}</g>'


def _skin_d(root: Any) -> str:
    for el in root.iter(f"{{{_SVG_NS}}}path"):
        if el.get("data-part") == "skin":
            return str(el.get("d"))
    return ""


def illustration_anchors(gender: str) -> dict[str, tuple[float, float]]:
    return anatomy.anchors()


def render_body_map(states: list[CategoryState], gender: str, *, interactive: bool) -> Markup:
    """Category icons and links around the medical illustration (web: clickable; PDF: static)."""
    figure = illustration(gender, organ_states(states), STATE_COLOR)
    return render_with_figure(
        states, gender, interactive, figure, illustration_anchors(gender), credit=anatomy.CREDIT
    )
