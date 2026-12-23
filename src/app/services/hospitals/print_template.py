"""PDF printing formats: pre-printed letterhead, plain white paper, or a custom format.

One validated model, `PrintTemplate`, describes every format. The PDF export (src/app/services/pdf/export.py)
and the print templates read only `layout()` and the `show_*` switches: there is no hospital-specific code.

Measurements are millimetres on A4 (210 × 297 mm). Every number is bounded, so a saved or typed setting can
never push the report off the page or behind a pre-printed header.
"""

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import Field, ValidationError, field_validator

from app.schemas.common import CamelModel

TemplateKind = Literal["letterhead", "plain", "custom"]
CoverStyle = Literal["brand", "white", "none"]


class PrintTemplate(CamelModel):
    kind: TemplateKind = "plain"
    show_hospital_logo: bool = True
    show_lab_logo: bool = False
    show_hospital_name: bool = True
    show_lab_name: bool = True
    show_accreditation: bool = True
    show_contact: bool = True  # address, phone, email, website
    # Cover: "brand" = full-colour first page, "white" = title page that prints inside the margins,
    # "none" = no cover. The full-colour back page only prints with a "brand" cover.
    cover_style: CoverStyle = "brand"
    show_back_cover: bool = True
    top_mm: float = Field(default=7, ge=5, le=90)  # blank space kept at the top (pre-printed header)
    bottom_mm: float = Field(default=6, ge=5, le=60)  # blank space kept at the bottom (pre-printed footer)
    side_mm: float = Field(default=14, ge=8, le=30)
    logo_height_mm: float = Field(default=12, ge=8, le=30)
    logo_align: Literal["left", "center", "right"] = "left"
    header_note: str = Field(default="", max_length=120)
    footer_note: str = Field(default="", max_length=160)

    @field_validator("header_note", "footer_note")
    @classmethod
    def _one_line(cls, v: str) -> str:
        return " ".join(v.split())  # no line breaks or control characters in the page header/footer


LETTERHEAD = PrintTemplate(
    kind="letterhead",
    show_hospital_logo=False,
    show_lab_logo=False,
    show_hospital_name=False,
    show_lab_name=False,
    show_accreditation=False,
    show_contact=False,
    cover_style="white",
    show_back_cover=False,
    top_mm=45,
    bottom_mm=25,
)
PLAIN = PrintTemplate(kind="plain")
PRESETS: dict[str, PrintTemplate] = {"letterhead": LETTERHEAD, "plain": PLAIN, "custom": PLAIN}


def preset(kind: str) -> PrintTemplate:
    base = PRESETS.get(kind, PLAIN)
    return base.model_copy(update={"kind": kind if kind in PRESETS else "plain"})


def resolve(kind: str, overrides: dict[str, Any] | None = None) -> PrintTemplate:
    """The preset for `kind` with the given fields changed (validated again).

    Letterhead keeps every hospital detail off the page whatever is sent: only its margins can change.
    Plain paper always prints the full branding. Only "custom" honours every switch.
    """
    base = preset(kind)
    data = base.model_dump()
    if overrides:
        allowed = set(PrintTemplate.model_fields)
        if kind == "letterhead":
            allowed = {"top_mm", "bottom_mm", "side_mm", "header_note", "footer_note"}
        elif kind == "plain":
            allowed = {"side_mm", "header_note", "footer_note"}
        for key, value in overrides.items():
            name = _field_name(key)
            if name in allowed and name != "kind":
                data[name] = value
    return PrintTemplate.model_validate(data)


def _field_name(key: str) -> str:
    """camelCase or snake_case key → field name."""
    for name, f in PrintTemplate.model_fields.items():
        if key in (name, f.alias):
            return name
    return key


def from_stored(data: dict[str, Any] | None) -> PrintTemplate | None:
    """A template saved in the database; None when it is missing or no longer valid."""
    if not data:
        return None
    try:
        return PrintTemplate.model_validate(data)
    except ValidationError:
        return None


@dataclass(frozen=True)
class Layout:
    """Where things go on a body page (mm). Computed, never stored."""

    top_reserved: float  # blank area for a pre-printed header
    bottom_reserved: float
    side: float
    header_h: float  # running header strip (branding and/or patient line)
    footer_h: float
    margin_top: float  # body page margins handed to the PDF renderer
    margin_bottom: float
    branded_header: bool  # the header shows hospital branding (logo / name / lab / accreditation)


LEGACY_HEADER_MM = 10.0  # the standard Smart Lab header (reports without a hospital)
FOOTER_MM = 8.0


def layout(t: PrintTemplate, *, has_brand: bool, has_accreditation: bool = False) -> Layout:
    """Body page layout for a template. Without a hospital this reproduces the standard 22 / 18 mm margins."""
    branded = has_brand and (t.show_hospital_logo or t.show_hospital_name or t.show_lab_name)
    header = LEGACY_HEADER_MM
    if branded:
        header = max(LEGACY_HEADER_MM, (t.logo_height_mm + 2) if t.show_hospital_logo else 0)
        if t.show_accreditation and has_accreditation:
            header += 4
    if t.header_note:
        header += 4
    footer = FOOTER_MM
    if has_brand and t.show_contact:
        footer += 4.5
    if t.footer_note:
        footer += 4
    return Layout(
        top_reserved=t.top_mm,
        bottom_reserved=t.bottom_mm,
        side=t.side_mm,
        header_h=header,
        footer_h=footer,
        margin_top=t.top_mm + header + 5,
        margin_bottom=t.bottom_mm + footer + 4,
        branded_header=branded,
    )
