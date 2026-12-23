"""Static consultation content assembled per abnormal analyte when AI is unavailable or invalid.

Source: content/fallbacks/consultation.json + catalog static* texts. Always passes the same
postprocess() filters as AI output (diet, allergies, caps).
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.config import PROJECT_ROOT
from app.services.ai.advice.schemas import (
    ConsultationInput,
    ConsultationOutput,
    DietCard,
    DietPrinciple,
    FoodItem,
    LifestyleTip,
    MealPlan,
    Nutrient,
    ParameterExplanation,
    WeightManagement,
)
from app.services.rules.catalog import load_catalog

FALLBACK_PATH = PROJECT_ROOT / "content" / "fallbacks" / "consultation.json"


@lru_cache(maxsize=1)
def load_fallback_content(path: Path = FALLBACK_PATH) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _dedupe(items: list[Any], key: str) -> list[Any]:
    seen, out = set(), []
    for it in items:
        k = getattr(it, key).lower()
        if k not in seen:
            seen.add(k)
            out.append(it)
    return out


def _interleave(lists: list[list[Any]]) -> list[Any]:
    out: list[Any] = []
    for i in range(max((len(x) for x in lists), default=0)):
        out.extend(x[i] for x in lists if i < len(x))
    return out


def fallback_explanation(code: str, status: str, value: float | None) -> ParameterExplanation:
    """Static explanation for one abnormal analyte (also used per-slot when AI text is missing)."""
    fb = load_fallback_content()
    an = load_catalog().by_code()[code]
    direction = "LOW" if status == "LOW" else "HIGH"
    if status == "CRITICAL" and value is not None and an.criticalLow is not None:
        direction = "LOW" if value <= an.criticalLow else "HIGH"
    grp = fb["codes"].get(code) or fb["groups"].get(an.group, {})
    return ParameterExplanation(
        code=code,
        whatItIs=an.staticDescription,
        impact=an.staticImpactLow if direction == "LOW" else an.staticImpactHigh,
        commonCauses=list(grp.get("causes", {}).get(direction, [])),
        doctorQuestions=list(grp.get("questions", [])),
    )


def build_fallback(inp: ConsultationInput, goal: str) -> ConsultationOutput:
    fb = load_fallback_content()
    cat = load_catalog().by_code()

    # Collect content blocks in a stable order: per-code overrides, then groups, then general.
    blocks: list[tuple[dict[str, Any], list[str]]] = []
    group_codes: dict[str, list[str]] = {}
    for a in inp.abnormal:
        if a.code in fb["codes"]:
            blocks.append((fb["codes"][a.code], [a.code]))
        group_codes.setdefault(cat[a.code].group, []).append(a.code)
    for g, codes in group_codes.items():
        if g in fb["groups"]:
            blocks.append((fb["groups"][g], codes))
    blocks.append((fb["general"], []))

    explanations = [fallback_explanation(a.code, a.status, a.value) for a in inp.abnormal]

    # Interleave blocks (round-robin) so list caps keep something for every condition.
    principles = _interleave(
        [[DietPrinciple(**p, linkedTo=c) for p in b.get("principles", [])] for b, c in blocks]
    )
    nutrients = _interleave([[Nutrient(**n, linkedTo=c) for n in b.get("nutrients", [])] for b, c in blocks])
    # Diet cards: postprocess() keeps only linked ones (general cards only when nothing is abnormal),
    # applies the diet/allergy filters and the doctor-guided kidney/electrolyte rule.
    diet_cards = _interleave(
        [[DietCard(**dc, linkedTo=c) for dc in b.get("dietCards", [])] for b, c in blocks]
    )
    eat = _interleave([[FoodItem(**e, linkedTo=c) for e in b.get("eat", [])] for b, c in blocks])
    avoid = _interleave([[FoodItem(**v, linkedTo=c) for v in b.get("avoid", [])] for b, c in blocks])

    older = (inp.patient.age or 0) >= 60
    lifestyle = [
        LifestyleTip(category=t["category"], tip=t.get("olderTip", t["tip"]) if older else t["tip"])
        for t in fb["lifestyle"]
    ]
    plan = fb["mealPlans"].get(inp.patient.dietPreference, fb["mealPlans"]["veg"])
    w = fb["weight"].get(goal, fb["weight"]["maintain"])

    return ConsultationOutput(
        parameterExplanations=explanations,
        weightManagement=WeightManagement(summary=w["summary"], tips=list(w["tips"])),
        diet={  # pydantic coerces the dict
            "principles": _dedupe(principles, "title"),
            "sampleDayPlan": [MealPlan(**m) for m in plan],
        },
        dietCards=_dedupe(diet_cards, "title"),
        nutrients=_dedupe(nutrients, "nutrient"),
        eat=_dedupe(eat, "item"),
        avoid=_dedupe(avoid, "item"),
        lifestyle=lifestyle,
        doctorOnlyConsiderations=[],
    )
