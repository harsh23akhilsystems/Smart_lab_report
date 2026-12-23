"""Semantic checks applied after schema validation (ai-consultation.md §4) and to fallback text.

Diet/allergy filters, linkedTo validation, word limits, list caps, fixed meal slots,
and the "no invented numbers" rule.
"""

import re
from collections.abc import Set
from dataclasses import dataclass

from app.services.ai.advice.schemas import (
    DIET_CARD_ORDER,
    LIFESTYLE_ORDER,
    MEAL_SLOTS,
    ConsultationInput,
    ConsultationOutput,
    DietCard,
    DietPrinciple,
    Dish,
    FoodItem,
    LifestyleTip,
    MealPlan,
    Nutrient,
    ParameterExplanation,
    WeightManagement,
)

MAX_WORDS = 30
CAPS = {
    "eat": 8,
    "avoid": 8,
    "nutrients": 6,
    "principles": 6,
    "tips": 6,
    "lifestyle_per_cat": 2,
    "diet_cards": 8,
    "diet_cards_per_cat": 2,
    "card_foods": 4,
    "dishes_per_meal": 2,
}
# Abnormal kidney function, electrolytes or urine protein: protein, potassium and fluid amounts must be
# set by the doctor, so no "eat more protein" or "drink more water" cards (section 10 shows a fixed
# "ask your doctor" note instead).
DOCTOR_GUIDED_CODES = frozenset(
    {"CREAT", "EGFR", "UREA", "BUN", "BUN_CREAT", "NA", "K", "CL", "CA", "PHOS", "U_PROTEIN", "UACR"}
)
DOCTOR_GUIDED_CATEGORIES = frozenset({"protein", "hydration"})
_POTASSIUM_RICH = re.compile(
    r"\b(bananas?|coconut water|potato(es)?|sweet potato(es)?|tomato(es)?|oranges?|orange juice|"
    r"mosambi|kiwis?|avocados?|spinach|palak|dried fruits?|dates|raisins?|kishmish|apricots?|"
    r"figs?|anjeer|pomegranate|anar|beetroot|mushrooms?|rajma|kidney beans|coconut)\b",
    re.I,
)
# Fluid amounts are for the doctor to set when kidney/electrolyte results are abnormal.
_FLUID = re.compile(r"\b(water|fluids?|litres?|liters?|glasses|hydrat\w*|coconut water|nimbu pani)\b", re.I)
GUIDED_HYDRATION_TIP = {
    "en": "Ask your doctor how much fluid is right for you each day.",
    "hi": "आपके लिए रोज़ कितना पानी या तरल ठीक है, यह अपने डॉक्टर से पूछें।",
}
# Foods that work against a specific abnormal result (never suggested as "eat more" for it).
_RESULT_BLOCK: tuple[tuple[frozenset[str], re.Pattern[str]], ...] = (
    (
        frozenset({"HBA1C", "FBS", "PPBS", "RBS", "TG"}),
        re.compile(r"\b(jaggery|gur|sugar|honey|sweets?|mithai|juices?|dates|sharbat)\b", re.I),
    ),
    (
        frozenset({"URIC"}),
        re.compile(
            r"\b(mackerel|sardines?|anchov\w*|organ meats?|liver|kidney meat|mutton|red meat|"
            r"prawns?|shrimp|seafood|beer|alcohol)\b",
            re.I,
        ),
    ),
)
_MILK_WORDS = (
    r"milk|curd|dahi|paneer|ghee|butter|cheese|yog(h)?urt|buttermilk|chaas|lassi|khoa|cream|whey|kheer|raita"
)
_WHEAT_WORDS = r"wheat|atta|maida|roti|chapati|phulka|paratha|bread|suji|sooji|semolina|rava|dalia"
# Other names for common allergens (Indian names included).
_ALLERGEN_WORDS: dict[str, str] = {
    "peanut": r"peanuts?|groundnuts?|moong\s?phali|mungfali|singdana|chikki|peanut butter",
    "groundnut": r"peanuts?|groundnuts?|moong\s?phali|mungfali|singdana|chikki",
    "milk": _MILK_WORDS,
    "dairy": _MILK_WORDS,
    "lactose": _MILK_WORDS,
    "egg": r"eggs?|omelette|bhurji|egg[- ]white|egg yolk",
    "gluten": _WHEAT_WORDS + r"|barley|jau|rye",
    "wheat": _WHEAT_WORDS,
    "nut": r"nuts?|almonds?|badam|walnuts?|akhrot|cashews?|kaju|pista(chios?)?|hazelnuts?",
    "tree nut": r"nuts?|almonds?|badam|walnuts?|akhrot|cashews?|kaju|pista(chios?)?|hazelnuts?",
    "soy": r"soy|soya|tofu|edamame",
    "fish": r"fish|mackerel|salmon|sardines?|tuna|bangda|rohu|seafood",
    "shellfish": r"prawns?|shrimp|crab|lobster|shellfish|seafood",
    "sesame": r"sesame|til|tahini|gingelly",
    "mustard": r"mustard|sarson|rai",
}

