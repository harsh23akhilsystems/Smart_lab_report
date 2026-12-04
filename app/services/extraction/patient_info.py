"""Read patient name / age / gender from the header of an uploaded report.

Runs locally (regex). This text is personal data, so it is never sent to the AI.
Returns only what is clearly printed; anything uncertain stays None.
"""

import re
from dataclasses import dataclass

_STOP = r"(?=\s{2,}|\s+(?:age|sex|gender|mobile|phone|lab|ref|uhid|sample|dob|date|id|reg)\b|\s*[|,;(]|$)"
# Label separator: ":" or a free-standing dash ("Name - Ravi"), never the hyphen of "patient-friendly".
_SEP = r"(?:\s*:\s*|\s+[\-–]\s*|[\-–]\s+)"
_TITLE = r"(?:mr|mrs|ms|miss|master|baby|dr|smt|shri|sri|kumari|km)\.?\s+"
_PERSON = rf"(?P<name>[A-Za-z][A-Za-z.' ]{{1,60}}?){_STOP}"
_NAME = re.compile(
    rf"\b(?:patient(?:'s)?\s*name|patient|name){_SEP}(?:{_TITLE})?{_PERSON}",
    re.I | re.M,
)
# Layouts without a colon: "Patient  Ms. Sulochana", "Patient Name  Ravi Kumar" (label starts the line).
_NAME_NO_SEP = re.compile(
    rf"^\s*(?:(?:patient(?:'s)?\s*name|patient|name)\s+{_TITLE}|patient(?:'s)?\s+name\s+(?:{_TITLE})?)"
    rf"{_PERSON}",
    re.I | re.M,
)
# Words that follow a "Patient" label but are not a name ("Patient details", "Patient ID").
_NOT_A_NAME = re.compile(
    r"^(details?|information|info|summary|report|id|no|number|copy|type|portal|name)\b", re.I
)
_AGE_SEX = re.compile(
    r"age\s*/\s*(?:sex|gender)\s*[:\-]?\s*(?P<age>\d{1,3})\s*(?:y|yr|yrs|years?)?\s*[/,]\s*(?P<sex>male|female|m|f)\b",
    re.I,
)
_AGE = re.compile(
    r"\bage\s*[:\-]?\s*(?P<age>\d{1,3})\s*(?:y|yr|yrs|years?)\b"
    r"|\bage\s*[:\-]\s*(?P<age2>\d{1,3})\b(?!\s*(?:m|mo|mon|months?|d|days?|w|wks?|weeks?)\b)",
    re.I,
)
_SEX = re.compile(r"\b(?:sex|gender)\s*[:\-]?\s*(?P<sex>male|female|m|f)\b", re.I)
_SEX_AFTER_AGE = re.compile(r"\b\d{1,3}\s*(?:y|yrs?|years?)\s*[/,]\s*(?P<sex>male|female|m|f)\b", re.I)


@dataclass
class PatientInfo:
    name: str | None = None
    age: int | None = None
    gender: str | None = None  # "male" | "female"


def _gender(token: str) -> str:
    return "female" if token.lower().startswith("f") else "male"


def extract_patient_info(text: str) -> PatientInfo:
    head = "\n".join(text.splitlines()[:40])  # personal details sit in the header
    info = PatientInfo()
    for rx in (_NAME, _NAME_NO_SEP):
        m = rx.search(head)
        if not m:
            continue
        name = re.sub(r"\s+", " ", m.group("name")).strip(" .")
        if 2 <= len(name) <= 60 and not re.search(r"\d", name) and not _NOT_A_NAME.match(name):
            info.name = name.title() if name.isupper() or name.islower() else name
            break
    m2 = _AGE_SEX.search(head)
    if m2:
        info.age, info.gender = int(m2.group("age")), _gender(m2.group("sex"))
    else:
        a = _AGE.search(head)
        if a:
            info.age = int(a.group("age") or a.group("age2"))
        s = _SEX.search(head) or _SEX_AFTER_AGE.search(head)
        if s:
            info.gender = _gender(s.group("sex"))
    if info.age is not None and not (0 < info.age <= 120):
        info.age = None
    return info


def patient_names(text: str) -> set[str]:
    """Every distinct patient name printed in the text (to catch two people's reports in one file)."""
    names: set[str] = set()
    for rx in (_NAME, _NAME_NO_SEP):
        for m in rx.finditer(text):
            name = re.sub(r"\s+", " ", m.group("name")).strip(" .").lower()
            if 2 <= len(name) <= 60 and not re.search(r"\d", name) and not _NOT_A_NAME.match(name):
                names.add(name)
    # "Ravi Kumar" and "Ravi" are the same person printed differently: keep only the longest forms.
    return {n for n in names if not any(o != n and set(n.split()) <= set(o.split()) for o in names)}
