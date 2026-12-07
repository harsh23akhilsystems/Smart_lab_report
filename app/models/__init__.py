"""SQLAlchemy models. See docs/specs/data-model.md — keep the two in sync."""

import enum
import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import JSON, Date, DateTime, Enum, Float, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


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


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.PATIENT)
    registration_no: Mapped[str | None] = mapped_column(String(64))  # doctors only
    signature_path: Mapped[str | None] = mapped_column(String(512))  # doctors only
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Patient(Base):
    __tablename__ = "patients"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(255))
    age: Mapped[int | None]  # None = not provided / not on the report
    gender: Mapped[str] = mapped_column(String(16))  # male | female | other | unknown
    height_cm: Mapped[float | None] = mapped_column(Float)
    weight_kg: Mapped[float | None] = mapped_column(Float)
    waist_cm: Mapped[float | None] = mapped_column(Float)
    phone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(255))
    diet_preference: Mapped[str] = mapped_column(String(16))  # veg|nonveg|eggetarian|vegan
    region: Mapped[str | None] = mapped_column(String(64))
    allergies: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_pregnant: Mapped[bool] = mapped_column(default=False)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    reports: Mapped[list["Report"]] = relationship(back_populates="patient")


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    # Human-readable ID shown on the cover, e.g. AGL-2026-000123
    public_ref: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.id"))
    status: Mapped[ReportStatus] = mapped_column(Enum(ReportStatus), default=ReportStatus.DRAFT)
    package_name: Mapped[str | None] = mapped_column(String(128))
    problems: Mapped[list[str]] = mapped_column(JSON, default=list)
    problems_other: Mapped[str | None] = mapped_column(Text)
    current_medicines: Mapped[str | None] = mapped_column(Text)  # doctor-only visibility
    activity_level: Mapped[str] = mapped_column(String(16), default="sedentary")
    language: Mapped[str] = mapped_column(String(5), default="en")
    rules_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # deterministic output
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    patient: Mapped[Patient] = relationship(back_populates="reports")
    files: Mapped[list["UploadedFile"]] = relationship(back_populates="report")
    results: Mapped[list["LabResult"]] = relationship(back_populates="report")
    consultations: Mapped[list["Consultation"]] = relationship(back_populates="report")
    prescriptions: Mapped[list["Prescription"]] = relationship(back_populates="report")


class UploadedFile(Base):
    __tablename__ = "uploaded_files"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id"))
    original_name: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int]
    storage_key: Mapped[str] = mapped_column(String(512))  # encrypted blob location
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    sample_date: Mapped[date | None] = mapped_column(Date)
    is_current: Mapped[bool] = mapped_column(default=True)  # False = previous report for trends
    extraction_method: Mapped[str | None] = mapped_column(String(16))  # pdf_text|ocr
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    report: Mapped[Report] = relationship(back_populates="files")


class LabResult(Base):
    __tablename__ = "lab_results"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id"), index=True)
    file_id: Mapped[str | None] = mapped_column(ForeignKey("uploaded_files.id"))
    analyte_code: Mapped[str | None] = mapped_column(String(32), index=True)  # None = unmatched
    raw_name: Mapped[str] = mapped_column(String(255))
    value: Mapped[float | None] = mapped_column(Float)
    value_text: Mapped[str | None] = mapped_column(String(64))  # qualitative, e.g. "Nil"
    unit: Mapped[str | None] = mapped_column(String(32))
    ref_low: Mapped[float | None] = mapped_column(Float)
    ref_high: Mapped[float | None] = mapped_column(Float)
    ref_text: Mapped[str | None] = mapped_column(String(64))
    sample_date: Mapped[date | None] = mapped_column(Date)
    source: Mapped[ResultSource] = mapped_column(Enum(ResultSource))
    confirmed: Mapped[bool] = mapped_column(default=False)  # user confirmed in wizard step 4
    is_current: Mapped[bool] = mapped_column(default=True)  # False = from a previous report
    low_confidence: Mapped[bool] = mapped_column(default=False)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    row_order: Mapped[int] = mapped_column(default=0)

    report: Mapped[Report] = relationship(back_populates="results")


class Consultation(Base):
    __tablename__ = "consultations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id"), index=True)
    output: Mapped[dict[str, Any]] = mapped_column(JSON)  # validated ConsultationOutput
    input_hash: Mapped[str] = mapped_column(String(64))  # sha256 of the de-identified input
    model: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(16))
    is_fallback: Mapped[bool] = mapped_column(default=False)
    guard_triggered: Mapped[bool] = mapped_column(default=False)
    doctor_edited: Mapped[bool] = mapped_column(default=False)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    report: Mapped[Report] = relationship(back_populates="consultations")


class AIUsage(Base):
    """Tokens one AI request used (see app/services/ai/usage.py). Counts only: no prompts, no output.

    `report_id` is not a foreign key on purpose: the tokens stay counted after a report is deleted.
    """

    __tablename__ = "ai_usage"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    report_id: Mapped[str | None] = mapped_column(String(32), index=True)
    purpose: Mapped[str] = mapped_column(String(16))  # consultation | extract | structure
    part: Mapped[str | None] = mapped_column(String(48))  # advice part, e.g. AdviceFoods
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(16))  # ok | retry_ok | fallback
    requests: Mapped[int] = mapped_column(default=1)  # API responses (first call + retries)
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)  # includes thinking/reasoning tokens
    cached_input_tokens: Mapped[int] = mapped_column(default=0)  # part of input_tokens
    latency_ms: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class Prescription(Base):
    __tablename__ = "prescriptions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id"), index=True)
    doctor_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    drug_food_caution: Mapped[str | None] = mapped_column(Text)
    doctor_name: Mapped[str | None] = mapped_column(String(255))
    registration_no: Mapped[str | None] = mapped_column(String(64))
    signature_path: Mapped[str | None] = mapped_column(String(512))
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    report: Mapped[Report] = relationship(back_populates="prescriptions")


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))  # e.g. prescription.update, report.approve
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(32), index=True)
    diff: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # no free-text PHI beyond the change
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
