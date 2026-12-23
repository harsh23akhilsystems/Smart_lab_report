"""Allowlist of everything /api/v1 can return, and the /reviews request. What is not here cannot leave.

Never add: model, provider, usage, cost, prompt version, upstream ids, internal decisions or raw AI text.
The wizard's request models are in src/app/schemas.
"""

from datetime import date, datetime
from typing import Literal

from pydantic import Field, field_validator

from app.routers.api.envelope import ErrorCode
from app.schemas.common import CamelModel
from app.services.ai.advice.schemas import PatientAdvice

# ───────────── reports ─────────────


class Health(CamelModel):
    healthy: bool


class PatientSummary(CamelModel):
    name: str | None
    age: int | None
    gender: str | None


class QuickReport(CamelModel):
    """What ended up on the report (typed details win over what was read from the file)."""

    url: str = Field(examples=["/report/4f0c…"])
    found: int
    read_by_ai: int
    messages: list[str]
    patient: PatientSummary


class Analyte(CamelModel):
    code: str
    name: str
    unit: str
    group: str
    qualitative: bool


class Catalog(CamelModel):
    analytes: list[Analyte]


class Problem(CamelModel):
    code: str
    label: str


class Problems(CamelModel):
    problems: list[Problem]


class ReportCreated(CamelModel):
    id: str
    public_ref: str


class ReportSaved(CamelModel):
    id: str


class ReportDeleted(CamelModel):
    id: str
    deleted: Literal[True] = True


class ReportListItem(CamelModel):
    id: str
    public_ref: str
    status: str
    created_at: str


class ReportList(CamelModel):
    reports: list[ReportListItem]


class ResultRow(CamelModel):
    id: str
    analyte_code: str | None
    raw_name: str
    value: float | None
    value_text: str | None
    unit: str | None
    ref_low: float | None
    ref_high: float | None
    sample_date: date | None
    is_current: bool
    source: str
    low_confidence: bool
    warnings: list[str]
    confirmed: bool


class ReportDetails(CamelModel):
    name: str
    age: int | None
    gender: str
    height_cm: float | None
    weight_kg: float | None
    waist_cm: float | None
    phone: str | None
    email: str | None
    diet_preference: str
    region: str | None
    allergies: list[str]
    is_pregnant: bool
    consent: bool
    language: str
    package_name: str | None
    problems: list[str]
    problems_other: str | None
    current_medicines: str | None
    activity: str
    hospital_id: str | None = None


class ReportDraft(CamelModel):
    id: str
    status: str
    details: ReportDetails
    rows: list[ResultRow]


class UploadResult(CamelModel):
    name: str
    found: int
    messages: list[str]
    rows: list[ResultRow]


class ResultsSaved(CamelModel):
    saved: int


class ReportLink(CamelModel):
    url: str


# ───────────── review ─────────────

Score = int


class ReviewScores(CamelModel):
    clinical_accuracy: Score = Field(ge=0, le=10)
    factual_consistency: Score = Field(ge=0, le=10)
    evidence_support: Score = Field(ge=0, le=10)
    hallucination: Score = Field(ge=0, le=10)
    completeness: Score = Field(ge=0, le=10)
    patient_safety: Score = Field(ge=0, le=10)
    clarity: Score = Field(ge=0, le=10)


class ReviewFinding(CamelModel):
    category: str
    severity: Literal["critical", "high", "medium", "low"]
    section: str
    message: str


class Review(CamelModel):
    verdict: Literal["pass", "revise", "block"]
    scores: ReviewScores
    findings: list[ReviewFinding]
    unsupported_claims: list[str]
    missing_information: list[str]
    summary: str


class ReviewData(CamelModel):
    review: Review


class ReviewPatient(CamelModel):
    """No name, contact or id: this API never needs to know who the patient is."""

    age: int = Field(ge=1, le=120, strict=True)
    sex: Literal["male", "female", "other"]
    diet_preference: Literal["veg", "nonveg", "eggetarian", "vegan"] = "veg"
    activity: Literal["sedentary", "light", "moderate", "active"] = "sedentary"
    allergies: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("allergies")
    @classmethod
    def _short(cls, v: list[str]) -> list[str]:
        if any(len(a) > 40 for a in v):
            raise ValueError("each allergy must be 40 characters or fewer")
        return [a.strip() for a in v if a.strip()]


