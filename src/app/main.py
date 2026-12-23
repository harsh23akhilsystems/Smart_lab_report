"""App factory: middleware, routers, error handling."""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.core.config import APP_DIR, get_settings
from app.core.db import SessionLocal, ensure_indexes
from app.core.limiter import limiter
from app.core.logging_setup import setup_logging
from app.routers.api import errors
from app.routers.api.envelope import ErrorCode, Success, ok
from app.routers.api.middleware import IdempotencyMiddleware, RequestContextMiddleware
from app.routers.api.schemas import Health
from app.routers.api.v1 import hospitals as hospitals_api
from app.routers.api.v1 import reports as reports_api
from app.routers.pages import admin, auth, doctor, lis
from app.routers.pages import reports as pages
from app.routers.pages.theme_preview import router as theme_preview_router
from app.routers.pages.theme_preview import theme_preview_middleware
from app.services.rules.catalog import load_catalog

settings = get_settings()
setup_logging(logging.INFO)

CSP = (
    "default-src 'self'; script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)
INSPECTOR_JS = "/static/js/ai-inspector.js"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings.validate_for_production()
    load_catalog()  # fail fast: an invalid analyte catalog must stop startup
    ensure_indexes()  # MongoDB unique keys + query indexes (idempotent)
    if settings.auth_disabled:
        from app.services.local_users import ensure_local_users

        with SessionLocal() as db:
            ensure_local_users(db)
    if settings.demo_mode and settings.is_dev:  # ten fictional hospitals to try the branding with
        from app.services.hospitals.demo import seed_demo_hospitals
        from app.services.local_users import local_users

        with SessionLocal() as db:
            seed_demo_hospitals(db, members=local_users(db))
    from app.integrations.etl import scheduler  # automatic LIS sync when ORG_SYNC_MINUTES > 0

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
errors.install(app)
app.add_middleware(IdempotencyMiddleware)  # added before the session middleware = runs inside it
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
    if request.url.path == INSPECTOR_JS and not settings.inspector_on:  # dev tool: not served otherwise
        resp = errors.respond(request, ErrorCode.NOT_FOUND)
    else:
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


app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
app.include_router(auth.router)
app.include_router(pages.router)
app.include_router(hospitals_api.router)  # before reports_api: its catch-all route must stay last
app.include_router(hospitals_api.assets_router)
app.include_router(reports_api.router)
app.include_router(doctor.router)
app.include_router(admin.router)
app.include_router(lis.router)
# EXPERIMENTAL colour-theme preview (dev only, opt-in per browser): see src/app/routers/pages/theme_preview.py
app.include_router(theme_preview_router)
app.middleware("http")(theme_preview_middleware)
if settings.cors_origin_list:  # no CORS headers at all unless origins are listed
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,  # other sites use an API key, never our session cookie
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "X-API-Key", "Idempotency-Key"],
        expose_headers=["X-Request-Id", "Idempotent-Replay"],
    )
app.add_middleware(RequestContextMiddleware)  # last added = outermost


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    # Browsers ask for /favicon.ico automatically; send them to the SVG icon.
    return RedirectResponse("/static/img/favicon.svg", status_code=301)


@app.get("/healthz")
def healthz() -> Success[Health]:
    return ok(Health(healthy=True))
