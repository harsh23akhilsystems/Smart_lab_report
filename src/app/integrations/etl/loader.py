"""Load: store clean organization records in the project's MongoDB (never in the organization's).

Each organization report becomes a patient (reused when the same organization patient comes again), a report
with status EXTRACTED and its lab results, unconfirmed, through the app's own data layer
(src/app/core/db.py). Staff then review and generate it the normal way; the ETL never generates reports
or calls the AI.

Never overwrite, never duplicate:
- ids are derived from the organization ids (`stable_id`), so one organization report can only ever be one
  project report: a second import of the same record finds it and is counted as a duplicate;
- `etl_imports` (project DB) keeps one entry per organization report (`_id` = "<source>:<report id>"): status,
  project ids, source hash, run;
- a record that changed upstream (e.g. the LIS entered more results of the order) refreshes its imported
  draft only while nobody has touched it (EXTRACTED, unconfirmed imports, no files). Once staff confirmed,
  generated or edited it, the change is flagged `upstream_changed` and the report is never written over;
- existing patients are never updated by the ETL.

Patients imported this way have no owner account, so only staff, doctors and admins see their reports.
"""

import hashlib
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError

from app.core.db import Session, mongo_database
from app.integrations.etl.transformer import CleanRecord
from app.models import LabResult, Patient, Report, ReportStatus, ResultSource
from app.services.report.generate import new_public_ref

IMPORTS = "etl_imports"
RUNS = "etl_runs"


class Outcome(StrEnum):
    IMPORTED = "imported"
    UPDATED = "updated"  # already imported, still an untouched draft: refreshed with the newer LIS data
    DUPLICATE = "duplicate"  # already imported, unchanged upstream
    CHANGED_UPSTREAM = (
        "changed_upstream"  # already imported and reviewed by staff; flagged, never overwritten
    )


def stable_id(kind: str, key: str) -> str:
    """Same organization key → same project id (32 hex, like the app's own ids)."""
    return hashlib.sha256(f"{kind}|{key}".encode()).hexdigest()[:32]


def imports() -> Collection[dict[str, Any]]:
    return mongo_database()[IMPORTS]


def runs() -> Collection[dict[str, Any]]:
    return mongo_database()[RUNS]


def ensure_indexes() -> None:
    imports().create_index("status")
    imports().create_index("last_run_id")
    runs().create_index("started_at")


class Loader:
    def __init__(self, source_name: str, run_id: str) -> None:
        self.source_name = source_name
        self.run_id = run_id

    def _seen_again(self, rec: CleanRecord, entry: dict[str, Any] | None) -> Outcome:
        changed = entry is not None and entry.get("source_hash") != rec.source_hash
        update: dict[str, Any] = {"last_run_id": self.run_id, "last_seen_at": datetime.now(UTC)}
        if changed:
            update["upstream_changed"] = True  # flagged for review; the imported report is not touched
        imports().update_one({"_id": rec.source_key}, {"$set": update})
        return Outcome.CHANGED_UPSTREAM if changed else Outcome.DUPLICATE

    def load(self, rec: CleanRecord) -> Outcome:
        report_id = stable_id("report", rec.source_key)
        patient_id = stable_id("patient", rec.source_patient_key)
        entry = imports().find_one({"_id": rec.source_key})
        already = mongo_database()["reports"].find_one({"_id": report_id}, {"_id": 1}) is not None
        if already:
            if entry is None or entry.get("status") != Outcome.IMPORTED:  # e.g. a run stopped mid-way
                self._record(rec, report_id, patient_id)
                entry = imports().find_one({"_id": rec.source_key})
            if (
                entry is not None
                and entry.get("source_hash") != rec.source_hash
                and self._refresh(rec, report_id)
            ):
                self._record(rec, report_id, patient_id, refreshed=True)
                return Outcome.UPDATED
            return self._seen_again(rec, entry)

        with Session() as db:
            if db.get(Patient, patient_id) is None:  # never update an existing patient
                db.add(
                    Patient(
                        id=patient_id,
                        owner_user_id=None,
                        name=rec.patient_name,
                        age=rec.age,
                        gender=rec.gender,
                        diet_preference="veg",
                    )
                )
            db.add(
                Report(
                    id=report_id,
                    public_ref=new_public_ref(db),
                    patient_id=patient_id,
                    status=ReportStatus.EXTRACTED,
                    package_name=rec.package_name,
                )
            )
            self._add_results(db, rec, report_id)
            try:
                db.commit()
            except DuplicateKeyError:  # another run imported it at the same moment
                return self._seen_again(rec, imports().find_one({"_id": rec.source_key}))
        self._record(rec, report_id, patient_id)
        return Outcome.IMPORTED

    @staticmethod
    def _add_results(db: Session, rec: CleanRecord, report_id: str) -> None:
        for i, t in enumerate(rec.tests, start=1):
            db.add(
                LabResult(
                    # the source hash is part of the id: a refreshed import never reuses an old result id
                    id=stable_id("result", f"{rec.source_key}#{rec.source_hash[:12]}#{i}"),
                    report_id=report_id,
                    analyte_code=t.analyte_code,
                    raw_name=t.raw_name,
                    value=t.value,
                    value_text=t.value_text,
                    unit=t.unit,
                    ref_low=t.ref_low,
                    ref_high=t.ref_high,
                    ref_text=t.ref_text,
                    sample_date=rec.sample_date,
                    source=ResultSource.ORG_IMPORT,
                    confirmed=False,  # staff confirm in the normal review step
                    is_current=True,
                    warnings=list(t.warnings),
                    row_order=i,
                )
            )

    def _refresh(self, rec: CleanRecord, report_id: str) -> bool:
        """Replace an imported draft's results with newer LIS data, only while nobody has touched it:
        status EXTRACTED, no uploaded files, every result still an unconfirmed import. Otherwise False."""
        with Session() as db:
            report = db.get(Report, report_id)
            if report is None or report.status != ReportStatus.EXTRACTED or report.rules_snapshot is not None:
                return False
            results = db.find(LabResult, report_id=report_id)
            if any(r.confirmed or r.source != ResultSource.ORG_IMPORT for r in results):
                return False
            for r in results:
                db.delete(r)
            report.package_name = rec.package_name
            self._add_results(db, rec, report_id)
            db.commit()
        return True

    def _record(self, rec: CleanRecord, report_id: str, patient_id: str, *, refreshed: bool = False) -> None:
        now = datetime.now(UTC)
        imports().update_one(
            {"_id": rec.source_key},
            {
                "$set": {
                    "status": Outcome.IMPORTED.value,
                    "report_id": report_id,
                    "patient_id": patient_id,
                    "source_hash": rec.source_hash,
                    "warnings": list(rec.warnings),  # codes only, e.g. missing_patient_name
                    "last_run_id": self.run_id,
                    "last_seen_at": now,
                    **({"refreshed_at": now, "upstream_changed": False} if refreshed else {}),
                },
                "$setOnInsert": {"first_run_id": self.run_id, "imported_at": now}
                | ({} if refreshed else {"upstream_changed": False}),
            },
            upsert=True,
        )