MEAT = (
    r"chicken|fish|mutton|meat|prawns?|shrimp|seafood|beef|pork|lamb|crab|keema|liver curry|"
    r"mackerel|salmon|sardines?|tuna|bangda|rohu"
)
EGG = r"eggs?|egg[- ]white|omelette|bhurji|egg yolk"
DAIRY = r"milk|curd|dahi|paneer|ghee|butter|cheese|yog(h)?urt|buttermilk|chaas|lassi|khoa|cream|whey"

_DIET_BLOCK = {
    "veg": re.compile(rf"\b({MEAT}|{EGG})\b", re.I),
    "eggetarian": re.compile(rf"\b({MEAT})\b", re.I),
    "vegan": re.compile(rf"\b({MEAT}|{EGG}|{DAIRY}|honey)\b", re.I),
    "nonveg": None,
}
_GUIDED_NUTRIENT = re.compile(r"potassium|fluid|water|hydrat", re.I)
_VEGAN_OK = re.compile(r"\b(soy|almond|oat|coconut|peanut)\s+(milk|curd|yog(h)?urt)\b", re.I)
_LAB_NUM = re.compile(
    r"(\d+(?:\.\d+)?)\s*(mg/dl|µiu/ml|uiu/ml|miu/l|ng/ml|ng/dl|pg/ml|nmol/l|pmol/l|g/dl|u/l|iu/l|mmol/l|µg/dl|ug/dl)",
    re.I,
)


def trim_words(text: str, limit: int = MAX_WORDS) -> str:
    words = text.split()
    if len(words) <= limit:
        return text.strip()
    cut = " ".join(words[:limit])
    m = re.search(r"^(.*[.!?।])\s", cut + " ")
    if m and len(m.group(1).split()) >= limit // 2:
        return m.group(1)
    return cut.rstrip(",;:") + "…"


def _diet_blocked(text: str, diet: str) -> bool:
    rx = _DIET_BLOCK.get(diet)
    if rx is None:
        return False
    if diet == "vegan":
        text = _VEGAN_OK.sub("", text)
    return bool(rx.search(text))


def _allergen(text: str, allergies: list[str]) -> bool:
    t = text.lower()
    for a in allergies:
        a = a.strip().lower()
        if not a:
            continue
        key = a[:-1] if a.endswith("s") and a[:-1] in _ALLERGEN_WORDS else a
        words = _ALLERGEN_WORDS.get(key)
        if words and re.search(rf"\b(?:{words})\b", t):
            return True
        if re.search(rf"\b{re.escape(a)}", t):
            return True
    return False


def _allowed_numbers(inp: ConsultationInput) -> set[str]:
    nums: set[str] = set()
    for a in inp.abnormal:
        for v in [a.value, *a.previous]:
            if v is None:
                continue
            for dp in (0, 1, 2):
                nums.add(f"{round(v, dp):g}")
    # The printed ranges (and every other result) may be quoted too: without them an explanation such as
    # "the usual range is 0.5-1.1 mg/dL" was blanked and then reported as an empty explanation.
    for line in inp.lab_lines():
        _code, value, _unit, rng, _flag = line.split("|")
        nums.update(f"{float(n):g}" for n in re.findall(r"\d+(?:\.\d+)?", f"{value} {rng}"))
    return nums


