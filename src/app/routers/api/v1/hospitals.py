"""/api/v1 hospitals and PDF printing formats (docs/specs/hospitals.md).

Thin routes: the rules (who may use or edit a hospital, verified-only accreditation, branding) live in
src/app/services/hospitals/service.py. A hospital the user may not use answers 404, like an unknown one.
Included before reports_api in main.py, whose catch-all route must stay last.
"""

import json
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response
from pydantic import Field, ValidationError
from starlette.datastructures import UploadFile as StarletteUpload

from app.core.limiter import api_rate_limit, limiter
from app.core.security import CSRF, DB, CurrentUser, get_report_for, require_role
from app.models import AccreditationStatus, AssetKind, Hospital, HospitalAccreditation, Report, Role, User
from app.routers.api import schemas as out
from app.routers.api.envelope import API_PREFIX, ApiError, ErrorCode, ErrorDetail, Failure, Success, ok
from app.routers.api.errors import validation_details
from app.routers.api.v1.reports import hospital_not_found, known_form_fields
from app.schemas.common import CamelModel
from app.services.hospitals import printing
from app.services.hospitals import service as hs
from app.services.hospitals.assets import AssetError
from app.services.hospitals.print_template import PrintTemplate, TemplateKind, resolve
from app.services.timing import stage

_ERRORS: dict[int | str, dict[str, Any]] = {
    s: {"model": Failure} for s in (400, 401, 403, 404, 409, 422, 429)
}
router = APIRouter(prefix=API_PREFIX, dependencies=[Depends(api_rate_limit)], responses=_ERRORS)

Manager = Annotated[User, Depends(require_role(Role.STAFF, Role.ADMIN))]
Admin = Annotated[User, Depends(require_role(Role.ADMIN))]
Member = Annotated[User, Depends(require_role(Role.STAFF, Role.DOCTOR, Role.ADMIN))]

LOGO_MAX = 2 * 1024 * 1024
CERT_MAX = 5 * 1024 * 1024
_CREATE_FIELDS = (
    "name",
    "address",
    "phone",
    "email",
    "website",
    "labName",
    "labAddress",
    "labPhone",
    "labEmail",
    "brandColor",
    "noAccreditation",
    "accreditations",
    "hospitalLogo",
    "labLogo",
    *(f"certificate{i}" for i in range(hs.MAX_ACCREDITATIONS)),
)


class PrintRequest(CamelModel):
    """A printing format: the preset `kind`, plus the custom settings (letterhead and plain take only
    margins and notes; see print_template.resolve)."""

    kind: TemplateKind = "plain"
    settings: dict[str, Any] = Field(default_factory=dict, max_length=20)
    save_as_preferred: bool = False


# ───────────── helpers ─────────────


def _get(db: DB, user: User, hospital_id: str, *, edit: bool = False) -> Hospital:
    try:
        return hs.get_for(db, user, hospital_id, edit=edit)
    except hs.HospitalNotFound as e:
        raise hospital_not_found() from e


def _bad(e: hs.HospitalError | AssetError, field: str = "hospital") -> ApiError:
    name = getattr(e, "field", field)
    return ApiError(ErrorCode.VALIDATION_ERROR, str(e), [ErrorDetail(field=name, issue=str(e))])


def _invalid(e: ValidationError, prefix: str = "") -> ApiError:
    details = validation_details(e.errors())
    if prefix:
        details = [
            ErrorDetail(field=f"{prefix}.{d.field}" if d.field else prefix, issue=d.issue) for d in details
        ]
    return ApiError(ErrorCode.VALIDATION_ERROR, None, details)


async def _read(file: StarletteUpload | None, limit: int, field: str) -> bytes | None:
    if file is None or not file.filename:
        return None
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            f"Files must be {limit // (1024 * 1024)} MB or smaller.",
            [ErrorDetail(field=field, issue="is too large")],
        )
    return data or None


def asset_url(asset_id: str | None) -> str | None:
    return f"/hospital-assets/{asset_id}" if asset_id else None


def _acc(a: HospitalAccreditation) -> out.AccreditationOut:
    today = datetime.now(UTC).date()
    return out.AccreditationOut(
        id=a.id,
        kind=a.kind.value,
        name=a.name,
        certificate_no=a.certificate_no,
        valid_until=a.valid_until,
        status=a.status.value,
        printed=a.status == AccreditationStatus.VERIFIED
        and (a.valid_until is None or a.valid_until >= today),
        has_certificate=a.certificate_asset_id is not None,
    )


