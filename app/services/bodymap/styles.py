"""Body map styles the patient can switch between on the web report (the PDF always uses the hologram).

Every style shows the same thing: which body system each test category relates to, in its status colour,
with the same icons, links, chips and detail panels. Only the body figure in the middle changes.
"""

import base64
from dataclasses import dataclass

from markupsafe import Markup

from app.services.bodymap import anatomy, illustrated, mesh3d
from app.services.bodymap.categories import CategoryState
from app.services.bodymap.hologram import STATE_COLOR, organ_states, render_hologram, render_with_figure


@dataclass(frozen=True)
class BodyStyle:
    key: str
    label: str
    hint: str  # one line under the switch


STYLES: tuple[BodyStyle, ...] = (
    BodyStyle("hologram", "Hologram", "The approved body map (also used in the PDF)."),
    BodyStyle("illustration", "Medical illustration", "Real anatomy drawn as a medical illustration."),
    BodyStyle("linedrawing", "Line drawing", "Clinical line drawing of the real anatomy."),
)
DEFAULT = "hologram"
KEYS = frozenset(s.key for s in STYLES)


def render(style: str, states: list[CategoryState], gender: str, *, interactive: bool = True) -> Markup:
    """The full body map SVG in `style` (unknown style → ValueError)."""
    if style not in KEYS:
        raise ValueError(f"unknown body map style: {style}")
    if style == "hologram":
        return render_hologram(states, gender, interactive)
    organ_state = organ_states(states)
    if style == "illustration":
        figure = illustrated.illustration(gender, organ_state, STATE_COLOR)
        anchors = illustrated.illustration_anchors(gender)
        return render_with_figure(states, gender, interactive, figure, anchors, credit=anatomy.CREDIT)
    png = mesh3d.render_png(style, gender, organ_state, STATE_COLOR)
    figure = (
        f'<image href="data:image/png;base64,{base64.b64encode(png).decode()}" x="0" y="0" '
        f'width="{mesh3d.FRAME_W}" height="{mesh3d.FRAME_H}" preserveAspectRatio="none"/>'
    )
    return render_with_figure(states, gender, interactive, figure, mesh3d.anchors(), credit=anatomy.CREDIT)
