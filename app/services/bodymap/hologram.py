"""Holographic 3D-style body map (server-rendered SVG). docs/specs/body-map.md.

Composition (viewBox 1000×760): dark navy stage with neural-network lines and particles, a glowing
cyan gender-specific body (male / female / neutral) in the centre with skeleton + organ outlines,
round test-category icons on both sides connected to their body system by glowing lines.

Colours: green = normal, red = outside range, amber = borderline, grey = not in this report.
States come only from the report's confirmed results (categories.category_states).
Animations (float, scan, twinkle, ring) are CSS classes that are switched off in print / reduced motion.
"""

import math
from collections.abc import Callable
from functools import lru_cache

from markupsafe import Markup, escape

from app.services.bodymap.categories import CategoryState
from app.services.report.icons import icon_paths

W, H = 1000.0, 760.0
BX, BY = 300.0, 28.0  # body local (0..400, 0..700) → stage
CX = 200.0

STATE_COLOR: dict[str, str] = {
    "critical": "#FF4D6D",
    "abnormal": "#F87171",
    "borderline": "#FBBF24",
    "normal": "#34D399",
    "not_tested": "#64748B",
}
STATE_LABEL = {
    "critical": "Critical",
    "abnormal": "Outside range",
    "borderline": "Borderline",
    "normal": "Normal",
    "not_tested": "Not in report",
}
_RANK = {"critical": 4, "abnormal": 3, "borderline": 2, "normal": 1, "not_tested": 0}

# Right half silhouettes (x offset from centre, y), neck → crotch.
_MALE: list[tuple[float, float]] = [
    (13, 90),
    (15, 114),
    (40, 125),
    (62, 134),
    (75, 154),
    (79, 200),
    (83, 248),
    (87, 292),
    (90, 324),
    (89, 344),
    (81, 356),
    (72, 346),
    (70, 318),
    (66, 282),
    (60, 236),
    (51, 186),
    (47, 214),
    (43, 252),
    (45, 292),
    (53, 330),
    (56, 368),
    (52, 420),
    (46, 470),
    (44, 510),
    (46, 560),
    (41, 610),
    (36, 640),
    (45, 657),
    (37, 668),
    (12, 666),
    (10, 640),
    (14, 600),
    (16, 545),
    (14, 500),
    (12, 450),
    (6, 402),
    (0, 386),
]
_FEMALE: list[tuple[float, float]] = [
    (12, 92), (14, 114), (34, 124), (53, 132), (65, 152), (69, 198), (73, 246), (77, 290), (80, 322),
    (79, 342), (72, 352), (64, 342), (62, 316), (58, 280), (53, 236), (46, 186), (48, 212), (39, 254),
    (49, 300), (60, 336), (61, 372), (55, 424), (47, 472), (42, 510), (43, 560), (38, 610), (33, 640),
    (41, 657), (33, 668), (11, 666), (9, 640), (12, 600), (14, 545), (12, 500), (10, 452), (5, 404), (0, 388),
]  # fmt: skip


def _right_half(gender: str) -> list[tuple[float, float]]:
    if gender == "male":
        return _MALE
    if gender == "female":
        return _FEMALE
    return [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(_MALE, _FEMALE, strict=True)]


def _smooth_closed(pts: list[tuple[float, float]]) -> str:
    n, t = len(pts), 0.5
    d = [f"M{pts[0][0]:.1f},{pts[0][1]:.1f}"]
    for i in range(n):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
        c1 = (p1[0] + (p2[0] - p0[0]) * t / 3, p1[1] + (p2[1] - p0[1]) * t / 3)
        c2 = (p2[0] - (p3[0] - p1[0]) * t / 3, p2[1] - (p3[1] - p1[1]) * t / 3)
        d.append(f"C{c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}")
    return " ".join(d) + "Z"


@lru_cache(maxsize=3)
def body_path(gender: str) -> str:
    half = _right_half(gender)
    right = [(CX + dx, y) for dx, y in half]
    left = [(CX - dx, y) for dx, y in reversed(half[1:-1])]
    return _smooth_closed(right + left)


def _mirror_x(x: float) -> float:
    return 2 * CX - x


