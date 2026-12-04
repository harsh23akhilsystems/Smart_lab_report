"""Copy the Smart Lab Report database into MongoDB so it can be browsed in MongoDB Compass.

    make mongo-sync            (or: uv run python scripts/mongo_sync.py)

One-way mirror: the app keeps using its own SQL database (SQLite / PostgreSQL) as the source of truth;
this script only reads it and writes a copy into MongoDB. Run it again any time to refresh the copy.

Writes to the MongoDB database MONGODB_DB (default `smart_lab_report`) at MONGODB_URL
(default mongodb://localhost:27017/), both read from the environment or .env.local:

- one collection per table: users, patients, reports, uploaded_files, lab_results, consultations,
  prescriptions, audit_logs (`_id` = the row id; rows deleted in the app are removed here too)
- `report_trace`: one document per report with everything that happened to it, in time order
  (created → files → values read → advice written → doctor review → audit events)
- `sync_runs`: when each sync ran and how many documents it copied
- `latency_traces` is written live by the app (one document per upload / generate / regenerate /
  PDF download, with each step's milliseconds); this script joins it into `report_trace` and never
  deletes it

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

from pymongo import MongoClient, ReplaceOne  # noqa: E402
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
            docs = []
            for row in conn.execute(select(*cols)).mappings():
                doc = {k: _bson(v) for k, v in row.items()}
                doc["tenant_id"], doc["facility_id"] = TENANT
                doc["_id"] = doc.pop("id", None) or f"{table.name}-{len(docs)}"
                docs.append(doc)
            out[table.name] = docs
    return out


def build_traces(
    t: dict[str, list[dict[str, Any]]], latency: dict[str, list[dict[str, Any]]] | None = None
) -> list[dict[str, Any]]:
    """One readable document per report: who it is for, what was read, what the AI wrote, who did what."""
    by_report: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for name in ("uploaded_files", "lab_results", "consultations", "prescriptions"):
        for d in t.get(name, []):
            by_report[d["report_id"]][name].append(d)
    audits: dict[str, list[dict[str, Any]]] = defaultdict(list)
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
        sources: dict[str, int] = defaultdict(int)
        for x in current:
            sources[str(x.get("source"))] += 1
        snapshot = r.get("rules_snapshot") or {}

        events: list[dict[str, Any]] = [{"at": r.get("created_at"), "step": "report created"}]
        for f in g["uploaded_files"]:
            events.append(
                {
                    "at": f.get("created_at"),
                    "step": "file uploaded",
                    "file": f.get("original_name"),
                    "read_by": f.get("extraction_method"),
                }
            )
        if current:
            events.append(
                {
                    "at": r.get("generated_at") or r.get("created_at"),
                    "step": "values read",
                    "count": len(current),
                    "by_source": dict(sources),
                }
            )
        if r.get("generated_at"):
            events.append(
                {
                    "at": r["generated_at"],
                    "step": "report generated",
                    "out_of_range": snapshot.get("out_of_range", []),
                }
            )
        for c in g["consultations"]:
            events.append(
                {
                    "at": c.get("created_at"),
                    "step": "advice written",
                    "by": "built-in fallback text" if c.get("is_fallback") else c.get("model"),
                    "prompt_version": c.get("prompt_version"),
                    "medicine_guard_triggered": c.get("guard_triggered"),
                    "doctor_edited": c.get("doctor_edited"),
                    "active": c.get("is_active"),
                }
            )
        for rx in g["prescriptions"]:
            events.append(
                {
                    "at": rx.get("created_at"),
                    "step": "doctor prescription saved",
                    "doctor": rx.get("doctor_name"),
                }
            )
        if r.get("approved_at"):
            events.append({"at": r["approved_at"], "step": "approved by doctor"})
        for a in audits.get(rid, []):
            actor = users.get(a.get("actor_id") or "", {})
            events.append(
                {
                    "at": a.get("created_at"),
                    "step": "audit: " + str(a.get("action")),
                    "actor": actor.get("email"),
                    "actor_role": actor.get("role"),
                }
            )
        timings = sorted((latency or {}).get(rid, []), key=lambda x: x["started_at"])
        for lt in timings:
            events.append(
                {
                    "at": lt["started_at"],
                    "step": f"timed: {lt['kind']} took {lt['total_s']} s",
                    "ms_by_stage": lt.get("ms_by_stage"),
                }
            )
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
                "values": [
                    {
                        "code": x.get("analyte_code"),
                        "name": x.get("raw_name"),
                        "value": x.get("value") if x.get("value") is not None else x.get("value_text"),
                        "unit": x.get("unit"),
                        "range": [x.get("ref_low"), x.get("ref_high")],
                        "read_by": x.get("source"),
                        "date": x.get("sample_date"),
                    }
                    for x in current
                ],
                "latency": [
                    {
                        "kind": lt["kind"],
                        "status": lt.get("status"),
                        "model": lt.get("model"),
                        "latency_ms": lt.get("latency_ms"),
                        "error": lt.get("error"),
                        "started_at": lt["started_at"],
                        "total_s": lt["total_s"],
                        "ok": lt.get("ok"),
                        "ms_by_stage": lt.get("ms_by_stage"),
                        "ai": lt.get("ai"),
                    }
                    for lt in timings
                ],
                "slowest_request_s": max((lt["total_s"] for lt in timings), default=None),
                "timeline": events,
            }
        )
    return traces


def mirror(db: Any, name: str, docs: list[dict[str, Any]]) -> None:
    coll = db[name]
    if docs:
        coll.bulk_write([ReplaceOne({"_id": d["_id"]}, d, upsert=True) for d in docs], ordered=False)
    coll.delete_many({"_id": {"$nin": [d["_id"] for d in docs]}})  # removed in the app → removed here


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
    for name, docs in tables.items():
        mirror(db, name, docs)
        print(f"  {name:<16} {len(docs):>6} documents")
    # Latency traces are written by the app itself (app/services/latency_trace.py); join them in.
    latency: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for lt in db["latency_traces"].find({"report_id": {"$ne": None}}, {"_id": 0}):
        latency[lt["report_id"]].append(lt)
    traces = build_traces(tables, latency)
    mirror(db, "report_trace", traces)
    print(f"  {'report_trace':<16} {len(traces):>6} documents")

    # Indexes for the usual Compass filters.
    for coll, key in [
        ("reports", "public_ref"),
        ("lab_results", "report_id"),
        ("consultations", "report_id"),
        ("uploaded_files", "report_id"),
        ("prescriptions", "report_id"),
        ("audit_logs", "entity_id"),
        ("report_trace", "public_ref"),
        ("latency_traces", "report_id"),
        ("latency_traces", "started_at"),
        ("latency_traces", "status"),
        ("latency_traces", "tenant_id"),
        ("latency_traces", "facility_id"),
    ]:
        db[coll].create_index(key)

    took = round(time.monotonic() - t0, 2)
    db["sync_runs"].insert_one(
        {
            "at": datetime.now(UTC),
            "seconds": took,
            "source": engine.url.get_backend_name(),
            "counts": {k: len(v) for k, v in tables.items()} | {"report_trace": len(traces)},
        }
    )
    print(f"Synced to MongoDB database '{db_name}' in {took}s. Open it in MongoDB Compass.")


if __name__ == "__main__":
    main()
