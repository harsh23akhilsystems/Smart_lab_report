"""Fixed body-map hotspots (docs/specs/body-map.md). Coordinates use the SVG viewBox x 0..400, y 0..690.

Marker positions sit on the organ shapes drawn in render.py.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Region:
    key: str
    label: str
    x: int
    y: int
    side: Literal["left", "right"]


REGIONS: tuple[Region, ...] = (
    Region("brain_nerves", "Brain & Nerves", 200, 46, "left"),
    Region("skin_hair", "Skin & Hair", 222, 22, "right"),
    Region("thyroid", "Thyroid", 200, 121, "right"),
    Region("lungs", "Lungs", 172, 198, "left"),
    Region("heart", "Heart & Vessels", 211, 204, "right"),
    Region("liver", "Liver", 180, 259, "left"),
    Region("stomach_gut", "Stomach & Gut", 229, 268, "right"),
    Region("pancreas", "Pancreas (Blood sugar)", 212, 294, "right"),
    Region("kidneys", "Kidneys", 176, 320, "left"),
    Region("blood", "Blood", 127, 262, "left"),
    Region("bones_joints", "Bones & Joints", 172, 505, "left"),
)

REGION_KEYS: frozenset[str] = frozenset(r.key for r in REGIONS)
