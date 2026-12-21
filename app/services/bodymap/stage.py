"""Body map stage (server-rendered SVG), drawn around the medical illustration. docs/specs/body-map.md.

Composition (viewBox 1000×760): dark navy stage, the medical illustration of the body in the centre
(illustrated.py), round test-category icons on both sides linked to their body system.

Colours: green = normal, red = outside range, amber = borderline, grey = not in this report.
States come only from the report's confirmed results (categories.category_states).
The pulse on out-of-range icons is a CSS animation, switched off in print and under reduced motion.
"""

from collections.abc import Callable

from markupsafe import Markup, escape

from app.services.bodymap.categories import CategoryState
from app.services.report.icons import icon_paths

W, H = 1000.0, 760.0
BX, BY = 300.0, 28.0  # body local (0..400, 0..700) → stage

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


def _defs() -> str:
    return (
        "<defs>"
        '<radialGradient id="hb-bg" cx=".5" cy=".42" r=".75"><stop offset="0" stop-color="#0E2A5C"/>'
        '<stop offset=".55" stop-color="#081A3F"/><stop offset="1" stop-color="#040B22"/></radialGradient>'
        '<radialGradient id="hb-icon" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#1E3A6E"/>'
        '<stop offset="1" stop-color="#0A1838"/></radialGradient>'
        '<filter id="hb-glow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="3.2" result="b"/>'
        '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>'
        '<filter id="hb-glow-lg" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="7" result="b"/>'
        '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>'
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


def _open() -> list[str]:
    """Stage: the <svg>, its accessible name, shared filters/gradients and the background."""
    return [
        f'<svg viewBox="0 0 {W:.0f} {H:.0f}" class="hb-svg block w-full" role="img" aria-labelledby="hb-title hb-desc">',
        '<title id="hb-title">Body map of your test categories</title>',
        '<desc id="hb-desc">Each test category is linked to the body system it relates to. Green: normal; red: outside '
        "range; amber: borderline; grey: not in this report. A blood test does not image organs.</desc>",
        _defs(),
        f'<rect width="{W:.0f}" height="{H:.0f}" rx="28" fill="url(#hb-bg)"/>',
    ]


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


def render_with_figure(
    states: list[CategoryState],
    gender: str,
    interactive: bool,
    figure: str,
    anchors: dict[str, tuple[float, float]],
    credit: str = "",
) -> Markup:
    """The stage, category icons and links around the body figure (`figure`: markup in body px 400 × 700;
    `anchors`: organ → body px where its links end; a category's own `anchor` when its organ has none)."""

    def anchor(s: CategoryState) -> tuple[float, float]:
        return anchors.get(s.category.organ, s.category.anchor)

    p = _open()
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
