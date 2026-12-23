"""The JSON API, /api/v1: reports (create, upload, confirm values, generate, delete) and advice reviews.

Every route returns `ok(<model from src/app/routers/api/schemas.py>)`, the allowlisted envelope.
Errors are raised as ApiError (or by the shared guards) and formatted by src/app/routers/api/errors.py.
"""

import logging
from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.limiter import api_rate_limit, limiter
from app.core.request_context import keep_private
from app.core.security import CSRF, DB, CurrentUser, get_report_for, require_role, visible_reports
from app.models import LabResult, Patient, Report, ReportStatus, ResultSource, Role, User
from app.routers.api import schemas as out
from app.routers.api.envelope import API_PREFIX, ApiError, ErrorCode, ErrorDetail, Failure, Success, ok
from app.routers.api.review import create_review, stored_review
from app.schemas import PROBLEMS, ResultsIn, WizardDetails
from app.services.ai.advice.service import active_consultation, default_client
from app.services.ai.monitoring import activity, usage
from app.services.ai.reading.structure import structure_lines
from app.services.extraction.pipeline import ExtractionError, extract, sniff_kind
from app.services.extraction.store import save_extracted
from app.services.hospitals.service import (
    HospitalError,
    HospitalNotFound,
    change_report_hospital,
    hospital_for_new_report,
)
from app.services.latency_trace import collect
from app.services.quick import QuickError, build_quick_report
from app.services.report.generate import (
    GenerationError,
    delete_report,
    generate_report,
    new_public_ref,
)
from app.services.rules.catalog import load_catalog
from app.services.timing import stage

log = logging.getLogger(__name__)
_ERRORS: dict[int | str, dict[str, Any]] = {
    s: {"model": Failure} for s in (400, 401, 403, 404, 409, 422, 429, 500, 503)
}
router = APIRouter(prefix=API_PREFIX, dependencies=[Depends(api_rate_limit)], responses=_ERRORS)

Creator = Annotated[User, Depends(require_role(Role.PATIENT, Role.STAFF, Role.ADMIN))]


Clinician = Annotated[User, Depends(require_role(Role.STAFF, Role.DOCTOR, Role.ADMIN))]


def _invalid(field: str, issue: str) -> ApiError:
    return ApiError(ErrorCode.VALIDATION_ERROR, issue, [ErrorDetail(field=field, issue=issue)])


def hospital_not_found() -> ApiError:
    return ApiError(
        ErrorCode.NOT_FOUND,
        "This hospital was not found.",
        [ErrorDetail(field="hospitalId", issue="was not found")],
    )


def _hospital_for(db: Any, user: User, hospital_id: str | None) -> str | None:
    """The hospital a new report is made for; an ID the user may not use is "not found"."""
    try:
        return hospital_for_new_report(db, user, hospital_id)
    except HospitalNotFound as e:
        raise hospital_not_found() from e


def _row(r: LabResult) -> out.ResultRow:
    return out.ResultRow(
        id=r.id,
        analyte_code=r.analyte_code,
        raw_name=r.raw_name,
        value=r.value,
        value_text=r.value_text,
        unit=r.unit,
        ref_low=r.ref_low,
        ref_high=r.ref_high,
        sample_date=r.sample_date,
        is_current=r.is_current,
        source=r.source.value,
        low_confidence=r.low_confidence,
        warnings=r.warnings or [],
        confirmed=r.confirmed,
    )


def _rows(report: Report) -> list[out.ResultRow]:
    return [_row(r) for r in sorted(report.results, key=lambda r: (not r.is_current, r.row_order))]


def _details(report: Report) -> out.ReportDetails:
    p = report.patient
    return out.ReportDetails(
        name=p.name,
        age=p.age,
        gender=p.gender,
        height_cm=p.height_cm,
        weight_kg=p.weight_kg,
        waist_cm=p.waist_cm,
        phone=p.phone,
        email=p.email,
        diet_preference=p.diet_preference,
        region=p.region,
        allergies=p.allergies or [],
        is_pregnant=p.is_pregnant,
        consent=p.consent_at is not None,
        language=report.language,
        package_name=report.package_name,
        problems=report.problems or [],
        problems_other=report.problems_other,
        current_medicines=report.current_medicines,
        activity=report.activity_level,
        hospital_id=report.hospital_id,
    )


