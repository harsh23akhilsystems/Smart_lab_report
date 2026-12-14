"""Authentication, roles, CSRF and signed tokens. See docs/specs/doctor-review.md and SECURITY_PRIVACY.md."""

import secrets
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pwdlib import PasswordHash

from app.config import get_settings
from app.db import Session, get_db
from app.models import Patient, Report, Role, User

_pwd = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _pwd.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _pwd.verify(password, hashed)
    except Exception:  # malformed hash
        return False


# ───────────── session user ─────────────


def login_session(request: Request, user: User) -> None:
    request.session.clear()
    request.session["uid"] = user.id
    request.session["csrf"] = secrets.token_urlsafe(32)


def optional_user(request: Request, db: Annotated[Session, Depends(get_db)]) -> User | None:
    uid = request.session.get("uid")
    user = db.get(User, uid) if uid else None
    if user is None and get_settings().auth_disabled:
        # Sign-in-free local mode: act as the local patient until another role is chosen.
        from app.services.local_users import local_user

        user = local_user(db, Role.PATIENT)
        if user is not None:
            login_session(request, user)
    request.state.user = user  # for templates (nav)
    return user


def current_user(user: Annotated[User | None, Depends(optional_user)]) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail="Please sign in.")
    return user


def require_role(*roles: Role) -> Callable[..., User]:
    def dep(user: Annotated[User, Depends(current_user)]) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="You do not have access to this page.")
        return user

    return dep


CurrentUser = Annotated[User, Depends(current_user)]
DB = Annotated[Session, Depends(get_db)]


# ───────────── object-level access ─────────────


def can_view_report(user: User, report: Report) -> bool:
    if user.role in (Role.STAFF, Role.DOCTOR, Role.ADMIN):
        return True
    return report.patient.owner_user_id == user.id


def can_edit_report(user: User, report: Report) -> bool:
    if user.role in (Role.STAFF, Role.ADMIN):
        return True
    return user.role == Role.PATIENT and report.patient.owner_user_id == user.id


def get_report_for(db: Session, report_id: str, user: User, *, edit: bool = False) -> Report:
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found.")
    allowed = can_edit_report(user, report) if edit else can_view_report(user, report)
    if not allowed:
        # 404 rather than 403 so report IDs can't be probed.
        raise HTTPException(status_code=404, detail="Report not found.")
    return report


def visible_reports(db: Session, user: User, limit: int = 200) -> list[Report]:
    """Newest first: every report for staff/doctor/admin, a patient's own reports for a patient."""
    if user.role != Role.PATIENT:
        return db.find(Report, order="-created_at", limit=limit)
    own = [p.id for p in db.find(Patient, owner_user_id=user.id)]
    return db.find(Report, order="-created_at", limit=limit, patient_id__in=own)


def patient_owned_by(user: User, patient: Patient) -> bool:
    return user.role != Role.PATIENT or patient.owner_user_id == user.id


# ───────────── CSRF ─────────────


def csrf_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        request.session["csrf"] = tok
    return str(tok)


async def verify_csrf(request: Request) -> None:
    expected = request.session.get("csrf")
    sent = request.headers.get("x-csrf-token")
    if sent is None and request.headers.get("content-type", "").startswith(
        ("application/x-www-form-urlencoded", "multipart/form-data")
    ):
        form = await request.form()
        val = form.get("csrf_token")
        sent = val if isinstance(val, str) else None
    if not expected or not sent or not secrets.compare_digest(str(expected), sent):
        raise HTTPException(status_code=403, detail="Security token expired. Reload the page.")


CSRF = Depends(verify_csrf)


# ───────────── signed, time-limited tokens (downloads) ─────────────


def _serializer(salt: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key.get_secret_value(), salt=salt)


def sign_token(payload: dict[str, str], salt: str) -> str:
    return _serializer(salt).dumps(payload)


def read_token(token: str, salt: str, max_age: int) -> dict[str, str]:
    try:
        data = _serializer(salt).loads(token, max_age=max_age)
    except SignatureExpired as e:
        raise HTTPException(status_code=410, detail="This download link has expired.") from e
    except BadSignature as e:
        raise HTTPException(status_code=404, detail="Invalid link.") from e
    if not isinstance(data, dict):
        raise HTTPException(status_code=404, detail="Invalid link.")
    return {str(k): str(v) for k, v in data.items()}
