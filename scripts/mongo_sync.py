"""Copy the Smart Lab Report database into MongoDB so it can be browsed in MongoDB Compass.

    make mongo-sync            (or: uv run python scripts/mongo_sync.py)

One-way mirror: the app keeps using its own SQL database (SQLite / PostgreSQL) as the source of truth;
this script only reads it and writes a copy into MongoDB. Run it again any time to refresh the copy.

Writes ONE collection, `report_trace`, in the MongoDB database MONGODB_DB (default
`smart_lab_report`) at MONGODB_URL (default mongodb://localhost:27017/), both read from the
environment or .env.local. One document per report (`_id` = report id) with everything about it:
patient basics, the values read, counts, the advice (model / fallback / guard / doctor edits), a
timeline in time order (created → files → values read → advice written → doctor review → audit
events → timed requests) and `latency`: every upload / generate / regenerate / PDF download with
each step's milliseconds. The app appends those latency entries live
(app/services/latency_trace.py); this script keeps them and never overwrites them. Reports deleted
in the app are removed here too.

Older layouts (one collection per table, `sync_runs`, `latency_traces`) are cleaned up: latency
entries from `latency_traces` are moved into `report_trace` first, then those collections are dropped.

Never copied: password hashes and the storage keys of the encrypted uploaded files (the files
themselves stay encrypted in uploads/). Other databases on the MongoDB server are not touched.
"""

import os
import sys
import time
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pymongo import MongoClient, UpdateOne  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.models import AuditLog  # noqa: E402,F401  (registers every model on Base.metadata)

# Columns that must never leave the app database.
TENANT = ["default", "default"]  # set in main() from TENANT_ID / FACILITY_ID
SKIP_COLUMNS = {"users": {"password_hash"}, "uploaded_files": {"storage_key"}}


def _env(name: str, default: str) -> str:
    """Environment first, then .env.local (same place the app reads its settings)."""
    if os.environ.get(name):
        return os.environ[name]
    env_file = ROOT / ".env.local"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name and value.strip():
                return value.strip().strip('"').strip("'")
    return default


