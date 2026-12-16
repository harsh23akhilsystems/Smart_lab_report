"""Analyte catalog: loading, validation, name and unit normalisation.

See docs/specs/rules-engine.md §1. The catalog is validated at load time; invalid = bug.
"""

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.bodymap.regions import REGION_KEYS

CATALOG_PATH = Path(__file__).resolve().parents[2] / "data" / "analytes.json"

Group = Literal[
    "cbc",
    "diabetes",
    "lipid",
    "liver",
    "kidney",
    "electrolytes",
    "thyroid",
    "vitamins",
    "iron",
    "inflammation",
    "cardiac_risk",
    "urine",
    "other",
]
Direction = Literal["both", "high_bad", "low_bad"]
Gender = Literal["any", "male", "female"]
Trigger = Literal["CRITICAL", "HIGH", "LOW", "BORDERLINE"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RefRange(_Strict):
    gender: Gender
    ageMin: float = 0
    ageMax: float = 200
    low: float | None
    high: float | None

    @model_validator(mode="after")
    def _check(self) -> "RefRange":
        if self.low is None and self.high is None:
            raise ValueError("range needs low and/or high")
        if self.low is not None and self.high is not None and self.low >= self.high:
            raise ValueError(f"low {self.low} >= high {self.high}")
        return self


class UnitConversion(_Strict):
    from_: str = Field(alias="from")
    factor: float
    offset: float = 0.0


class FollowUpRule(_Strict):
    when: list[Trigger]
    test: str
    timing: str
    reason: str
    skipIfPresent: list[str] = []


class Analyte(_Strict):
    code: str = Field(pattern=r"^[A-Z0-9_]+$")
    displayName: str
    synonyms: list[str]
    group: Group
    bodyRegion: str
    defaultUnit: str
    unitAliases: list[str] = []
    unitConversions: list[UnitConversion] = []
    referenceRanges: list[RefRange]
    borderlineLow: float | None = None
    borderlineHigh: float | None = None
    criticalLow: float | None = None
    criticalHigh: float | None = None
    plausibleMin: float
    plausibleMax: float
    direction: Direction = "both"
    qualitative: bool = False
    importance: float | None = None
    followUpTests: list[FollowUpRule] = []
    staticDescription: str
    staticImpactHigh: str
    staticImpactLow: str

    @model_validator(mode="after")
    def _check(self) -> "Analyte":
        if self.bodyRegion not in REGION_KEYS:
            raise ValueError(f"{self.code}: unknown bodyRegion {self.bodyRegion!r}")
        if not self.qualitative and not self.referenceRanges:
            raise ValueError(f"{self.code}: numeric analyte needs referenceRanges")
        if not self.qualitative and not any(r.gender == "any" for r in self.referenceRanges):
            raise ValueError(f"{self.code}: needs an 'any' gender range as fallback")
        return self

    def range_for(self, gender: str, age: float) -> RefRange | None:
        """Most specific matching range: exact gender first, then 'any'."""
        g = gender if gender in ("male", "female") else "any"
        for want in (g, "any"):
            for rr in self.referenceRanges:
                if rr.gender == want and rr.ageMin <= age <= rr.ageMax:
                    return rr
        return None


class Catalog(_Strict):
    version: str
    analytes: list[Analyte]

    @model_validator(mode="after")
    def _unique(self) -> "Catalog":
        codes: set[str] = set()
        names: dict[str, str] = {}
        for a in self.analytes:
            if a.code in codes:
                raise ValueError(f"duplicate code {a.code}")
            codes.add(a.code)
            for n in {normalize_name(x) for x in (a.code, a.displayName, *a.synonyms)}:
                if n in names and names[n] != a.code:
                    raise ValueError(f"name {n!r} used by {names[n]} and {a.code}")
                names[n] = a.code
        for a in self.analytes:
            for fu in a.followUpTests:
                for c in fu.skipIfPresent:
                    if c not in codes:
                        raise ValueError(f"{a.code}: skipIfPresent references unknown code {c}")
        return self

    def by_code(self) -> dict[str, Analyte]:
        return {a.code: a for a in self.analytes}

    def order(self) -> dict[str, int]:
        return {a.code: i for i, a in enumerate(self.analytes)}

    def name_index(self) -> dict[str, str]:
        idx: dict[str, str] = {}
        for a in self.analytes:
            for n in (a.code, a.displayName, *a.synonyms):
                idx[normalize_name(n)] = a.code
        return idx


# ─────────────── normalisation helpers ───────────────

_METHOD_SUFFIX = re.compile(
    r"\((?:clia|eclia|cmia|hplc|elisa|calculated|calc|serum|plasma|whole blood|edta|"
    r"ifcc|ngsp|direct|enzymatic|photometry|spectrophotometry)\)",
    re.I,
)


def normalize_name(name: str) -> str:
    s = _METHOD_SUFFIX.sub(" ", name.lower())
    s = re.sub(r",\s*(serum|plasma|whole blood|edta)\b", " ", s)
    s = s.replace("haemo", "hemo").replace("γ", "gamma")
    s = re.sub(r"[^a-z0-9%/:()+\- ]+", " ", s)
    s = re.sub(r"[\s\-]+", " ", s).strip()
    return s


# Common OCR misreads of "µ" as "p" in units that have no real "p" form.
_OCR_UNIT_FIXES = {"piu/ml": "uiu/ml"}


# Unit words as printed by labs or copied by the AI reader → symbol form.
_UNIT_WORDS = (
    (r"\bper\s*cent\b|\bpercent(age)?\b|\bpct\b", "%"),
    (r"\bmicrograms?\b", "ug"),
    (r"\bmilligrams?\b", "mg"),
    (r"\bnanograms?\b", "ng"),
    (r"\bpicograms?\b", "pg"),
    (r"\bgrams?\b", "g"),
    (r"\bdeci\s*litre?s?\b|\bdeciliters?\b", "dl"),
    (r"\bmilli\s*litre?s?\b|\bmilliliters?\b", "ml"),
    (r"\blitre?s?\b|\bliters?\b", "l"),
    (r"\bunits\b", "u"),
    (r"\s+per\s+", "/"),
)


def canon_unit(unit: str | None) -> str:
    if not unit:
        return ""
    u = unit.strip().lower()
    for pat, rep in _UNIT_WORDS:
        u = re.sub(pat, rep, u)
    u = u.replace("µ", "u").replace("μ", "u").replace("mcg", "ug")
    u = re.sub(r"\s+", "", u)
    u = u.replace("cumm", "ul").replace("cu.mm", "ul").replace("mm3", "ul").replace("mm^3", "ul")
    u = u.replace("micro", "u").replace("²", "2")
    # Count units as labs print them: 10³/µL, x 10³/µL, 10*3/uL, 10e3/uL, /cmm → 10^3/ul, /ul
    u = u.replace("³", "^3").replace("⁹", "^9").replace("⁶", "^6")
    u = re.sub(r"^[x×*]?10(?:\*|e|\^)?(\d)(?=/)", r"10^\1", u)
    u = re.sub(r"cmm$", "ul", u)
    return _OCR_UNIT_FIXES.get(u, u)


class Converted(BaseModel):
    value: float
    unit: str
    converted: bool
    factor: float
    offset: float
    unit_known: bool


def to_default_unit(a: Analyte, value: float, unit: str | None) -> Converted:
    """Convert to the analyte's default unit. Unknown unit → unchanged, unit_known=False."""
    cu = canon_unit(unit)
    same = {canon_unit(a.defaultUnit), *(canon_unit(x) for x in a.unitAliases)}
    if cu == "" or cu in same:
        return Converted(
            value=value,
            unit=a.defaultUnit,
            converted=False,
            factor=1.0,
            offset=0.0,
            unit_known=True,
        )
    for c in a.unitConversions:
        if canon_unit(c.from_) == cu:
            return Converted(
                value=value * c.factor + c.offset,
                unit=a.defaultUnit,
                converted=True,
                factor=c.factor,
                offset=c.offset,
                unit_known=True,
            )
    return Converted(value=value, unit=unit or "", converted=False, factor=1.0, offset=0.0, unit_known=False)


@lru_cache(maxsize=1)
def load_catalog(path: Path = CATALOG_PATH) -> Catalog:
    return Catalog.model_validate(json.loads(path.read_text(encoding="utf-8")))