# Organ / region outlines in body coordinates. Keys are referenced by categories.Category.organ.
_LUNG = "M188 150 Q166 148 160 176 Q153 210 158 240 Q172 248 190 238 Q195 196 188 150Z"
_LUNG_R = "M212 150 Q234 148 240 176 Q247 210 242 240 Q228 248 210 238 Q205 196 212 150Z"
ORGANS: dict[str, str] = {
    "brain": '<ellipse cx="200" cy="44" rx="22" ry="16"/><path d="M186 40 Q193 34 200 40 Q207 34 214 40 M188 50 Q200 56 212 50" fill="none"/>',
    "thyroid": '<ellipse cx="193.5" cy="121" rx="7" ry="5.5"/><ellipse cx="206.5" cy="121" rx="7" ry="5.5"/>',
    "lungs": f'<path d="{_LUNG}"/><path d="{_LUNG_R}"/>',
    "heart": '<path d="M212 224 C201 215 194 207 196 198 C198 189 208 188 212 196 C216 188 226 189 228 198 C230 207 223 215 212 224Z"/>',
    "aorta": '<path d="M206 222 Q200 240 200 300 L200 380" fill="none" stroke-width="4"/>',
    "liver": '<path d="M152 252 Q176 236 216 246 Q208 270 184 277 Q160 281 152 268Z"/>',
    "stomach": '<path d="M214 250 Q238 246 242 266 Q242 288 222 291 Q208 289 213 277 Q225 275 222 264 Q215 261 214 250Z"/>',
    "pancreas": '<path d="M186 292 Q206 283 238 289 Q231 299 207 301 Q193 301 186 292Z"/>',
    "kidney_left": '<ellipse cx="176" cy="322" rx="9" ry="15"/>',
    "kidney_right": '<ellipse cx="224" cy="322" rx="9" ry="15"/>',
    "bladder": '<ellipse cx="200" cy="372" rx="15" ry="10"/>',
    "vessels_left": '<path d="M188 140 Q150 140 132 170 L124 262 L126 330" fill="none" stroke-width="4"/>',
    "vessels_right": f'<path d="M212 140 Q250 140 268 170 L{_mirror_x(124)} 262 L{_mirror_x(126)} 330" fill="none" stroke-width="4"/>',
    "bones": '<path d="M184 396 L176 500 M216 396 L224 500" fill="none" stroke-width="6" stroke-linecap="round"/>',
    "joints": '<ellipse cx="174" cy="506" rx="10" ry="12"/><ellipse cx="226" cy="506" rx="10" ry="12"/>',
}
SKELETON = (
    "M200 112 L200 384 "  # spine
    + " ".join(f"M200 {y} Q{176 - (y - 160) / 6:.0f} {y - 6} {162 + (y - 160) / 5:.0f} {y + 12} "
               f"M200 {y} Q{224 + (y - 160) / 6:.0f} {y - 6} {238 - (y - 160) / 5:.0f} {y + 12}" for y in range(160, 238, 14))
    + " M170 368 Q200 402 230 368 M158 142 L142 232 M142 236 L132 322 M242 142 L258 232 M258 236 L268 322"
    + " M184 398 L178 500 M178 512 L176 632 M216 398 L222 500 M222 512 L224 632 M178 134 L222 134"
)  # fmt: skip
HAIR_FEMALE = "M168 58 Q164 12 200 10 Q236 12 232 58 Q238 98 228 124 Q216 110 218 70 Q200 40 182 70 Q184 110 172 124 Q162 98 168 58Z"


def _lcg(seed: int) -> "list[float]":
    out, x = [], seed
    for _ in range(400):
        x = (1103515245 * x + 12345) % (2**31)
        out.append(x / 2**31)
    return out


