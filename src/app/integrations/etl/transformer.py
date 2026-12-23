"""Transform: one organization report (its documents) → a clean, validated record to load. Pure: no I/O.

Reuses the app's own cleaning, so imported values are treated exactly like uploaded ones:
- test names → catalog codes (`match_code` / `normalize_rows`: synonyms, fuzzy match, duplicates merged, units
  checked against the catalog, implausible values flagged);
- numbers (`parse_number`: "12,5", "1,234") and printed ranges (`parse_range`: "13 - 17", "< 200").
Also normalised here: identifiers, gender, age (or date of birth), dates.

A record that cannot be imported raises `Invalid(code)`; the code (e.g. "missing_patient_id") is what the run
summary shows. Values and names never appear in errors or logs.
"""

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from app.integrations.etl.config import FieldMap
from app.integrations.etl.extractor import SourceRecord
from app.services.extraction.normalize import normalize_rows
from app.services.extraction.parser import ParsedRow, parse_number, parse_range

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/\-]{0,127}$")
_COMPARATOR = re.compile(r"^\s*(<=|>=|≤|≥|<|>)\s*")
_GENDER = {
    "m": "male", "male": "male", "man": "male", "f": "female", "female": "female", "woman": "female",
    "o": "other", "other": "other", "x": "other",
}  # fmt: skip
_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%Y/%m/%d")


class Invalid(ValueError):
    """The record cannot be imported. `code` is safe to log (no data)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CleanTest:
    raw_name: str
    analyte_code: str | None
    value: float | None
    value_text: str | None
    unit: str | None
    ref_low: float | None
    ref_high: float | None
    ref_text: str | None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class CleanRecord:
    source_key: str  # "<source>:<report id>": the import's idempotency key
    source_patient_key: str  # "<source>:<patient id>"
    source_hash: str  # sha256 of the source document: tells a later change upstream
    patient_name: str
    age: int | None
    gender: str  # male | female | other | unknown
    sample_date: date | None
    package_name: str | None
    tests: tuple[CleanTest, ...]
    warnings: tuple[str, ...] = field(default=())


def get(doc: Mapping[str, Any], path: str) -> Any:
    """Value at a dotted path ("patient.name"), or None."""
    cur: Any = doc
    for part in path.split("."):
        if not isinstance(cur, Mapping):
            return None
        cur = cur.get(part)
    return cur


def _text(v: Any, max_len: int = 160) -> str | None:
    if v is None:
        return None
    s = re.sub(r"\s+", " ", str(v)).strip()
    return s[:max_len] or None


def identifier(v: Any) -> str | None:
    s = _text(v, 200)
    if s is None:
        return None
    if not _ID.match(s):
        raise Invalid("invalid_identifier")
    return s


def gender(v: Any) -> str:
    s = (_text(v) or "").lower()
    return _GENDER.get(s, "unknown")


def to_date(v: Any) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        d = (v if v.tzinfo else v.replace(tzinfo=UTC)).astimezone(UTC).date()
    elif isinstance(v, date):
        d = v
    else:
        s = str(v).strip()
        parsed: date | None = None
        try:
            parsed = datetime.fromisoformat(s.replace("Z", "+00:00")).date()
        except ValueError:
            for fmt in _DATE_FORMATS:
                try:
                    parsed = datetime.strptime(s, fmt).date()
                    break
                except ValueError:
                    continue
        if parsed is None:
            raise Invalid("invalid_date")
        d = parsed
    if d.year < 1900 or d > datetime.now(UTC).date():
        raise Invalid("invalid_date")
    return d


def age(v: Any, dob: Any, on: date | None) -> int | None:
    if v not in (None, ""):
        n = parse_number(str(v))
        if n is None or not (0 <= n <= 130):
            raise Invalid("invalid_age")
        return int(n)
    born = to_date(dob)
    if born is None:
        return None
    ref = on or datetime.now(UTC).date()
    years = ref.year - born.year - ((ref.month, ref.day) < (born.month, born.day))
    if not (0 <= years <= 130):
        raise Invalid("invalid_age")
    return years


def _value(v: Any) -> tuple[float | None, str | None, list[str]]:
    """(number, text, warnings). Text results ("Negative") stay text; "<0.5" keeps 0.5 + a warning."""
    if v is None:
        return None, None, []
    if isinstance(v, bool):
        return None, str(v).lower(), []
    if isinstance(v, int | float):
        if not math.isfinite(float(v)):
            return None, None, ["invalid_value"]
        return float(v), None, []
    s = _text(v, 60) or ""
    m = _COMPARATOR.match(s)
    n = parse_number(s[m.end() :] if m else s)
    if n is not None and math.isfinite(n):
        return n, None, (["censored_value"] if m else [])
    return None, s or None, []


def _range(t: Mapping[str, Any], f: FieldMap) -> tuple[float | None, float | None, str | None]:
    lo, hi = get(t, f.test_low), get(t, f.test_high)
    lo_n = parse_number(str(lo)) if lo not in (None, "") else None
    hi_n = parse_number(str(hi)) if hi not in (None, "") else None
    if lo_n is not None or hi_n is not None:
        if lo_n is not None and hi_n is not None and lo_n >= hi_n:
            return None, None, None  # inverted range: use the catalog's
        return lo_n, hi_n, _text(get(t, f.test_range), 60)
    text = _text(get(t, f.test_range), 60)
    if not text:
        return None, None, None
    lo_r, hi_r, ref_text, _ = parse_range(text)
    return lo_r, hi_r, ref_text  # unparseable text ("ssss") → None: the catalog range applies


def _tests(raw: Any, f: FieldMap) -> tuple[CleanTest, ...]:
    if not isinstance(raw, list | tuple):
        raise Invalid("no_results")
    rows: list[ParsedRow] = []
    for t in raw:
        if not isinstance(t, Mapping):
            continue
        name = _text(get(t, f.test_name))
        if not name:
            continue
        value, value_text, warns = _value(get(t, f.test_value))
        if value is None and value_text is None:
            continue  # no result entered (e.g. "retest advised")
        lo, hi, ref_text = _range(t, f)
        rows.append(
            ParsedRow(
                raw_name=name, value=value, value_text=value_text, unit=_text(get(t, f.test_unit), 30),
                ref_low=lo, ref_high=hi, ref_text=ref_text, warnings=list(warns),
            )
        )  # fmt: skip
    clean = tuple(
        CleanTest(
            raw_name=r.raw_name, analyte_code=code, value=r.value, value_text=r.value_text, unit=r.unit,
            ref_low=r.ref_low, ref_high=r.ref_high, ref_text=r.ref_text, warnings=tuple(r.warnings),
        )
        for r, code in normalize_rows(rows)  # catalog match, unit checks, duplicates merged
    )  # fmt: skip
    if not clean:
        raise Invalid("no_results")
    return clean


def source_hash(docs: Any) -> str:
    def plain(v: Any) -> Any:
        if isinstance(v, Mapping):
            return {k: plain(x) for k, x in v.items()}
        if isinstance(v, list | tuple):
            return [plain(x) for x in v]
        return v

    raw = json.dumps(plain(docs), sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _first(docs: tuple[Mapping[str, Any], ...], path: str) -> Any:
    """The first non-empty value at `path` across the record's documents."""
    for d in docs:
        v = get(d, path)
        if v not in (None, ""):
            return v
    return None


