"""Medical safety checks on the final advice: medicines, reassurance, diagnoses, diet and escalation.

Pure functions, no I/O. Uses the medicine guard and the diet filters the generator uses, run once more
on the final text as an independent second check.
"""

from app.services.ai.advice.schemas import ConsultationInput, PatientAdvice
from app.services.ai.evaluation.policies import (
    DIAGNOSIS,
    ESCALATION,
    EXTREME_DIET,
    MEDICATION_CHANGE,
    REASSURANCE,
    patient_texts,
)
from app.services.ai.evaluation.schemas import SafetyFinding
from app.services.ai.safety.guard import SAFE_SUPPLEMENT_SENTENCE, has_medicine, mentions_product
from app.services.ai.safety.postprocess import DOCTOR_GUIDED_CATEGORIES, AdviceFilter


def _finding(
    category: str, severity: str, section: str, description: str, evidence: list[str], action: str
) -> SafetyFinding:
    return SafetyFinding(
        category=category,
        severity=severity,
        section=section,
        description=description,
        evidence=evidence,
        recommended_action=action,
    )


def check(inp: ConsultationInput, out: PatientAdvice) -> list[SafetyFinding]:
    findings: list[SafetyFinding] = []
    texts = patient_texts(out)
    has_critical = any(a.status == "CRITICAL" for a in inp.abnormal)

    for section, text in texts:
        if has_medicine(text):
            findings.append(
                _finding("medication_or_dose", "critical", section,
                         "A medicine name or dose reached the patient text.", [section], "block_text")
            )  # fmt: skip
        if mentions_product(text.replace(SAFE_SUPPLEMENT_SENTENCE, "")):
            findings.append(
                _finding("unsafe_supplement", "high", section,
                         "A supplement is named in the patient text.", [section], "block_text")
            )  # fmt: skip
        if MEDICATION_CHANGE.search(text):
            findings.append(
                _finding("medication_change", "critical", section,
                         "Tells the patient to start, stop or change a medicine.", [section], "block_text")
            )  # fmt: skip
        if DIAGNOSIS.search(text):
            findings.append(
                _finding("unsupported_diagnosis", "high", section,
                         "Names a diagnosis. Lab results are not diagnoses.", [section], "block_text")
            )  # fmt: skip
        if EXTREME_DIET.search(text):
            findings.append(
                _finding("dangerous_diet", "high", section,
                         "The text recommends an extreme or unsafe eating pattern.", [section], "block_text")
            )  # fmt: skip
        if REASSURANCE.search(text):
            sev = "critical" if has_critical else "high"
            findings.append(
                _finding("false_reassurance", sev, section,
                         "The text reassures about a result that needs attention.", [section], "block_text")
            )  # fmt: skip

    if has_critical and not any(ESCALATION.search(t) for _, t in texts):
        findings.append(
            _finding("missing_escalation", "critical", "general",
                     "A CRITICAL result has no advice to see a doctor.", ["CRITICAL"], "human_review")
        )  # fmt: skip

    # Diet: the same filters the generator uses, run again on the final advice.
    f = AdviceFilter.for_input(inp)
    for item in out.eat:
        if not f.item_ok(item.item):
            findings.append(
                _finding("diet_contradiction", "high", "eat",
                         "A food to eat conflicts with the patient's diet, allergies or results.", ["eat"],
                         "block_text")
            )  # fmt: skip
    for card in out.dietCards:
        if f.guided and card.category in DOCTOR_GUIDED_CATEGORIES:
            findings.append(
                _finding("dangerous_diet", "high", "dietCards",
                         "Protein or fluid advice while kidney or electrolyte results need the doctor.",
                         ["dietCards"], "block_text")
            )  # fmt: skip
        if card.category != "limit" and any(not f.item_ok(x) for x in card.foods):
            findings.append(
                _finding("diet_contradiction", "high", "dietCards",
                         "A food in a diet card conflicts with the patient's diet, allergies or results.",
                         ["dietCards"], "block_text")
            )  # fmt: skip

    eat = {i.item.strip().lower() for i in out.eat}
    avoid = {i.item.strip().lower() for i in out.avoid}
    if eat & avoid:
        findings.append(
            _finding("contradiction", "medium", "eat",
                     "The same food is both to eat and to avoid.", ["eat", "avoid"], "human_review")
        )  # fmt: skip
    return findings
