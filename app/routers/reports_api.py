"""Wizard APIs: create report, upload, extract, confirm values, generate, regenerate, delete."""

import hashlib
import logging
from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import select

from app.config import get_settings
from app.limiter import limiter
from app.models import (
    LabResult,
    Patient,
    Report,
    ReportStatus,
    ResultSource,
    Role,
    UploadedFile,
    User,
)
from app.schemas import PROBLEMS, ResultsIn, WizardDetails
from app.security import CSRF, DB, CurrentUser, get_report_for, require_role
from app.services.ai.service import default_client
from app.services.ai.structure import structure_lines
from app.services.extraction.pipeline import ExtractionError, extract, sniff_kind
from app.services.latency_trace import collect
from app.services.quick import QuickError, build_quick_report
from app.services.report.generate import (
    GenerationError,
    delete_report,
    generate_report,
    new_public_ref,
)
from app.services.rules.catalog import load_catalog
from app.services.storage import get_storage
from app.services.timing import stage

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

Creator = Annotated[User, Depends(require_role(Role.PATIENT, Role.STAFF, Role.ADMIN))]
MIME = {"pdf": "application/pdf", "jpeg": "image/jpeg", "png": "image/png"}


def _row_json(r: LabResult) -> dict[str, Any]:
    return {
        "id": r.id,
        "file_id": r.file_id,
        "analyte_code": r.analyte_code,
        "raw_name": r.raw_name,
        "value": r.value,
        "value_text": r.value_text,
        "unit": r.unit,
        "ref_low": r.ref_low,
        "ref_high": r.ref_high,
        "sample_date": r.sample_date.isoformat() if r.sample_date else None,
        "is_current": r.is_current,
        "source": r.source.value,
        "low_confidence": r.low_confidence,
        "warnings": r.warnings or [],
        "confirmed": r.confirmed,
    }


def _file_json(f: UploadedFile) -> dict[str, Any]:
    return {
        "id": f.id,
        "name": f.original_name,
        "size": f.size_bytes,
        "is_current": f.is_current,
        "sample_date": f.sample_date.isoformat() if f.sample_date else None,
        "extraction_method": f.extraction_method,
    }


def _details_json(report: Report) -> dict[str, Any]:
    p = report.patient
    return {
        "name": p.name,
        "age": p.age,
        "gender": p.gender,
        "height_cm": p.height_cm,
        "weight_kg": p.weight_kg,
        "waist_cm": p.waist_cm,
        "phone": p.phone,
        "email": p.email,
        "diet_preference": p.diet_preference,
        "region": p.region,
        "allergies": p.allergies or [],
        "is_pregnant": p.is_pregnant,
        "consent": p.consent_at is not None,
        "language": report.language,
        "package_name": report.package_name,
        "problems": report.problems or [],
        "problems_other": report.problems_other,
        "current_medicines": report.current_medicines,
        "activity": report.activity_level,
    }


def _quick_report_traced(*args: Any, **kwargs: Any) -> Any:
    """build_quick_report with a latency trace (runs in the worker thread, so stages are captured)."""
    with collect("quick_report") as trace:
        res = build_quick_report(*args, **kwargs)
        trace.set_report(res.report)
        return res


