"""Hospitals: who may use which hospital, creating and editing them, accreditation, and report branding.

Rules (docs/specs/hospitals.md):
- Admins may use every hospital. Staff and doctors only the hospitals in `user.hospital_ids`. Patients none.
- A hospital is only ever looked up through `get_for()`, which answers "not found" for a hospital the user
  may not use, so hospital IDs cannot be probed and one hospital's details never reach another's staff.
- Accreditation typed by staff is SELF_DECLARED. Only an admin can mark it VERIFIED. A report prints only
  VERIFIED accreditation that has not expired, checked again every time the report is shown or printed.
- A report keeps a copy of its hospital's details from generation time (`report.branding_snapshot`), so a
  later edit of the hospital never changes reports already given to patients. Logos are immutable assets.
"""

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from pydantic import Field, field_validator, model_validator

from app.core.db import Session
from app.models import (
    AccreditationKind,
    AccreditationStatus,
    AssetKind,
    Hospital,
    HospitalAccreditation,
    HospitalAsset,
    HospitalBranding,
    HospitalLab,
    Report,
    ReportStatus,
    ReportTemplate,
    Role,
    User,
)
from app.schemas.common import CamelModel
from app.services.hospitals import assets
from app.services.hospitals.print_template import PLAIN, PrintTemplate, from_stored

MAX_ACCREDITATIONS = 5
_PHONE = re.compile(r"^\+?[0-9][0-9 ()-]{5,19}$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[A-Za-z]{2,}$")
_WEBSITE = re.compile(r"^(https?://)?[A-Za-z0-9.-]+\.[A-Za-z]{2,}(/[^\s]*)?$")
_CERT_NO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/._ -]{0,59}$")
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
DEFAULT_NAMES = {
    AccreditationKind.NABL: "NABL Accredited",
    AccreditationKind.NABH: "NABH Accredited",
    AccreditationKind.ISO: "ISO Certified",
}


class HospitalError(ValueError):
    """Safe message for staff; `field` names the form field."""

    def __init__(self, message: str, field: str = "hospital") -> None:
        super().__init__(message)
        self.field = field


class HospitalNotFound(LookupError):
    """Unknown hospital, or one the user may not use (the same answer, so IDs cannot be probed)."""


# ───────────── input models ─────────────


def _clean(v: object) -> object:
    return " ".join(v.split()) if isinstance(v, str) else v


def _blank_none(v: object) -> object:
    v = _clean(v)
    return None if v == "" else v


class AccreditationIn(CamelModel):
    kind: AccreditationKind
    name: str = Field(default="", max_length=80)
    certificate_no: str = Field(min_length=1, max_length=60)
    valid_until: date | None = None
    certificate_file: str | None = Field(default=None, pattern=r"^certificate[0-4]$")

    _strip = field_validator("name", "certificate_no", mode="before")(_clean)

    @field_validator("valid_until", "certificate_file", mode="before")
    @classmethod
    def _none(cls, v: object) -> object:
        return _blank_none(v)

    @field_validator("certificate_no")
    @classmethod
    def _cert(cls, v: str) -> str:
        if not _CERT_NO.match(v):
            raise ValueError("use letters, digits, spaces and / . _ - only")
        return v

    @model_validator(mode="after")
    def _named(self) -> "AccreditationIn":
        if not self.name:
            if self.kind == AccreditationKind.OTHER:
                raise ValueError("name the certification")
            self.name = DEFAULT_NAMES[self.kind]
        return self