def _invents_numbers(text: str, allowed: Set[str]) -> bool:
    return any(f"{float(m.group(1)):g}" not in allowed for m in _LAB_NUM.finditer(text))


def doctor_guided_diet(inp: ConsultationInput) -> bool:
    return any(a.code in DOCTOR_GUIDED_CODES for a in inp.abnormal)


def _map_slot(meal: str) -> str | None:
    m = meal.lower()
    if "early" in m or "wake" in m:
        return None  # not part of the 5-meal plan
    if "breakfast" in m:
        return "Breakfast"
    if "mid" in m:
        return "Mid-morning"
    if "lunch" in m:
        return "Lunch"
    if "evening" in m or "snack" in m or "tea" in m:
        return "Evening"
    if "dinner" in m or "supper" in m:
        return "Dinner"
    return None


def _sort_cards(cards: list[DietCard]) -> list[DietCard]:
    return sorted(cards, key=lambda c: DIET_CARD_ORDER.index(c.category))  # stable within a category


def _spread(cards: list[DietCard], cap: int) -> list[DietCard]:
    """Up to `cap` cards, one per category first (so "limit" is never crowded out), then the rest."""
    first: list[DietCard] = []
    rest: list[DietCard] = []
    seen: set[str] = set()
    for c in _sort_cards(cards):
        (rest if c.category in seen else first).append(c)
        seen.add(c.category)
    return (first + rest)[:cap]


@dataclass(frozen=True)
class AdviceFilter:
    """The patient-specific safety rules every piece of advice text must pass.

    Built once per consultation from the de-identified input; each section of the output is then
    filtered through the same rules (diet preference, allergies, kidney guidance, result-specific
    food blocks, valid links and the "no invented numbers" rule).
    """

    diet: str
    allergies: list[str]
    abnormal: frozenset[str]
    borderline: frozenset[str]
    valid_links: frozenset[str]
    allowed_numbers: frozenset[str]
    guided: bool
    result_blocks: tuple[re.Pattern[str], ...]
    has_abnormal: bool

    @classmethod
    def for_input(cls, inp: ConsultationInput) -> "AdviceFilter":
        abnormal = frozenset(a.code for a in inp.abnormal)
        borderline = frozenset(inp.borderline)
        return cls(
            diet=inp.patient.dietPreference,
            allergies=[a.lower() for a in inp.patient.allergies],
            abnormal=abnormal,
            borderline=borderline,
            valid_links=abnormal | {p.lower() for p in inp.problems} | borderline,
            allowed_numbers=frozenset(_allowed_numbers(inp)),
            guided=doctor_guided_diet(inp),
            result_blocks=tuple(rx for codes, rx in _RESULT_BLOCK if codes & abnormal),
            has_abnormal=bool(inp.abnormal),
        )

    def links(self, ls: list[str]) -> list[str]:
        """Only links to a validated abnormal/borderline result or a stated problem, each once."""
        seen: list[str] = []
        for x in ls:
            key = x.strip()
            cand = key.upper() if key.upper() in self.abnormal | self.borderline else key.lower()
            if cand in self.valid_links and cand not in seen:
                seen.append(cand)
        return seen

    def linked_or_general(self, links: list[str]) -> bool:
        """Advice must be backed by a result, unless the patient has no abnormal result at all."""
        return bool(links) or not self.has_abnormal

    def food_ok(self, text: str) -> bool:
        """Any text about food: respects the diet preference and allergies."""
        return not _diet_blocked(text, self.diet) and not _allergen(text, self.allergies)

    def item_ok(self, text: str) -> bool:
        """A food NAME suggested to eat: also the kidney rule and result-specific blocks."""
        if not self.food_ok(text):
            return False
        if self.guided and (_POTASSIUM_RICH.search(text) or _FLUID.search(text)):
            return False
        return not any(rx.search(text) for rx in self.result_blocks)

    def text_ok(self, text: str) -> bool:
        return bool(text.strip()) and not _invents_numbers(text, self.allowed_numbers)

    def trimmed(self, text: str, limit: int = MAX_WORDS) -> str:
        """The text shortened to `limit` words, or "" when it fails text_ok."""
        return trim_words(text, limit) if self.text_ok(text) else ""