def _summary(db: DB, h: Hospital) -> out.HospitalSummary:
    lab = hs.primary_lab(db, h.id)
    b = hs.branding(db, h.id)
    return out.HospitalSummary(
        id=h.id,
        name=h.name,
        lab_name=lab.name if lab else None,
        city_line=h.address if len(h.address) <= 60 else h.address[:57].rstrip(", ") + "…",
        logo_url=asset_url(b.logo_asset_id),
        is_demo=h.is_demo,
        accreditations=[_acc(a) for a in hs.accreditations(db, h.id)],
    )


def _full(db: DB, user: User, h: Hospital) -> out.HospitalOut:
    lab = hs.primary_lab(db, h.id)
    b = hs.branding(db, h.id)
    return out.HospitalOut(
        id=h.id,
        name=h.name,
        address=h.address,
        phone=h.phone,
        email=h.email,
        website=h.website,
        brand_color=b.brand_color,
        logo_url=asset_url(b.logo_asset_id),
        is_demo=h.is_demo,
        can_edit=hs.can_edit(user, h),
        lab=out.LabOut(
            name=lab.name,
            address=lab.address,
            phone=lab.phone,
            email=lab.email,
            logo_url=asset_url(lab.logo_asset_id),
        )
        if lab
        else None,
        accreditations=[_acc(a) for a in hs.accreditations(db, h.id)],
    )


# ───────────── hospitals ─────────────


@router.get("/hospitals")
def list_hospitals(user: CurrentUser, db: DB) -> Success[out.HospitalList]:
    """The hospitals this user may make reports for (patients: none)."""
    rows = hs.hospitals_for(db, user)
    return ok(out.HospitalList(hospitals=[_summary(db, h) for h in rows], can_add=hs.can_create(user)))


@router.post("/hospitals", status_code=201, dependencies=[CSRF, known_form_fields(*_CREATE_FIELDS)])
@limiter.limit("20/hour")
async def create_hospital(  # noqa: PLR0913 - one form field per argument
    request: Request,
    user: Manager,
    db: DB,
    name: Annotated[str, Form(max_length=120)] = "",
    address: Annotated[str, Form(max_length=300)] = "",
    phone: Annotated[str, Form(max_length=20)] = "",
    email: Annotated[str, Form(max_length=200)] = "",
    website: Annotated[str, Form(max_length=200)] = "",
    lab_name: Annotated[str, Form(alias="labName", max_length=120)] = "",
    lab_address: Annotated[str, Form(alias="labAddress", max_length=300)] = "",
    lab_phone: Annotated[str, Form(alias="labPhone", max_length=20)] = "",
    lab_email: Annotated[str, Form(alias="labEmail", max_length=200)] = "",
    brand_color: Annotated[str, Form(alias="brandColor", max_length=7)] = "",
    no_accreditation: Annotated[bool, Form(alias="noAccreditation")] = False,
    accreditations: Annotated[str, Form(max_length=5000)] = "[]",
    hospital_logo: Annotated[UploadFile | None, File(alias="hospitalLogo")] = None,
    lab_logo: Annotated[UploadFile | None, File(alias="labLogo")] = None,
) -> Success[out.HospitalOut]:
    """Add a hospital. Accreditation is saved as self-declared; an admin verifies it before any report
    shows it. The creator becomes a member of the hospital."""
    try:
        acc_list = json.loads(accreditations or "[]")
    except ValueError as e:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, None, [ErrorDetail(field="accreditations", issue="is not valid JSON")]
        ) from e
    try:
        data = hs.HospitalIn.model_validate(
            {
                "name": name,
                "address": address,
                "phone": phone,
                "email": email,
                "website": website,
                "labName": lab_name,
                "labAddress": lab_address,
                "labPhone": lab_phone,
                "labEmail": lab_email,
                "brandColor": brand_color,
                "noAccreditation": no_accreditation,
                "accreditations": acc_list,
            }
        )
    except ValidationError as e:
        raise _invalid(e) from e
    form = await request.form()
    certificates: dict[str, bytes] = {}
    for i in range(hs.MAX_ACCREDITATIONS):
        f = form.get(f"certificate{i}")
        if isinstance(f, str) or f is None:
            continue
        raw = await _read(f, CERT_MAX, f"certificate{i}")
        if raw:
            certificates[f"certificate{i}"] = raw
    try:
        h = hs.create_hospital(
            db,
            user,
            data,
            logo=await _read(hospital_logo, LOGO_MAX, "hospitalLogo"),
            lab_logo=await _read(lab_logo, LOGO_MAX, "labLogo"),
            certificates=certificates,
        )
    except hs.HospitalError as e:
        raise _bad(e) from e
    db.commit()
    return ok(_full(db, user, h))