async def _read_upload(file: UploadFile) -> bytes:
    limit = get_settings().max_upload_mb
    data = await file.read(limit * 1024 * 1024 + 1)
    if len(data) > limit * 1024 * 1024:
        raise _invalid("file", f"Files must be {limit} MB or smaller.")
    if sniff_kind(data) is None:
        raise _invalid("file", "Please upload a PDF, JPG or PNG file.")
    return data


def known_form_fields(*names: str) -> Any:
    """Forms ignore extra fields by default; this refuses them like the JSON bodies do."""
    allowed = {*names, "csrf_token"}

    async def check(request: Request) -> None:
        extra = [k for k in (await request.form()) if k not in allowed]
        if extra:
            details = [ErrorDetail(field=k[:60], issue="is not a known field") for k in extra[:20]]
            raise ApiError(ErrorCode.VALIDATION_ERROR, None, details)

    return Depends(check)


def _quick_report_traced(*args: Any, **kwargs: Any) -> Any:
    """build_quick_report with a latency trace (runs in the worker thread, so stages are captured)."""
    with collect("quick_report") as trace:
        res = build_quick_report(*args, **kwargs)
        trace.set_report(res.report)
        return res


_QUICK_FIELDS = (
    "file",
    "text",
    "name",
    "age",
    "gender",
    "heightCm",
    "weightKg",
    "dietPreference",
    "problems",
    "hospitalId",
)


@router.post("/quick-report", dependencies=[CSRF, known_form_fields(*_QUICK_FIELDS)])
@limiter.limit(lambda: get_settings().rate_limit_generate)
async def quick_report(
    request: Request,
    user: Creator,
    db: DB,
    file: Annotated[UploadFile | None, File()] = None,
    text: Annotated[str, Form(max_length=5000)] = "",
    name: Annotated[str, Form(max_length=120)] = "",
    age: Annotated[int | None, Form(ge=1, le=120)] = None,
    gender: Annotated[str, Form(pattern="^(male|female|other|)$")] = "",
    height_cm: Annotated[float | None, Form(alias="heightCm", ge=50, le=250)] = None,
    weight_kg: Annotated[float | None, Form(alias="weightKg", ge=10, le=300)] = None,
    diet_preference: Annotated[
        str, Form(alias="dietPreference", pattern="^(veg|nonveg|eggetarian|vegan|)$")
    ] = "",
    problems: Annotated[list[str] | None, Form()] = None,
    hospital_id: Annotated[str, Form(alias="hospitalId", max_length=32)] = "",
) -> Success[out.QuickReport]:
    """Demo one-step flow: upload any report and/or type values → AI reads data → fixed Smart Report."""
    upload = None
    if file is not None and file.filename:
        upload = (file.filename, await _read_upload(file))
    elif not text.strip():
        raise _invalid("file", "Upload a lab report or type at least one value.")
    if any(p not in PROBLEMS for p in problems or []):
        raise _invalid("problems", "contains an unknown problem")
    keep_private(name)
    hospital = _hospital_for(db, user, hospital_id or None)
    details = {
        "hospital_id": hospital,
        "name": name.strip(),
        "age": age,
        "gender": gender,
        "height_cm": height_cm,
        "weight_kg": weight_kg,
        "diet_preference": diet_preference,
        "problems": problems or None,
    }
    try:
        with stage("quick.total"):
            res = await run_in_threadpool(
                _quick_report_traced,
                db,
                user,
                details=details,
                file=upload,
                text=text,
                client=default_client("extract"),
            )
    except QuickError as e:
        db.rollback()
        raise ApiError(ErrorCode.PROCESSING_FAILED, str(e)) from e
    db.commit()
    p = res.report.patient
    return ok(
        out.QuickReport(
            url=f"/report/{res.report.id}",
            found=res.found,
            read_by_ai=res.by_ai,
            messages=res.messages,
            patient=out.PatientSummary(name=p.name, age=p.age, gender=p.gender),
        )
    )


@router.get("/catalog")
def catalog(_: CurrentUser) -> Success[out.Catalog]:
    analytes = [
        out.Analyte(
            code=a.code, name=a.displayName, unit=a.defaultUnit, group=a.group, qualitative=a.qualitative
        )
        for a in load_catalog().analytes
    ]
    return ok(out.Catalog(analytes=analytes))


@router.get("/problems")
def problems(_: CurrentUser) -> Success[out.Problems]:
    return ok(out.Problems(problems=[out.Problem(code=c, label=label) for c, label in PROBLEMS.items()]))