@lru_cache(maxsize=1)
def _network() -> str:
    """Deterministic neural-network backdrop (same every render)."""
    r = _lcg(20261202)
    pts = [(r[2 * i] * W, r[2 * i + 1] * H) for i in range(48)]
    parts = []
    for i, (x1, y1) in enumerate(pts):
        near = sorted(((math.dist((x1, y1), p), j) for j, p in enumerate(pts) if j != i))[:2]
        for dist, j in near:
            if j > i and dist < 230:
                x2, y2 = pts[j]
                parts.append(f'<line x1="{x1:.0f}" y1="{y1:.0f}" x2="{x2:.0f}" y2="{y2:.0f}"/>')
    lines = f'<g stroke="#38BDF8" stroke-opacity=".10" stroke-width="1">{"".join(parts)}</g>'
    dots = "".join(
        f'<circle class="bm-twinkle" cx="{x:.0f}" cy="{y:.0f}" r="{1 + r[100 + i] * 1.8:.1f}" '
        f'style="animation-delay:{r[200 + i] * 4:.1f}s"/>'
        for i, (x, y) in enumerate(pts)
    )
    return lines + f'<g fill="#7DD3FC" fill-opacity=".55">{dots}</g>'


def _defs(gender: str) -> str:
    return (
        "<defs>"
        '<radialGradient id="hb-bg" cx=".5" cy=".42" r=".75"><stop offset="0" stop-color="#0E2A5C"/>'
        '<stop offset=".55" stop-color="#081A3F"/><stop offset="1" stop-color="#040B22"/></radialGradient>'
        '<linearGradient id="hb-body" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#22D3EE" stop-opacity=".26"/>'
        '<stop offset=".55" stop-color="#0EA5E9" stop-opacity=".12"/><stop offset="1" stop-color="#22D3EE" stop-opacity=".22"/></linearGradient>'
        '<linearGradient id="hb-side" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#67E8F9" stop-opacity=".28"/>'
        '<stop offset=".35" stop-color="#67E8F9" stop-opacity="0"/><stop offset=".65" stop-color="#67E8F9" stop-opacity="0"/>'
        '<stop offset="1" stop-color="#67E8F9" stop-opacity=".28"/></linearGradient>'
        '<linearGradient id="hb-scan" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#67E8F9" stop-opacity="0"/>'
        '<stop offset=".5" stop-color="#67E8F9" stop-opacity=".55"/><stop offset="1" stop-color="#67E8F9" stop-opacity="0"/></linearGradient>'
        '<radialGradient id="hb-disc" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#22D3EE" stop-opacity=".45"/>'
        '<stop offset="1" stop-color="#22D3EE" stop-opacity="0"/></radialGradient>'
        '<radialGradient id="hb-icon" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#1E3A6E"/>'
        '<stop offset="1" stop-color="#0A1838"/></radialGradient>'
        '<filter id="hb-glow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="3.2" result="b"/>'
        '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>'
        '<filter id="hb-glow-lg" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="7" result="b"/>'
        '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>'
        f'<clipPath id="hb-clip"><path d="{body_path(gender)}"/><ellipse cx="200" cy="56" rx="31" ry="37"/></clipPath>'
        "</defs>"
    )


def _column_positions(n: int) -> list[float]:
    if n <= 1:
        return [H / 2]
    top, bottom = 62.0, H - 70.0
    step = (bottom - top) / (n - 1)
    return [top + i * step for i in range(n)]


def _status_text(s: CategoryState) -> str:
    if s.state == "not_tested":
        return "Not in report"
    if s.abnormal:
        return f"{s.abnormal} of {s.tested} outside range"
    if s.borderline:
        return f"{s.borderline} borderline"
    return "Normal"


def organ_states(states: list[CategoryState]) -> dict[str, str]:
    """Organ colour = worst state of the categories that point to it."""
    organ_state: dict[str, str] = {}
    for s in states:
        cur = organ_state.get(s.category.organ, "not_tested")
        if _RANK[s.state] > _RANK[cur]:
            organ_state[s.category.organ] = s.state
    return organ_state


def _open(g: str) -> list[str]:
    """Stage: the <svg>, its accessible name, shared filters/gradients and the background."""
    return [
        f'<svg viewBox="0 0 {W:.0f} {H:.0f}" class="hb-svg block w-full" role="img" aria-labelledby="hb-title hb-desc">',
        '<title id="hb-title">Body map of your test categories</title>',
        '<desc id="hb-desc">Each test category is linked to the body system it relates to. Green: normal; red: outside '
        "range; amber: borderline; grey: not in this report. A blood test does not image organs.</desc>",
        _defs(g),
        f'<rect width="{W:.0f}" height="{H:.0f}" rx="28" fill="url(#hb-bg)"/>',
    ]