def _diet_card(c: DietCard, f: AdviceFilter, *, require_link: bool) -> DietCard | None:
    """One card made safe for this patient, or None when it must not be shown."""
    c = c.model_copy(deep=True)
    c.linkedTo = f.links(c.linkedTo)
    if require_link and not c.linkedTo:
        return None  # not supported by any result
    if f.guided and c.category in DOCTOR_GUIDED_CATEGORIES:
        return None
    positive = c.category != "limit"  # "limit" cards name foods to cut down, so no diet filter
    had_foods = bool(c.foods)
    c.foods = [trim_words(x, 6) for x in c.foods if x.strip() and (not positive or f.item_ok(x))]
    if f.guided and positive:
        c.foods = [x for x in c.foods if not _POTASSIUM_RICH.search(x)]
    c.foods = c.foods[: CAPS["card_foods"]]
    if positive and had_foods and not c.foods:
        return None  # every example food was unsafe for this patient
    title_ok = f.food_ok(c.title) or not positive
    if not (c.title.strip() and title_ok and f.text_ok(c.why) and f.text_ok(c.title)):
        return None
    if positive and not f.food_ok(c.why):
        return None
    if c.category == "swap" and not (c.swapFrom.strip() and c.foods):
        return None
    if c.category != "swap":
        c.swapFrom = ""
    return c


def _diet_cards(cards: list[DietCard], f: AdviceFilter, *, require_link: bool) -> list[DietCard]:
    """Only cards backed by a validated abnormal result / stated problem, safe for diet + allergies."""
    out: list[DietCard] = []
    seen: set[str] = set()
    per_cat: dict[str, int] = {}
    for card in cards:
        c = _diet_card(card, f, require_link=require_link)
        if c is None:
            continue
        key = c.title.strip().lower()
        if key in seen or per_cat.get(c.category, 0) >= CAPS["diet_cards_per_cat"]:
            continue
        c.title, c.why, c.swapFrom = trim_words(c.title, 8), trim_words(c.why, 25), trim_words(c.swapFrom, 6)
        seen.add(key)
        per_cat[c.category] = per_cat.get(c.category, 0) + 1
        out.append(c)
    return _sort_cards(_spread(out, CAPS["diet_cards"]))


def _explanations(items: list[ParameterExplanation], f: AdviceFilter) -> list[ParameterExplanation]:
    """Only abnormal codes, one each."""
    out: list[ParameterExplanation] = []
    seen: set[str] = set()
    for pe in items:
        code = pe.code.strip().upper()
        if code not in f.abnormal or code in seen:
            continue
        pe.code = code
        pe.whatItIs = f.trimmed(pe.whatItIs)
        pe.impact = f.trimmed(pe.impact)
        pe.commonCauses = [trim_words(c) for c in pe.commonCauses if f.text_ok(c)][:MAX_CAUSES]
        pe.doctorQuestions = [trim_words(q) for q in pe.doctorQuestions if f.text_ok(q)][:4]
        seen.add(code)
        out.append(pe)
    return out


def _weight(w: WeightManagement, f: AdviceFilter) -> None:
    w.summary = f.trimmed(w.summary)
    w.tips = [trim_words(t) for t in w.tips if f.text_ok(t)][: CAPS["tips"]]


def _principles(items: list[DietPrinciple], f: AdviceFilter) -> list[DietPrinciple]:
    out = []
    for p in items:
        p.linkedTo = f.links(p.linkedTo)
        if f.linked_or_general(p.linkedTo) and f.text_ok(p.detail) and f.food_ok(p.detail + p.title):
            p.title, p.detail = trim_words(p.title, 10), trim_words(p.detail)
            out.append(p)
    return out[: CAPS["principles"]]


