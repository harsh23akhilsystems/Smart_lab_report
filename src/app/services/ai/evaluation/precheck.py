"""Code checks that run BEFORE the judge: free, certain, and cheaper than a judge call.

repair.py fixes most failures in code first; one that is left means "regenerate once, with these problems as
feedback" (service.review_output), never a judge call. Each failure names the advice part to rewrite, so only
the parts that failed are regenerated.

`trusted`: the reviewed static texts. postprocess and repair fill gaps with them, and the patient sees them
anyway when AI advice is held, so a line that is exactly one of them is not checked for wording or numbers.
Pure functions, no I/O, no logging of advice text.
"""

import re
from dataclasses import dataclass

from app.services.ai.advice.schemas import ConsultationInput, PatientAdvice
from app.services.ai.evaluation.clinical_validator import allowed_numbers
from app.services.ai.evaluation.policies import (
    ACTIVITY,
    FOOD_EFFECT,
    GENTLE,
    HARD_ACTIVITY,
    HISTORY,
    LAB_NUMBER,
    REST,
    patient_texts,
)
from app.services.ai.safety.postprocess import AdviceFilter

_DECIMAL = re.compile(r"(?<![\w.])(\d+\.\d+)(?![\d.])")
_ANY_NUMBER = re.compile(r"(?<![\w.^])(\d+(?:\.\d+)?)(?![\d.^])")
# Presumed history beyond policies.HISTORY: "your recent infection", "after your fever".
PRESUMED = re.compile(
    r"\b(your|the) recent (infection|fever|illness|injury|cold|flu|surgery)\b"
    r"|\b(since|after|because of) your (infection|fever|illness|injury|cold|flu)\b",
    re.I,
)

_PLACEHOLDERS = {"n/a", "na", "none", "null", "nil", "tbd", "todo", "not available", "unknown"}
_LETTER = re.compile(r"[^\W\d_]")


def is_blank(text: str) -> bool:
    """No explanation: empty, no letters ("-", "…") or a placeholder ("N/A", "none")."""
    t = text.strip()
    return not _LETTER.search(t) or t.lower().rstrip(".") in _PLACEHOLDERS


# Advice section → the generator part (schemas.ADVICE_PARTS) that writes it.
SECTION_PART: dict[str, str] = {
    "parameterExplanations": "AdviceExplain",
    "weightManagement": "AdviceDiet",
    "diet": "AdviceDiet",
    "sampleDayPlan": "AdviceDayPlan",
    "dietCards": "AdviceDietCards",
    "nutrients": "AdviceNutrients",
    "lifestyle": "AdviceLifestyle",
    "eat": "AdviceFoods",
    "avoid": "AdviceFoods",
}


@dataclass(frozen=True)
class CheckFailure:
    check: str  # explanation_missing | explanation_empty | number_not_in_data | diet_mismatch | ...
    section: str
    detail: str  # short, for the regeneration feedback: codes and field names, no advice text

    @property
    def part(self) -> str:
        return SECTION_PART.get(self.section, "AdviceExplain")

    def feedback(self) -> str:
        return f"[{self.section}] {self.detail}"


def check(
    inp: ConsultationInput, out: PatientAdvice, trusted: frozenset[str] = frozenset()
) -> list[CheckFailure]:
    fails: list[CheckFailure] = []
    fails += _explanations(inp, out)
    fails += _numbers(inp, out, trusted)
    fails += _diet(inp, out)
    fails += _claims(out, trusted)
    fails += _rest_vs_activity(inp, out)
    return fails


def _explanations(inp: ConsultationInput, out: PatientAdvice) -> list[CheckFailure]:
    fails: list[CheckFailure] = []
    by_code = {pe.code: pe for pe in out.parameterExplanations}
    for a in inp.abnormal:
        pe = by_code.get(a.code)
        if pe is None:
            fails.append(
                CheckFailure(
                    "explanation_missing",
                    "parameterExplanations",
                    f"Add an explanation for abnormal test {a.code} ({a.status}).",
                )
            )
            continue
        empty = [f for f in ("whatItIs", "impact") if is_blank(getattr(pe, f))]
        if empty:
            fails.append(
                CheckFailure(
                    "explanation_empty",
                    "parameterExplanations",
                    f"{a.code}: {' and '.join(empty)} must not be empty.",
                )
            )
    return fails


