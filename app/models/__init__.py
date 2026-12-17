"""Data models, one MongoDB collection each (see app/db.py). See docs/specs/data-model.md — keep in sync.

Fields are plain attributes. Links (`report.patient`, `report.results`, …) are read through the session
that loaded the object, so they include that session's unsaved changes.
"""

import enum
import uuid
from dataclasses import field
from datetime import UTC, date, datetime
from typing import Any

from app.db import Base, model


def _uuid() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(UTC)


class Role(enum.StrEnum):
    PATIENT = "patient"
    STAFF = "staff"
    DOCTOR = "doctor"
    ADMIN = "admin"


class ReportStatus(enum.StrEnum):
    DRAFT = "DRAFT"
    EXTRACTED = "EXTRACTED"
    GENERATED = "GENERATED"
    AWAITING_DOCTOR_REVIEW = "AWAITING_DOCTOR_REVIEW"
    DOCTOR_APPROVED = "DOCTOR_APPROVED"


class ResultSource(enum.StrEnum):
    PDF_TEXT = "pdf_text"
    OCR = "ocr"
    AI_STRUCTURED = "ai_structured"
    MANUAL = "manual"
    ORG_IMPORT = "org_import"  # imported from the organization (LIS) database, unconfirmed


@model("users")
class User(Base):
    id: str = field(default_factory=_uuid)
    email: str  # unique
    password_hash: str
    name: str
    role: Role = Role.PATIENT
    registration_no: str | None = None  # doctors only
    created_at: datetime = field(default_factory=_now)


@model("patients")
class Patient(Base):
    id: str = field(default_factory=_uuid)
    owner_user_id: str | None = None
    name: str
    age: int | None = None  # None = not provided / not on the report
    gender: str  # male | female | other | unknown
    height_cm: float | None = None
    weight_kg: float | None = None
    waist_cm: float | None = None
    phone: str | None = None
    email: str | None = None
    diet_preference: str  # veg|nonveg|eggetarian|vegan
    region: str | None = None
    allergies: list[str] = field(default_factory=list)
    is_pregnant: bool = False
    consent_at: datetime | None = None
    created_at: datetime = field(default_factory=_now)

    @property
    def reports(self) -> list["Report"]:
        return self.session().find(Report, patient_id=self.id)


@model("reports")
class Report(Base):
    id: str = field(default_factory=_uuid)
    public_ref: str  # unique, human-readable ID shown on the cover, e.g. AGL-2026-000123
    patient_id: str
    status: ReportStatus = ReportStatus.DRAFT
    package_name: str | None = None
    problems: list[str] = field(default_factory=list)
    problems_other: str | None = None
    current_medicines: str | None = None  # doctor-only visibility
    activity_level: str = "sedentary"
    language: str = "en"
    rules_snapshot: dict[str, Any] | None = None  # deterministic output
    generated_at: datetime | None = None
    approved_at: datetime | None = None  # set when the doctor approves: the report shows "Consultation: yes"
    downloaded_at: datetime | None = None  # first PDF download: the report shows "Downloaded: yes"
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)  # set on every saved change

    @property
    def patient(self) -> Patient:
        p = self.session().get(Patient, self.patient_id)
        if p is None:
            raise LookupError("report without patient")
        return p

    @property
    def results(self) -> list["LabResult"]:
        return self.session().find(LabResult, report_id=self.id)

    @property
    def consultations(self) -> list["Consultation"]:
        return self.session().find(Consultation, report_id=self.id)


class _InReport(Base):
    report_id: str

    @property
    def report(self) -> Report:
        r = self.session().get(Report, self.report_id)
        if r is None:
            raise LookupError("report not found")
        return r


@model("lab_results")
class LabResult(_InReport):
    id: str = field(default_factory=_uuid)
    report_id: str
    analyte_code: str | None = None  # None = unmatched
    raw_name: str
    value: float | None = None
    value_text: str | None = None  # qualitative, e.g. "Nil"
    unit: str | None = None
    ref_low: float | None = None
    ref_high: float | None = None
    ref_text: str | None = None
    sample_date: date | None = None
    source: ResultSource
    confirmed: bool = False  # user confirmed in wizard step 4
    is_current: bool = True  # False = from a previous report
    low_confidence: bool = False
    warnings: list[str] = field(default_factory=list)
    row_order: int = 0


@model("consultations")
class Consultation(_InReport):
    id: str = field(default_factory=_uuid)
    report_id: str
    output: dict[str, Any]  # validated ConsultationOutput
    input_hash: str  # sha256 of the de-identified input
    model: str
    prompt_version: str
    is_fallback: bool = False
    guard_triggered: bool = False
    doctor_edited: bool = False
    is_active: bool = True
    # Independent evaluation (app/ai_evaluation): decision and structured record. None = not evaluated.
    evaluation_decision: str | None = None  # PASS | FAIL | HUMAN_REVIEW | REGENERATE
    evaluation: dict[str, Any] | None = None
    created_at: datetime = field(default_factory=_now)


@model("ai_activity")
class AIActivity(_InReport):
    """One AI step as staff may see it (app/services/ai/activity.py): an allowlisted record, never the
    provider's request or answer. Deleted with its report."""

    id: str = field(default_factory=_uuid)
    report_id: str
    record: dict[str, Any]  # app.api.schemas.ActivityRecord, camelCase
    created_at: datetime = field(default_factory=_now)


@model("ai_usage")
class AIUsage(Base):
    """Tokens one AI request used (see app/services/ai/usage.py). Counts only: no prompts, no output.

    Kept after its report is deleted, so the totals match what the AI key used.
    """

    id: str = field(default_factory=_uuid)
    report_id: str | None = None
    purpose: str  # consultation | extract | structure
    part: str | None = None  # advice part, e.g. AdviceFoods
    provider: str
    model: str
    outcome: str  # ok | retry_ok | fallback
    requests: int = 1  # API responses (first call + retries)
    input_tokens: int = 0
    output_tokens: int = 0  # includes thinking/reasoning tokens
    cached_input_tokens: int = 0  # part of input_tokens
    latency_ms: int = 0
    request_id: str | None = None  # the requestId the client saw (None: CLI or scheduler)
    provider_ids: list[str] = field(default_factory=list)  # the provider's message ids
    prompt_version: str | None = None
    created_at: datetime = field(default_factory=_now)
