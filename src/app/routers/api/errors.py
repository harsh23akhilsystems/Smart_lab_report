"""Global error handlers: the client gets the generic envelope, the log gets the real cause by requestId."""

import logging
import traceback
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from pymongo.errors import PyMongoError
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import get_settings
from app.routers.api.envelope import (
    API_PREFIX,
    DEFAULT_MESSAGE,
    HTTP_STATUS,
    ApiError,
    ErrorCode,
    ErrorDetail,
    code_for_status,
    error_response,
)

log = logging.getLogger("app.api")
_LOCATIONS = {"body", "query", "path", "header", "cookie", "form"}


def wants_html(request: Request) -> bool:
    return not request.url.path.startswith(API_PREFIX) and "text/html" in request.headers.get("accept", "")


def field_path(loc: Sequence[Any]) -> str:
    """("body", "labs", 0, "value") → "labs[0].value"."""
    out = ""
    for i, part in enumerate(loc):
        if i == 0 and part in _LOCATIONS:
            continue
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out or "body"


_ISSUES = {
    "missing": "is required",
    "extra_forbidden": "is not a known field",
    "float_type": "must be a number",
    "float_parsing": "must be a number",
    "int_type": "must be a whole number",
    "int_parsing": "must be a whole number",
    "string_type": "must be text",
    "json_invalid": "must be valid JSON",
}


def validation_details(errors: Sequence[Any]) -> list[ErrorDetail]:
    """Field and reason only: the rejected value is never echoed back."""
    out = []
    for e in errors:
        kind = str(e.get("type", ""))
        issue = _ISSUES.get(kind) or str(e.get("msg", "is invalid")).removeprefix("Value error, ")
        loc = ("body",) if kind == "json_invalid" else e.get("loc", ())
        out.append(ErrorDetail(field=field_path(loc), issue=issue))
    return out[:50]


def _page(request: Request, status: int, message: str) -> Response:
    from app.web import templates

    try:
        return templates.TemplateResponse(
            request, "error.html", {"code": status, "message": message}, status_code=status
        )
    except Exception:  # the error page itself must never fail (e.g. no session on the request)
        return PlainTextResponse(message, status_code=status)


def respond(
    request: Request, code: ErrorCode, message: str | None = None, details: list[ErrorDetail] | None = None
) -> Response:
    if wants_html(request):
        return _page(request, HTTP_STATUS[code], message or DEFAULT_MESSAGE[code])
    return error_response(code, message, details)


def unexpected(request: Request, exc: Exception) -> Response:
    """Any exception nobody handled. Logged with its type and code locations; the exception text is left out,
    because it can hold patient values (Pydantic) or a connection string (database)."""
    frames = [
        f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno}:{f.name}"
        for f in traceback.extract_tb(exc.__traceback__)
    ]
    log.error(
        "api.unhandled_error",
        extra={"error": type(exc).__name__, "path": request.url.path, "frames": frames[-8:]},
    )
    down = isinstance(exc, PyMongoError)
    return respond(request, ErrorCode.SERVICE_UNAVAILABLE if down else ErrorCode.INTERNAL_ERROR)


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError) -> Response:
        log.info("api.error", extra={"code": exc.code.value, "path": request.url.path})
        return respond(request, exc.code, exc.message, exc.details)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
        code = code_for_status(exc.status_code)
        if wants_html(request):
            if exc.status_code == 401:
                return RedirectResponse(f"/login?next={request.url.path}", status_code=303)
            return _page(request, exc.status_code, str(exc.detail))
        # One wording for every 404, so an answer never tells whether a route or a record exists.
        message = None if code in (ErrorCode.NOT_FOUND, ErrorCode.INTERNAL_ERROR) else str(exc.detail)
        return error_response(code, message)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> Response:
        from app.core.security import client_id

        # A broken body is read before the sign-in check: do not tell a stranger that the route exists.
        stranger = client_id(request) is None and not get_settings().auth_disabled
        if stranger and request.url.path.startswith(API_PREFIX):
            return error_response(ErrorCode.UNAUTHORIZED)
        return respond(request, ErrorCode.VALIDATION_ERROR, None, validation_details(exc.errors()))

    @app.exception_handler(RateLimitExceeded)
    async def rate_limited(request: Request, exc: RateLimitExceeded) -> Response:
        return respond(request, ErrorCode.RATE_LIMITED)
