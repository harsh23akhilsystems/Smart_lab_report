"""Test categories shown around the hologram body map (docs/specs/body-map.md).

Every catalog analyte belongs to exactly one category (tests/unit/test_hologram.py enforces this).
A category's state comes only from the confirmed results in the report:
worst status of its tested analytes, or "not_tested" when none of its tests are in the report.
Anchors are in body coordinates (x 0..400, y 0..700); they mark the body system the markers relate to.
"""

from dataclasses import dataclass, field
from typing import Literal

from app.services.rules.models import OUT_OF_RANGE, SEVERITY_RANK, EvaluatedResult, Status

Side = Literal["left", "right"]
State = Literal["critical", "abnormal", "borderline", "normal", "not_tested"]


@dataclass(frozen=True, slots=True)
class Category:
    key: str
    label: str
    icon: str  # key in app.services.report.icons
    codes: tuple[str, ...]
    anchor: tuple[float, float]
    side: Side
    organ: str  # organ shape highlighted in the body (hologram.ORGANS)


CATEGORIES: tuple[Category, ...] = (
    # ── left column (top → bottom) ──
    Category("b12", "Vitamin B12", "zap", ("B12", "FOLATE"), (200, 44), "left", "brain"),
    Category("thyroid", "Thyroid", "thyroid", ("TSH", "FT3", "FT4", "T3", "T4", "ANTITPO"), (200, 121), "left", "thyroid"),
    Category("liver", "Liver", "liver", ("AST", "ALT", "AST_ALT", "GGT", "ALP", "BILT", "BILD", "BILI", "TP", "ALB", "GLOB", "AG"),
             (176, 258), "left", "liver"),
    Category("cbc", "CBC", "droplet", ("HB", "RBC", "HCT", "MCV", "MCH", "MCHC", "RDW", "WBC", "NEUT", "LYMPH", "MONO", "EOS",
                                       "BASO", "PLT", "MPV"), (128, 268), "left", "vessels_left"),
    Category("kidney", "Kidney", "kidney", ("CREAT", "EGFR", "UREA", "BUN", "BUN_CREAT", "URIC"), (176, 322), "left", "kidney_left"),
    Category("urine", "Urine", "tube", ("U_PH", "U_SG", "U_PROTEIN", "U_GLUCOSE", "U_KETONES", "U_BLOOD", "U_PUS", "U_RBC",
                                        "U_EPI", "UACR"), (200, 372), "left", "bladder"),
    Category("vitd", "Vitamin D", "sun", ("VITD",), (176, 452), "left", "bones"),
    # ── right column (top → bottom) ──
    Category("lipid", "Lipid Profile", "heart", ("TC", "TG", "HDL", "LDL", "VLDL", "NONHDL", "TC_HDL", "LDL_HDL"),
             (212, 204), "right", "heart"),
    Category("hscrp", "hs-CRP & Heart Risk", "activity", ("HSCRP", "APOA1", "APOB", "APOB_APOA1", "LPA"), (204, 240),
             "right", "aorta"),
    Category("iron", "Iron Studies", "shield", ("IRON", "TIBC", "UIBC", "TSAT", "FERRITIN"), (272, 268), "right", "vessels_right"),
    Category("glucose", "Glucose", "flame", ("FBS", "PPBS", "RBS"), (214, 290), "right", "pancreas"),
    Category("hba1c", "HbA1c", "target", ("HBA1C",), (232, 298), "right", "pancreas"),
    Category("electrolytes", "Electrolytes", "zap", ("NA", "K", "CL", "CA", "PHOS"), (224, 322), "right", "kidney_right"),
    Category("esr", "ESR (Inflammation)", "flame", ("ESR", "CRP"), (226, 505), "right", "joints"),
)  # fmt: skip

CATEGORY_BY_CODE: dict[str, str] = {code: c.key for c in CATEGORIES for code in c.codes}


@dataclass
class CategoryState:
    category: Category
    state: State
    results: list[EvaluatedResult] = field(default_factory=list)
    abnormal: int = 0
    borderline: int = 0

    @property
    def key(self) -> str:
        return self.category.key

    @property
    def tested(self) -> int:
        return len(self.results)

    @property
    def status(self) -> str:
        """Status token used by pills/colours (NORMAL / BORDERLINE / HIGH / CRITICAL / not_tested)."""
        return {
            "critical": "CRITICAL",
            "abnormal": "HIGH",
            "borderline": "BORDERLINE",
            "normal": "NORMAL",
            "not_tested": "not_tested",
        }[self.state]


def category_states(results: list[EvaluatedResult]) -> list[CategoryState]:
    by_cat: dict[str, list[EvaluatedResult]] = {}
    for r in results:
        key = CATEGORY_BY_CODE.get(r.code)
        if key:
            by_cat.setdefault(key, []).append(r)
    out = []
    for c in CATEGORIES:
        rs = by_cat.get(c.key, [])
        abn = sum(r.status in OUT_OF_RANGE for r in rs)
        bl = sum(r.status == Status.BORDERLINE for r in rs)
        if not rs:
            state: State = "not_tested"
        elif any(r.status == Status.CRITICAL for r in rs):
            state = "critical"
        elif abn:
            state = "abnormal"
        elif bl:
            state = "borderline"
        else:
            state = "normal"
        rs_sorted = sorted(rs, key=lambda r: -SEVERITY_RANK[r.status])
        out.append(CategoryState(category=c, state=state, results=rs_sorted, abnormal=abn, borderline=bl))
    return out
