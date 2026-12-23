"""Rebuild `report_trace`, the readable one-document-per-report view, from the app's MongoDB collections.

    make mongo-sync            (or: uv run python scripts/mongo_sync.py)

MongoDB is the app's only database: users, patients, reports, lab_results, consultations and ai_usage are
written by the app itself. Uploaded files are never stored, so there is no file collection.
This script only READS those collections and (re)writes `report_trace`: one document per report
(`_id` = report id) with patient basics, the values read, counts, the advice (model / fallback / guard /
doctor edits), AI token totals, a timeline in time order and `latency` (every upload / generate /
regenerate / PDF download with each step's milliseconds). The app appends those latency entries live
(src/app/services/latency_trace.py); this script keeps them and never overwrites them. Reports deleted in
the app are removed from `report_trace` too. It never deletes or changes any other collection.

Never copied into report_trace: password hashes.
"""

import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


import app.models  # noqa: E402,F401  (registers every model with Base)
from app.core.config import get_settings  # noqa: E402
from app.core.connections.app_db import app_database, kind_database  # noqa: E402
from app.core.db import Base, collection  # noqa: E402

TENANT = ["default", "default"]  # set in main() from TENANT_ID / FACILITY_ID
SKIP_FIELDS = {"password_hash": 0, "_seq": 0}


def read_tables() -> dict[str, list[dict[str, Any]]]:
    """Every app collection (by name), without secrets."""
    return {m.__collection__: list(collection(m).find({}, SKIP_FIELDS)) for m in Base.registry}


Rows = list[dict[str, Any]]


def _report_events(r: dict[str, Any], g: dict[str, Rows], current: Rows, snapshot: dict[str, Any]) -> Rows:
    """Timeline entries from the report itself: created, values read, generated, advice, approval."""
    sources: dict[str, int] = defaultdict(int)
    for x in current:
        sources[str(x.get("source"))] += 1
    events: Rows = [{"at": r.get("created_at"), "step": "report created"}]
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
    if r.get("downloaded_at"):
        events.append({"at": r["downloaded_at"], "step": "PDF downloaded"})
    if r.get("approved_at"):
        events.append({"at": r["approved_at"], "step": "approved by doctor"})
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
    for name in ("lab_results", "consultations", "ai_usage"):
        for d in t.get(name, []):
            by_report[d["report_id"]][name].append(d)
    patients = {p["_id"]: p for p in t.get("patients", [])}

    traces = []
    for r in t.get("reports", []):
        rid = r["_id"]
        g = by_report[rid]
        p = patients.get(r["patient_id"], {})
        results = sorted(g["lab_results"], key=lambda x: x.get("row_order") or 0)
        current = [x for x in results if x.get("is_current")]
        snapshot = r.get("rules_snapshot") or {}
        timings = sorted((latency or {}).get(rid, []), key=lambda x: x["started_at"])
        events = _report_events(r, g, current, snapshot)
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
                "downloaded_at": r.get("downloaded_at"),
                "counts": {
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
KINDS = [
    "users",
    "patients",
    "reports",
    "lab_results",
    "consultations",
    "ai_activity",
    "ai_usage",
    "report_trace",
]
NO_REPORT_ID = "requests-without-report"  # written by the app for requests that never made a report
_LIVE_FIELDS = ("latency", "slowest_request_s")  # owned by the app's live writer


def existing_latency(db: Any) -> dict[str, list[dict[str, Any]]]:
    """Latency entries the app already saved, per report."""
    latency: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in db[COLLECTION].find({}, {"latency": 1}):
        latency[d["_id"]].extend(d.get("latency") or [])
    return latency


def write_traces(db: Any, traces: list[dict[str, Any]]) -> None:
    coll = db[COLLECTION]
    for d in traces:
        fields = {k: v for k, v in d.items() if k not in _LIVE_FIELDS and k != "_id"}
        coll.update_one({"_id": d["_id"]}, {"$set": fields}, upsert=True)
    keep = {d["_id"] for d in traces} | {NO_REPORT_ID}
    for row in list(coll.find({}, {"_id": 1})):
        if row["_id"] not in keep:
            coll.delete_one({"_id": row["_id"]})  # removed in the app → removed here


def main() -> None:
    settings = get_settings()
    TENANT[:] = [settings.tenant_id, settings.facility_id]
    t0 = time.monotonic()
    db = kind_database()
    try:
        app_database().client.admin.command("ping")
    except Exception as e:
        print(
            f"Cannot reach MongoDB at {settings.mongodb_url.split('@')[-1]} ({type(e).__name__}). Is it running?"
        )
        sys.exit(1)

    traces = build_traces(read_tables(), existing_latency(db))
    write_traces(db, traces)
    for key in ["public_ref", "tenant_id", "facility_id", "status", "latency.started_at", "latency.status"]:
        # Explicit name: the default name would clash with the reports index on the same key.
        db[COLLECTION].create_index(key, name=f"trace_{key.replace('.', '_')}")

    took = round(time.monotonic() - t0, 2)
    for name in KINDS:
        print(f"  {name:<20} {app_database()[name].count_documents({}):>6} documents")
    print(f"report_trace rebuilt in MongoDB database '{settings.mongodb_db}' in {took}s.")


if __name__ == "__main__":
    main()