@router.post("/quick-report", dependencies=[CSRF])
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
    height_cm: Annotated[float | None, Form(ge=50, le=250)] = None,
    weight_kg: Annotated[float | None, Form(ge=10, le=300)] = None,
    diet_preference: Annotated[str, Form(pattern="^(veg|nonveg|eggetarian|vegan|)$")] = "",
    problems: Annotated[list[str] | None, Form()] = None,
) -> JSONResponse:
    """Demo one-step flow: upload any report and/or type values → AI reads data → fixed Smart Report."""
    upload = None
    if file is not None and file.filename:
        limit = get_settings().max_upload_mb * 1024 * 1024
        data = await file.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, f"Files must be {get_settings().max_upload_mb} MB or smaller.")
        upload = (file.filename, data)
    details = {
        "name": name.strip(),
        "age": age,
        "gender": gender,
        "height_cm": height_cm,
        "weight_kg": weight_kg,
        "diet_preference": diet_preference,
        "problems": [p for p in (problems or []) if p in PROBLEMS] or None,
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
        raise HTTPException(400, str(e)) from e
    db.commit()
    return JSONResponse(
        {
            "url": f"/report/{res.report.id}",
            "found": res.found,
            "by_ai": res.by_ai,
            "ai_used": res.ai_used,
            "messages": res.messages,
            # What ended up on the report (typed details win over what was read from the file).
            "patient": {
                "name": res.report.patient.name,
                "age": res.report.patient.age,
                "gender": res.report.patient.gender,
            },
        }
    )


@router.get("/catalog")
def catalog(_: CurrentUser) -> list[dict[str, Any]]:
    return [
        {
            "code": a.code,
            "name": a.displayName,
            "unit": a.defaultUnit,
            "group": a.group,
            "qualitative": a.qualitative,
        }
        for a in load_catalog().analytes
    ]


@router.get("/problems")
def problems(_: CurrentUser) -> dict[str, str]:
    return PROBLEMS


def _apply_details(report: Report, d: WizardDetails) -> None:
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
def create_report(d: WizardDetails, user: Creator, db: DB) -> dict[str, str]:
    patient = Patient(
        owner_user_id=user.id if user.role == Role.PATIENT else None,
        name=d.name,
        age=d.age,
        gender=d.gender,
        height_cm=d.height_cm,
        weight_kg=d.weight_kg,
        diet_preference=d.diet_preference,
    )
    report = Report(public_ref=new_public_ref(db), patient=patient, status=ReportStatus.DRAFT)
    _apply_details(report, d)
    db.add_all([patient, report])
    db.commit()
    return {"id": report.id, "public_ref": report.public_ref}


@router.get("/reports/{report_id}")
def get_report(report_id: str, user: CurrentUser, db: DB) -> dict[str, Any]:
    report = get_report_for(db, report_id, user, edit=True)
    return {
        "id": report.id,
        "status": report.status.value,
        "details": _details_json(report),
        "files": [_file_json(f) for f in report.files],
        "rows": [_row_json(r) for r in sorted(report.results, key=lambda r: (not r.is_current, r.row_order))],
    }


@router.put("/reports/{report_id}", dependencies=[CSRF])
def update_report(report_id: str, d: WizardDetails, user: CurrentUser, db: DB) -> dict[str, str]:
    report = get_report_for(db, report_id, user, edit=True)
    _apply_details(report, d)
    db.commit()
    return {"id": report.id}


@router.post("/reports/{report_id}/files", dependencies=[CSRF])
@limiter.limit(lambda: get_settings().rate_limit_upload)
async def upload_file(
    request: Request,
    report_id: str,
    user: CurrentUser,
    db: DB,
    file: Annotated[UploadFile, File()],
    is_current: Annotated[bool, Form()] = True,
    sample_date: Annotated[date | None, Form()] = None,
) -> JSONResponse:
    report = get_report_for(db, report_id, user, edit=True)
    if report.patient.consent_at is None:
        raise HTTPException(400, "Consent is required before uploading.")
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"Files must be {get_settings().max_upload_mb} MB or smaller.")
    kind = sniff_kind(data)
    if kind is None:
        raise HTTPException(415, "Please upload a PDF, JPG or PNG file.")
    digest = hashlib.sha256(data).hexdigest()
    dup = next((f for f in report.files if f.sha256 == digest), None)
    if dup is not None:
        return JSONResponse(_file_json(dup))
    key = await run_in_threadpool(get_storage().put, data)
    uf = UploadedFile(
        report_id=report.id,
        original_name=(file.filename or f"report.{kind}")[:200],
        mime_type=MIME[kind],
        size_bytes=len(data),
        storage_key=key,
        sha256=digest,
        sample_date=sample_date,
        is_current=is_current,
    )
    db.add(uf)
    db.commit()
    return JSONResponse(_file_json(uf), status_code=201)


@router.delete("/reports/{report_id}/files/{file_id}", dependencies=[CSRF])
def delete_file(report_id: str, file_id: str, user: CurrentUser, db: DB) -> dict[str, bool]:
    report = get_report_for(db, report_id, user, edit=True)
    f = next((f for f in report.files if f.id == file_id), None)
    if f is None:
        raise HTTPException(404, "File not found.")
    for r in list(report.results):
        if r.file_id == f.id:
            db.delete(r)
    get_storage().delete(f.storage_key)
    db.delete(f)
    db.commit()
    return {"ok": True}


