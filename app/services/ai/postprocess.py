"""Semantic checks applied after schema validation (ai-consultation.md §4) and to fallback text.

Diet/allergy filters, linkedTo validation, word limits, list caps, fixed meal slots,
and the "no invented numbers" rule.
"""

import re
from collections.abc import Callable

from app.services.ai.schemas import (
    DIET_CARD_ORDER,
    LIFESTYLE_ORDER,
    MEAL_SLOTS,
    ConsultationInput,
    ConsultationOutput,
    DietCard,
    Dish,
    LifestyleTip,
    MealPlan,
    ParameterExplanation,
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
    return nums


def _invents_numbers(text: str, allowed: set[str]) -> bool:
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


def _diet_cards(
    cards: list[DietCard],
    links: Callable[[list[str]], list[str]],
    food_ok: Callable[[str], bool],
    text_ok: Callable[[str], bool],
    guided: bool,
    *,
    require_link: bool,
    item_ok: Callable[[str], bool] | None = None,
) -> list[DietCard]:
    """Only cards backed by a validated abnormal result / stated problem, safe for diet + allergies."""
    out: list[DietCard] = []
    seen: set[str] = set()
    per_cat: dict[str, int] = {}
    for c in cards:
        c = c.model_copy(deep=True)
        c.linkedTo = links(c.linkedTo)
        if require_link and not c.linkedTo:
            continue  # not supported by any result → not shown
        if guided and c.category in DOCTOR_GUIDED_CATEGORIES:
            continue
        positive = c.category != "limit"  # "limit" cards name foods to cut down, so no diet filter
        ok_item = item_ok or food_ok
        had_foods = bool(c.foods)
        c.foods = [trim_words(f, 6) for f in c.foods if f.strip() and (not positive or ok_item(f))]
        if guided and positive:
            c.foods = [f for f in c.foods if not _POTASSIUM_RICH.search(f)]
        c.foods = c.foods[: CAPS["card_foods"]]
        if positive and had_foods and not c.foods:
            continue  # every example food was unsafe for this patient
        title_ok = food_ok(c.title) or not positive
        if not (c.title.strip() and title_ok and text_ok(c.why) and text_ok(c.title)):
            continue
        if positive and not food_ok(c.why):
            continue
        if c.category == "swap" and not (c.swapFrom.strip() and c.foods):
            continue
        if c.category != "swap":
            c.swapFrom = ""
        key = c.title.strip().lower()
        if key in seen or per_cat.get(c.category, 0) >= CAPS["diet_cards_per_cat"]:
            continue
        c.title, c.why, c.swapFrom = trim_words(c.title, 8), trim_words(c.why, 25), trim_words(c.swapFrom, 6)
        seen.add(key)
        per_cat[c.category] = per_cat.get(c.category, 0) + 1
        out.append(c)
    return _sort_cards(_spread(out, CAPS["diet_cards"]))


def _spread(cards: list[DietCard], cap: int) -> list[DietCard]:
    """Up to `cap` cards, one per category first (so "limit" is never crowded out), then the rest."""
    first: list[DietCard] = []
    rest: list[DietCard] = []
    seen: set[str] = set()
    for c in _sort_cards(cards):
        (rest if c.category in seen else first).append(c)
        seen.add(c.category)
    return (first + rest)[:cap]


def postprocess(
    out: ConsultationOutput, inp: ConsultationInput, fallback: ConsultationOutput | None = None
) -> ConsultationOutput:
    o = out.model_copy(deep=True)
    diet = inp.patient.dietPreference
    allergies = [a.lower() for a in inp.patient.allergies]
    abnormal = {a.code for a in inp.abnormal}
    valid_links = abnormal | {p.lower() for p in inp.problems} | set(inp.borderline)
    allowed_nums = _allowed_numbers(inp)
    guided = doctor_guided_diet(inp)

    def links(ls: list[str]) -> list[str]:
        seen: list[str] = []
        for x in ls:
            key = x.strip()
            cand = key.upper() if key.upper() in abnormal | set(inp.borderline) else key.lower()
            if cand in valid_links and cand not in seen:
                seen.append(cand)
        return seen

    result_blocks = [rx for codes, rx in _RESULT_BLOCK if codes & abnormal]

    def food_ok(text: str) -> bool:
        """Any text about food: respects the diet preference and allergies."""
        return not _diet_blocked(text, diet) and not _allergen(text, allergies)

    def item_ok(text: str) -> bool:
        """A food NAME suggested to eat: also the kidney rule and result-specific blocks."""
        if not food_ok(text):
            return False
        if guided and (_POTASSIUM_RICH.search(text) or _FLUID.search(text)):
            return False
        return not any(rx.search(text) for rx in result_blocks)

    def text_ok(text: str) -> bool:
        return bool(text.strip()) and not _invents_numbers(text, allowed_nums)

    # parameter explanations: only abnormal codes, one each
    pe_seen: dict[str, int] = {}
    pes: list[ParameterExplanation] = []
    for pe in o.parameterExplanations:
        code = pe.code.strip().upper()
        if code not in abnormal or code in pe_seen:
            continue
        pe.code = code
        pe.whatItIs = trim_words(pe.whatItIs) if text_ok(pe.whatItIs) else ""
        pe.impact = trim_words(pe.impact) if text_ok(pe.impact) else ""
        pe.commonCauses = [trim_words(c) for c in pe.commonCauses if text_ok(c)][:5]
        pe.doctorQuestions = [trim_words(q) for q in pe.doctorQuestions if text_ok(q)][:4]
        pe_seen[code] = len(pes)
        pes.append(pe)
    o.parameterExplanations = pes

    o.weightManagement.summary = (
        trim_words(o.weightManagement.summary) if text_ok(o.weightManagement.summary) else ""
    )
    o.weightManagement.tips = [trim_words(t) for t in o.weightManagement.tips if text_ok(t)][: CAPS["tips"]]

    principles = []
    for p in o.diet.principles:
        p.linkedTo = links(p.linkedTo)
        if (p.linkedTo or not inp.abnormal) and text_ok(p.detail) and food_ok(p.detail + p.title):
            p.title, p.detail = trim_words(p.title, 10), trim_words(p.detail)
            principles.append(p)
    o.diet.principles = principles[: CAPS["principles"]]

    o.dietCards = _diet_cards(
        o.dietCards, links, food_ok, text_ok, guided, require_link=bool(inp.abnormal), item_ok=item_ok
    )
    if fallback is not None and len(o.dietCards) < 3:
        have = {c.category for c in o.dietCards}
        # Fallback cards pass the same diet/allergy/kidney filters (general cards need no link).
        safe = _diet_cards(
            fallback.dietCards, links, food_ok, text_ok, guided, require_link=False, item_ok=item_ok
        )
        extra = [c for c in safe if c.category not in have]
        o.dietCards = _sort_cards(_spread([*o.dietCards, *extra], CAPS["diet_cards"]))

    slots: dict[str, MealPlan] = {}
    fallback_meals = fallback.diet.sampleDayPlan if fallback is not None else []
    for m in [*o.diet.sampleDayPlan, *fallback_meals]:  # fallback only fills empty slots
        slot = _map_slot(m.meal)
        if slot is None or slot in slots:
            continue
        dishes = [
            Dish(
                name=trim_words(d.name, 6),
                note=trim_words(d.note, 14) if text_ok(d.note) else "",
                image=d.image,
            )
            for d in m.dishes
            if d.name.strip() and item_ok(d.name) and food_ok(d.note)
        ][: CAPS["dishes_per_meal"]]
        items = [trim_words(i, 15) for i in m.items if item_ok(i) and i.strip()]
        if dishes:
            slots[slot] = MealPlan(meal=slot, items=[d.name for d in dishes], dishes=dishes)
        elif items:
            slots[slot] = MealPlan(meal=slot, items=items[:4])
    o.diet.sampleDayPlan = [slots[s] for s in MEAL_SLOTS if s in slots]

    nutrients = []
    for n in o.nutrients:
        n.linkedTo = links(n.linkedTo)
        if guided and re.search(r"potassium|fluid|water|hydrat", n.nutrient, re.I):
            continue  # the doctor guides potassium and fluids when kidney/electrolyte values are off
        n.foodSources = [f for f in n.foodSources if item_ok(f)][:6]
        if (n.linkedTo or not inp.abnormal) and n.foodSources and text_ok(n.why):
            n.why = trim_words(n.why)
            nutrients.append(n)
    o.nutrients = nutrients[: CAPS["nutrients"]]

    eat = []
    for e in o.eat:
        e.linkedTo = links(e.linkedTo)
        if (e.linkedTo or not inp.abnormal) and item_ok(e.item) and text_ok(e.reason):
            e.item, e.reason = trim_words(e.item, 12), trim_words(e.reason)
            eat.append(e)
    o.eat = eat[: CAPS["eat"]]

    avoid = []
    for a in o.avoid:
        a.linkedTo = links(a.linkedTo)
        if (a.linkedTo or not inp.abnormal) and text_ok(a.reason):
            a.item, a.reason = trim_words(a.item, 12), trim_words(a.reason)
            avoid.append(a)
    o.avoid = avoid[: CAPS["avoid"]]
    # Never leave "what to eat / avoid" empty for a patient with abnormal results (the empty state
    # says "All good here"): fill from the static fallback, through the same filters.
    if fallback is not None and inp.abnormal:
        if not o.eat:
            o.eat = [e for e in fallback.eat if item_ok(e.item) and text_ok(e.reason)][: CAPS["eat"]]
        if not o.avoid:
            o.avoid = [a for a in fallback.avoid if text_ok(a.reason)][: CAPS["avoid"]]

    by_cat: dict[str, list[LifestyleTip]] = {c: [] for c in LIFESTYLE_ORDER}
    for t in o.lifestyle:
        if text_ok(t.tip) and len(by_cat[t.category]) < CAPS["lifestyle_per_cat"]:
            t.tip = trim_words(t.tip)
            by_cat[t.category].append(t)
    if fallback is not None:
        for t in fallback.lifestyle:
            if not by_cat[t.category]:
                by_cat[t.category].append(t)
    if guided:  # fluid amounts are set by the doctor
        by_cat["hydration"] = [LifestyleTip(category="hydration", tip=GUIDED_HYDRATION_TIP[inp.language])]
    o.lifestyle = [t for c in LIFESTYLE_ORDER for t in by_cat[c]]

    for d in o.doctorOnlyConsiderations:
        d.linkedTo = links(d.linkedTo)
        d.point = trim_words(d.point, 40)
    return o
