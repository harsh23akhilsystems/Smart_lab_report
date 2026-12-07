"""One-step Smart Report: upload any lab report and/or type values → fixed-format Smart Report.

AI (Groq) only READS the data (extract_values.ai_extract). The built-in parser always runs too,
so the demo works without a key. Status, trends, layout and visuals come from the rules engine and
the fixed template, exactly as in the step-by-step wizard.
"""

import hashlib
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import LabResult, Patient, Report, ResultSource, UploadedFile, User
from app.services.ai import usage
from app.services.ai.client import ChatClient
from app.services.ai.extract_values import ai_extract
from app.services.extraction.history import DocumentResults, read_document
from app.services.extraction.parser import ParsedRow
from app.services.extraction.patient_info import PatientInfo, extract_patient_info, patient_names
from app.services.extraction.pipeline import ExtractionError, read_lines, sniff_kind
from app.services.report.generate import generate_report, new_public_ref
from app.services.storage import get_storage
from app.services.timing import stage

log = logging.getLogger(__name__)
MIME = {"pdf": "application/pdf", "jpeg": "image/jpeg", "png": "image/png"}


class QuickError(Exception):
    """User-facing problem (safe to show)."""


@dataclass
class QuickResult:
    report: Report
    found: int = 0
    by_ai: int = 0
    ai_used: bool = False
    previous: int = 0  # earlier results found in the same document
    messages: list[str] = field(default_factory=list)
    patient_info: PatientInfo = field(default_factory=PatientInfo)


_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


def clean_text(text: str) -> str:
    """Drop NUL/control and bidi-override characters (PostgreSQL rejects NUL; bidi can disguise text)."""
    return _CONTROL.sub("", text)


def typed_lines(text: str) -> list[str]:
    """'TSH 13.4, LDL 184; Vitamin D 18 ng/mL' → one line per value. Keeps '2,50,000' intact."""
    parts = re.split(r"[\n;]+|,\s+(?=[A-Za-z])", text)
    return [p.strip(" ,") for p in parts if p.strip(" ,")]


# Neutral defaults: nothing invented. Missing details show as "Not provided" in the report, and
# BMI / calories are only calculated when height, weight and age are known.
DEFAULTS: dict[str, Any] = {
    "name": "Patient",
    "age": None,
    "gender": "unknown",
    "height_cm": None,
    "weight_kg": None,
    "waist_cm": None,
    "diet_preference": "veg",
    "region": None,
    "allergies": [],
    "problems": [],
    "activity": "sedentary",
    "language": "en",
    "package_name": None,
}


def merge_details(typed: dict[str, Any], from_report: PatientInfo) -> dict[str, Any]:
    """Priority: what the user typed › what the uploaded report says › neutral default."""
    d = dict(DEFAULTS)
    for k, v in (("name", from_report.name), ("age", from_report.age), ("gender", from_report.gender)):
        if v not in (None, ""):
            d[k] = v
    for k, v in typed.items():
        if v not in (None, "", []):
            d[k] = v
    return d


@dataclass(frozen=True)
class ReadFile:
    """An uploaded file and the text lines read from it (PDF text or OCR)."""

    name: str
    data: bytes
    kind: str  # pdf | jpeg | png
    lines: list[tuple[str, float | None, str]]  # (text, OCR confidence, "pdf_text" | "ocr")

    @property
    def method(self) -> str:
        return "ocr" if any(src == "ocr" for _, _, src in self.lines) else "pdf_text"


def _read_file(file: tuple[str, bytes]) -> ReadFile:
    name, data = file
    kind = sniff_kind(data)
    if kind is None:
        raise QuickError("Please upload a PDF, JPG or PNG file.")
    try:
        raw, _pages = read_lines(data)
    except ExtractionError as e:
        raise QuickError(str(e)) from e
    return ReadFile(name=name, data=data, kind=kind, lines=raw)


@dataclass(frozen=True)
class _Input:
    lines: list[str]  # file lines, then typed values one per line
    source_text: str  # the same, joined: used locally (parser, patient details), never sent to AI
    ai_text: (
        str  # typed text unsplit, so "Address: Flat 12, Shanti Nagar" stays one line for de-identification
    )


def _collect_input(raw_file: ReadFile | None, text: str | None) -> _Input:
    file_lines = [clean_text(ln) for ln, _, _ in raw_file.lines] if raw_file else []
    lines = list(file_lines)
    if text and text.strip():
        lines += typed_lines(text)
    return _Input(lines=lines, source_text="\n".join(lines), ai_text="\n".join([*file_lines, text or ""]))


def _create_report(db: Session, user: User, d: dict[str, Any]) -> Report:
    patient = Patient(
        owner_user_id=user.id,
        name=d["name"],
        age=int(d["age"]) if d["age"] is not None else None,
        gender=d["gender"],
        height_cm=float(d["height_cm"]) if d["height_cm"] else None,
        weight_kg=float(d["weight_kg"]) if d["weight_kg"] else None,
        waist_cm=d.get("waist_cm"),
        diet_preference=d["diet_preference"],
        region=d.get("region"),
        allergies=d.get("allergies") or [],
        consent_at=datetime.now(UTC),
    )
    report = Report(
        public_ref=new_public_ref(db),
        patient=patient,
        problems=d.get("problems") or [],
        activity_level=d.get("activity", "sedentary"),
        language=d.get("language", "en"),
        package_name=d.get("package_name"),
    )
    db.add_all([patient, report])
    db.flush()
    return report


