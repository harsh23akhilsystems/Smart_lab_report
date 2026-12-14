"""Remove personal identifiers from report text before it leaves the server.

See docs/specs/extraction-pipeline.md §6. Any text sent to the AI MUST pass through `deidentify`.
"""

import re

_HEADER = re.compile(
    r"^\s*(name|patient|pt\.?|mr\.?|mrs\.?|ms\.?|miss|age\s*/\s*sex|age|sex|gender|mobile|phone|"
    r"contact|email|e-mail|address|addr|uhid|mrn|lab\s*(no|id)|sample\s*(no|id)|barcode|"
    r"ref(\.|erred)?\s*by|dr\.?|doctor|consultant|registration|reg\.?\s*no|patient\s*id|visit\s*id|"
    r"client|centre|center|collected\s*at|location)\b",
    re.I,
)
# Same labels anywhere in a line ("City Diagnostics   Patient Name: …"): drop from the label on.
_LABEL_MID = re.compile(
    r"\b(patient\s*name|name\s*[:\-]|d\.?\s?o\.?\s?b\.?|date\s*of\s*birth|birth\s*date|aadha?ar|abha|"
    r"report\s*(id|no)|accession|address|uhid|mrn|patient\s*id|lab\s*(no|id)|sample\s*(no|id)|"
    r"ref(\.|erred)?\s*by|mobile|phone|e-?mail)\b.*$",
    re.I,
)
_PHONE = re.compile(r"(\+?91[\s\-]?)?(?<!\d)[6-9]\d{4}[\s\-]?\d{5}(?!\d)")
_INTL_PHONE = re.compile(r"\+\d{1,3}[\s\-]?\d[\d\s\-]{6,14}\d")
_LANDLINE = re.compile(r"(?<![\d.])0\d{2,4}[\s\-]?\d{6,8}(?!\d)")
_AADHAAR = re.compile(r"(?<!\d)\d{4}\s?\d{4}\s?\d{4}(?!\d)")
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+")
_PIN = re.compile(r"(?<!\d)\d{6}(?!\d)")
_SPACED_PIN = re.compile(r"(?<=[A-Za-z])(\s*[-,]?\s*)\d{3}\s\d{3}(?![\d.])")
_LONG_ID = re.compile(r"\b[A-Z]{1,5}[\-/]?\d{5,}\b")
_DOCTOR = re.compile(r"\b(?:[Dd][Rr]|[Dd]octor)\.?\s+[A-Z][\w.]*(?:\s+[A-Z][\w.]*)?")
# Address lines without a label ("Flat 12, Shanti Nagar"); lab result lines are kept.
_ADDRESS = re.compile(
    r"\b(flat|house\s*no|h\.?\s?no|street|road|nagar|colony|sector|apartments?|lane|marg|village|"
    r"district|tehsil|near)\b",
    re.I,
)
_LAB_UNIT = re.compile(r"\d\s*(mg|g/|%|u/l|iu|mmol|meq|fl\b|pg|ng|µ|/c|/hpf|thou|lakh|cells|ml/)", re.I)

MASK = "[REDACTED]"
# A 6-digit number that is a lab count, not a postcode: right before a count unit ("245000 /cumm",
# "150000 cells/µL") or one end of a numeric range ("150000 - 410000"). Only on lines that are not addresses.
_COUNT_AFTER = re.compile(r"\s*(?:/\s*(?:c|u|µ|mm)|cells|x\s*10|lakh)", re.I)
_RANGE_AROUND = re.compile(r"(?:\d\s*[-–]\s*$)|(?:^\s*[-–]\s*\d)")


def _mask_pin(line: str) -> str:
    """Mask 6-digit numbers (postcodes), except lab counts and ranges on a lab-result line."""
    lab_line = bool(_LAB_UNIT.search(line)) and not _ADDRESS.search(line)

    def repl(m: re.Match[str]) -> str:
        if lab_line:
            after, before = line[m.end() : m.end() + 12], line[max(0, m.start() - 12) : m.start()]
            if _COUNT_AFTER.match(after) or _RANGE_AROUND.search(before) or _RANGE_AROUND.match(after):
                return m.group(0)
        return MASK

    return _PIN.sub(repl, line)


def deidentify(text: str, patient_name: str | None = None) -> str:
    name_tokens = [t for t in re.split(r"\s+", patient_name or "") if len(t) >= 3 and t.isalpha()]
    out: list[str] = []
    for line in text.splitlines():
        if _HEADER.match(line) or (_ADDRESS.search(line) and not _LAB_UNIT.search(line)):
            continue
        line = _LABEL_MID.sub(MASK, line)
        line = _EMAIL.sub(MASK, line)
        line = _INTL_PHONE.sub(MASK, line)
        line = _PHONE.sub(MASK, line)
        line = _AADHAAR.sub(MASK, line)
        line = _LANDLINE.sub(MASK, line)
        line = _LONG_ID.sub(MASK, line)
        line = _SPACED_PIN.sub(r"\1" + MASK, line)
        line = _mask_pin(line)
        line = _DOCTOR.sub(MASK, line)
        for tok in name_tokens:
            line = re.sub(rf"\b{re.escape(tok)}\b", MASK, line, flags=re.I)
        out.append(line)
    return "\n".join(out)
