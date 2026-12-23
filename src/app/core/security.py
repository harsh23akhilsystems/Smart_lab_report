"""Authentication, roles, CSRF and signed tokens. See docs/specs/doctor-review.md and SECURITY_PRIVACY.md."""

import hashlib
import secrets
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pwdlib import PasswordHash

from app.core.config import get_settings
from app.core.db import Session, get_db
from app.core.request_context import keep_private
from app.models import Patient, Report, Role, User

_pwd = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _pwd.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _pwd.verify(password, hashed)
    except Exception:  # malformed hash
        return False


# ───────────── API keys (machine clients of /api/v1) ─────────────

API_KEY_HEADER = "X-API-Key"


def _sent_api_key(request: Request) -> str | None:
    """Only the JSON API accepts a key; pages always use the browser session."""
    if not request.url.path.startswith("/api/v1"):
        return None
    return request.headers.get(API_KEY_HEADER)


def _api_key_owner(key: str) -> tuple[str, str] | None:
    """(key hash, user email) of a valid key."""
    digest = hashlib.sha256(key.encode()).hexdigest()
    for known, email in get_settings().api_key_users.items():
        if secrets.compare_digest(known, digest):
            return known, email
    return None


def client_id(request: Request) -> str | None:
    """Who is calling, for rate limits and idempotency: a valid API key or the signed-in user. An invalid
    key is nobody (it is then limited by IP, so keys cannot be guessed without limit)."""
    key = _sent_api_key(request)
    if key is not None:
        owner = _api_key_owner(key)
        return f"key:{owner[0][:16]}" if owner else None
    uid = request.session.get("uid") if "session" in request.scope else None
    return f"user:{uid}" if uid else None


# ───────────── session user ─────────────


def login_session(request: Request, user: User) -> None:
    request.session.clear()
    request.session["uid"] = user.id
    request.session["csrf"] = secrets.token_urlsafe(32)


def optional_user(request: Request, db: Annotated[Session, Depends(get_db)]) -> User | None:
    key = _sent_api_key(request)
    if key is not None:  # never falls back to the session: a key request has no CSRF check
        owner = _api_key_owner(key)
        request.state.user = db.first(User, email=owner[1]) if owner else None
        return request.state.user  # type: ignore[no-any-return]
    uid = request.session.get("uid")
    user = db.get(User, uid) if uid else None
    if user is None and get_settings().auth_disabled:
        # Sign-in-free local mode: act as the local patient until another role is chosen.
        from app.services.local_users import local_user

        user = local_user(db, Role.PATIENT)
        if user is None:  # e.g. a database that started empty: create the local users, never a dead end
            from app.services.local_users import ensure_local_users

            user = ensure_local_users(db)[Role.PATIENT]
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


def _in_hospital_scope(user: User, report: Report) -> bool:
    """Staff and doctors work only on their own hospitals' reports (reports without a hospital: everyone,
    as before). Admins: every report. See src/app/services/hospitals/service.py."""
    from app.services.hospitals.service import report_in_scope

    return report_in_scope(user, report)


def can_view_report(user: User, report: Report) -> bool:
    if user.role in (Role.STAFF, Role.DOCTOR, Role.ADMIN):
        return _in_hospital_scope(user, report)
    return report.patient.owner_user_id == user.id


def can_edit_report(user: User, report: Report) -> bool:
    if user.role in (Role.STAFF, Role.ADMIN):
        return _in_hospital_scope(user, report)
    return user.role == Role.PATIENT and report.patient.owner_user_id == user.id


def get_report_for(db: Session, report_id: str, user: User, *, edit: bool = False) -> Report:
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found.")
    keep_private(report.patient.name)
    allowed = can_edit_report(user, report) if edit else can_view_report(user, report)
    if not allowed:
        # 404 rather than 403 so report IDs can't be probed.
        raise HTTPException(status_code=404, detail="Report not found.")
    return report


def visible_reports(db: Session, user: User, limit: int = 200) -> list[Report]:
    """Newest first: every report for staff/doctor/admin, a patient's own reports for a patient."""
    if user.role != Role.PATIENT:
        return db.find(Report, order="-created_at", limit=limit, **hospital_filter(user))
    own = [p.id for p in db.find(Patient, owner_user_id=user.id)]
    return db.find(Report, order="-created_at", limit=limit, patient_id__in=own)


def hospital_filter(user: User) -> dict[str, Any]:
    """Query filter for the reports a staff member or doctor may list (none for admins)."""
    from app.services.hospitals.service import scope

    s = scope(user)
    return {} if s is None else {"hospital_id__in": [*sorted(s), None]}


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
    if _sent_api_key(request) is not None:
        return  # not a browser session: another site cannot send this header, and the key itself is checked
    if (
        request.url.path.startswith("/api/v1")
        and client_id(request) is None
        and not get_settings().auth_disabled
    ):
        raise HTTPException(status_code=401, detail="Please sign in.")  # same answer as an unknown route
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