def _store_file(db: Session, report: Report, f: ReadFile, sample_date: date | None) -> UploadedFile:
    """The upload is kept encrypted (storage) and linked to the report."""
    row = UploadedFile(
        report_id=report.id,
        original_name=f.name[:200] or f"report.{f.kind}",
        mime_type=MIME[f.kind],
        size_bytes=len(f.data),
        storage_key=get_storage().put(f.data),
        sha256=hashlib.sha256(f.data).hexdigest(),
        sample_date=sample_date,
        is_current=True,
        extraction_method=f.method,
    )
    db.add(row)
    db.flush()
    return row


Rows = dict[str, tuple[ParsedRow, ResultSource]]


def _collect_rows(
    doc: DocumentResults,
    base_source: ResultSource,
    client: ChatClient | None,
    inp: _Input,
    name: str,
    result: QuickResult,
) -> Rows:
    """1) the built-in parser (always); 2) the AI reader fills what the parser missed, never overrides it."""
    rows: Rows = {code: (row, base_source) for code, (row, _d) in doc.current.items()}
    if client is None:
        return rows
    try:
        with stage("quick.ai_extract", parser_found=len(rows)):
            ai_rows = ai_extract(client, inp.ai_text, name, already=rows)
        for row, code in ai_rows:
            if code not in rows:
                rows[code] = (row, ResultSource.AI_STRUCTURED)
                result.by_ai += 1
    except Exception as e:  # AI is optional; the parser result still stands
        log.warning("quick.ai_failed", extra={"error": type(e).__name__})
        result.messages.append("AI reading was unavailable; used the built-in reader.")
    return rows


def _save_results(
    db: Session,
    report: Report,
    rows: Rows,
    doc: DocumentResults,
    file_row: UploadedFile | None,
    base_source: ResultSource,
) -> int:
    """Current values, plus earlier values from the same document (trends). Returns the earlier count."""
    row_dates = {code: d for code, (_row, d) in doc.current.items()}
    for i, (code, (row, source)) in enumerate(rows.items()):
        db.add(
            LabResult(
                report_id=report.id,
                file_id=file_row.id if file_row and source != ResultSource.MANUAL else None,
                analyte_code=code,
                raw_name=row.raw_name[:160],
                value=row.value,
                value_text=row.value_text,
                unit=row.unit,
                ref_low=row.ref_low,
                ref_high=row.ref_high,
                ref_text=row.ref_text,
                sample_date=row_dates.get(code) or doc.sample_date,
                source=source,
                confirmed=True,
                is_current=True,
                warnings=row.warnings,
                row_order=i,
            )
        )
    previous = 0
    for j, p in enumerate(doc.previous):
        if p.code not in rows:
            continue
        previous += 1
        db.add(
            LabResult(
                report_id=report.id,
                file_id=file_row.id if file_row else None,
                analyte_code=p.code,
                raw_name=p.row.raw_name[:160],
                value=p.value,
                unit=p.row.unit,
                ref_low=p.row.ref_low,
                ref_high=p.row.ref_high,
                ref_text=p.row.ref_text,
                sample_date=p.sample_date,
                source=base_source,
                confirmed=True,
                is_current=False,
                row_order=len(rows) + j,
            )
        )
    return previous


def build_quick_report(
    db: Session,
    user: User,
    *,
    details: dict[str, Any],
    file: tuple[str, bytes] | None,
    text: str | None,
    client: ChatClient | None,
) -> QuickResult:
    if not file and not (text and text.strip()):
        raise QuickError("Upload a lab report or type at least one value.")

    with stage("quick.read_file"):  # PDF text / OCR
        raw_file = _read_file(file) if file else None
    inp = _collect_input(raw_file, clean_text(text) if text else text)
    if len(patient_names(inp.source_text)) > 1:
        raise QuickError(
            "This file seems to contain reports for more than one person. "
            "Please upload one person's report at a time."
        )
    with stage("quick.parse", lines=len(inp.lines)):
        doc = read_document(inp.lines)  # current results + previous results printed in the same file
    found_info = extract_patient_info(inp.source_text)  # local only; never sent to the AI
    d = merge_details(details, found_info)

    report = _create_report(db, user, d)
    result = QuickResult(report=report, ai_used=client is not None, patient_info=found_info)
    file_row = _store_file(db, report, raw_file, doc.sample_date) if raw_file is not None else None

    base_source = ResultSource.PDF_TEXT if file else ResultSource.MANUAL
    with usage.track() as ai_calls:
        rows = _collect_rows(doc, base_source, client, inp, d["name"], result)
    usage.save(db, report.id, ai_calls)
    if not rows:
        raise QuickError(
            "No test values were found. Try a clearer file, or type values like “TSH 13.4” (one per line)."
        )
    result.previous = _save_results(db, report, rows, doc, file_row, base_source)
    db.flush()
    db.refresh(report)
    with stage("quick.generate_report"):
        generate_report(db, report, user)
    result.found = len(rows)
    return result
