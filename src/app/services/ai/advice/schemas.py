"""Strict contract for the AI consultation output. See docs/specs/ai-consultation.md §4.

`extra="forbid"` everywhere: unknown keys fail validation and trigger the corrective retry.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

LifestyleCategory = Literal["activity", "sleep", "stress", "hydration", "sunlight", "habits"]
LIFESTYLE_ORDER: tuple[LifestyleCategory, ...] = (
    "activity",
    "sleep",
    "stress",
    "hydration",
    "sunlight",
    "habits",
)
MEAL_SLOTS: tuple[str, ...] = (
    "Breakfast",
    "Mid-morning",
    "Lunch",
    "Evening",
    "Dinner",
)


# Diet cards (section 10). Display order of the categories:
DietCardCategory = Literal["include", "produce", "protein", "fats", "swap", "limit", "hydration"]
DIET_CARD_ORDER: tuple[DietCardCategory, ...] = (
    "include",
    "produce",
    "protein",
    "fats",
    "swap",
    "limit",
    "hydration",
)
# Food illustrations available in src/app/services/report/food_art.py (a test checks every key has art).
FoodImage = Literal[
    "dal", "roti", "rice", "oats", "millet", "vegetables", "leafy_greens", "salad", "fruit_bowl",
    "apple", "banana", "citrus", "nuts", "seeds", "curd", "milk", "paneer", "egg", "fish",
    "chicken", "tofu", "legumes", "sprouts", "water", "tea", "oil", "sweets", "fried_snack",
    "sugary_drink", "salt", "plate",
]  # fmt: skip


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ParameterExplanation(_S):
    code: str
    whatItIs: str
    impact: str
    commonCauses: list[str] = Field(default_factory=list)
    doctorQuestions: list[str] = Field(default_factory=list)


class WeightManagement(_S):
    summary: str
    tips: list[str] = Field(default_factory=list)


class DietPrinciple(_S):
    title: str
    detail: str
    linkedTo: list[str] = Field(default_factory=list)


class Dish(_S):
    name: str  # e.g. "Moong dal chilla"
    note: str = ""  # one short line: portion or why
    image: FoodImage = "plate"


class MealPlan(_S):
    meal: str
    items: list[str] = Field(default_factory=list)  # dish names (kept for older reports / doctor form)
    dishes: list[Dish] = Field(default_factory=list)


class DietCard(_S):
    """One visual recommendation card. Must be linked to a validated abnormal result or a stated problem."""

    category: DietCardCategory
    title: str  # short, actionable: "Add a bowl of dal daily"
    why: str  # why it matters, ≤ 25 words, plain language
    foods: list[str] = Field(default_factory=list)  # up to 4 example foods
    swapFrom: str = ""  # only for category "swap": what to replace
    image: FoodImage = "plate"
    linkedTo: list[str] = Field(default_factory=list)


class Diet(_S):
    principles: list[DietPrinciple] = Field(default_factory=list)
    sampleDayPlan: list[MealPlan] = Field(default_factory=list)


class Nutrient(_S):
    nutrient: str
    why: str
    foodSources: list[str] = Field(default_factory=list)
    linkedTo: list[str] = Field(default_factory=list)


class FoodItem(_S):
    item: str
    reason: str
    linkedTo: list[str] = Field(default_factory=list)


class LifestyleTip(_S):
    category: LifestyleCategory
    tip: str


class DoctorConsideration(_S):
    point: str
    linkedTo: list[str] = Field(default_factory=list)


class PatientAdvice(_S):
    """Everything a patient may see. Built by dropping doctorOnlyConsiderations."""

    parameterExplanations: list[ParameterExplanation] = Field(default_factory=list)
    weightManagement: WeightManagement
    diet: Diet
    dietCards: list[DietCard] = Field(default_factory=list)
    nutrients: list[Nutrient] = Field(default_factory=list)
    eat: list[FoodItem] = Field(default_factory=list)
    avoid: list[FoodItem] = Field(default_factory=list)
    lifestyle: list[LifestyleTip] = Field(default_factory=list)


class ConsultationOutput(PatientAdvice):
    doctorOnlyConsiderations: list[DoctorConsideration] = Field(default_factory=list)

    def patient_view(self) -> PatientAdvice:
        return PatientAdvice.model_validate(self.model_dump(exclude={"doctorOnlyConsiderations"}))


# Parts written in parallel (sizes balanced by measured latency: the slowest part sets the wait);
# merged → ConsultationOutput. Every top-level key appears in exactly one part, except `diet`, whose
# principles and day plan are written by two parts (NESTED_PART_KEYS) and merged back (checked by a test).
class AdviceExplain(_S):
    parameterExplanations: list[ParameterExplanation] = Field(default_factory=list)


class DietPrinciples(_S):
    principles: list[DietPrinciple] = Field(default_factory=list)


class AdviceDiet(_S):
    weightManagement: WeightManagement
    diet: DietPrinciples


class AdviceDayPlan(_S):
    sampleDayPlan: list[MealPlan] = Field(default_factory=list)


class AdviceNutrients(_S):
    nutrients: list[Nutrient] = Field(default_factory=list)
    doctorOnlyConsiderations: list[DoctorConsideration] = Field(default_factory=list)


class AdviceLifestyle(_S):
    lifestyle: list[LifestyleTip] = Field(default_factory=list)


class AdviceFoods(_S):
    eat: list[FoodItem] = Field(default_factory=list)
    avoid: list[FoodItem] = Field(default_factory=list)


class AdviceDietCards(_S):
    dietCards: list[DietCard] = Field(default_factory=list)


ADVICE_PARTS: tuple[type[_S], ...] = (
    AdviceExplain,
    AdviceDiet,
    AdviceDayPlan,
    AdviceDietCards,
    AdviceNutrients,
    AdviceLifestyle,
    AdviceFoods,
)
# Part key → the ConsultationOutput key it is nested under after merging.
NESTED_PART_KEYS: dict[str, str] = {"sampleDayPlan": "diet"}


# ───────────── input (de-identified) ─────────────


def status_flag(status: str, value: float | None, rng: str) -> str:
    """Short flag for a rules-engine status. CRITICAL gets its side (CL/CH) from the range."""
    simple = {"NORMAL": "N", "BORDERLINE": "B", "LOW": "L", "HIGH": "H", "UNKNOWN": "U"}
    if status in simple:
        return simple[status]
    lo = rng[1:] if rng.startswith(">") else (rng.split("-")[0] if "-" in rng[1:] else "")
    try:
        return "CL" if value is not None and lo and value < float(lo) else "CH"
    except ValueError:
        return "CH"


class AIPatient(_S):
    age: int | None
    gender: str
    bmi: float | None
    bmiBand: str | None
    dietPreference: str
    region: str | None
    activity: str
    allergies: list[str]


class AIAbnormal(_S):
    code: str
    name: str
    value: float | None
    valueText: str | None = None
    unit: str
    range: str
    status: str
    previous: list[float]

    def line(self) -> str:
        v = f"{self.value:g}" if self.value is not None else (self.valueText or "")
        return f"{self.code}|{v}|{self.unit}|{self.range}|{status_flag(self.status, self.value, self.range)}"


class ConsultationInput(_S):
    language: Literal["en", "hi"]
    patient: AIPatient
    problems: list[str]
    abnormal: list[AIAbnormal]
    borderline: list[str]  # codes
    # One line per test, status calculated in code: "code|value|unit|range|flag".
    # flag: N normal, B borderline, L/H low/high, CL/CH critical, U not checkable (unit or value unsure).
    normalSummary: list[str]  # flag N only
    borderlineSummary: list[str] = Field(default_factory=list)  # flag B
    unverified: list[str] = Field(default_factory=list)  # flag U: never presented as normal
    # How soon to see a doctor, from src/app/services/rules/urgency.py (never from the AI).
    urgency: Literal["routine", "see_doctor_soon", "urgent"] = "routine"
    urgencyReasons: list[str] = Field(default_factory=list)
    warningSigns: list[str] = Field(default_factory=list)

    def lab_lines(self) -> list[str]:
        """Every test as "code|value|unit|range|flag" (abnormal first)."""
        return [
            *(a.line() for a in self.abnormal),
            *self.borderlineSummary,
            *self.unverified,
            *self.normalSummary,
        ]
