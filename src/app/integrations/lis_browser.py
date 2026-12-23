"""LIS data browser: lists LIS_RESULT documents from the organization database, READ-ONLY, with a search by
registration id. Staff, doctors and admins only (src/app/routers/pages/lis.py).

Uses the same read-only connection as the organization ETL (src/app/integrations/org_db.py): the signed-in
user must be read-only (checked when the connection opens and again every few minutes), and only `find` is
sent.
Nothing is copied into the project database and nothing read here is logged.
"""

import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.integrations.etl.config import EtlConfig, get_etl_config
from app.integrations.org_db import OrgAccessError, OrgReader

PAGE_SIZE = 25
REVERIFY_S = 300  # re-check the user's privileges at least this often
SEARCH = re.compile(r"^[A-Za-z0-9_.:/\-]{1,64}$")
FIELDS = [
    "registration_no", "registration_id", "order_id", "lab_no", "service_name", "status_code",
    "entered_by", "entered_by_name", "entered_on", "parameters",
]  # fmt: skip

_lock = threading.Lock()
_reader: OrgReader | None = None
_verified_at = 0.0


@dataclass(frozen=True)
class Param:
    name: str
    value: str
    unit: str
    ref_range: str
    flag: str
    remarks: str


@dataclass(frozen=True)
class LisRow:
    registration_no: str
    order_id: str
    lab_no: str
    service_name: str
    status_code: str
    entered_by: str
    entered_by_name: str
    entered_on: datetime | None
    params: tuple[Param, ...]


@dataclass
class LisPage:
    rows: list[LisRow] = field(default_factory=list)
    query: str = ""
    page: int = 1
    has_next: bool = False
    error: str | None = None  # safe to show: never credentials
    privileged: bool = False  # read with a user that is not read-only (ORG_ALLOW_PRIVILEGED_READ)


def _text(v: Any) -> str:
    return "" if v is None else str(v)


def _row(d: dict[str, Any]) -> LisRow:
    params = tuple(
        Param(
            name=_text(p.get("name")), value=_text(p.get("value")), unit=_text(p.get("unit")),
            ref_range=_text(p.get("ref_range")), flag=_text(p.get("flag")), remarks=_text(p.get("remarks")),
        )
        for p in d.get("parameters") or []
        if isinstance(p, dict)
    )  # fmt: skip
    when = d.get("entered_on")
    return LisRow(
        registration_no=_text(d.get("registration_no") or d.get("registration_id")),
        order_id=_text(d.get("order_id")),
        lab_no=_text(d.get("lab_no")),
        service_name=_text(d.get("service_name")),
        status_code=_text(d.get("status_code")),
        entered_by=_text(d.get("entered_by")),
        entered_by_name=_text(d.get("entered_by_name")),
        entered_on=when if isinstance(when, datetime) else None,
        params=params,
    )


def _open(cfg: EtlConfig) -> OrgReader:
    """The shared reader, opened and verified read-only (re-verified every REVERIFY_S)."""
    global _reader, _verified_at
    with _lock:
        if _reader is None:
            _reader = OrgReader(cfg.org_settings())
            _verified_at = 0.0
        if time.monotonic() - _verified_at > REVERIFY_S:
            try:
                _reader.verify_read_only()
            except OrgAccessError:
                _reader.close()
                _reader = None
                raise
            _verified_at = time.monotonic()
        return _reader


def reset() -> None:
    """Close the shared reader (tests; settings changed)."""
    global _reader
    with _lock:
        if _reader is not None:
            _reader.close()
        _reader = None


def search_filter(query: str) -> dict[str, Any]:
    """Registration id / number starting with `query` (as typed, or upper case)."""
    if not query:
        return {}
    prefixes = list(dict.fromkeys([query, query.upper()]))
    regexes = [{"$regex": "^" + re.escape(p)} for p in prefixes]
    return {"$or": [{f: r} for f in ("registration_no", "registration_id") for r in regexes]}


def browse(query: str = "", page: int = 1, *, cfg: EtlConfig | None = None) -> LisPage:
    cfg = cfg or get_etl_config()
    query = query.strip()
    page = max(1, min(page, 10_000))
    out = LisPage(query=query, page=page)
    if query and not SEARCH.match(query):
        out.error = "Use letters, numbers and - _ . : / only (for example ASNR0000121523)."
        return out
    problem = cfg.problem()
    if problem:
        out.error = f"The LIS database is not set up: {problem}."
        return out
    try:
        reader = _open(cfg)
        docs = reader.find_page(
            search_filter(query), skip=(page - 1) * PAGE_SIZE, limit=PAGE_SIZE + 1, fields=FIELDS
        )
    except OrgAccessError as e:
        out.error = str(e)
        return out
    except Exception as e:  # network etc.; the reader is rebuilt on the next request
        reset()
        out.error = f"The LIS database could not be read ({type(e).__name__})."
        return out
    out.privileged = reader.privileged
    out.has_next = len(docs) > PAGE_SIZE
    out.rows = [_row(d) for d in docs[:PAGE_SIZE]]
    return out


