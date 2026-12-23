"""Everything the app stores lives in the app database (smart_lab_report), one collection per kind."""

from app.core.connections.app_db import app_database, kind_collection

KINDS = {
    "users",
    "patients",
    "reports",
    "lab_results",
    "consultations",
    "ai_activity",  # "Request & Response" panel records
    "ai_usage",
    "report_trace",
    "etl_imports",  # organization import ledger (restored ETL)
    "etl_runs",  # organization import run summaries
    # multi-hospital branding (docs/specs/hospitals.md)
    "hospitals",
    "hospital_labs",
    "hospital_branding",
    "hospital_accreditations",
    "hospital_assets",
    "report_templates",
}


def test_each_kind_is_its_own_collection_and_ids_never_collide() -> None:
    reports = kind_collection("reports")
    trace = kind_collection("report_trace")
    reports.insert_one({"_id": "same-id", "title": "report"})
    trace.insert_one({"_id": "same-id", "title": "trace"})

    assert reports.find_one({"_id": "same-id"})["title"] == "report"  # type: ignore[index]
    assert trace.find_one({"_id": "same-id"})["title"] == "trace"  # type: ignore[index]
    stored = app_database()["reports"].find_one({"_id": "same-id"})
    assert stored is not None and "kind" not in stored  # plain id, no prefix, no kind field

    assert set(app_database().list_collection_names()) <= KINDS  # no other collections are created
