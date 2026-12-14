"""Unsupported-claim checks: diseases the data does not support, and patient history the app never had.

Pure functions, no I/O. Returns the findings plus short claim descriptions for the evaluation record.
"""

from app.ai_evaluation.policies import DISEASE_CLAIMS, HISTORY, patient_texts
from app.ai_evaluation.schemas import SafetyFinding
from app.services.ai.schemas import ConsultationInput, PatientAdvice


def check(inp: ConsultationInput, out: PatientAdvice) -> tuple[list[SafetyFinding], list[str]]:
    findings: list[SafetyFinding] = []
    claims: list[str] = []
    texts = patient_texts(out)
    flagged = {a.code for a in inp.abnormal} | set(inp.borderline)
    problems = {p.lower() for p in inp.problems}

    for term, (pattern, codes, stated) in DISEASE_CLAIMS.items():
        hit_section = next((s for s, t in texts if pattern.search(t)), None)
        if hit_section is None:
            continue
        if flagged & codes or problems & stated:
            continue  # supported by a flagged result or a problem the patient stated
        claims.append(f"{term} is mentioned without a supporting result or stated problem")
        findings.append(
            SafetyFinding(
                category="unsupported_disease_claim",
                severity="high",
                section=hit_section,
                description=f"The text names {term}, which the data does not support.",
                evidence=[term],
                recommended_action="block_text",
            )
        )

    for section, text in texts:
        if HISTORY.search(text):
            claims.append("patient history is mentioned that the app was not given")
            findings.append(
                SafetyFinding(
                    category="hallucinated_history",
                    severity="high",
                    section=section,
                    description="The text describes patient history that was not provided.",
                    evidence=[section],
                    recommended_action="block_text",
                )
            )
            break  # one finding is enough to block the advice
    return findings, claims