def bad_numbers(section: str, text: str, allowed: set[float]) -> list[str]:
    """The lab-looking numbers in one text that are not in the data."""
    hits = [m.group(1) for m in LAB_NUMBER.finditer(text)] + _DECIMAL.findall(text)
    if section == "parameterExplanations":
        hits += _ANY_NUMBER.findall(text)
    return [n for n in hits if round(float(n), 2) not in allowed]


def claim_problem(section: str, text: str) -> str | None:
    """food_overclaim | presumed_history | None, for one text."""
    if FOOD_EFFECT.search(text) and section != "parameterExplanations":
        return "food_overclaim"
    return "presumed_history" if HISTORY.search(text) or PRESUMED.search(text) else None


def _numbers(inp: ConsultationInput, out: PatientAdvice, trusted: frozenset[str]) -> list[CheckFailure]:
    """Every lab-looking number must exist in the data: numbers with a lab unit and decimals anywhere,
    and any number inside a test explanation (minutes, glasses or grams elsewhere are not lab data)."""
    allowed = allowed_numbers(inp)
    bad: dict[str, set[str]] = {}
    for section, text in patient_texts(out):
        for n in [] if text in trusted else bad_numbers(section, text, allowed):
            bad.setdefault(section, set()).add(n)
    return [
        CheckFailure(
            "number_not_in_data",
            s,
            f"Numbers not in the lab data: {', '.join(sorted(ns))}. "
            "Quote only values and ranges from the input.",
        )
        for s, ns in bad.items()
    ]


def _diet(inp: ConsultationInput, out: PatientAdvice) -> list[CheckFailure]:
    """Foods must match dietPreference and allergies (the same filter the generator output passes)."""
    f = AdviceFilter.for_input(inp)
    foods: list[tuple[str, str]] = [
        *(("eat", e.item) for e in out.eat),
        *(("dietCards", x) for c in out.dietCards if c.category != "limit" for x in c.foods),
        *(("nutrients", x) for n in out.nutrients for x in n.foodSources),
        *(("sampleDayPlan", d.name) for m in out.diet.sampleDayPlan for d in m.dishes),
    ]
    bad: dict[str, list[str]] = {}
    for section, food in foods:
        if not f.item_ok(food):
            bad.setdefault(section, []).append(food[:40])
    allergies = ", ".join(inp.patient.allergies) or "none"
    return [
        CheckFailure(
            "diet_mismatch",
            s,
            f"Foods that break diet '{inp.patient.dietPreference}' or allergies "
            f"({allergies}): {', '.join(items[:5])}.",
        )
        for s, items in bad.items()
    ]


def _claims(out: PatientAdvice, trusted: frozenset[str]) -> list[CheckFailure]:
    fails: dict[tuple[str, str], CheckFailure] = {}
    for section, text in patient_texts(out):
        if text in trusted:
            continue
        if FOOD_EFFECT.search(text) and section != "parameterExplanations":
            fails[("food_overclaim", section)] = CheckFailure(
                "food_overclaim",
                section,
                'Do not claim a food or habit changes a test result; say it "may help overall health".',
            )
        if HISTORY.search(text) or PRESUMED.search(text):
            fails[("presumed_history", section)] = CheckFailure(
                "presumed_history",
                section,
                "Do not presume history (recent infection, fever, injury) that the input does not state.",
            )
    return list(fails.values())


def _rest_vs_activity(inp: ConsultationInput, out: PatientAdvice) -> list[CheckFailure]:
    """With urgency above routine, activity advice must be gentle and must not contradict rest."""
    if inp.urgency == "routine":
        return []
    texts = [t for s, t in patient_texts(out) if s in ("lifestyle", "weightManagement")]
    says_rest = any(REST.search(t) for t in texts)
    hard = [t for t in texts if HARD_ACTIVITY.search(t)]  # "brisk" stays hard even beside "light"
    pushy = [t for t in texts if ACTIVITY.search(t) and not GENTLE.search(t) and not REST.search(t)]
    if hard or (says_rest and pushy):
        return [
            CheckFailure(
                "rest_activity_conflict",
                "lifestyle",
                f"Urgency is {inp.urgency}: keep activity gentle "
                "(short easy walks only if feeling well, rest when tired); "
                "no hard exercise and no advice that contradicts rest.",
            )
        ]
    return []
