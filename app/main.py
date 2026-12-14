"""App factory: middleware, routers, error handling."""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.config import BASE_DIR, get_settings
from app.db import SessionLocal, ensure_indexes
from app.limiter import limiter
from app.logging_setup import setup_logging
from app.routers import admin, auth, doctor, lis, pages, reports_api
from app.services.rules.catalog import load_catalog
from app.theme_preview import router as theme_preview_router
from app.theme_preview import theme_preview_middleware
from app.web import templates

settings = get_settings()
setup_logging(logging.INFO)

CSP = (
    "default-src 'self'; script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings.validate_for_production()
    load_catalog()  # fail fast: an invalid analyte catalog must stop startup
    ensure_indexes()  # MongoDB unique keys + query indexes (idempotent)
    if settings.auth_disabled:
        from app.services.local_users import ensure_local_users

        with SessionLocal() as db:
            ensure_local_users(db)
    from app.etl import scheduler  # automatic LIS sync when ORG_SYNC_MINUTES > 0

    scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(
    title="Augastam Lab Report",
    docs_url="/api/docs" if settings.is_dev else None,
    redoc_url=None,
    openapi_url="/api/openapi.json" if settings.is_dev else None,
    lifespan=lifespan,
)
app.state.limiter = limiter
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key.get_secret_value(),
    session_cookie="augastam_session",
    max_age=settings.session_max_age_seconds,
    same_site="lax",
    https_only=not (settings.is_dev or settings.is_test),
)


@app.middleware("http")
async def security_headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    resp = await call_next(request)
    resp.headers.setdefault("Content-Security-Policy", CSP)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if not (settings.is_dev or settings.is_test):
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.url.path.startswith(("/report", "/api", "/doctor", "/files", "/lis")):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


app.mount("/static", StaticFiles(directory=BASE_DIR / "app" / "static"), name="static")
app.include_router(auth.router)
app.include_router(pages.router)
app.include_router(reports_api.router)
app.include_router(doctor.router)
app.include_router(admin.router)
app.include_router(lis.router)
# EXPERIMENTAL colour-theme preview (dev only, opt-in per browser): see app/theme_preview.py
app.include_router(theme_preview_router)
app.middleware("http")(theme_preview_middleware)


def _wants_html(request: Request) -> bool:
    return not request.url.path.startswith("/api") and "text/html" in request.headers.get("accept", "")


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
    if _wants_html(request):
        if exc.status_code == 401:
            return RedirectResponse(f"/login?next={request.url.path}", status_code=303)
        return templates.TemplateResponse(
            request,
            "error.html",
            {"code": exc.status_code, "message": exc.detail},
            status_code=exc.status_code,
        )
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> Response:
    errors = []
    for e in exc.errors():
        loc = ".".join(str(x) for x in e.get("loc", []) if x not in ("body",))
        msg = str(e.get("msg", "Invalid value")).removeprefix("Value error, ")
        errors.append({"field": loc, "message": msg})
    return JSONResponse({"detail": "Please check the highlighted fields.", "errors": errors}, status_code=422)


@app.exception_handler(RateLimitExceeded)
async def rate_limited(request: Request, exc: RateLimitExceeded) -> Response:
    return JSONResponse({"detail": "Too many requests. Please wait a minute and try again."}, status_code=429)


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    # Browsers ask for /favicon.ico automatically; send them to the SVG icon.
    return RedirectResponse("/static/img/favicon.svg", status_code=301)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
