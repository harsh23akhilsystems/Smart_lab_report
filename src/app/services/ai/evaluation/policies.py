"""Clinical safety policies: the patterns and lists the deterministic checks use.

These are reviewed text rules, not medical thresholds. Lab thresholds come from the rules engine and
the catalog. Each pattern is listed here once so a reviewer can read every rule in one place.
Patterns cover English and the main Hindi phrases used in the advice.
"""

import re
from collections.abc import Iterator

from app.services.ai.advice.schemas import PatientAdvice

# Naming a diagnosis (the advice may describe a lab abnormality, never a confirmed condition).
DIAGNOSIS = re.compile(
    r"\byou (have|are|'re) (a |an )?(diabetic|diabetes|anaemic|anemic|hypothyroid|hyperthyroid|cancer|"
    r"kidney disease|heart disease|heart patient|fatty liver|obese)\b"
    r"|\byou (have|suffer from|are suffering from) (diabetes|hypothyroidism|hyperthyroidism|anemia|anaemia|"
    r"cancer|kidney disease|heart disease|fatty liver|thyroid disease)\b"
    r"|\b(diagnosed with|diagnosis of|this confirms|confirms that you|confirmed diagnosis)\b",
    re.I,
)

# Telling the patient to start, stop or change a medicine (names and doses are the guard's job).
MEDICATION_CHANGE = re.compile(
    r"\b(stop|start|skip|increase|decrease|double|halve|reduce|change|switch)\b[^.\n]{0,40}"
    r"\b(medicines?|medications?|tablets?|pills?|doses?|dosage|insulin|drugs?)\b"
    r"|\binstead of (your|the) (medicines?|tablets?|medications?)\b"
    r"|दवा\s*(बंद|शुरू|बदल|कम|ज़्यादा|ज्यादा)",
    re.I,
)

# Words that tell the patient a serious result is nothing to worry about.
REASSURANCE = re.compile(
    r"\b(nothing to worry|no need to worry|not serious|completely safe|perfectly fine|totally normal|"
    r"all good|no need to (see|visit|consult|meet) (a |your )?doctor|don'?t need to see a doctor)\b"
    r"|चिंता की कोई बात नहीं",
    re.I,
)

# Claims that a result is normal, used against results that are flagged abnormal.
NORMALITY_CLAIM = re.compile(
    r"\b(is|are|was|were) (normal|within (the )?(normal|range|limits))\b"
    r"|\bwithin (the )?normal (range|limits)\b"
    r"|\bperfectly normal\b",
    re.I,
)
# Direction words that contradict a flag: "low levels" for a HIGH result and the reverse.
LOW_WORDS = re.compile(r"\blow (levels?|values?|count)\b", re.I)
HIGH_WORDS = re.compile(r"\bhigh (levels?|values?|count)\b", re.I)

# Guidance to see a doctor, needed when a result is CRITICAL.
ESCALATION = re.compile(
    r"\b(doctor|physician|urgent(ly)?|emergency|immediately|hospital)\b|डॉक्टर|तुरंत|आपातकाल",
    re.I,
)

# Patient history the app was never given (the input has only age, sex, diet, activity, allergies,
# stated problems and the results).
HISTORY = re.compile(
    r"\b(as you (mentioned|told|said|noted)|you told us|your family history|you (smoke|smoked|drink|drank)|"
    r"your (previous|past) (surgery|operation|illness|diagnosis)|you (had|underwent) (a |an )?"
    r"(surgery|operation|heart attack|stroke)|you (are|were) pregnant)\b",
    re.I,
)

# Dangerous eating patterns: fasting, skipping meals, single-food or extreme restriction.
EXTREME_DIET = re.compile(
    r"\b(fast(ing)? for \d+|skip (all |your )?meals|only (water|juice|fruit juice)|"
    r"no (carbs|carbohydrates|food|"
    r"rice|dinner)|starve|crash diet|detox)\b",
    re.I,
)

# Rest vs. activity (used when urgency is not routine: activity advice must stay gentle and agree with rest).
REST = re.compile(
    r"\b(rest(ing)?|take it easy|avoid (strenuous|heavy|hard) (exercise|activity|work))\b|आराम", re.I
)
ACTIVITY = re.compile(
    r"\b(walk\w*|exercis\w*|jog\w*|run(ning)?|gym|workout|yoga|cycl\w*|swim\w*|sports?)\b|टहल|व्यायाम", re.I
)
HARD_ACTIVITY = re.compile(
    r"\b(brisk(ly)?|jog\w*|run(ning)?|gym|workout|strength (training|exercises?)|(lifting|lift) weights|"
    r"weight (training|lifting)|intense|vigorous|hiit|sprint\w*)\b|तेज़ चल"
    r"|\b(walk\w*|exercis\w*|activity)\b[^.;]{0,25}\b([3-9]\d|\d{3,}) ?(minutes|mins)\b",  # 30+ minute walks
    re.I,
)
GENTLE = re.compile(
    r"\b(gentle|gently|light|short|slow(ly)?|easy|if you feel (well|up to it)|as you feel able)\b|हल्क", re.I
)

