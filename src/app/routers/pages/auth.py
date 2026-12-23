from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from slowapi.util import get_remote_address

from app.core.config import get_settings
from app.core.limiter import limiter
from app.core.security import CSRF, DB, hash_password, login_session, verify_password
from app.models import Role, User
from app.web import templates

router = APIRouter()


def _home_for(user: User) -> str:
    return "/doctor" if user.role == Role.DOCTOR else "/"


def _safe_next(nxt: str | None) -> str | None:
    return nxt if nxt and nxt.startswith("/") and not nxt.startswith("//") else None


@router.post("/switch-role", dependencies=[CSRF])
def switch_role(request: Request, db: DB, role: Annotated[str, Form()]) -> Response:
    """Sign-in-free mode only: become the local user with the chosen role."""
    if not get_settings().auth_disabled:
        return RedirectResponse("/login", status_code=303)
    from app.services.local_users import local_user

    try:
        user = local_user(db, Role(role))
    except ValueError:
        user = None
    if user is None:
        return RedirectResponse("/", status_code=303)
    login_session(request, user)
    return RedirectResponse(_home_for(user), status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str | None = None) -> Response:
    if get_settings().auth_disabled:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "auth/login.html", {"next": _safe_next(next), "error": None})


@router.post("/login", dependencies=[CSRF])
@limiter.limit(lambda: get_settings().rate_limit_login, key_func=get_remote_address)
def login(
    request: Request,
    db: DB,
    email: Annotated[str, Form()],
    password: Annotated[str, Form()],
    next: Annotated[str | None, Form()] = None,
) -> Response:
    user = db.first(User, email=email.strip().lower())
    if user is None or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            request,
            "auth/login.html",
            {"next": _safe_next(next), "error": "Incorrect email or password.", "email": email},
            status_code=400,
        )
    login_session(request, user)
    return RedirectResponse(_safe_next(next) or _home_for(user), status_code=303)


@router.post("/logout", dependencies=[CSRF])
def logout(request: Request) -> Response:
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.get("/register", response_class=HTMLResponse)
def register_page(request: Request) -> Response:
    return templates.TemplateResponse(request, "auth/register.html", {"error": None})


@router.post("/register", dependencies=[CSRF])
@limiter.limit(lambda: get_settings().rate_limit_login, key_func=get_remote_address)
def register(
    request: Request,
    db: DB,
    name: Annotated[str, Form(max_length=120)],
    email: Annotated[str, Form(max_length=200)],
    password: Annotated[str, Form(max_length=200)],
) -> Response:
    email = email.strip().lower()
    error = None
    if len(password) < 8:
        error = "Password must be at least 8 characters."
    elif "@" not in email:
        error = "Enter a valid email address."
    elif db.exists(User, email=email):
        error = "An account with this email already exists."
    if error:
        return templates.TemplateResponse(
            request,
            "auth/register.html",
            {"error": error, "name": name, "email": email},
            status_code=400,
        )
    user = User(email=email, name=name.strip(), password_hash=hash_password(password), role=Role.PATIENT)
    db.add(user)
    db.commit()
    login_session(request, user)
    return RedirectResponse("/", status_code=303)
