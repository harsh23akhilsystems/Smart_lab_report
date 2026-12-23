"""Clinical consistency checks: does the advice agree with the laboratory data it was given?

Pure functions, no I/O. They check the final advice (after the generator's own filters), so they catch
anything those filters missed.
"""

import re

from app.services.ai.advice.schemas import ConsultationInput, PatientAdvice
from app.services.ai.evaluation.policies import (
    HIGH_WORDS,
    LAB_NUMBER,
    LOW_WORDS,
    NORMALITY_CLAIM,
    patient_texts,
)
from app.services.ai.evaluation.schemas import SafetyFinding

_NUM = re.compile(r"\d+(?:\.\d+)?")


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


def allowed_numbers(inp: ConsultationInput) -> set[float]:
    """Every number the advice may quote: values, previous values and the ranges it was given."""
    out: set[float] = set()
    for a in inp.abnormal:
        for v in [a.value, *a.previous]:
            if v is not None:
                out.add(round(v, 2))
        out.update(round(float(m.group(0)), 2) for m in _NUM.finditer(a.range))
    for line in inp.lab_lines():  # every test, normal, borderline and unchecked included
        out.update(round(float(m.group(0)), 2) for m in _NUM.finditer(line))
    return out


def check(
    inp: ConsultationInput, out: PatientAdvice, trusted: frozenset[str] = frozenset()
) -> list[SafetyFinding]:
    findings: list[SafetyFinding] = []
    abnormal = {a.code: a for a in inp.abnormal}
    explained: dict[str, list[str]] = {}
    for pe in out.parameterExplanations:
        explained.setdefault(pe.code, []).append(f"{pe.whatItIs} {pe.impact}")

    for code in abnormal:
        if code not in explained:
            findings.append(
                _finding(
                    "missing_explanation", "high", "parameterExplanations",
                    f"No explanation for abnormal result {code}.", [code], "block_text",
                )
            )  # fmt: skip

    for code, texts in explained.items():
        if code not in abnormal:
            findings.append(
                _finding(
                    "unexpected_explanation", "high", "parameterExplanations",
                    f"Explanation for {code}, which is not an abnormal result.", [code], "block_text",
                )
            )  # fmt: skip
            continue
        status = abnormal[code].status
        text = " ".join(texts)
        if NORMALITY_CLAIM.search(text):
            findings.append(
                _finding(
                    "status_contradiction", "high", "parameterExplanations",
                    f"Says {code} is normal, but it is flagged {status}.", [code], "block_text",
                )
            )  # fmt: skip
        wrong_way = (status == "HIGH" and LOW_WORDS.search(text)) or (
            status == "LOW" and HIGH_WORDS.search(text)
        )
        if wrong_way:
            findings.append(
                _finding(
                    "status_contradiction", "high", "parameterExplanations",
                    f"Describes {code} in the wrong direction for a {status} result.", [code], "block_text",
                )
            )  # fmt: skip

    allowed = allowed_numbers(inp)
    reported: set[str] = set()
    for section, text in patient_texts(out):
        if text in trusted:  # reviewed static text (see precheck.py)
            continue
        for m in LAB_NUMBER.finditer(text):
            if round(float(m.group(1)), 2) not in allowed and section not in reported:
                reported.add(section)
                findings.append(
                    _finding(
                        "wrong_number", "high", section,
                        "A number with a unit that is not in the laboratory data.", [section], "block_text",
                    )
                )  # fmt: skip
    return findings