def _cards_with_fallback(
    cards: list[DietCard], f: AdviceFilter, fallback: ConsultationOutput | None
) -> list[DietCard]:
    out = _diet_cards(cards, f, require_link=f.has_abnormal)
    if fallback is None or len(out) >= 3:
        return out
    have = {c.category for c in out}
    # Fallback cards pass the same diet/allergy/kidney filters (general cards need no link).
    extra = [c for c in _diet_cards(fallback.dietCards, f, require_link=False) if c.category not in have]
    return _sort_cards(_spread([*out, *extra], CAPS["diet_cards"]))


def _meal(m: MealPlan, slot: str, f: AdviceFilter) -> MealPlan | None:
    dishes = [
        Dish(
            name=trim_words(d.name, 6),
            note=trim_words(d.note, 14) if f.text_ok(d.note) else "",
            image=d.image,
        )
        for d in m.dishes
        if d.name.strip() and f.item_ok(d.name) and f.food_ok(d.note)
    ][: CAPS["dishes_per_meal"]]
    if dishes:
        return MealPlan(meal=slot, items=[d.name for d in dishes], dishes=dishes)
    items = [trim_words(i, 15) for i in m.items if f.item_ok(i) and i.strip()]
    return MealPlan(meal=slot, items=items[:4]) if items else None


def _day_plan(meals: list[MealPlan], f: AdviceFilter, fallback: ConsultationOutput | None) -> list[MealPlan]:
    """The fixed 5 meal slots; the fallback plan only fills slots the AI left empty."""
    slots: dict[str, MealPlan] = {}
    fallback_meals = fallback.diet.sampleDayPlan if fallback is not None else []
    for m in [*meals, *fallback_meals]:
        slot = _map_slot(m.meal)
        if slot is None or slot in slots:
            continue
        plan = _meal(m, slot, f)
        if plan is not None:
            slots[slot] = plan
    return [slots[s] for s in MEAL_SLOTS if s in slots]


def _nutrients(items: list[Nutrient], f: AdviceFilter) -> list[Nutrient]:
    out = []
    for n in items:
        n.linkedTo = f.links(n.linkedTo)
        if f.guided and _GUIDED_NUTRIENT.search(n.nutrient):
            continue  # the doctor guides potassium and fluids when kidney/electrolyte values are off
        n.foodSources = [x for x in n.foodSources if f.item_ok(x)][:6]
        if f.linked_or_general(n.linkedTo) and n.foodSources and f.text_ok(n.why):
            n.why = trim_words(n.why)
            out.append(n)
    return out[: CAPS["nutrients"]]


def _food_items(items: list[FoodItem], f: AdviceFilter, *, to_eat: bool) -> list[FoodItem]:
    """ "Eat" items must also be safe foods for this patient; "avoid" items only need valid text."""
    out = []
    for e in items:
        e.linkedTo = f.links(e.linkedTo)
        if f.linked_or_general(e.linkedTo) and (not to_eat or f.item_ok(e.item)) and f.text_ok(e.reason):
            e.item, e.reason = trim_words(e.item, 12), trim_words(e.reason)
            out.append(e)
    return out[: CAPS["eat" if to_eat else "avoid"]]


def _lifestyle(
    tips: list[LifestyleTip], f: AdviceFilter, fallback: ConsultationOutput | None, language: str
) -> list[LifestyleTip]:
    by_cat: dict[str, list[LifestyleTip]] = {c: [] for c in LIFESTYLE_ORDER}
    for t in tips:
        if f.text_ok(t.tip) and len(by_cat[t.category]) < CAPS["lifestyle_per_cat"]:
            t.tip = trim_words(t.tip)
            by_cat[t.category].append(t)
    if fallback is not None:
        for t in fallback.lifestyle:
            if not by_cat[t.category]:
                by_cat[t.category].append(t)
    if f.guided:  # fluid amounts are set by the doctor
        by_cat["hydration"] = [LifestyleTip(category="hydration", tip=GUIDED_HYDRATION_TIP[language])]
    return [t for c in LIFESTYLE_ORDER for t in by_cat[c]]


