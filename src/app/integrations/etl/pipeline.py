"""Organization ETL: Extract (organization MongoDB, read-only) → Transform → Load (project MongoDB).

    make org-etl                         dry run: read + transform only, nothing is written anywhere but the
                                         run summary in the project DB
    make org-etl ARGS="--load"           import into the project database
    make org-etl ARGS="--load --limit 50"

Runs only from the command line, never inside the web app or report generation. One run at a time per
source (a lock in `etl_runs`). Each record is handled on its own: a bad record is counted under its error code
and the run goes on. The run summary (counts, error codes, organization commands sent) is printed and saved in
`etl_runs`; it never contains names, values or other medical data.
"""

import logging
import time
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo.errors import DuplicateKeyError

from app.integrations.etl import loader as loading
from app.integrations.etl.config import EtlConfig
from app.integrations.etl.extractor import Extractor, SourceRecord, freeze
from app.integrations.etl.loader import Loader, Outcome
from app.integrations.etl.transformer import Invalid, transform
from app.integrations.org_db import OrgAccessError

log = logging.getLogger("app.etl")
LOCK_TTL = timedelta(hours=2)  # a lock older than this is from a crashed run
MAX_FAILED_LISTED = 1000


@dataclass
class RunSummary:
    run_id: str
    source: str
    dry_run: bool
    started_at: datetime
    finished_at: datetime | None = None
    status: str = "running"  # ok | partial | refused | busy | error | alert
    error: str | None = None  # safe message (no credentials, no data)
    read: int = 0
    transformed: int = 0
    incremental: bool = False  # only documents new / changed since the last full or incremental load
    imported: int = 0
    updated: int = 0  # untouched drafts refreshed with newer LIS data
    duplicates: int = 0
    changed_upstream: int = 0
    failed: int = 0
    failed_by_code: dict[str, int] = field(default_factory=dict)
    failed_source_ids: list[str] = field(default_factory=list)  # organization _id values, to find them
    org_commands: dict[str, int] = field(default_factory=dict)
    org_write_commands: int = 0  # must be 0
    privileged_user: bool = False  # read with a user that is not read-only (ORG_ALLOW_PRIVILEGED_READ)
    duration_ms: int = 0

    def lines(self) -> list[str]:
        out = [
            f"run {self.run_id}  source={self.source}  "
            f"{'DRY RUN' if self.dry_run else 'LOAD'}  status={self.status}",
            f"read={self.read} transformed={self.transformed} imported={self.imported} "
            f"updated={self.updated} duplicates={self.duplicates} "
            f"changed_upstream={self.changed_upstream} failed={self.failed}",
            f"organization write commands: {self.org_write_commands}"
            + (
                "  (WARNING: user is not read-only, allowed by ORG_ALLOW_PRIVILEGED_READ)"
                if self.privileged_user
                else ""
            ),
            f"duration: {self.duration_ms} ms",
        ]
        if self.failed_by_code:
            out.append(
                "failed by reason: " + ", ".join(f"{k}={v}" for k, v in sorted(self.failed_by_code.items()))
            )
        if self.error:
            out.append(f"error: {self.error}")
        return out


def _lock(source: str, run_id: str) -> bool:
    key = f"lock:{source}"
    now = datetime.now(UTC)
    loading.runs().delete_one({"_id": key, "locked_at": {"$lt": now - LOCK_TTL}})
    try:
        loading.runs().insert_one({"_id": key, "run_id": run_id, "locked_at": now})
        return True
    except DuplicateKeyError:
        return False


def _unlock(source: str, run_id: str) -> None:
    loading.runs().delete_one({"_id": f"lock:{source}", "run_id": run_id})


def _save(summary: RunSummary) -> None:
    doc: dict[str, Any] = asdict(summary)
    doc["_id"] = doc.pop("run_id")
    loading.runs().replace_one({"_id": doc["_id"]}, doc, upsert=True)


def _state_key(source: str) -> str:
    return f"state:{source}"


def sync_state(source: str) -> dict[str, Any] | None:
    """Where the last load stopped: newest `_id` and last-change time read (project DB, `etl_runs`)."""
    return loading.runs().find_one({"_id": _state_key(source)})


def _since(cfg: EtlConfig) -> dict[str, Any] | None:
    """Filter for documents new or changed since the saved state (None = read everything)."""
    state = sync_state(cfg.source_name)
    if not state or state.get("max_id") is None:
        return None
    ors: list[dict[str, Any]] = [{"_id": {"$gt": state["max_id"]}}]
    if state.get("max_updated") is not None:
        ors.append(
            {cfg.field.updated: {"$gte": state["max_updated"]}}
        )  # >=: overlap is harmless (idempotent)
    return {"$or": ors}