class HospitalDetails(CamelModel):
    name: str = Field(min_length=2, max_length=120)
    address: str = Field(min_length=5, max_length=300)
    phone: str = Field(max_length=20)
    email: str = Field(max_length=200)
    website: str | None = Field(default=None, max_length=200)
    lab_name: str = Field(min_length=2, max_length=120)
    lab_address: str | None = Field(default=None, max_length=300)
    lab_phone: str | None = Field(default=None, max_length=20)
    lab_email: str | None = Field(default=None, max_length=200)
    brand_color: str | None = Field(default=None, max_length=7)

    _strip = field_validator("name", "address", "phone", "email", "lab_name", mode="before")(_clean)
    _none = field_validator("website", "lab_address", "lab_phone", "lab_email", "brand_color", mode="before")(
        _blank_none
    )

    @field_validator("phone", "lab_phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        if v is not None and not _PHONE.match(v):
            raise ValueError("enter a valid phone number")
        return v

    @field_validator("email", "lab_email")
    @classmethod
    def _email(cls, v: str | None) -> str | None:
        if v is not None and not _EMAIL.match(v):
            raise ValueError("enter a valid email address")
        return v.lower() if v else v

    @field_validator("website")
    @classmethod
    def _website(cls, v: str | None) -> str | None:
        if v is not None and not _WEBSITE.match(v):
            raise ValueError("enter a web address such as www.example.com")
        return v

    @field_validator("brand_color")
    @classmethod
    def _color(cls, v: str | None) -> str | None:
        if v is not None and not _COLOR.match(v):
            raise ValueError("use a colour like #0B1F4D")
        return v.upper() if v else v


class HospitalIn(HospitalDetails):
    no_accreditation: bool = False
    accreditations: list[AccreditationIn] = Field(default_factory=list, max_length=MAX_ACCREDITATIONS)

    @model_validator(mode="after")
    def _either(self) -> "HospitalIn":
        if self.no_accreditation and self.accreditations:
            raise ValueError("choose 'No accreditation' or add certifications, not both")
        files = [a.certificate_file for a in self.accreditations if a.certificate_file]
        if len(files) != len(set(files)):
            raise ValueError("each certificate file can belong to one certification only")
        return self


# ───────────── access ─────────────


def scope(user: User) -> set[str] | None:
    """Hospital IDs the user may use; None = every hospital (admin)."""
    if user.role == Role.ADMIN:
        return None
    if user.role == Role.PATIENT:
        return set()
    return set(user.hospital_ids or [])


def may_use(user: User, hospital_id: str) -> bool:
    s = scope(user)
    return s is None or hospital_id in s


def report_in_scope(user: User, report: Report) -> bool:
    """Staff/doctors: reports of their hospitals, and reports made without a hospital (as before)."""
    return report.hospital_id is None or may_use(user, report.hospital_id)


def hospitals_for(db: Session, user: User) -> list[Hospital]:
    s = scope(user)
    if s is None:
        rows = db.find(Hospital)
    elif not s:
        return []
    else:
        rows = db.find(Hospital, id__in=sorted(s))
    return sorted(rows, key=lambda h: (h.is_demo, h.name.lower()))


def get_for(db: Session, user: User, hospital_id: str, *, edit: bool = False) -> Hospital:
    if not isinstance(hospital_id, str) or not re.fullmatch(r"[0-9a-f]{32}", hospital_id):
        raise HospitalNotFound
    h = db.get(Hospital, hospital_id)
    if h is None or not may_use(user, h.id):
        raise HospitalNotFound
    if edit and not can_edit(user, h):
        raise HospitalNotFound
    return h


def can_edit(user: User, hospital: Hospital) -> bool:
    """Admins, and staff of that hospital. Doctors and patients never edit hospitals."""
    if user.role == Role.ADMIN:
        return True
    return user.role == Role.STAFF and hospital.id in (user.hospital_ids or [])


def can_create(user: User) -> bool:
    return user.role in (Role.STAFF, Role.ADMIN)


def hospital_for_new_report(db: Session, user: User, hospital_id: str | None) -> str | None:
    """The hospital a new report is made for. A given ID must be one the user may use (else not found).
    Without one: the user's only hospital when they have exactly one, otherwise no hospital (standard
    branding). Patients never choose a hospital."""
    if hospital_id:
        if user.role == Role.PATIENT:
            raise HospitalNotFound
        return get_for(db, user, hospital_id).id
    s = scope(user)
    if s is not None and len(s) == 1:
        only = next(iter(s))
        if db.get(Hospital, only) is not None:
            return only
    return None


def change_report_hospital(db: Session, user: User, report: Report, hospital_id: str | None) -> None:
    """The wizard may change the hospital only before the report is generated."""
    if hospital_id == report.hospital_id or hospital_id is None:
        return
    if report.status not in (ReportStatus.DRAFT, ReportStatus.EXTRACTED) or report.rules_snapshot is not None:
        raise HospitalError("The hospital cannot be changed after the report is generated.")
    report.hospital_id = hospital_for_new_report(db, user, hospital_id)


# ───────────── create / edit ─────────────


def _slug(db: Session, name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "hospital"
    slug, n = base, 2
    while db.exists(Hospital, slug=slug):
        slug, n = f"{base}-{n}", n + 1
    return slug


def create_hospital(
    db: Session,
    user: User,
    data: HospitalIn,
    *,
    logo: bytes | None = None,
    lab_logo: bytes | None = None,
    certificates: dict[str, bytes] | None = None,
    is_demo: bool = False,
) -> Hospital:
    """Everything is checked before anything is added to the session, so a bad file saves nothing."""
    if not is_demo and not can_create(user):
        raise HospitalError("Only staff and admins can add a hospital.")
    certificates = certificates or {}
    unused = set(certificates) - {a.certificate_file for a in data.accreditations}
    if unused:
        raise HospitalError("A certificate was uploaded without its certification.", sorted(unused)[0])
    h = Hospital(
        slug=_slug(db, data.name),
        name=data.name,
        address=data.address,
        phone=data.phone,
        email=data.email,
        website=data.website,
        is_demo=is_demo,
        created_by=user.id,
    )
    try:
        logo_asset = assets.make_logo(h.id, AssetKind.HOSPITAL_LOGO, logo) if logo else None
    except assets.AssetError as e:
        raise HospitalError(str(e), "hospitalLogo") from e
    try:
        lab_asset = assets.make_logo(h.id, AssetKind.LAB_LOGO, lab_logo) if lab_logo else None
    except assets.AssetError as e:
        raise HospitalError(str(e), "labLogo") from e
    cert_assets: dict[str, HospitalAsset] = {}
    for key, raw in certificates.items():
        try:
            cert_assets[key] = assets.make_certificate(h.id, raw)
        except assets.AssetError as e:
            raise HospitalError(str(e), key) from e

    new: list[Any] = [h, *(a for a in (logo_asset, lab_asset) if a), *cert_assets.values()]
    new.append(
        HospitalLab(
            hospital_id=h.id,
            name=data.lab_name,
            address=data.lab_address,
            phone=data.lab_phone,
            email=data.lab_email,
            logo_asset_id=lab_asset.id if lab_asset else None,
        )
    )
    new.append(
        HospitalBranding(
            hospital_id=h.id,
            logo_asset_id=logo_asset.id if logo_asset else None,
            brand_color=data.brand_color or "#0B1F4D",
        )
    )
    for a in data.accreditations:
        cert = cert_assets.get(a.certificate_file or "")
        new.append(
            HospitalAccreditation(
                hospital_id=h.id,
                kind=a.kind,
                name=a.name,
                certificate_no=a.certificate_no,
                valid_until=a.valid_until,
                certificate_asset_id=cert.id if cert else None,
                status=AccreditationStatus.SELF_DECLARED,  # never verified on creation
                created_by=user.id,
            )
        )
    db.add_all(new)
    if user.role != Role.PATIENT and h.id not in (user.hospital_ids or []):
        user.hospital_ids = [*(user.hospital_ids or []), h.id]  # the creator works for it
    return h


def update_hospital(db: Session, hospital: Hospital, data: HospitalDetails) -> None:
    hospital.name, hospital.address = data.name, data.address
    hospital.phone, hospital.email, hospital.website = data.phone, data.email, data.website
    hospital.updated_at = datetime.now(UTC)
    lab = primary_lab(db, hospital.id)
    if lab is None:
        lab = HospitalLab(hospital_id=hospital.id, name=data.lab_name)
        db.add(lab)
    lab.name, lab.address = data.lab_name, data.lab_address
    lab.phone, lab.email = data.lab_phone, data.lab_email
    lab.updated_at = datetime.now(UTC)
    if data.brand_color:
        branding(db, hospital.id).brand_color = data.brand_color


def set_logo(db: Session, hospital: Hospital, kind: AssetKind, data: bytes) -> HospitalAsset:
    asset = assets.make_logo(hospital.id, kind, data)
    db.add(asset)
    if kind == AssetKind.HOSPITAL_LOGO:
        branding(db, hospital.id).logo_asset_id = asset.id
    else:
        lab = primary_lab(db, hospital.id)
        if lab is not None:
            lab.logo_asset_id = asset.id
    return asset


def add_accreditation(
    db: Session, user: User, hospital: Hospital, data: AccreditationIn, certificate: bytes | None
) -> HospitalAccreditation:
    if len(accreditations(db, hospital.id)) >= MAX_ACCREDITATIONS * 2:
        raise HospitalError("This hospital already has the most certifications allowed.")
    cert = assets.make_certificate(hospital.id, certificate) if certificate else None
    acc = HospitalAccreditation(
        hospital_id=hospital.id,
        kind=data.kind,
        name=data.name,
        certificate_no=data.certificate_no,
        valid_until=data.valid_until,
        certificate_asset_id=cert.id if cert else None,
        created_by=user.id,
    )
    db.add_all([x for x in (cert, acc) if x is not None])
    return acc


def set_accreditation_status(
    db: Session, admin: User, acc: HospitalAccreditation, status: AccreditationStatus
) -> None:
    """Admins only. Verifying records who did it and when; any other status clears that."""
    if admin.role != Role.ADMIN:
        raise HospitalError("Only an admin can verify accreditation.")
    acc.status = status
    verified = status == AccreditationStatus.VERIFIED
    acc.verified_by = admin.id if verified else None
    acc.verified_at = datetime.now(UTC) if verified else None
    acc.updated_at = datetime.now(UTC)


# ───────────── reads ─────────────


def primary_lab(db: Session, hospital_id: str) -> HospitalLab | None:
    labs = db.find(HospitalLab, hospital_id=hospital_id)
    return next((x for x in labs if x.is_primary), labs[0] if labs else None)


def branding(db: Session, hospital_id: str) -> HospitalBranding:
    b = db.first(HospitalBranding, hospital_id=hospital_id)
    if b is None:
        b = HospitalBranding(hospital_id=hospital_id)
        db.add(b)
    return b


def accreditations(db: Session, hospital_id: str) -> list[HospitalAccreditation]:
    return db.find(HospitalAccreditation, hospital_id=hospital_id)


def printable_accreditations(
    db: Session, hospital_id: str, today: date | None = None
) -> list[HospitalAccreditation]:
    """Verified and not expired: the only accreditation a report may show."""
    today = today or datetime.now(UTC).date()
    return [
        a
        for a in accreditations(db, hospital_id)
        if a.status == AccreditationStatus.VERIFIED and (a.valid_until is None or a.valid_until >= today)
    ]


def asset_for(db: Session, hospital_id: str, asset_id: str | None) -> HospitalAsset | None:
    """An asset of this hospital only: an ID that belongs to another hospital gives nothing."""
    if not asset_id:
        return None
    a = db.get(HospitalAsset, asset_id)
    return a if a is not None and a.hospital_id == hospital_id else None


# ───────────── report branding ─────────────


def snapshot(db: Session, hospital: Hospital) -> dict[str, Any]:
    """The hospital's details for one report, taken when the report is generated."""
    lab = primary_lab(db, hospital.id)
    b = branding(db, hospital.id)
    return {
        "hospitalId": hospital.id,
        "name": hospital.name,
        "address": hospital.address,
        "phone": hospital.phone,
        "email": hospital.email,
        "website": hospital.website,
        "labName": lab.name if lab else None,
        "labAddress": lab.address if lab else None,
        "labPhone": lab.phone if lab else None,
        "labEmail": lab.email if lab else None,
        "logoAssetId": b.logo_asset_id,
        "labLogoAssetId": lab.logo_asset_id if lab else None,
        "brandColor": b.brand_color if _COLOR.match(b.brand_color or "") else "#0B1F4D",
        "takenAt": datetime.now(UTC).isoformat(),
    }


def stamp_report(db: Session, report: Report) -> None:
    """Called by generate_report: copy the hospital's current details onto the report."""
    if report.hospital_id is None:
        report.branding_snapshot = None
        return
    h = db.get(Hospital, report.hospital_id)
    report.branding_snapshot = snapshot(db, h) if h is not None else None


@dataclass(frozen=True)
class Brand:
    """What the report templates show for a hospital (all text is autoescaped by Jinja)."""

    name: str
    address: str
    phone: str
    email: str
    website: str | None
    lab_name: str | None
    lab_address: str | None
    lab_contact: str | None
    logo: str | None  # data: URI
    lab_logo: str | None
    color: str
    accreditations: list[dict[str, str]] = field(default_factory=list)

    @property
    def contact_line(self) -> str:
        return " · ".join(x for x in (self.phone, self.email, self.website) if x)


def brand_for(db: Session, report: Report, today: date | None = None) -> Brand | None:
    """Branding of one report: its own snapshot and its own hospital's assets only."""
    snap = report.branding_snapshot
    if not report.hospital_id or not snap or snap.get("hospitalId") != report.hospital_id:
        return None
    hid = report.hospital_id
    lab_contact = " · ".join(x for x in (snap.get("labPhone"), snap.get("labEmail")) if x) or None
    return Brand(
        name=str(snap.get("name") or ""),
        address=str(snap.get("address") or ""),
        phone=str(snap.get("phone") or ""),
        email=str(snap.get("email") or ""),
        website=snap.get("website"),
        lab_name=snap.get("labName"),
        lab_address=snap.get("labAddress"),
        lab_contact=lab_contact,
        logo=assets.data_uri(asset_for(db, hid, snap.get("logoAssetId"))),
        lab_logo=assets.data_uri(asset_for(db, hid, snap.get("labLogoAssetId"))),
        color=str(snap.get("brandColor") or "#0B1F4D"),
        accreditations=[
            {
                "name": a.name,
                "number": a.certificate_no,
                "valid_until": a.valid_until.isoformat() if a.valid_until else "",
            }
            for a in printable_accreditations(db, hid, today)
        ],
    )


# ───────────── printing formats ─────────────


def preferred_template(db: Session, hospital_id: str | None) -> PrintTemplate:
    if hospital_id:
        row = db.first(ReportTemplate, hospital_id=hospital_id, is_preferred=True)
        t = from_stored(row.settings if row else None)
        if t is not None:
            return t
    return PLAIN


def save_preferred_template(db: Session, user: User, hospital: Hospital, t: PrintTemplate) -> ReportTemplate:
    if not can_edit(user, hospital):
        raise HospitalNotFound
    row = db.first(ReportTemplate, hospital_id=hospital.id, is_preferred=True)
    if row is None:
        row = ReportTemplate(hospital_id=hospital.id, name="Preferred format", settings={})
        db.add(row)
    row.settings = t.model_dump(mode="json")
    row.updated_by = user.id
    row.updated_at = datetime.now(UTC)
    return row


# ───────────── members (admin) ─────────────


def add_member(db: Session, hospital: Hospital, email: str) -> User:
    u = db.first(User, email=email.strip().lower())
    if u is None or u.role not in (Role.STAFF, Role.DOCTOR):
        raise HospitalError("No staff or doctor account has this email.", "email")
    if hospital.id not in (u.hospital_ids or []):
        u.hospital_ids = [*(u.hospital_ids or []), hospital.id]
    return u


def remove_member(db: Session, hospital: Hospital, user_id: str) -> None:
    u = db.get(User, user_id)
    if u is not None and hospital.id in (u.hospital_ids or []):
        u.hospital_ids = [x for x in u.hospital_ids if x != hospital.id]


def members(db: Session, hospital: Hospital) -> list[User]:
    users = db.find(User, role__in=[Role.STAFF, Role.DOCTOR])
    return [u for u in users if hospital.id in (u.hospital_ids or [])]