def _apply_details(report: Report, d: WizardDetails) -> None:
    keep_private(d.name)
    p = report.patient
    p.name, p.age, p.gender = d.name, d.age, d.gender
    p.height_cm, p.weight_kg, p.waist_cm = d.height_cm, d.weight_kg, d.waist_cm
    p.phone, p.email = d.phone, d.email
    p.diet_preference, p.region, p.allergies = d.diet_preference, d.region, d.allergies
    p.is_pregnant = d.is_pregnant
    if p.consent_at is None:
        p.consent_at = datetime.now(UTC)
    report.problems, report.problems_other = d.problems, d.problems_other
    report.current_medicines, report.activity_level = d.current_medicines, d.activity
    report.language, report.package_name = d.language, d.package_name


@router.post("/reports", dependencies=[CSRF])
def create_report(d: WizardDetails, user: Creator, db: DB) -> Success[out.ReportCreated]:
    patient = Patient(
        owner_user_id=user.id if user.role == Role.PATIENT else None,
        name=d.name,
        age=d.age,
        gender=d.gender,
        height_cm=d.height_cm,
        weight_kg=d.weight_kg,
        diet_preference=d.diet_preference,
    )
    report = Report(
        public_ref=new_public_ref(db),
        patient_id=patient.id,
        status=ReportStatus.DRAFT,
        hospital_id=_hospital_for(db, user, d.hospital_id),
    )
    db.add_all([patient, report])
    _apply_details(report, d)
    db.commit()
    return ok(out.ReportCreated(id=report.id, public_ref=report.public_ref))


@router.get("/reports/{report_id}")
def get_report(report_id: str, user: CurrentUser, db: DB) -> Success[out.ReportDraft]:
    report = get_report_for(db, report_id, user, edit=True)
    draft = out.ReportDraft(
        id=report.id, status=report.status.value, details=_details(report), rows=_rows(report)
    )
    return ok(draft)


@router.put("/reports/{report_id}", dependencies=[CSRF])
def update_report(report_id: str, d: WizardDetails, user: CurrentUser, db: DB) -> Success[out.ReportSaved]:
    report = get_report_for(db, report_id, user, edit=True)
    try:
        change_report_hospital(db, user, report, d.hospital_id)
    except HospitalNotFound as e:
        raise hospital_not_found() from e
    except HospitalError as e:
        raise _invalid("hospitalId", str(e)) from e
    _apply_details(report, d)
    db.commit()
    return ok(out.ReportSaved(id=report.id))


@router.post(
    "/reports/{report_id}/upload",
    status_code=201,
    dependencies=[CSRF, known_form_fields("file", "isCurrent", "sampleDate")],
)
@limiter.limit(lambda: get_settings().rate_limit_upload)
async def upload_file(
    request: Request,
    report_id: str,
    user: CurrentUser,
    db: DB,
    file: Annotated[UploadFile, File()],
    is_current: Annotated[bool, Form(alias="isCurrent")] = True,
    sample_date: Annotated[date | None, Form(alias="sampleDate")] = None,
) -> Success[out.UploadResult]:
    """Reads one uploaded file in memory and keeps only the values it contains (unconfirmed rows).
    The file itself is never stored."""
    report = get_report_for(db, report_id, user, edit=True)
    if report.patient.consent_at is None:
        raise _invalid("consent", "Consent is required before uploading.")
    name = (file.filename or "report")[:200]
    data = await _read_upload(file)
    try:
        res = await run_in_threadpool(extract, data)
    except ExtractionError as e:
        raise ApiError(ErrorCode.PROCESSING_FAILED, f"{name}: {e}") from e
    ai_rows: list[tuple[Any, str]] = []
    client = default_client("extract")
    if client is not None and res.unparsed_lines:
        with usage.track(report.id) as ai_calls:  # the worker thread shares this context
            try:
                ai_rows = await run_in_threadpool(
                    structure_lines, client, res.unparsed_lines, report.patient.name
                )
            except Exception as e:  # AI is optional here
                log.warning("ai.structure_failed", extra={"error": type(e).__name__})
        usage.save(db, report.id, ai_calls)
    order = max((r.row_order for r in report.results), default=0)
    order, found = save_extracted(
        db, report, res, ai_rows, order, is_current=is_current, sample_date=sample_date
    )
    if report.status == ReportStatus.DRAFT:
        report.status = ReportStatus.EXTRACTED
    db.commit()
    db.refresh(report)
    messages = [] if found else [f"{name}: no test values found — you can add them manually."]
    return ok(out.UploadResult(name=name, found=found, messages=messages, rows=_rows(report)))


