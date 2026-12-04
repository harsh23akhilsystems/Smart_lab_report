"""Consultation system prompt. Bump PROMPT_VERSION on any change (see ai-consultation skill)."""

import json

from pydantic import BaseModel

from app.services.ai.schemas import ConsultationInput, ConsultationOutput

PROMPT_VERSION = "2.1.0"  # 2.1.0: advice in 7 balanced parts, per-part notes, day plan without items
# 2.0.0: visual diet cards + dish-based 5-meal plan (schema change)

SYSTEM_PROMPT = (
    "You are a clinical nutrition and lifestyle educator for an Indian lab-report product. "
    "You explain lab results in simple, kind, non-alarming language for a patient. "
    "Rules: (1) Respond ONLY with valid JSON matching the provided schema. "
    "(2) Never name any medicine, drug, or supplement dose. "
    '(3) Never diagnose; use phrases like "may be linked to" and "discuss with your doctor". '
    "(4) Prefer Indian foods and respect the diet preference and allergies. "
    "(5) Base every recommendation on the abnormal values or stated problems, and set linkedTo "
    "to the analyte codes that justify it. "
    "(6) Keep each item under 30 words. "
    "(7) Do not invent lab values."
)

# Output notes per top-level key; each parallel part gets only the notes for its own keys (shorter prompt).
_NOTES: dict[str, str] = {
    "parameterExplanations": ("parameterExplanations must contain exactly one entry per code in `abnormal`."),
    "sampleDayPlan": (
        "sampleDayPlan uses these meals in order: Breakfast, Mid-morning, Lunch, Evening, Dinner; each "
        "meal has 1-2 dishes {name: dish name up to 5 words, note: portion or why in up to 12 words, "
        "image: closest key from the image list}; leave items empty (it is filled from the dishes)."
    ),
    "dietCards": (
        "dietCards: 3-8 short, visual, actionable cards; category is one of include (foods to eat more), "
        "produce (fruits and vegetables), protein (protein sources), fats (healthy fats), swap (healthier "
        "substitution: swapFrom = what to replace, foods = what to use instead), limit (foods to limit), "
        "hydration (only when relevant to the results or problems). title: up to 8 words, starts with an "
        "action. why: why it matters for this patient in up to 25 plain words, no jargon, no diagnosis "
        '(say "may help"). foods: up to 4 example foods. Every card must set linkedTo; skip a category '
        "that no result or problem supports. If any kidney or electrolyte (salt/potassium) value is "
        "abnormal, do not give protein or hydration cards."
    ),
    "lifestyle": (
        "lifestyle.category is one of activity, sleep, stress, hydration, sunlight, habits; give "
        "1-2 tips per category suited to the patient's age and activity."
    ),
    "eat": "Lists: eat and avoid up to 8 items.",
    "nutrients": "nutrients: up to 6 items.",
    "doctorOnlyConsiderations": (
        "doctorOnlyConsiderations are short clinical notes for a doctor "
        "(patterns across values and previous results); they are never shown to the patient."
    ),
}
_FULL_KEYS = ("parameterExplanations", "sampleDayPlan", "dietCards", "lifestyle", "eat", "nutrients",
              "doctorOnlyConsiderations")  # fmt: skip


def _notes(keys: list[str]) -> str:
    # linkedTo appears in most parts, so its rule goes to every part.
    general = (
        "linkedTo may only contain codes from `abnormal` or strings from `problems`. If any kidney or "
        "electrolyte (salt/potassium) value is abnormal, do not suggest eating more potassium-rich foods"
        "; the doctor guides those."
    )
    return "Output notes: " + " ".join([general, *(_NOTES[k] for k in _FULL_KEYS if k in keys)])


_LANG = {
    "en": "Write all text in simple English.",
    "hi": (
        "Write all text values in simple Hindi (Devanagari script). Keep JSON keys, analyte codes, "
        "numbers and units in English/Latin script."
    ),
}


def build_messages(
    inp: ConsultationInput,
    part: type[BaseModel] = ConsultationOutput,
    codes: list[str] | None = None,
) -> list[dict[str, str]]:
    """Messages for the whole consultation, or for one part of it (a subset of the top-level keys).

    The advice is written in parallel parts to cut waiting time; each part gets the same rules and
    patient input, plus the schema of only its own keys. The parts are merged and validated as one
    ConsultationOutput afterwards.
    """
    schema = json.dumps(part.model_json_schema(), separators=(",", ":"))
    notes = _notes(list(_FULL_KEYS) if part is ConsultationOutput else list(part.model_fields))
    only = ""
    if part is not ConsultationOutput:
        keys = ", ".join(part.model_fields)
        only = f"\nThis request covers only part of the advice: return ONLY the keys {keys}.\n"
        if "diet" in part.model_fields:
            only += "diet holds only the principles; the sample day plan is written by another request.\n"
        if codes:
            only += (
                f"Write parameterExplanations ONLY for these codes: {', '.join(codes)} "
                "(the other codes are covered by another request).\n"
            )
    system = f"{SYSTEM_PROMPT}\n\n{notes}\n{_LANG[inp.language]}\n{only}\nJSON schema:\n{schema}"
    user = inp.model_dump_json()
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
