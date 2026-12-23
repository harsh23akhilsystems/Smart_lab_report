"""Admin pages: every setting the app reads (secrets are never shown), and hospitals."""

from datetime import date
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from app.core.security import CSRF, DB, require_role
from app.models import AccreditationStatus, AssetKind, HospitalAccreditation, Role, User
from app.routers.api.errors import validation_details
from app.services.hospitals import service as hs
from app.services.hospitals.assets import AssetError
from app.services.parameters_help import build_groups
from app.web import templates

router = APIRouter()

Admin = Annotated[User, Depends(require_role(Role.ADMIN))]


@router.get("/admin/parameters", response_class=HTMLResponse)
def parameters_page(request: Request, user: Admin) -> HTMLResponse:
    return templates.TemplateResponse(request, "admin/parameters.html", {"groups": build_groups()})


# ───────────── hospitals (docs/specs/hospitals.md) ─────────────
# Plain HTML forms. Staff see and edit the hospitals they work for; admins see every hospital and are the
# only ones who verify accreditation (after checking the certificate) and choose who works where.

Manager = Annotated[User, Depends(require_role(Role.STAFF, Role.ADMIN))]


def _back(msg: str, anchor: str = "") -> RedirectResponse:
    return RedirectResponse(f"/hospitals?{urlencode({'msg': msg})}{anchor}", status_code=303)


@router.get("/hospitals", response_class=HTMLResponse)
def hospitals_page(request: Request, user: Manager, db: DB) -> HTMLResponse:
    rows = []
    for h in hs.hospitals_for(db, user):
        rows.append(
            {
                "h": h,
                "lab": hs.primary_lab(db, h.id),
                "branding": hs.branding(db, h.id),
                "accreditations": hs.accreditations(db, h.id),
                "members": hs.members(db, h) if user.role == Role.ADMIN else [],
                "can_edit": hs.can_edit(user, h),
            }
        )
    ctx = {
        "rows": rows,
        "is_admin": user.role == Role.ADMIN,
        "msg": request.query_params.get("msg"),
        "today": date.today(),
    }
    return templates.TemplateResponse(request, "admin/hospitals.html", ctx)


@router.post("/hospitals/{hospital_id}/edit", dependencies=[CSRF])
async def hospital_edit(request: Request, hospital_id: str, user: Manager, db: DB) -> Response:
    try:
        h = hs.get_for(db, user, hospital_id, edit=True)
    except hs.HospitalNotFound:
        raise HTTPException(404, "Not found.") from None
    form = await request.form()
    fields = (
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
    )
    try:
        data = hs.HospitalDetails.model_validate({k: str(form.get(k) or "") for k in fields})
    except ValidationError as e:
        issue = "; ".join(f"{d.field}: {d.issue}" for d in validation_details(e.errors()))
        return _back(f"Not saved. {issue}", f"#h-{h.id}")
    hs.update_hospital(db, h, data)
    for key, kind in (("hospitalLogo", AssetKind.HOSPITAL_LOGO), ("labLogo", AssetKind.LAB_LOGO)):
        f = form.get(key)
        if f is not None and not isinstance(f, str) and f.filename:
            raw = await f.read(2 * 1024 * 1024 + 1)
            try:
                if len(raw) > 2 * 1024 * 1024:
                    raise AssetError("Logos must be 2 MB or smaller.")
                hs.set_logo(db, h, kind, raw)
            except AssetError as e:
                return _back(f"Not saved. {e}", f"#h-{h.id}")
    db.commit()
    return _back(f"Saved {h.name}. Reports made from now on use these details.", f"#h-{h.id}")


@router.post("/hospitals/{hospital_id}/accreditations/{accreditation_id}", dependencies=[CSRF])
def accreditation_status(
    hospital_id: str,
    accreditation_id: str,
    user: Admin,
    db: DB,
    status: Annotated[str, Form(pattern="^(SELF_DECLARED|VERIFIED|REJECTED)$")],
) -> Response:
    try:
        h = hs.get_for(db, user, hospital_id)
    except hs.HospitalNotFound:
        raise HTTPException(404, "Not found.") from None
    acc = db.get(HospitalAccreditation, accreditation_id)
    if acc is None or acc.hospital_id != h.id:
        raise HTTPException(404, "Not found.")
    hs.set_accreditation_status(db, user, acc, AccreditationStatus(status))
    db.commit()
    label = {"VERIFIED": "verified", "REJECTED": "rejected", "SELF_DECLARED": "set back to self-declared"}[
        status
    ]
    return _back(f"{acc.name} ({acc.certificate_no}) {label}.", f"#h-{h.id}")


@router.post("/hospitals/{hospital_id}/members", dependencies=[CSRF])
def member_add(
    hospital_id: str, user: Admin, db: DB, email: Annotated[str, Form(max_length=200)]
) -> Response:
    try:
        h = hs.get_for(db, user, hospital_id)
        u = hs.add_member(db, h, email)
    except hs.HospitalNotFound:
        raise HTTPException(404, "Not found.") from None
    except hs.HospitalError as e:
        return _back(str(e), f"#h-{hospital_id}")
    db.commit()
    return _back(f"{u.email} now works for {h.name}.", f"#h-{h.id}")


@router.post("/hospitals/{hospital_id}/members/{user_id}/remove", dependencies=[CSRF])
def member_remove(hospital_id: str, user_id: str, user: Admin, db: DB) -> Response:
    try:
        h = hs.get_for(db, user, hospital_id)
    except hs.HospitalNotFound:
        raise HTTPException(404, "Not found.") from None
    hs.remove_member(db, h, user_id)
    db.commit()
    return _back(f"Removed from {h.name}.", f"#h-{h.id}")
