"""Per-request latency traces saved to MongoDB for MongoDB Compass.

Everything lives in ONE collection, `report_trace`: one document per report (`_id` = report id). Each
traced request is appended to that report's `latency` list and `slowest_request_s` is kept up to date;
`scripts/mongo_sync.py` fills in the rest of the document (patient, values, advice, timeline). Requests
that never reached a report (for example an upload with no readable values) go to the single document
`_id = "requests-without-report"`.

    with collect("quick_report") as trace:
        ...                      # every `stage(...)` inside is recorded with its duration
        trace.set_report(report)

Active only when MONGODB_URL is set (.env.local). The document holds stage names, durations, counts and
AI timing/caching facts (model, part latencies, cache hits): never report contents, names, prompts or
AI output. Each latency entry carries tenant_id, facility_id (from settings), kind, status
(success / fallback / error), model, latency_ms and error (type, plus the message only for errors
written for the user). It is written on a background thread, so a slow or stopped MongoDB never
delays the user; failures are logged (error type only) and otherwise ignored.
"""

import logging
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from app.config import get_settings
from app.services.timing import current_trace

log = logging.getLogger(__name__)
COLLECTION = "report_trace"
NO_REPORT_ID = "requests-without-report"
# Kept on the report document itself, so not repeated inside each latency entry.
_ON_REPORT = ("report_id", "public_ref", "tenant_id", "facility_id")
# Errors whose message is written for the user (no report contents); others are saved as type only.
_USER_FACING = {"QuickError", "GenerationError", "ExtractionError", "HTTPException"}
_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="latency-trace")


class LatencyTrace:
    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.started_at = datetime.now(UTC)
        self._t0 = time.monotonic()
        self.total_ms = 0
        self.ok = True
        self.report_id: str | None = None
        self.public_ref: str | None = None
        self.stages: list[dict[str, Any]] = []
        self.notes: dict[str, Any] = {}
        self.error: dict[str, str] | None = None

    def set_error(self, e: BaseException) -> None:
        name = type(e).__name__
        msg = str(getattr(e, "detail", None) or e)[:200] if name in _USER_FACING else ""
        self.error = {"type": name, "message": msg}

    def status(self) -> str:
        """success | fallback (finished, but AI failed and built-in text/reader was used) | error."""
        if not self.ok:
            return "error"
        if self.notes.get("ai_advice_outcome") == "fallback" or self.notes.get("ai_extract_error"):
            return "fallback"
        return "success"

    def model(self) -> str | None:
        s = get_settings()
        return self.notes.get("ai_model") or (s.ai_model if s.ai_enabled else None)

    def ai_error(self) -> dict[str, Any] | None:
        errs = dict(self.notes.get("ai_advice_errors") or {})
        if self.notes.get("ai_extract_error"):
            errs["extract"] = self.notes["ai_extract_error"]
        return {"type": "ai_fallback", "parts": errs} if errs else None

    def set_report(self, report: Any) -> None:
        self.report_id = getattr(report, "id", None)
        self.public_ref = getattr(report, "public_ref", None)

    def add_stage(self, name: str, ms: int, ok: bool, counts: dict[str, int]) -> None:
        offset = int((time.monotonic() - self._t0) * 1000) - ms  # when the stage started
        self.stages.append({"stage": name, "ms": ms, "start_ms": max(offset, 0), "ok": ok, **counts})

    def add_note(self, fields: dict[str, Any]) -> None:
        self.notes.update(fields)

    def doc(self) -> dict[str, Any]:
        s = get_settings()
        return {
            "tenant_id": s.tenant_id,
            "facility_id": s.facility_id,
            "kind": self.kind,
            "status": self.status(),
            "model": self.model(),
            "latency_ms": self.total_ms,
            "error": self.error or self.ai_error(),
            "report_id": self.report_id,
            "public_ref": self.public_ref,
            "started_at": self.started_at,
            "total_ms": self.total_ms,
            "total_s": round(self.total_ms / 1000, 2),
            "ok": self.ok,
            "ai_provider": s.ai_provider if s.ai_enabled else None,
            "stages": sorted(self.stages, key=lambda st: st["start_ms"]),
            "ms_by_stage": {st["stage"]: st["ms"] for st in self.stages},
            "ai": self.notes,
        }


@lru_cache(maxsize=1)
def _collection() -> Any:
    from pymongo import MongoClient

    s = get_settings()
    client: MongoClient[dict[str, Any]] = MongoClient(
        s.mongodb_url, serverSelectionTimeoutMS=2000, connectTimeoutMS=2000, tz_aware=True
    )
    return client[s.mongodb_db][COLLECTION]


def save_update(doc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(filter, update) that appends one request trace to its report's document in `report_trace`."""
    rid = doc.get("report_id") or NO_REPORT_ID
    entry = {k: v for k, v in doc.items() if k not in _ON_REPORT}
    update: dict[str, Any] = {
        "$push": {"latency": entry},
        "$max": {"slowest_request_s": doc["total_s"]},
        "$setOnInsert": {"tenant_id": doc.get("tenant_id"), "facility_id": doc.get("facility_id")},
    }
    if doc.get("public_ref"):
        update["$set"] = {"public_ref": doc["public_ref"]}
    return {"_id": rid}, update


def _save(doc: dict[str, Any]) -> None:
    try:
        _collection().update_one(*save_update(doc), upsert=True)
    except Exception as e:  # tracing must never break the app
        log.warning("latency_trace.save_failed", extra={"error": type(e).__name__})


def enabled() -> bool:
    return bool(get_settings().mongodb_url)


@contextmanager
def collect(kind: str) -> Iterator[LatencyTrace]:
    trace = LatencyTrace(kind)
    token = current_trace.set(trace)
    try:
        yield trace
    except BaseException as e:
        trace.ok = False
        trace.set_error(e)
        raise
    finally:
        current_trace.reset(token)
        trace.total_ms = int((time.monotonic() - trace._t0) * 1000)
        log.info(
            "perf.request",
            extra={
                "kind": kind,
                "ms": trace.total_ms,
                "status": trace.status(),
                "report": trace.public_ref,
            },
        )
        if enabled():
            _writer.submit(_save, trace.doc())