def _hologram_figure(
    g: str, body: str, organ_state: dict[str, str], states: list[CategoryState]
) -> list[str]:
    p = [
        f'<g transform="translate({BX:.0f} {BY:.0f})">',
        # platform
        '<ellipse cx="200" cy="684" rx="150" ry="26" fill="url(#hb-disc)"/>',
        '<ellipse cx="200" cy="684" rx="118" ry="19" fill="none" stroke="#22D3EE" stroke-opacity=".6" filter="url(#hb-glow)"/>',
        '<ellipse class="hb-ring" cx="200" cy="684" rx="92" ry="14" fill="none" stroke="#67E8F9" stroke-width="2" '
        'stroke-dasharray="14 10" stroke-opacity=".8"/>',
        '<ellipse cx="200" cy="684" rx="60" ry="9" fill="none" stroke="#A5F3FC" stroke-opacity=".7"/>',
        '<g class="hb-float">',
    ]
    if g == "female":
        p.append(
            f'<path d="{HAIR_FEMALE}" fill="#22D3EE" fill-opacity=".10" stroke="#67E8F9" stroke-opacity=".55" stroke-width="1.2"/>'
        )
    p += [
        f'<path d="{body}" fill="url(#hb-body)"/>',
        f'<path d="{body}" fill="url(#hb-side)"/>',
        '<ellipse cx="200" cy="56" rx="31" ry="37" fill="url(#hb-body)"/>',
        f'<g fill="none" stroke="#67E8F9" stroke-width="1.6" filter="url(#hb-glow)"><path d="{body}"/>'
        '<ellipse cx="200" cy="56" rx="31" ry="37"/></g>',
        f'<path d="{SKELETON}" fill="none" stroke="#A5F3FC" stroke-opacity=".28" stroke-width="1.2"/>',
        f'<g fill="#22D3EE" fill-opacity=".06" stroke="#67E8F9" stroke-opacity=".35" stroke-width="1">{ORGANS["lungs"]}{ORGANS["stomach"]}</g>',
        '<g clip-path="url(#hb-clip)"><rect class="hb-scan" x="80" y="-40" width="240" height="46" fill="url(#hb-scan)"/></g>',
    ]
    for organ, shape in ORGANS.items():
        if organ in ("lungs", "stomach"):
            continue
        st = organ_state.get(organ)
        if st is None or st == "not_tested":
            p.append(
                f'<g fill="#22D3EE" fill-opacity=".08" stroke="#67E8F9" stroke-opacity=".45" stroke-width="1.2">{shape}</g>'
            )
        else:
            col = STATE_COLOR[st]
            p.append(
                f'<g fill="{col}" fill-opacity=".55" stroke="{col}" stroke-width="1.6" filter="url(#hb-glow)">{shape}</g>'
            )
    # highlight overlays (one per category; shown when the category is active)
    for s in states:
        p.append(
            f'<g class="hb-hl" data-hl="{s.key}" fill="#FFFFFF" fill-opacity=".55" stroke="#FFFFFF" stroke-width="2.2" '
            f'filter="url(#hb-glow-lg)">{ORGANS[s.category.organ]}</g>'
        )
    p.append("</g></g>")  # float, body transform
    return p


Anchor = Callable[[CategoryState], tuple[float, float]]