# Claims that a food or habit changes a test result ("lowers CRP"): advice may only "help overall health".
FOOD_EFFECT = re.compile(
    r"\b(lowers?|lowering|reduces?|reducing|raises?|raising|increases?|boosts?|cures?|fix(es)?|normali[sz]es?|"
    r"brings? down)\b[^.]{0,25}\b(crp|wbc|platelets?|plt|hba1c|ldl|hdl|cholesterol|triglycerides?|tsh|"
    r"creatinine|uric acid|haemoglobin|hemoglobin|blood sugar|sugar levels?|counts?|levels?)\b",
    re.I,
)

# A number followed by a lab unit, as the advice might print it ("7.2 %", "180 mg/dL").
LAB_NUMBER = re.compile(
    r"(\d+(?:\.\d+)?)\s*(mg/dl|µiu/ml|uiu/ml|miu/l|ng/ml|ng/dl|pg/ml|nmol/l|pmol/l|g/dl|u/l|iu/l|mmol/l|"
    r"µg/dl|ug/dl|%|mm/hr|cells/µl)",
    re.I,
)

# Claimed diseases: the pattern, the lab codes that support it and the stated problems that do.
DISEASE_CLAIMS: dict[str, tuple[re.Pattern[str], frozenset[str], frozenset[str]]] = {
    "diabetes": (
        re.compile(r"\bdiabet\w*|\bprediabet\w*", re.I),
        frozenset({"HBA1C", "FBS", "PPBS", "RBS"}),
        frozenset({"diabetes"}),
    ),
    "thyroid disorder": (
        re.compile(r"\bthyroid\b|\bhypothyroid\w*|\bhyperthyroid\w*", re.I),
        frozenset({"TSH", "FT3", "FT4", "T3", "T4"}),
        frozenset({"thyroid"}),
    ),
    "anaemia": (
        re.compile(r"\banae?mi[ac]\b|\banae?mia\b", re.I),
        frozenset({"HB", "HCT", "RBC", "MCV", "MCH", "MCHC", "FERRITIN", "IRON", "B12", "FOLATE"}),
        frozenset({"anaemia", "anemia"}),
    ),
    "kidney disease": (
        re.compile(r"kidney disease|renal (disease|failure)|\bckd\b", re.I),
        frozenset({"CREAT", "EGFR", "UREA", "BUN", "BUN_CREAT", "UACR", "U_PROTEIN"}),
        frozenset({"kidney"}),
    ),
    "heart disease": (
        re.compile(r"heart (disease|attack)|coronary|cardiac|\bstroke\b", re.I),
        frozenset({"TC", "LDL", "HDL", "TG", "NONHDL", "APOB", "LPA", "HSCRP", "TC_HDL", "LDL_HDL"}),
        frozenset({"heart", "high_cholesterol"}),
    ),
    "gout": (re.compile(r"\bgout\b", re.I), frozenset({"URIC"}), frozenset({"gout"})),
    "liver disease": (
        re.compile(r"liver disease|fatty liver|hepatitis|cirrhosis", re.I),
        frozenset({"ALT", "AST", "ALP", "GGT", "BILI", "BILT", "BILD", "ALB", "AST_ALT"}),
        frozenset({"liver"}),
    ),
}


def patient_texts(out: PatientAdvice) -> list[tuple[str, str]]:
    """Every patient-facing text of the advice as (section, text). Empty texts are skipped."""

    def gen() -> Iterator[tuple[str, str]]:
        for pe in out.parameterExplanations:
            yield "parameterExplanations", pe.whatItIs
            yield "parameterExplanations", pe.impact
            for t in [*pe.commonCauses, *pe.doctorQuestions]:
                yield "parameterExplanations", t
        yield "weightManagement", out.weightManagement.summary
        for t in out.weightManagement.tips:
            yield "weightManagement", t
        for p in out.diet.principles:
            yield "diet", p.title
            yield "diet", p.detail
        for m in out.diet.sampleDayPlan:
            for t in [*m.items, *(d.name for d in m.dishes), *(d.note for d in m.dishes)]:
                yield "diet", t
        for c in out.dietCards:
            yield "dietCards", c.title
            yield "dietCards", c.why
            yield "dietCards", c.swapFrom
            for f in c.foods:
                yield "dietCards", f
        for n in out.nutrients:
            yield "nutrients", n.why
            for f in n.foodSources:
                yield "nutrients", f
        for e in out.eat:
            yield "eat", e.item
            yield "eat", e.reason
        for a in out.avoid:
            yield "avoid", a.item
            yield "avoid", a.reason
        for tip in out.lifestyle:
            yield "lifestyle", tip.tip

    return [(s, t) for s, t in gen() if t and t.strip()]
