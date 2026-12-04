"""The fixed report structure. Order never changes. See docs/specs/report-template.md.

Changing this tuple is a product decision (report-section skill). tests/unit/test_sections_and_static.py
pins it. Each report shows these in this order; "weight" only when height and weight are known, and the
visible numbers are then renumbered without gaps (`sections_for`).
"""

from dataclasses import dataclass, replace
from typing import Literal

Source = Literal["template", "static", "rules", "rules+ai", "ai", "doctor"]


@dataclass(frozen=True, slots=True)
class SectionSpec:
    number: int  # number shown to the reader (renumbered per report when a section is left out)
    key: str
    source: Source
    file_no: int = 0  # template file number; 0 = same as `number`

    @property
    def fileno(self) -> int:
        return self.file_no or self.number

    @property
    def template(self) -> str:
        return f"report/sections/{self.fileno:02d}_{self.key}.html"

    @property
    def anchor(self) -> str:
        return f"s-{self.key}"


SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec(1, "cover", "template"),
    SectionSpec(2, "contents", "template"),  # right after the cover; entries adapt to the report
    SectionSpec(3, "how_to_read", "static"),
    SectionSpec(4, "overview", "rules"),
    SectionSpec(5, "body_map", "rules"),
    SectionSpec(6, "oor_summary", "rules"),
    SectionSpec(7, "oor_details", "rules+ai"),
    SectionSpec(8, "detailed_results", "rules"),
    SectionSpec(9, "weight", "rules+ai"),
    SectionSpec(10, "diet", "ai"),
    SectionSpec(11, "nutrients", "ai"),
    SectionSpec(12, "eat_avoid", "ai"),
    SectionSpec(13, "lifestyle", "ai"),
    # 14 "prescription" was removed from the report at the owner's request (2026-12-03).
    SectionSpec(15, "followups", "rules"),
    SectionSpec(16, "references", "static"),
    SectionSpec(17, "disclaimer", "static"),
    SectionSpec(18, "back_cover", "template"),
)
# Shown only when the patient's height and weight are known (owner's request, 2026-12-03).
OPTIONAL_SECTIONS: frozenset[str] = frozenset({"weight"})

# Sections whose AI-based guidance is replaced by a notice for pregnancy / under-18.
GUIDANCE_SECTIONS: frozenset[str] = frozenset({"weight", "diet", "nutrients", "eat_avoid", "lifestyle"})
# Print body = everything except the covers (rendered as separate full-bleed pages).
BODY_SECTIONS: tuple[SectionSpec, ...] = tuple(s for s in SECTIONS if s.key not in ("cover", "back_cover"))


def sections_for(*, has_height_weight: bool) -> tuple[SectionSpec, ...]:
    """The sections of ONE report, numbered 1, 2, 3 … with no gaps (template files keep their number)."""
    keep = [s for s in SECTIONS if s.key != "weight" or has_height_weight]
    return tuple(replace(s, number=i, file_no=s.fileno) for i, s in enumerate(keep, start=1))


def body_of(sections: tuple[SectionSpec, ...]) -> tuple[SectionSpec, ...]:
    return tuple(s for s in sections if s.key not in ("cover", "back_cover"))