def _columns(states: list[CategoryState], anchor: Anchor, interactive: bool) -> list[str]:
    """Category icons in two columns, each linked by a curve to its body system (`anchor`, body px)."""
    p: list[str] = []
    for side in ("left", "right"):
        col_states = [s for s in states if s.category.side == side]
        ys = _column_positions(len(col_states))
        cx = 110.0 if side == "left" else W - 110.0
        for s, cy in zip(col_states, ys, strict=True):
            col = STATE_COLOR[s.state]
            lx, ly = anchor(s)
            ax, ay = lx + BX, ly + BY
            ex = cx + 36 if side == "left" else cx - 36
            dx = 150 if side == "left" else -150
            tested = s.state != "not_tested"
            p.append(
                f'<path class="hb-link" data-link="{s.key}" d="M{ex:.0f},{cy:.0f} C{ex + dx:.0f},{cy:.0f} {ax - dx / 2:.0f},{ay:.0f} {ax:.0f},{ay:.0f}" '
                f'fill="none" stroke="{col}" stroke-width="{1.6 if tested else 1}" stroke-opacity="{0.65 if tested else 0.3}"'
                f"{'' if tested else ' stroke-dasharray="4 5"'}{' filter="url(#hb-glow)"' if tested else ''}/>"
            )
            if tested:
                p.append(f'<circle cx="{ax:.0f}" cy="{ay:.0f}" r="4" fill="{col}" filter="url(#hb-glow)"/>')
            label = f"{s.category.label}: {STATE_LABEL[s.state]}"
            attrs = (
                f' data-cat="{s.key}" tabindex="0" role="button" aria-label="{escape(label)}"'
                if interactive
                else ""
            )
            p.append(f'<g class="hb-cat" data-cat-state="{s.state}"{attrs}>')
            if s.state in ("critical", "abnormal"):
                p.append(
                    f'<circle class="hb-pulse" cx="{cx:.0f}" cy="{cy:.0f}" r="34" fill="{col}" fill-opacity=".25"/>'
                )
            p += [
                f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="34" fill="url(#hb-icon)" stroke="{col}" stroke-width="2.5" '
                f"{'filter="url(#hb-glow)"' if tested else 'stroke-opacity=".6"'}/>",
                f'<circle class="hb-ring-active" cx="{cx:.0f}" cy="{cy:.0f}" r="40" fill="none" stroke="#FFFFFF" stroke-width="2"/>',
                f'<g transform="translate({cx - 14:.0f} {cy - 14:.0f}) scale(1.1667)" fill="none" stroke="{"#E0F2FE" if tested else "#94A3B8"}" '
                f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{icon_paths(s.category.icon)}</g>',
                f'<circle cx="{cx + 24:.0f}" cy="{cy - 24:.0f}" r="7" fill="{col}" stroke="#0A1838" stroke-width="2"/>',
                f'<text x="{cx:.0f}" y="{cy + 52:.0f}" text-anchor="middle" font-size="14" font-weight="700" fill="#F1F5F9">'
                f"{escape(s.category.label)}</text>",
                f'<text x="{cx:.0f}" y="{cy + 68:.0f}" text-anchor="middle" font-size="11.5" font-weight="600" fill="{col}">'
                f"{escape(_status_text(s))}</text>",
                "</g>",
            ]
    return p


def render_hologram(states: list[CategoryState], gender: str, interactive: bool) -> Markup:
    """The approved body map (web default and the PDF)."""
    g = gender if gender in ("male", "female") else "other"
    p = _open(g)
    p.append(_network())
    p += _hologram_figure(g, body_path(g), organ_states(states), states)
    p += _columns(states, lambda s: s.category.anchor, interactive)
    p.append("</svg>")
    return Markup("".join(p))  # noqa: S704 — static geometry + escaped labels


def render_with_figure(
    states: list[CategoryState],
    gender: str,
    interactive: bool,
    figure: str,
    anchors: dict[str, tuple[float, float]],
    credit: str = "",
) -> Markup:
    """The same stage, icons and links around another body figure (`figure`: markup in body px 400 × 700;
    `anchors`: organ → body px where its links end, for organs placed differently than in the hologram)."""
    g = gender if gender in ("male", "female") else "other"

    def anchor(s: CategoryState) -> tuple[float, float]:
        return anchors.get(s.category.organ, s.category.anchor)

    p = _open(g)
    p.append(f'<g transform="translate({BX:.0f} {BY:.0f})">{figure}')
    for s in states:  # highlight: a glowing ring where the active category's link ends
        x, y = anchor(s)
        p.append(
            f'<g class="hb-hl" data-hl="{s.key}"><circle cx="{x:.0f}" cy="{y:.0f}" r="19" fill="#FFFFFF" '
            'fill-opacity=".18" stroke="#FFFFFF" stroke-width="3" filter="url(#hb-glow-lg)"/></g>'
        )
    p.append("</g>")
    p += _columns(states, anchor, interactive)
    if credit:
        p.append(
            f'<text x="{W / 2:.0f}" y="{H - 10:.0f}" text-anchor="middle" font-size="10" fill="#94A3B8">{escape(credit)}</text>'
        )
    p.append("</svg>")
    return Markup("".join(p))  # noqa: S704 — generated geometry + escaped labels