@router.get("/hospitals/{hospital_id}")
def get_hospital(hospital_id: str, user: Member, db: DB) -> Success[out.HospitalOut]:
    return ok(_full(db, user, _get(db, user, hospital_id)))


@router.put("/hospitals/{hospital_id}", dependencies=[CSRF])
def update_hospital(
    hospital_id: str, user: Manager, db: DB, body: Annotated[hs.HospitalDetails, Body()]
) -> Success[out.HospitalOut]:
    """Edit details. Reports already generated keep the details they were made with."""
    h = _get(db, user, hospital_id, edit=True)
    hs.update_hospital(db, h, body)
    db.commit()
    return ok(_full(db, user, h))


@router.post("/hospitals/{hospital_id}/logo", dependencies=[CSRF, known_form_fields("kind", "file")])
@limiter.limit("30/hour")
async def upload_logo(
    request: Request,
    hospital_id: str,
    user: Manager,
    db: DB,
    file: Annotated[UploadFile, File()],
    kind: Annotated[str, Form(pattern="^(hospital|lab)$")] = "hospital",
) -> Success[out.HospitalOut]:
    h = _get(db, user, hospital_id, edit=True)
    raw = await _read(file, LOGO_MAX, "file")
    if not raw:
        raise ApiError(ErrorCode.VALIDATION_ERROR, None, [ErrorDetail(field="file", issue="is required")])
    try:
        hs.set_logo(db, h, AssetKind.HOSPITAL_LOGO if kind == "hospital" else AssetKind.LAB_LOGO, raw)
    except AssetError as e:
        raise _bad(e, "file") from e
    db.commit()
    return ok(_full(db, user, h))


@router.post(
    "/hospitals/{hospital_id}/accreditations",
    status_code=201,
    dependencies=[CSRF, known_form_fields("kind", "name", "certificateNo", "validUntil", "certificate")],
)
@limiter.limit("30/hour")
async def add_accreditation(  # noqa: PLR0913
    request: Request,
    hospital_id: str,
    user: Manager,
    db: DB,
    kind: Annotated[str, Form(max_length=10)],
    certificate_no: Annotated[str, Form(alias="certificateNo", max_length=60)],
    name: Annotated[str, Form(max_length=80)] = "",
    valid_until: Annotated[str, Form(alias="validUntil", max_length=10)] = "",
    certificate: Annotated[UploadFile | None, File()] = None,
) -> Success[out.HospitalOut]:
    """Added as self-declared, whoever adds it."""
    h = _get(db, user, hospital_id, edit=True)
    try:
        data = hs.AccreditationIn.model_validate(
            {"kind": kind, "name": name, "certificateNo": certificate_no, "validUntil": valid_until}
        )
    except ValidationError as e:
        raise _invalid(e) from e
    try:
        hs.add_accreditation(db, user, h, data, await _read(certificate, CERT_MAX, "certificate"))
    except (hs.HospitalError, AssetError) as e:
        raise _bad(e, "certificate") from e
    db.commit()
    return ok(_full(db, user, h))


@router.post("/hospitals/{hospital_id}/accreditations/{accreditation_id}/status", dependencies=[CSRF])
def set_accreditation_status(
    hospital_id: str,
    accreditation_id: str,
    user: Admin,
    db: DB,
    body: Annotated[out.AccreditationStatusIn, Body()],
) -> Success[out.HospitalOut]:
    """Admins only: mark accreditation as verified (after checking the certificate) or rejected."""
    h = _get(db, user, hospital_id)
    acc = db.get(HospitalAccreditation, accreditation_id)
    if acc is None or acc.hospital_id != h.id:
        raise ApiError(ErrorCode.NOT_FOUND, "This accreditation was not found.")
    hs.set_accreditation_status(db, user, acc, AccreditationStatus(body.status))
    db.commit()
    return ok(_full(db, user, h))


# ───────────── printing formats ─────────────