def transform(rec: SourceRecord, fields: FieldMap, source_name: str) -> CleanRecord:
    """Validate and normalise one organization report (one or more documents). Raises Invalid(code)."""
    docs = rec.docs
    report_id = identifier(_first(docs, fields.report_id))
    if report_id is None and not fields.group_by:
        report_id = identifier(rec.doc.get("_id"))
    if report_id is None:
        raise Invalid("missing_report_id")
    patient_ids = {identifier(get(d, fields.patient_id)) for d in docs} - {None}
    if not patient_ids:
        raise Invalid("missing_patient_id")
    if len(patient_ids) > 1:
        raise Invalid("conflicting_patient_id")  # one order, two patients: never guess
    patient_id = patient_ids.pop()
    assert patient_id is not None
    warnings: list[str] = []
    name = _text(_first(docs, fields.patient_name), 120)
    if name is None:
        name = f"Patient {patient_id}"  # the LIS results carry no name; staff see the registration no.
        warnings.append("missing_patient_name")
    dates = [d for d in (to_date(get(x, fields.sample_date)) for x in docs) if d is not None]
    sample = max(dates) if dates else None
    if sample is None:
        warnings.append("missing_sample_date")
    services = dict.fromkeys(s for s in (_text(get(d, fields.package_name), 120) for d in docs) if s)
    raw_tests: list[Any] = []
    for d in docs:
        tests = get(d, fields.tests)
        if isinstance(tests, list | tuple):
            raw_tests.extend(tests)
    return CleanRecord(
        source_key=f"{source_name}:{report_id}",
        source_patient_key=f"{source_name}:{patient_id}",
        source_hash=source_hash(docs),
        patient_name=name,
        age=age(_first(docs, fields.patient_age), _first(docs, fields.patient_dob), sample),
        gender=gender(_first(docs, fields.patient_gender)),
        sample_date=sample,
        package_name=_text("; ".join(services), 100),  # the wizard allows 100
        tests=_tests(raw_tests, fields),
        warnings=tuple(warnings),
    )