def _save_state(cfg: EtlConfig, ex: Extractor, previous: dict[str, Any] | None) -> None:
    prev = previous or {}

    def newest(a: Any, b: Any) -> Any:
        try:
            return b if a is None or (b is not None and b > a) else a
        except TypeError:
            return b if b is not None else a

    loading.runs().replace_one(
        {"_id": _state_key(cfg.source_name)},
        {
            "max_id": newest(prev.get("max_id"), ex.max_id),
            "max_updated": newest(prev.get("max_updated"), ex.max_updated),
            "saved_at": datetime.now(UTC),
        },
        upsert=True,
    )


def run(
    cfg: EtlConfig,
    *,
    load: bool = False,
    limit: int | None = None,
    extractor: Extractor | None = None,
    incremental: bool = False,
) -> RunSummary:
    """One ETL run. `load=False` (default) = dry run. `extractor`: for tests (a prepared reader)."""
    t0 = time.monotonic()
    s = RunSummary(
        run_id=uuid.uuid4().hex, source=cfg.source_name, dry_run=not load, started_at=datetime.now(UTC)
    )
    if extractor is None and not cfg.configured():
        s.status, s.error = "refused", cfg.problem()
        return s
    loading.ensure_indexes()
    if not _lock(cfg.source_name, s.run_id):
        s.status, s.error = "busy", "another run for this source is in progress"
        return s
    codes: Counter[str] = Counter()
    ex = extractor or Extractor(cfg.org_settings(), group_by=cfg.field.group_by)
    ex.updated_path = cfg.field.updated
    state = sync_state(cfg.source_name)
    where = _since(cfg) if incremental else None
    s.incremental = where is not None
    try:
        loader = Loader(cfg.source_name, s.run_id)
        with ex:  # verifies the read-only user first
            for rec in ex.records(limit=limit, where=where):
                s.read += 1
                try:
                    clean = transform(rec, cfg.field, cfg.source_name)
                    s.transformed += 1
                    if not load:
                        continue
                    outcome = loader.load(clean)
                except Invalid as e:
                    code = e.code
                except Exception as e:  # never stop the run for one record; never log its content
                    code = f"error_{type(e).__name__}"
                    log.warning("record failed: %s", code)
                else:
                    if outcome is Outcome.IMPORTED:
                        s.imported += 1
                    elif outcome is Outcome.UPDATED:
                        s.updated += 1
                    elif outcome is Outcome.CHANGED_UPSTREAM:
                        s.changed_upstream += 1
                    else:
                        s.duplicates += 1
                    continue
                s.failed += 1
                codes[code] += 1
                if len(s.failed_source_ids) < MAX_FAILED_LISTED:
                    s.failed_source_ids.append(rec.source_id)
        s.status = "partial" if s.failed else "ok"
        if load and limit is None:  # a limited run did not see everything: keep the old state
            _save_state(cfg, ex, state)
    except OrgAccessError as e:
        s.status, s.error = "refused", str(e)
    except Exception as e:
        s.status, s.error = "error", f"{type(e).__name__}"
        log.exception("organization ETL run stopped")
    finally:
        s.failed_by_code = dict(codes)
        s.org_commands = dict(ex.audit.commands)
        s.org_write_commands = ex.audit.write_commands
        s.privileged_user = ex.privileged
        if s.org_write_commands:
            s.status = "alert"  # should never happen: the reader only reads
            log.error("organization ETL sent %d non-read commands", s.org_write_commands)
        s.finished_at = datetime.now(UTC)
        s.duration_ms = int((time.monotonic() - t0) * 1000)
        _save(s)
        _unlock(cfg.source_name, s.run_id)
    log.info("organization ETL %s: %s", s.status, s.lines()[1])
    return s


def import_order(cfg: EtlConfig, key: str, reader: Any) -> tuple[str, Outcome]:
    """Import (or refresh) one organization report on demand, e.g. the LIS page's Generate button.

    `reader` is an already verified OrgReader. Returns (project report id, outcome); raises Invalid(code),
    or LookupError when no document has this key. Same rules as a run: idempotent, never overwrites a
    report staff have touched."""
    path = cfg.field.group_by
    docs = reader.find_in(path, [key]) if path else reader.find_page({"_id": key}, skip=0, limit=1)
    if not docs:
        raise LookupError("not found")
    rec = SourceRecord(docs=tuple(freeze(d) for d in docs), batch=0, key=key)
    clean = transform(rec, cfg.field, cfg.source_name)
    loading.ensure_indexes()
    outcome = Loader(cfg.source_name, f"ui-{uuid.uuid4().hex[:12]}").load(clean)
    return loading.stable_id("report", clean.source_key), outcome