@router.put("/reports/{report_id}/results", dependencies=[CSRF])
def save_results(report_id: str, body: ResultsIn, user: CurrentUser, db: DB) -> Success[out.ResultsSaved]:
    report = get_report_for(db, report_id, user, edit=True)
    codes = load_catalog().by_code()
    for r in list(report.results):
        db.delete(r)
    db.flush()
    for i, row in enumerate(body.rows):
        code = row.analyte_code if row.analyte_code in codes else None
        db.add(
            LabResult(
                report_id=report.id,
                analyte_code=code,
                raw_name=row.raw_name,
                value=row.value,
                value_text=row.value_text,
                unit=row.unit,
                ref_low=row.ref_low,
                ref_high=row.ref_high,
                sample_date=row.sample_date,
                source=ResultSource(row.source),
                confirmed=True,
                is_current=row.is_current,
                row_order=i,
            )
        )
    db.commit()
    return ok(out.ResultsSaved(saved=len(body.rows)))


@router.post("/reports/{report_id}/generate", dependencies=[CSRF])
@limiter.limit(lambda: get_settings().rate_limit_generate)
def generate(request: Request, report_id: str, user: CurrentUser, db: DB) -> Success[out.ReportLink]:
    report = get_report_for(db, report_id, user, edit=True)
    try:
        with collect("generate") as trace:
            trace.set_report(report)
            generate_report(db, report)
    except GenerationError as e:
        raise ApiError(ErrorCode.PROCESSING_FAILED, str(e)) from e
    db.commit()
    return ok(out.ReportLink(url=f"/report/{report.id}"))


def regenerate(db: Any, report: Report) -> None:
    """A new advice from the AI (also used by the report page's button)."""
    try:
        with collect("regenerate_advice") as trace:
            trace.set_report(report)
            generate_report(db, report, force_ai=True)
    except GenerationError as e:
        raise ApiError(ErrorCode.PROCESSING_FAILED, str(e)) from e
    db.commit()


@router.post("/reports/{report_id}/regenerate-advice", dependencies=[CSRF])
@limiter.limit(lambda: get_settings().rate_limit_generate)
def regenerate_advice(request: Request, report_id: str, user: Clinician, db: DB) -> Success[out.ReportLink]:
    report = get_report_for(db, report_id, user)
    regenerate(db, report)
    return ok(out.ReportLink(url=f"/report/{report.id}"))


@router.delete("/reports/{report_id}", dependencies=[CSRF])
def delete(report_id: str, user: CurrentUser, db: DB) -> Success[out.ReportDeleted]:
    report = get_report_for(db, report_id, user, edit=True)
    delete_report(db, report)
    db.commit()
    return ok(out.ReportDeleted(id=report_id))


@router.get("/reports")
def list_reports(user: CurrentUser, db: DB) -> Success[out.ReportList]:
    items = [
        out.ReportListItem(
            id=r.id, public_ref=r.public_ref, status=r.status.value, created_at=r.created_at.isoformat()
        )
        for r in visible_reports(db, user)
    ]
    return ok(out.ReportList(reports=items))


# ───────────── reviews (clinicians only: patients are never shown scores) ─────────────


@router.get("/reports/{report_id}/review")
def report_review(report_id: str, user: Clinician, db: DB) -> Success[out.ReviewData]:
    """The independent review stored with this report's current advice."""
    report = get_report_for(db, report_id, user)
    return ok(out.ReviewData(review=stored_review(active_consultation(db, report.id))))


@router.get("/reports/{report_id}/activity")
def report_activity(
    report_id: str, user: Annotated[User, Depends(require_role(Role.STAFF, Role.ADMIN))], db: DB
) -> Success[out.ActivityList]:
    """Each AI step of this report: what was asked, the checked result and any problem. Oldest first."""
    report = get_report_for(db, report_id, user)
    return ok(out.ActivityList(activity=activity.records_for(db, report)))


@router.post("/reviews", dependencies=[CSRF])
@limiter.limit(lambda: get_settings().rate_limit_generate)
def review(request: Request, body: out.ReviewRequest, user: Clinician, db: DB) -> Success[out.ReviewData]:
    """Writes advice for these values and returns its independent review. No patient data is saved."""
    return ok(out.ReviewData(review=create_review(db, body)))


# Last route: anything else under /api/v1, wrong methods included. Signed out → 401 like every real route,
# signed in → the generic 404, so an answer never shows which routes exist.
@router.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
def unknown(path: str, _: CurrentUser) -> None:
    raise ApiError(ErrorCode.NOT_FOUND)
