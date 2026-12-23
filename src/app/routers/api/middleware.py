"""Request id, HTTPS, the last-resort error handler and Idempotency-Key. Plain ASGI: worker threads and
handlers share the request context, and streamed responses are not buffered."""

import hashlib
import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from fastapi.responses import RedirectResponse, Response
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core import request_context
from app.core.config import get_settings
from app.routers.api.envelope import API_PREFIX, ErrorCode, ErrorDetail, error_response
from app.routers.api.errors import unexpected

log = logging.getLogger("app.api")
_HIDDEN_HEADERS = ("server", "x-powered-by")


class RequestContextMiddleware:
    """Outermost. Gives every request an id (also sent as X-Request-Id), enforces HTTPS in production and
    turns any unhandled exception into the generic error."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = request_context.new_request_id()
        tokens = request_context.begin(rid)
        started = time.monotonic()
        status = 0

        async def send_wrapped(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                for name in _HIDDEN_HEADERS:
                    del headers[name]
                headers["X-Request-Id"] = rid
            await send(message)

        request = Request(scope, receive)
        try:
            blocked = _https_only(request)
            if blocked is not None:
                await blocked(scope, receive, send_wrapped)
                return
            try:
                await self.app(scope, receive, send_wrapped)
            except Exception as e:
                response = unexpected(request, e)
                if status:  # the response has begun: it can only be cut off
                    raise
                await response(scope, receive, send_wrapped)
        finally:
            if request.url.path.startswith(API_PREFIX):
                ms = int((time.monotonic() - started) * 1000)
                log.info(
                    "api.request",
                    extra={"method": request.method, "path": request.url.path, "status": status, "ms": ms},
                )
            request_context.end(tokens)


def _https_only(request: Request) -> Response | None:
    """Production: plain HTTP is refused (API) or redirected (pages). The TLS proxy must set
    X-Forwarded-Proto. /healthz stays open for the container's own check."""
    s = get_settings()
    if s.is_dev or s.is_test or request.url.path == "/healthz":
        return None
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    if proto == "https":
        return None
    if request.url.path.startswith("/api"):  # never redirect: the body was already sent in the clear
        return error_response(ErrorCode.FORBIDDEN, "HTTPS is required.")
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(f"{s.app_base_url.rstrip('/')}{request.url.path}{query}", status_code=308)


# ───────────── Idempotency-Key ─────────────

_KEY = re.compile(r"^[A-Za-z0-9_\-]{8,128}$")
TTL_S = 3600
MAX_ENTRIES = 500


@dataclass
class _Entry:
    fingerprint: str
    created: float
    status: int = 0  # 0 = still running
    body: bytes = b""


class IdempotencyStore:
    """Finished responses by client + path + key. Memory only, one hour: a response can hold patient values,
    and deleting a report must not leave a copy in a database. One store per process."""

    def __init__(self) -> None:
        self._items: OrderedDict[str, _Entry] = OrderedDict()

    def get(self, key: str) -> _Entry | None:
        now = time.monotonic()
        for k in [k for k, e in self._items.items() if now - e.created > TTL_S]:
            del self._items[k]
        return self._items.get(key)

    def start(self, key: str, fingerprint: str) -> _Entry:
        entry = self._items[key] = _Entry(fingerprint, time.monotonic())
        while len(self._items) > MAX_ENTRIES:
            self._items.popitem(last=False)
        return entry

    def drop(self, key: str) -> None:
        self._items.pop(key, None)

    def clear(self) -> None:
        self._items.clear()


store = IdempotencyStore()


class IdempotencyMiddleware:
    """POST /api/v1/… with an Idempotency-Key: the same request sent again gets the first answer, the work is
    not done twice. Only successful answers are kept, so a failed request can be retried with the same key.
    Must sit inside SessionMiddleware (the key belongs to one client)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = Headers(scope=scope) if scope["type"] == "http" else None
        if (
            headers is None
            or scope["method"] != "POST"
            or not scope["path"].startswith(API_PREFIX)
            or "idempotency-key" not in headers
        ):
            await self.app(scope, receive, send)
            return
        raw = headers["idempotency-key"]
        if not _KEY.match(raw):
            detail = ErrorDetail(field="Idempotency-Key", issue="must be 8 to 128 letters, digits, - or _")
            await error_response(ErrorCode.VALIDATION_ERROR, None, [detail])(scope, receive, send)
            return
        from app.core.security import client_id

        client = client_id(Request(scope))
        if client is None:  # not signed in: the route answers 401
            await self.app(scope, receive, send)
            return
        body = await _read(receive, (get_settings().max_upload_mb + 1) * 1024 * 1024)
        if body is None:
            await error_response(ErrorCode.VALIDATION_ERROR, "The request is too large.")(
                scope, receive, send
            )
            return
        key = hashlib.sha256(f"{client}|{scope['path']}|{raw}".encode()).hexdigest()
        fingerprint = _fingerprint(headers, body)
        entry = store.get(key)
        if entry is not None:
            if entry.fingerprint != fingerprint:
                message = "This Idempotency-Key was already used for a different request."
                await error_response(ErrorCode.CONFLICT, message)(scope, receive, send)
            elif entry.status == 0:
                message = "The first request with this Idempotency-Key is still running."
                await error_response(ErrorCode.CONFLICT, message)(scope, receive, send)
            else:
                replay = Response(entry.body, entry.status, {"Idempotent-Replay": "true"}, "application/json")
                await replay(scope, receive, send)
            return

        entry = store.start(key, fingerprint)
        chunks: list[bytes] = []
        status = 0

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, _replayed(body, receive), capture)
        finally:
            if 200 <= status < 300:
                entry.status, entry.body = status, b"".join(chunks)
            else:
                store.drop(key)


async def _read(receive: Receive, limit: int) -> bytes | None:
    parts: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None  # nobody is waiting for the answer
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            return None
        parts.append(chunk)
        if not message.get("more_body"):
            return b"".join(parts)


def _replayed(body: bytes, receive: Receive) -> Receive:
    sent = False

    async def inner() -> Any:
        nonlocal sent
        if sent:
            return await receive()
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return inner


def _fingerprint(headers: Headers, body: bytes) -> str:
    """Same content → same fingerprint. Browsers pick a new multipart boundary each time: it is removed."""
    ctype = headers.get("content-type", "")
    m = re.search(r'boundary="?([^";]+)', ctype)
    if m:
        body = body.replace(m.group(1).encode(), b"boundary")
    return hashlib.sha256(ctype.split(";")[0].encode() + b"\n" + body).hexdigest()