@router.post("/reports/{report_id}/extract", dependencies=[CSRF])
async def extract_values(report_id: str, user: CurrentUser, db: DB) -> dict[str, Any]:
    report = get_report_for(db, report_id, user, edit=True)
    if not report.files:
        raise HTTPException(400, "Please upload at least one report first.")
    messages: list[str] = []
    client = default_client("extract")
    order = max((r.row_order for r in report.results), default=0)
    for f in report.files:
        if f.extraction_method is not None:
            continue  # already extracted; user edits are preserved
        try:
            data = await run_in_threadpool(get_storage().get, f.storage_key)
            res = await run_in_threadpool(extract, data)
        except ExtractionError as e:
            messages.append(f"{f.original_name}: {e}")
            continue
        extra = []
        if client is not None and res.unparsed_lines:
            try:
                extra = await run_in_threadpool(
                    structure_lines, client, res.unparsed_lines, report.patient.name
                )
            except Exception as e:  # AI is optional here
                log.warning("ai.structure_failed", extra={"error": type(e).__name__})
        f.extraction_method = res.method
        if f.sample_date is None:
            f.sample_date = res.sample_date
        found = {er.code for er in res.rows if er.code}
        items = [(er.row, er.code, er.source) for er in res.rows] + [
            (row, code, "ai_structured") for row, code in extra if code not in found
        ]
        for row, code, source in items:
            order += 1
            db.add(
                LabResult(
                    report_id=report.id,
                    file_id=f.id,
                    analyte_code=code,
                    raw_name=row.raw_name[:160],
                    value=row.value,
                    value_text=row.value_text,
                    unit=row.unit,
                    ref_low=row.ref_low,
                    ref_high=row.ref_high,
                    ref_text=row.ref_text,
                    sample_date=f.sample_date,
                    source=ResultSource(source),
                    confirmed=False,
                    is_current=f.is_current,
                    low_confidence=row.low_confidence,
                    warnings=row.warnings,
                    row_order=order,
                )
            )
        # Previous results printed next to the current ones ("Before" column) → trend data.
        if f.is_current:
            for er in res.rows:
                if er.code is None or er.row.prev_value is None:
                    continue
                order += 1
                db.add(
                    LabResult(
                        report_id=report.id,
                        file_id=f.id,
                        analyte_code=er.code,
                        raw_name=er.row.raw_name[:160],
                        value=er.row.prev_value,
                        unit=er.row.unit,
                        ref_low=er.row.ref_low,
                        ref_high=er.row.ref_high,
                        ref_text=er.row.ref_text,
                        sample_date=res.previous_date,
                        source=ResultSource(er.source),
                        confirmed=False,
                        is_current=False,
                        low_confidence=er.row.low_confidence,
                        warnings=[],
                        row_order=order,
                    )
                )
        if not items:
            messages.append(f"{f.original_name}: no test values found — you can add them manually.")
    if report.status == ReportStatus.DRAFT:
        report.status = ReportStatus.EXTRACTED
    db.commit()
    db.refresh(report)
    return {
        "rows": [_row_json(r) for r in sorted(report.results, key=lambda r: (not r.is_current, r.row_order))],
        "files": [_file_json(f) for f in report.files],
        "messages": messages,
    }


@router.put("/reports/{report_id}/results", dependencies=[CSRF])
def save_results(report_id: str, body: ResultsIn, user: CurrentUser, db: DB) -> dict[str, Any]:
    report = get_report_for(db, report_id, user, edit=True)
    codes = load_catalog().by_code()
    file_ids = {f.id for f in report.files}
    for r in list(report.results):
        db.delete(r)
    db.flush()
    for i, row in enumerate(body.rows):
        code = row.analyte_code if row.analyte_code in codes else None
        db.add(
            LabResult(
                report_id=report.id,
                file_id=row.file_id if row.file_id in file_ids else None,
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
    return {"ok": True, "saved": len(body.rows)}


@router.post("/reports/{report_id}/generate", dependencies=[CSRF])
@limiter.limit(lambda: get_settings().rate_limit_generate)
def generate(request: Request, report_id: str, user: CurrentUser, db: DB) -> dict[str, str]:
    report = get_report_for(db, report_id, user, edit=True)
    try:
        with collect("generate") as trace:
            trace.set_report(report)
            generate_report(db, report, user)
    except GenerationError as e:
        raise HTTPException(400, str(e)) from e
    db.commit()
    return {"url": f"/report/{report.id}"}


@router.post("/reports/{report_id}/regenerate-advice", dependencies=[CSRF])
@limiter.limit(lambda: get_settings().rate_limit_generate)
def regenerate_advice(
    request: Request,
    report_id: str,
    user: Annotated[User, Depends(require_role(Role.STAFF, Role.DOCTOR, Role.ADMIN))],
    db: DB,
) -> Response:
    report = get_report_for(db, report_id, user)
    try:
        with collect("regenerate_advice") as trace:
            trace.set_report(report)
            generate_report(db, report, user, force_ai=True)
    except GenerationError as e:
        raise HTTPException(400, str(e)) from e
    db.commit()
    from_doctor = "/doctor/" in (request.headers.get("referer") or "")
    target = f"/doctor/reports/{report.id}" if from_doctor else f"/report/{report.id}"
    return RedirectResponse(f"{target}?msg=New+advice+generated", status_code=303)


@router.post("/reports/{report_id}/delete", dependencies=[CSRF])
def delete(report_id: str, user: CurrentUser, db: DB) -> Response:
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(404, "Report not found.")
    allowed = (
        user.role == Role.ADMIN
        or (user.role == Role.PATIENT and report.patient.owner_user_id == user.id)
        or user.role == Role.STAFF
    )
    if not allowed:
        raise HTTPException(404, "Report not found.")
    delete_report(db, report, user)
    db.commit()
    return RedirectResponse("/reports?deleted=1", status_code=303)


@router.get("/reports")
def list_reports(user: CurrentUser, db: DB) -> list[dict[str, Any]]:
    q = select(Report).order_by(Report.created_at.desc()).limit(200)
    if user.role == Role.PATIENT:
        q = q.join(Patient).where(Patient.owner_user_id == user.id)
    return [
        {
            "id": r.id,
            "public_ref": r.public_ref,
            "status": r.status.value,
            "created_at": r.created_at.isoformat(),
        }
        for r in db.scalars(q)
    ]