def _bson(v: Any) -> Any:
    """SQL value → something MongoDB can store."""
    if isinstance(v, Enum):
        return v.value
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=UTC)
    if isinstance(v, date):  # BSON has no date-only type
        return datetime(v.year, v.month, v.day, tzinfo=UTC)
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, bytes):
        return None
    if isinstance(v, dict):
        return {str(k): _bson(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_bson(x) for x in v]
    return v


def read_tables() -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    with engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            skip = SKIP_COLUMNS.get(table.name, set())
            cols = [c for c in table.columns if c.name not in skip]
            docs: list[dict[str, Any]] = []
            for row in conn.execute(select(*cols)).mappings():
                doc = {k: _bson(v) for k, v in row.items()}
                doc["tenant_id"], doc["facility_id"] = TENANT
                doc["_id"] = doc.pop("id", None) or f"{table.name}-{len(docs)}"
                docs.append(doc)
            out[table.name] = docs
    return out


Rows = list[dict[str, Any]]


def _report_events(r: dict[str, Any], g: dict[str, Rows], current: Rows, snapshot: dict[str, Any]) -> Rows:
    """Timeline entries from the report itself: created, files, values read, generated, advice, approval."""
    sources: dict[str, int] = defaultdict(int)
    for x in current:
        sources[str(x.get("source"))] += 1
    events: Rows = [{"at": r.get("created_at"), "step": "report created"}]
    events += [
        {"at": f.get("created_at"), "step": "file uploaded", "file": f.get("original_name"), "read_by": f.get("extraction_method")}
        for f in g["uploaded_files"]
    ]  # fmt: skip
    if current:
        at = r.get("generated_at") or r.get("created_at")
        events.append({"at": at, "step": "values read", "count": len(current), "by_source": dict(sources)})
    if r.get("generated_at"):
        out_of_range = snapshot.get("out_of_range", [])
        events.append({"at": r["generated_at"], "step": "report generated", "out_of_range": out_of_range})
    events += [
        {
            "at": c.get("created_at"),
            "step": "advice written",
            "by": "built-in fallback text" if c.get("is_fallback") else c.get("model"),
            "prompt_version": c.get("prompt_version"),
            "medicine_guard_triggered": c.get("guard_triggered"),
            "doctor_edited": c.get("doctor_edited"),
            "active": c.get("is_active"),
        }
        for c in g["consultations"]
    ]
    events += [
        {"at": rx.get("created_at"), "step": "doctor prescription saved", "doctor": rx.get("doctor_name")}
        for rx in g["prescriptions"]
    ]
    if r.get("approved_at"):
        events.append({"at": r["approved_at"], "step": "approved by doctor"})
    return events


def _audit_events(audits: Rows, users: dict[str, dict[str, Any]]) -> Rows:
    events = []
    for a in audits:
        actor = users.get(a.get("actor_id") or "", {})
        events.append(
            {
                "at": a.get("created_at"),
                "step": "audit: " + str(a.get("action")),
                "actor": actor.get("email"),
                "actor_role": actor.get("role"),
            }
        )
    return events


def _timed_events(timings: Rows) -> Rows:
    return [
        {"at": lt["started_at"], "step": f"timed: {lt['kind']} took {lt['total_s']} s", "ms_by_stage": lt.get("ms_by_stage")}
        for lt in timings
    ]  # fmt: skip


def _value(x: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": x.get("analyte_code"),
        "name": x.get("raw_name"),
        "value": x.get("value") if x.get("value") is not None else x.get("value_text"),
        "unit": x.get("unit"),
        "range": [x.get("ref_low"), x.get("ref_high")],
        "read_by": x.get("source"),
        "date": x.get("sample_date"),
    }


def _ai_tokens(calls: Rows) -> dict[str, Any]:
    """Tokens this report used on the AI key (rows of the ai_usage table), in total and per purpose."""

    def tally(rows: Rows) -> dict[str, int]:
        return {
            "input": sum(r.get("input_tokens") or 0 for r in rows),
            "output": sum(r.get("output_tokens") or 0 for r in rows),
            "cached_input": sum(r.get("cached_input_tokens") or 0 for r in rows),
            "requests": sum(r.get("requests") or 0 for r in rows),
        }

    purposes = sorted({r["purpose"] for r in calls})
    return {
        **tally(calls),
        "by_purpose": {p: tally([r for r in calls if r["purpose"] == p]) for p in purposes},
        "models": sorted({r["model"] for r in calls}),
    }


def build_traces(t: dict[str, Rows], latency: dict[str, Rows] | None = None) -> Rows:
    """One readable document per report: who it is for, what was read, what the AI wrote, who did what."""
    by_report: dict[str, dict[str, Rows]] = defaultdict(lambda: defaultdict(list))
    for name in ("uploaded_files", "lab_results", "consultations", "prescriptions", "ai_usage"):
        for d in t.get(name, []):
            by_report[d["report_id"]][name].append(d)
    audits: dict[str, Rows] = defaultdict(list)
    for a in t.get("audit_logs", []):
        audits[a["entity_id"]].append(a)
    patients = {p["_id"]: p for p in t.get("patients", [])}
    users = {u["_id"]: u for u in t.get("users", [])}

    traces = []
    for r in t.get("reports", []):
        rid = r["_id"]
        g = by_report[rid]
        p = patients.get(r["patient_id"], {})
        results = sorted(g["lab_results"], key=lambda x: x.get("row_order") or 0)
        current = [x for x in results if x.get("is_current")]
        snapshot = r.get("rules_snapshot") or {}
        timings = sorted((latency or {}).get(rid, []), key=lambda x: x["started_at"])
        events = _report_events(r, g, current, snapshot) + _audit_events(audits.get(rid, []), users)
        events += _timed_events(timings)
        events.sort(key=lambda e: e.get("at") or datetime.min.replace(tzinfo=UTC))
        traces.append(
            {
                "_id": rid,
                "tenant_id": TENANT[0],
                "facility_id": TENANT[1],
                "public_ref": r.get("public_ref"),
                "status": r.get("status"),
                "patient": {
                    "id": p.get("_id"),
                    "name": p.get("name"),
                    "age": p.get("age"),
                    "gender": p.get("gender"),
                },
                "created_at": r.get("created_at"),
                "generated_at": r.get("generated_at"),
                "approved_at": r.get("approved_at"),
                "counts": {
                    "files": len(g["uploaded_files"]),
                    "current_values": len(current),
                    "previous_values": len(results) - len(current),
                    "out_of_range": len(snapshot.get("out_of_range", [])),
                    "consultations": len(g["consultations"]),
                },
                "values": [_value(x) for x in current],
                "ai_tokens": _ai_tokens(g["ai_usage"]),
                "latency": timings,
                "slowest_request_s": max((lt["total_s"] for lt in timings), default=None),
                "timeline": events,
            }
        )
    return traces


COLLECTION = "report_trace"
NO_REPORT_ID = "requests-without-report"  # written by the app for requests that never made a report
# Collections of the old layout (copies of the SQL tables + bookkeeping). Dropped by the sync.
OLD_COLLECTIONS = [
    "users",
    "patients",
    "reports",
    "uploaded_files",
    "lab_results",
    "consultations",
    "prescriptions",
    "audit_logs",
    "sync_runs",
    "latency_traces",
]
_LIVE_FIELDS = ("latency", "slowest_request_s")  # owned by the app's live writer


def existing_latency(db: Any) -> dict[str, list[dict[str, Any]]]:
    """Latency entries already saved per report, plus any left in the old `latency_traces`."""
    latency: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in db[COLLECTION].find({}, {"latency": 1}):
        latency[d["_id"]].extend(d.get("latency") or [])
    if "latency_traces" in db.list_collection_names():
        for lt in db["latency_traces"].find({}, {"_id": 0}):
            rid = lt.pop("report_id", None) or NO_REPORT_ID
            for k in ("public_ref", "tenant_id", "facility_id"):
                lt.pop(k, None)
            latency[rid].append(lt)
    return latency


def write_traces(db: Any, traces: list[dict[str, Any]], latency: dict[str, list[dict[str, Any]]]) -> None:
    coll = db[COLLECTION]
    ops = [
        UpdateOne(
            {"_id": d["_id"]}, {"$set": {k: v for k, v in d.items() if k not in _LIVE_FIELDS}}, upsert=True
        )
        for d in traces
    ]
    if "latency_traces" in db.list_collection_names():  # one-time move of the old live traces
        for rid, entries in latency.items():
            ops.append(
                UpdateOne(
                    {"_id": rid},
                    {
                        "$set": {
                            "latency": sorted(entries, key=lambda x: x["started_at"]),
                            "slowest_request_s": max((e["total_s"] for e in entries), default=None),
                        }
                    },
                    upsert=True,
                )
            )
    if ops:
        coll.bulk_write(ops, ordered=True)
    keep = [d["_id"] for d in traces] + [NO_REPORT_ID]
    coll.delete_many({"_id": {"$nin": keep}})  # removed in the app → removed here


def main() -> None:
    url = _env("MONGODB_URL", "mongodb://localhost:27017/")
    db_name = _env("MONGODB_DB", "smart_lab_report")
    TENANT[:] = [_env("TENANT_ID", "default"), _env("FACILITY_ID", "default")]
    t0 = time.monotonic()
    client: MongoClient[dict[str, Any]] = MongoClient(url, serverSelectionTimeoutMS=5000, tz_aware=True)
    try:
        client.admin.command("ping")
    except Exception as e:
        print(f"Cannot reach MongoDB at {url.split('@')[-1]} ({type(e).__name__}). Is it running?")
        sys.exit(1)
    db = client[db_name]

    tables = read_tables()
    latency = existing_latency(db)
    traces = build_traces(tables, latency)
    write_traces(db, traces, latency)

    existing = set(db.list_collection_names())
    dropped = [name for name in OLD_COLLECTIONS if name in existing]
    for name in dropped:
        db.drop_collection(name)

    for key in ["public_ref", "tenant_id", "facility_id", "status", "latency.started_at", "latency.status"]:
        db[COLLECTION].create_index(key)

    took = round(time.monotonic() - t0, 2)
    print(f"  {COLLECTION:<16} {db[COLLECTION].count_documents({}):>6} documents")
    if dropped:
        print(f"  removed old collections: {', '.join(dropped)}")
    print(f"Synced to MongoDB database '{db_name}' in {took}s. Open it in MongoDB Compass.")


if __name__ == "__main__":
    main()