@router.get("/hospitals/{hospital_id}/print-template")
def get_print_template(hospital_id: str, user: Member, db: DB) -> Success[PrintTemplate]:
    h = _get(db, user, hospital_id)
    return ok(hs.preferred_template(db, h.id))


@router.put("/hospitals/{hospital_id}/print-template", dependencies=[CSRF])
def save_print_template(
    hospital_id: str, user: Manager, db: DB, body: Annotated[PrintRequest, Body()]
) -> Success[PrintTemplate]:
    h = _get(db, user, hospital_id, edit=True)
    t = _template(body)
    hs.save_preferred_template(db, user, h, t)
    db.commit()
    return ok(t)


def _template(body: PrintRequest) -> PrintTemplate:
    try:
        return resolve(body.kind, body.settings)
    except ValidationError as e:
        raise _invalid(e, "settings") from e


def _printable(db: DB, user: User, report_id: str, body: PrintRequest) -> tuple[Report, PrintTemplate]:
    report = get_report_for(db, report_id, user)
    if report.rules_snapshot is None:
        raise ApiError(ErrorCode.CONFLICT, "The report is not generated yet.")
    t = _template(body)
    if body.save_as_preferred:
        if report.hospital_id is None:
            raise ApiError(
                ErrorCode.VALIDATION_ERROR,
                "This report has no hospital to save the format for.",
                [ErrorDetail(field="saveAsPreferred", issue="needs a hospital")],
            )
        try:
            h = hs.get_for(db, user, report.hospital_id, edit=True)
        except hs.HospitalNotFound as e:
            raise ApiError(ErrorCode.FORBIDDEN, "Only this hospital's staff can save its format.") from e
        hs.save_preferred_template(db, user, h, t)
        db.commit()
    return report, t


@router.post("/reports/{report_id}/print-preview", dependencies=[CSRF])
@limiter.limit("10/minute")  # each new format launches a headless browser
async def print_preview(
    request: Request, report_id: str, user: CurrentUser, db: DB, body: Annotated[PrintRequest, Body()]
) -> Success[out.PrintPreview]:
    """The first pages of the PDF in this format; the download that follows reuses the same PDF."""
    report, t = _printable(db, user, report_id, body)
    lang = report.language or "en"
    with stage("pdf.preview"):
        key, images, count = await printing.preview(db, report, user.id, lang, t)
    pages = [f"/files/report-preview/{key}/{n}.png" for n in range(1, images + 1)]
    return ok(out.PrintPreview(pages=pages, page_count=count))


@router.post("/reports/{report_id}/print-link", dependencies=[CSRF])
def print_link(
    report_id: str, user: CurrentUser, db: DB, body: Annotated[PrintRequest, Body()]
) -> Success[out.PrintLink]:
    """A signed 5-minute download link for the PDF in this format."""
    from app.routers.pages.reports import pdf_link

    report, t = _printable(db, user, report_id, body)
    return ok(out.PrintLink(url=pdf_link(report, user, report.language or "en", t)))


# ───────────── asset files (not JSON; served to members only) ─────────────

assets_router = APIRouter()


@assets_router.get("/files/report-preview/{key}/{n}.png")
def report_preview_page(key: str, n: int, user: CurrentUser) -> Response:
    """A page image of a preview this user built in the last few minutes."""
    png = printing.preview_image(key, user.id, n) if len(key) == 64 else None
    if png is None:
        return Response("Not found.", status_code=404)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-store"})


@assets_router.get("/hospital-assets/{asset_id}")
def hospital_asset(asset_id: str, user: CurrentUser, db: DB) -> Response:
    """A logo for anyone who may use the hospital; a certificate only for those who may edit it."""
    from app.models import HospitalAsset

    a = db.get(HospitalAsset, asset_id) if len(asset_id) == 32 else None
    if a is None or not hs.may_use(user, a.hospital_id):
        return Response("Not found.", status_code=404)
    if a.kind == AssetKind.CERTIFICATE:
        h = db.get(Hospital, a.hospital_id)
        if h is None or not hs.can_edit(user, h):
            return Response("Not found.", status_code=404)
    headers = {
        "Cache-Control": "private, max-age=86400, immutable",  # a new upload gets a new id
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }
    if a.kind == AssetKind.CERTIFICATE:
        ext = "pdf" if a.content_type == "application/pdf" else "png"
        headers["Content-Disposition"] = f'attachment; filename="certificate.{ext}"'
    return Response(bytes(a.data), media_type=a.content_type, headers=headers)
