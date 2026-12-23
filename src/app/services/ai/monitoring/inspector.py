"""Dev-only AI inspector: the real HTTP request and response of each AI call, per report, live.

Shown in a right-side drawer of the report page (development only; staff, doctors and admins, or any
"View as" role while AUTH_DISABLED is on). Each request is registered the moment it is sent, so the
drawer shows it while it is still running, and is completed when the response (or error) arrives.

Kept in this process's memory only, for a short time: never logged, never written to MongoDB, gone on
restart. Secret headers (the API key) are masked before they are stored. The request body holds only
the de-identified input built by input_builder.py (no names, phone numbers, emails or lab IDs).
"""

import re
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from app.core.config import get_settings

MAX_REPORTS = 30
MAX_CALLS_PER_REPORT = 40
TTL_S = 2 * 60 * 60
_SECRET_HEADER = re.compile(r"key|auth|token|cookie|secret|password", re.I)


def mask_headers(headers: Any) -> dict[str, str]:
    """Header name → value; every credential masked (only an auth scheme such as "Bearer" is kept)."""
    out: dict[str, str] = {}
    for name, value in dict(headers or {}).items():
        v = str(value)
        if _SECRET_HEADER.search(str(name)):
            scheme = v.split(" ", 1)[0] if " " in v else ""
            v = f"{scheme} ••••(masked)".strip()
        out[str(name)] = v
    return out


@dataclass
class Exchange:
    """One HTTP request to the AI API and what came back. `response is None and error is None` = in flight."""

    request: dict[str, Any]
    response: dict[str, Any] | None = None
    error: str | None = None
    # method, url, request_headers (masked), status_code, response_headers, request_id, elapsed_ms
    http: dict[str, Any] = field(default_factory=dict)
    validation_error: str | None = None  # the reply was not valid JSON for the schema
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def finish(
        self, response: dict[str, Any] | None, http: dict[str, Any] | None, error: str | None = None
    ) -> None:
        self.http = http or {}
        self.response = response
        self.error = error
        self.finished_at = time.time()

    @property
    def state(self) -> str:
        if self.finished_at is None:
            return "pending"
        return "error" if self.error or self.validation_error else "ok"


@dataclass
class InspectedCall:
    purpose: str  # extract | consultation | judge
    part: str | None
    outcome: str = "running"  # running → ok | retry_ok | fallback
    latency_ms: int = 0
    exchanges: list[Exchange] = field(default_factory=list)
    at: float = field(default_factory=time.time)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    run: str = ""  # one generate/regenerate/upload run


_store: OrderedDict[str, tuple[float, list[InspectedCall]]] = OrderedDict()
_lock = threading.Lock()
_watch: ContextVar[tuple[str, str] | None] = ContextVar("ai_inspector_report", default=None)


def inspector_enabled() -> bool:
    return get_settings().inspector_on


@contextmanager
def watching(report_id: str | None) -> Iterator[None]:
    """AI calls made inside this block (or in threads that copied its context) show live for this report."""
    if not report_id or not inspector_enabled():
        yield
        return
    token = _watch.set((report_id, uuid.uuid4().hex[:8]))
    try:
        yield
    finally:
        _watch.reset(token)


def _prune(now: float) -> None:
    for key in [k for k, (saved, _) in _store.items() if now - saved > TTL_S]:
        del _store[key]
    while len(_store) > MAX_REPORTS:
        _store.popitem(last=False)


def _add(report_id: str, calls: list[InspectedCall]) -> None:
    now = time.time()
    with _lock:
        _, old = _store.pop(report_id, (now, []))
        known = {c.id for c in old}
        _store[report_id] = (now, (old + [c for c in calls if c.id not in known])[-MAX_CALLS_PER_REPORT:])
        _prune(now)


def start_call(purpose: str, part: str | None) -> InspectedCall | None:
    """A new call, shown at once (live) when a report is being watched; None when the inspector is off."""
    if not inspector_enabled():
        return None
    watched = _watch.get()
    call = InspectedCall(purpose, part, run=watched[1] if watched else "")
    if watched:
        _add(watched[0], [call])
    return call


def save(report_id: str, calls: list[InspectedCall]) -> None:
    """Keep calls for a report (calls already shown live are not added twice)."""
    if calls and inspector_enabled():
        _add(report_id, calls)


def calls_for(report_id: str) -> list[InspectedCall]:
    if not inspector_enabled():
        return []
    with _lock:
        _prune(time.time())
        entry = _store.get(report_id)
        return list(entry[1]) if entry else []


def _exchange_json(e: Exchange) -> dict[str, Any]:
    return {
        "state": e.state,
        "request": e.request,
        "response": e.response,
        "error": e.error,
        "http": e.http,
        "validation_error": e.validation_error,
        "started_at": e.started_at,
        "finished_at": e.finished_at,
    }


def as_json(calls: list[InspectedCall]) -> list[dict[str, Any]]:
    with _lock:  # calls in flight are completed by other threads
        return [
            {
                "id": c.id,
                "run": c.run,
                "purpose": c.purpose,
                "part": c.part,
                "outcome": c.outcome,
                "latency_ms": c.latency_ms,
                "at": c.at,
                "attempts": [_exchange_json(e) for e in c.exchanges],
            }
            for c in calls
        ]


def clear() -> None:
    """Tests."""
    with _lock:
        _store.clear()
