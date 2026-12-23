"""The doctor's edits to the patient advice (Doctor Dashboard → "Advice" form).

Turns the form text back into a validated ConsultationOutput, keeping each item's image and linked
results from the AI version with the same title. Doctor text is not filtered (the doctor may
override), but the medicine guard still reports anything that looks like a medicine or dose.
"""

from collections.abc import Mapping
from typing import Any

from app.services.ai.advice.schemas import (
    DIET_CARD_ORDER,
    LIFESTYLE_ORDER,
    MEAL_SLOTS,
    ConsultationOutput,
    DietCard,
)
from app.services.ai.safety.guard import has_medicine

# Fields the doctor can edit; a change in any of them makes a new, doctor-edited consultation.
EDITABLE_FIELDS = ("weightManagement", "diet", "dietCards", "eat", "avoid", "lifestyle")


def _lines(text: str) -> list[str]:
    return [x.strip() for x in text.splitlines() if x.strip()]


def _pairs(text: str) -> list[tuple[str, str]]:
    """'item :: reason' per line."""
    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        a, _, b = line.partition("::")
        out.append((a.strip()[:120], b.strip()[:300]))
    return out


def diet_cards_from_form(
    text: str, old_cards: dict[str, DietCard], links_p: dict[str, list[str]]
) -> list[dict[str, Any]]:
    """Doctor-edited cards: 'category :: title :: why :: food, food :: swap-from' per line.

    Unknown categories become "include". Image and linked results are kept from the AI card with the
    same title (doctor edits are not re-filtered: the doctor may override).
    """
    cards = []
    for line in text.splitlines():
        parts = [x.strip() for x in line.split("::")]
        if len(parts) < 3 or not parts[1]:
            continue
        cat = parts[0].lower() if parts[0].lower() in DIET_CARD_ORDER else "include"
        foods = [f.strip()[:60] for f in (parts[3] if len(parts) > 3 else "").split(",") if f.strip()][:6]
        prev = old_cards.get(parts[1].lower())
        cards.append(
            {
                "category": cat,
                "title": parts[1][:120],
                "why": parts[2][:300],
                "foods": foods,
                "swapFrom": (parts[4] if len(parts) > 4 else "")[:80] if cat == "swap" else "",
                "image": prev.image if prev else "plate",
                "linkedTo": prev.linkedTo if prev else links_p.get(parts[1].lower(), []),
            }
        )
    return cards


def _meals(form: Mapping[str, str], old: ConsultationOutput) -> list[dict[str, Any]]:
    """'dish :: note; dish :: note' per meal slot."""
    old_dishes = {d.name.lower(): d for m in old.diet.sampleDayPlan for d in m.dishes}
    meals = []
    for n, slot in enumerate(MEAL_SLOTS):
        dishes = []
        for part in form.get(f"meal_{n}", "").split(";"):
            name, _, note = (x.strip() for x in part.partition("::"))
            if name:
                prev = old_dishes.get(name.lower())
                image = prev.image if prev else "plate"  # "plate" → picked from the dish name when shown
                dishes.append({"name": name[:80], "note": note[:120], "image": image})
        meals.append({"meal": slot, "items": [d["name"] for d in dishes], "dishes": dishes})
    return meals


def advice_from_form(form: Mapping[str, str], old: ConsultationOutput) -> ConsultationOutput:
    """The edited advice. Doctor-only considerations and explanations are kept from `old`."""
    links_p = {p.title.lower(): p.linkedTo for p in old.diet.principles}
    links_e = {e.item.lower(): e.linkedTo for e in old.eat}
    links_a = {e.item.lower(): e.linkedTo for e in old.avoid}
    data = old.model_dump()
    data["weightManagement"] = {
        "summary": form.get("weight_summary", "").strip()[:400],
        "tips": _lines(form.get("weight_tips", "")),
    }
    data["diet"] = {"principles": [], "sampleDayPlan": _meals(form, old)}  # cards replace the old principles
    data["dietCards"] = diet_cards_from_form(
        form.get("diet_cards", ""), {c.title.lower(): c for c in old.dietCards}, links_p
    )
    data["eat"] = [
        {"item": a, "reason": b, "linkedTo": links_e.get(a.lower(), [])}
        for a, b in _pairs(form.get("eat", ""))
    ]
    data["avoid"] = [
        {"item": a, "reason": b, "linkedTo": links_a.get(a.lower(), [])}
        for a, b in _pairs(form.get("avoid", ""))
    ]
    data["lifestyle"] = [
        {"category": c, "tip": x} for c in LIFESTYLE_ORDER for x in _lines(form.get(f"life_{c}", ""))
    ]
    return ConsultationOutput.model_validate(data)


def patient_strings(o: ConsultationOutput) -> list[str]:
    s = [o.weightManagement.summary, *o.weightManagement.tips]
    s += [p.title + " " + p.detail for p in o.diet.principles]
    s += [i for m in o.diet.sampleDayPlan for i in m.items]
    s += [d.name + " " + d.note for m in o.diet.sampleDayPlan for d in m.dishes]
    s += [" ".join([c.title, c.why, c.swapFrom, *c.foods]) for c in o.dietCards]
    s += [e.item + " " + e.reason for e in [*o.eat, *o.avoid]]
    s += [t.tip for t in o.lifestyle]
    return s


def medicine_warnings(o: ConsultationOutput) -> list[str]:
    """Doctor text that looks like a medicine or dose (shown as a warning, not removed)."""
    return [text[:80] for text in patient_strings(o) if has_medicine(text)]


def changed_fields(old: ConsultationOutput, new: ConsultationOutput) -> list[str]:
    return [k for k in EDITABLE_FIELDS if getattr(old, k) != getattr(new, k)]