class ReviewLab(CamelModel):
    """A value as printed. There is no status field: high, low and critical are calculated by the server."""

    code: str = Field(min_length=1, max_length=32)
    value: float = Field(strict=True, allow_inf_nan=False)
    unit: str = Field(min_length=1, max_length=32)
    range: str | None = Field(default=None, max_length=40, examples=["<6", "4-11"])


class ReviewOptions(CamelModel):
    language: Literal["en", "hi"] = "en"


class ReviewRequest(CamelModel):
    patient: ReviewPatient
    labs: list[ReviewLab] = Field(min_length=1, max_length=200)
    options: ReviewOptions = Field(default_factory=ReviewOptions)


# ───────────── activity ("Request & Response" panel, staff and admin only) ─────────────


class ActivityPatient(CamelModel):
    """No name, contact or id."""

    age: int | None
    sex: str
    diet_preference: str
    activity: str
    allergies: list[str]


class ActivityLab(CamelModel):
    code: str
    value: float | str | None
    unit: str
    range: str
    status: str


class ActivityRequest(CamelModel):
    patient: ActivityPatient
    labs: list[ActivityLab]
    language: str
    report_date: date | None
    urgency: str


class ActivityChecks(CamelModel):
    """null = could not be checked (for example, no answer arrived)."""

    format_valid: bool | None
    numbers_match_data: bool | None


class ActivityResponse(CamelModel):
    result: PatientAdvice | Review | None
    checks: ActivityChecks


class ActivityError(CamelModel):
    code: ErrorCode
    message: str


class ActivityRecord(CamelModel):
    """One AI step of a report, in our own words. The stored records have exactly these fields."""

    request_id: str | None
    step: Literal["Advice generation", "Quality review"]
    status: Literal["success", "failed"]
    started_at: datetime
    duration_ms: int | None
    attempt: int
    request: ActivityRequest
    response: ActivityResponse
    error: ActivityError | None
    rebuilt: bool = False  # made later from the saved report: time and attempts were not recorded


class ActivityList(CamelModel):
    activity: list[ActivityRecord]


# ───────────── hospitals (docs/specs/hospitals.md) ─────────────


class AccreditationOut(CamelModel):
    """`status` says what may be claimed: only VERIFIED (by an admin) and unexpired is printed on reports."""

    id: str
    kind: str
    name: str
    certificate_no: str
    valid_until: date | None
    status: Literal["SELF_DECLARED", "VERIFIED", "REJECTED"]
    printed: bool  # verified and not expired: shown under the hospital name on reports
    has_certificate: bool


class LabOut(CamelModel):
    name: str
    address: str | None
    phone: str | None
    email: str | None
    logo_url: str | None


class HospitalSummary(CamelModel):
    id: str
    name: str
    lab_name: str | None
    city_line: str  # address, shortened for the picker
    logo_url: str | None
    is_demo: bool
    accreditations: list[AccreditationOut]


class HospitalList(CamelModel):
    hospitals: list[HospitalSummary]
    can_add: bool


class HospitalOut(CamelModel):
    id: str
    name: str
    address: str
    phone: str
    email: str
    website: str | None
    brand_color: str
    logo_url: str | None
    is_demo: bool
    can_edit: bool
    lab: LabOut | None
    accreditations: list[AccreditationOut]


class AccreditationStatusIn(CamelModel):
    status: Literal["SELF_DECLARED", "VERIFIED", "REJECTED"]


class PrintPreview(CamelModel):
    """The first pages of the PDF as it would be downloaded and its page count. `pages` are image paths
    on this server, valid for a few minutes and for this user only."""

    pages: list[str]
    page_count: int


class PrintLink(CamelModel):
    url: str  # one-time-style signed link, valid 5 minutes, for this user only