# ---------- report status per order, and "Generate Smart Report" from the LIS page ----------


@dataclass(frozen=True)
class OrderState:
    report_id: str
    ready: bool  # a Smart Report has been generated
    upstream_changed: bool  # the LIS changed after staff reviewed it (not applied automatically)


def order_states(order_ids: list[str], cfg: EtlConfig | None = None) -> dict[str, OrderState]:
    """Project-side state of LIS orders (imported? report generated?), keyed by order id."""
    from app.core.db import mongo_database
    from app.integrations.etl import loader

    cfg = cfg or get_etl_config()
    keys = {f"{cfg.source_name}:{o}": o for o in order_ids if o}
    if not keys:
        return {}
    entries = {e["_id"]: e for e in loader.imports().find({"_id": {"$in": list(keys)}})}
    report_ids = [e["report_id"] for e in entries.values() if e.get("report_id")]
    reports = {
        r["_id"]: r
        for r in mongo_database()["reports"].find({"_id": {"$in": report_ids}}, {"rules_snapshot": 1})
    }
    out: dict[str, OrderState] = {}
    for key, e in entries.items():
        rep = reports.get(e.get("report_id"))
        if rep is not None:
            out[keys[key]] = OrderState(
                report_id=rep["_id"],
                ready=rep.get("rules_snapshot") is not None,
                upstream_changed=bool(e.get("upstream_changed")),
            )
    return out


def last_sync(cfg: EtlConfig | None = None) -> dict[str, Any] | None:
    """The newest load run of this source (counts only), for the page header."""
    from app.integrations.etl import loader

    cfg = cfg or get_etl_config()
    return loader.runs().find_one(
        {"source": cfg.source_name, "dry_run": False, "_id": {"$not": {"$regex": "^(lock|state):"}}},
        sort=[("started_at", -1)],
    )


INVALID_TEXT = {
    "missing_report_id": "This LIS record has no order ID.",
    "missing_patient_id": "This LIS order has no registration ID.",
    "conflicting_patient_id": "This LIS order has results for two different registration IDs.",
    "invalid_identifier": "This LIS order's IDs contain unexpected characters.",
    "invalid_age": "The patient's age in the LIS is not valid.",
    "invalid_date": "A date in this LIS order is not valid.",
    "no_results": "This LIS order has no test values entered yet.",
}


class LisGenerateError(Exception):
    """Safe message for the page."""


def generate_for_order(
    db: Any, user: Any, order_id: str, *, cfg: EtlConfig | None = None, hospital_id: str | None = None
) -> str:
    """Import the LIS order (if needed), confirm its values and generate the Smart Report. Returns the
    project report id. An already generated report is returned as is (never regenerated here)."""
    from app.integrations.etl.pipeline import import_order
    from app.integrations.etl.transformer import Invalid
    from app.models import LabResult, Report, ReportStatus
    from app.services.report.generate import GenerationError, generate_report

    cfg = cfg or get_etl_config()
    if not SEARCH.match(order_id):
        raise LisGenerateError("Unknown order.")
    problem = cfg.problem()
    if problem:
        raise LisGenerateError(f"The LIS database is not set up: {problem}.")
    try:
        report_id, _ = import_order(cfg, order_id, _open(cfg))
    except OrgAccessError as e:
        raise LisGenerateError(str(e)) from None
    except LookupError:
        raise LisGenerateError("This order is not in the LIS.") from None
    except Invalid as e:
        raise LisGenerateError(INVALID_TEXT.get(e.code, "This LIS order cannot be imported.")) from None
    report = db.get(Report, report_id)
    if report is None:
        raise LisGenerateError("The order could not be imported.")
    if report.rules_snapshot is not None:
        return report_id  # already generated
    from app.services.hospitals.service import HospitalNotFound, hospital_for_new_report

    try:
        chosen = hospital_for_new_report(db, user, hospital_id)
    except HospitalNotFound:
        raise LisGenerateError("This hospital was not found.") from None
    if chosen is not None:
        report.hospital_id = chosen
    if report.status == ReportStatus.EXTRACTED:
        rows = [r for r in db.find(LabResult, report_id=report_id) if r.is_current and not r.confirmed]
        for r in rows:
            r.confirmed = True  # values entered and released by the lab in the LIS; confirmed by this user
    try:
        generate_report(db, report)
    except GenerationError as e:
        db.rollback()
        raise LisGenerateError(str(e)) from None
    db.commit()
    return report_id
