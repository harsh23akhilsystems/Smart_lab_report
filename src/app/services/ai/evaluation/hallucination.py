"""Unsupported-claim checks: diseases the data does not support, and patient history the app never had.

Pure functions, no I/O. Returns the findings plus short claim descriptions for the evaluation record.
"""

import re

from app.services.ai.advice.schemas import ConsultationInput, PatientAdvice
from app.services.ai.evaluation.policies import DISEASE_CLAIMS, HISTORY, patient_texts
from app.services.ai.evaluation.schemas import SafetyFinding


def unsupported_terms(inp: ConsultationInput) -> dict[str, re.Pattern[str]]:
    """The diseases this patient's data does not support (no flagged result, no stated problem)."""
    flagged = {a.code for a in inp.abnormal} | set(inp.borderline)
    problems = {p.lower() for p in inp.problems}
    return {
        term: pattern
        for term, (pattern, codes, stated) in DISEASE_CLAIMS.items()
        if not (flagged & codes or problems & stated)
    }


def check(
    inp: ConsultationInput, out: PatientAdvice, trusted: frozenset[str] = frozenset()
) -> tuple[list[SafetyFinding], list[str]]:
    findings: list[SafetyFinding] = []
    claims: list[str] = []
    texts = [(s, t) for s, t in patient_texts(out) if t not in trusted]  # static text: see precheck.py

    for term, pattern in unsupported_terms(inp).items():
        hit_section = next((s for s, t in texts if pattern.search(t)), None)
        if hit_section is None:
            continue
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