MAX_CAUSES = 3  # "possible causes your doctor may check": at most 3 (prompt 2.2.0)


def _urgency_tips(tips: list[LifestyleTip], inp: ConsultationInput) -> list[LifestyleTip]:
    """When urgency is not routine: the doctor-visit and warning-signs lines are always there (code-owned
    text from urgency_rules.json, used when the AI left them out), and hard exercise is replaced by a
    gentle-activity tip that agrees with rest."""
    from app.services.ai.evaluation.policies import HARD_ACTIVITY
    from app.services.rules.urgency import load_rules, urgency_lines

    lines = urgency_lines(inp.urgency, inp.warningSigns, inp.language)
    if lines is None:
        return tips
    doctor, warning = lines
    habits = [t for t in tips if t.category == "habits"]
    has_doctor = any("doctor" in t.tip.lower() or "डॉक्टर" in t.tip for t in habits)
    has_signs = any(_mentions_signs(t.tip) for t in habits)
    lead = [
        *([] if has_doctor else [LifestyleTip(category="habits", tip=doctor)]),
        *([] if has_signs else [LifestyleTip(category="habits", tip=warning)]),
    ]
    gentle = load_rules()["texts"]["hi" if inp.language == "hi" else "en"]["gentleActivity"]
    out: list[LifestyleTip] = []
    for t in tips:
        if t.category == "activity" and HARD_ACTIVITY.search(t.tip):
            t = LifestyleTip(category="activity", tip=gentle)
        if t not in out:
            out.append(t)
    habits_out = [*lead, *(t for t in out if t.category == "habits")][: CAPS["lifestyle_per_cat"]]
    by_cat = {c: [x for x in out if x.category == c] for c in LIFESTYLE_ORDER}
    by_cat["habits"] = habits_out
    return [t for c in LIFESTYLE_ORDER for t in by_cat[c]]


def _mentions_signs(text: str) -> bool:
    t = text.lower()
    return "warning sign" in t or "if you notice" in t or "medical help" in t or "दिखें" in text


def postprocess(
    out: ConsultationOutput, inp: ConsultationInput, fallback: ConsultationOutput | None = None
) -> ConsultationOutput:
    """The advice made safe for this patient, section by section (the AI output is not modified)."""
    o = out.model_copy(deep=True)
    f = AdviceFilter.for_input(inp)

    o.parameterExplanations = _explanations(o.parameterExplanations, f)
    _weight(o.weightManagement, f)
    o.diet.principles = _principles(o.diet.principles, f)
    o.dietCards = _cards_with_fallback(o.dietCards, f, fallback)
    o.diet.sampleDayPlan = _day_plan(o.diet.sampleDayPlan, f, fallback)
    o.nutrients = _nutrients(o.nutrients, f)
    o.eat = _food_items(o.eat, f, to_eat=True)
    o.avoid = _food_items(o.avoid, f, to_eat=False)
    # Never leave "what to eat / avoid" empty for a patient with abnormal results (the empty state
    # says "All good here"): fill from the static fallback, through the same filters.
    if fallback is not None and f.has_abnormal:
        if not o.eat:
            o.eat = [e for e in fallback.eat if f.item_ok(e.item) and f.text_ok(e.reason)][: CAPS["eat"]]
        if not o.avoid:
            o.avoid = [a for a in fallback.avoid if f.text_ok(a.reason)][: CAPS["avoid"]]
    o.lifestyle = _urgency_tips(_lifestyle(o.lifestyle, f, fallback, inp.language), inp)
    if inp.urgency != "routine":  # no hard-exercise tips while a doctor visit is advised
        from app.services.ai.evaluation.policies import HARD_ACTIVITY

        o.weightManagement.tips = [t for t in o.weightManagement.tips if not HARD_ACTIVITY.search(t)]

    for d in o.doctorOnlyConsiderations:
        d.linkedTo = f.links(d.linkedTo)
        d.point = trim_words(d.point, 40)
    return o
