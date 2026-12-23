"""Organization ETL (src/app/integrations/etl): read-only extract → transform → load, with a MOCK organization database.

The "organization" here is a throwaway local database seeded by a separate client; the real organization
database is never contacted. Local MongoDB has no users, so the privilege check is tested on its own
(`check_privileges`) and skipped for the mock reader only.
"""

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from types import MappingProxyType
from typing import Any

import pytest
from pymongo import MongoClient

from app.core.db import SessionLocal, mongo_database
from app.integrations.etl import loader as loading
from app.integrations.etl.config import EtlConfig, FieldMap
from app.integrations.etl.extractor import Extractor, SourceRecord, freeze
from app.integrations.etl.loader import stable_id
from app.integrations.etl.pipeline import run
from app.integrations.etl.transformer import Invalid, to_date, transform
from app.integrations.org_db import OrgAccessError, OrgReader, OrgSettings, check_privileges
from app.models import LabResult, Patient, Report, ReportStatus, ResultSource
from app.services.report.generate import generate_report

URL = os.environ["MONGODB_URL"]


CBC = "COMPLETE BLOOD COUNT -CBC(HB\\TLC\\PCV\\RBC\\PLATELET)"
LIPID = "LIPID PROFILE"


def _p(code: str, name: str, unit: str, ref: str | None, value: str, **kw: Any) -> dict[str, Any]:
    return {"parameter_code": code, "name": name, "unit": unit, "ref_range": ref, "value": value,
            "flag": None, "machine_readings": [], "remarks": "", **kw}  # fmt: skip


def _lis(order: int, service: str, **over: Any) -> dict[str, Any]:
    """One LIS_RESULT document (one service of one order), shaped like the organization's."""
    if service == CBC:
        params = [
            _p("LP20", "Haemoglobin (Hb)", "gm/dl", "12.0 - 17.0", "9.1", flag="L"),
            _p("LP23", "Total WBC Count", "/cu.mm", "4000 - 11000", "5000"),
            _p("LP21", "Creatinine, Serum", "mg/dl", "0.60 - 1.10", "", remarks="retest advised"),
            _p("LP22", "Ferritin, Serum", "ng/ml", "ssss", ""),
        ]
        day = order
    else:
        params = [
            _p("LP24", "Cholesterol, Total", "mg/dl", "< 200", "250", flag="H"),
            _p("LP25", "HDL Cholesterol", "mg/dl", "> 40", ""),
            _p("LP26", "Triglycerides", "mg/dl", "<= 150", "180"),
            _p("LP27", "C-Reactive Protein (CRP)", "mg/L", "The special reference range is empty.", ""),
            _p("LP29", "ESR (Westergren)", "mm/1st hr", None, ""),
        ]
        day = order + 10
    d: dict[str, Any] = {
        "result_id": str(uuid.uuid4()),
        "tenant_id": "T1",
        "facility_id": "F1",
        "order_id": f"ORD-{order:04d}",
        "order_detail_id": f"ORD-{order:04d}-{1 if service == CBC else 2}",
        "registration_id": f"ASNR{order % 3:010d}",
        "registration_no": f"ASNR{order % 3:010d}",
        "lab_no": f"LAB-2026-{order:06d}",
        "service_name": service,
        "status_code": "RE",
        "parameters": params,
        "entered_by_name": "Staff Name",
        "entered_on": datetime(2026, 3, min(day, 28), 11, 22, tzinfo=UTC),
        "updated_on": datetime(2026, 3, min(day, 28), 11, 22, tzinfo=UTC),
    }
    d.update(over)
    return d


def _orders(n: int = 5) -> list[dict[str, Any]]:
    """Every order has two documents (CBC, lipid); all CBCs first, so an order spans batches."""
    return [_lis(i, CBC) for i in range(1, n + 1)] + [_lis(i, LIPID) for i in range(1, n + 1)]


def _snapshot(db: Any) -> dict[str, Any]:
    return {
        name: (list(db[name].find().sort("_id", 1)), sorted(i["name"] for i in db[name].list_indexes()))
        for name in sorted(db.list_collection_names())
    }


class MockOrg:
    """A local database standing in for the organization's; seeded by its own client."""

    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self.name = f"slr_mockorg_{uuid.uuid4().hex[:8]}"
        self.admin = MongoClient(URL)
        self.db = self.admin[self.name]
        if docs:
            self.db["LIS_RESULT"].insert_many(docs)
        self.db["LIS_RESULT"].create_index("order_id")

    def extractor(self, batch_size: int = 2, cfg: EtlConfig | None = None) -> Extractor:
        settings = OrgSettings(
            url=URL, database=self.name, collection="LIS_RESULT", batch_size=batch_size,
            match=cfg.match() if cfg else (),
        )  # fmt: skip
        reader = OrgReader(settings)
        reader.verify_read_only = lambda: []  # type: ignore[method-assign]  # local server has no users
        return Extractor(settings, reader=reader, group_by="order_id")

    def drop(self) -> None:
        self.admin.drop_database(self.name)
        self.admin.close()


@pytest.fixture
def org() -> Iterator[MockOrg]:
    m = MockOrg(_orders() + [_lis(99, CBC, tenant_id="T2")])  # one document of another tenant
    yield m
    m.drop()


@pytest.fixture
def cfg() -> EtlConfig:
    return EtlConfig(
        _env_file=None, mongodb_url=None, mongodb_db=None, source_name=f"t{uuid.uuid4().hex[:6]}"
    )


# ---------- read-only checks ----------


def _status(actions: list[str], roles: list[str], users: bool = True) -> dict[str, Any]:
    return {
        "authInfo": {
            "authenticatedUsers": [{"user": "etl", "db": "org"}] if users else [],
            "authenticatedUserRoles": [{"role": r, "db": "org"} for r in roles],
            "authenticatedUserPrivileges": [
                {"resource": {"db": "org", "collection": ""}, "actions": actions}
            ],
        }
    }


def test_read_only_user_is_accepted() -> None:
    check_privileges(_status(["find", "listCollections", "listIndexes", "collStats", "dbStats"], ["read"]))


@pytest.mark.parametrize(
    ("actions", "roles", "users"),
    [
        (["find", "insert", "update", "remove"], ["readWrite"], True),
        (["find", "dropDatabase", "createIndex"], ["dbOwner"], True),
        (["anyAction"], ["root"], True),
        (["find"], [], False),  # not signed in
        ([], ["read"], True),  # no privileges at all
    ],
)
def test_anything_but_a_read_only_user_is_refused(actions: list[str], roles: list[str], users: bool) -> None:
    with pytest.raises(OrgAccessError):
        check_privileges(_status(actions, roles, users))


def test_refusal_messages_never_contain_the_url() -> None:
    secret = "mongodb://etl:S3cretPassw0rd@nowhere.invalid:1/?serverSelectionTimeoutMS=200"
    reader = OrgReader(OrgSettings(url=secret, database="x", collection="y", timeout_ms=200))
    with pytest.raises(OrgAccessError) as e:
        reader.verify_read_only()
    reader.close()
    assert "S3cretPassw0rd" not in str(e.value) and "nowhere.invalid" not in str(e.value)


def test_reader_has_no_write_methods() -> None:
    public = {n for n in dir(OrgReader) if not n.startswith("_")}
    assert public == {
        "close",
        "collection_names",
        "count",
        "database_names",
        "find_in",
        "find_page",
        "iter_batches",
        "verify_read_only",
    }


def test_unconfigured_run_is_refused_without_connecting(cfg: EtlConfig) -> None:
    s = run(cfg, load=True)
    assert s.status == "refused" and s.read == 0


# ---------- extract ----------


def test_extract_groups_an_orders_documents_across_batches(org: MockOrg, cfg: EtlConfig) -> None:
    with org.extractor(batch_size=2) as ex:
        recs = list(ex.records())
    assert [r.key for r in recs] == [f"ORD-{n:04d}" for n in (1, 2, 3, 4, 5, 99)]
    assert [len(r.docs) for r in recs] == [2, 2, 2, 2, 2, 1]  # each order once, with both its documents
    assert {d["service_name"] for d in recs[0].docs} == {CBC, LIPID}
    with org.extractor(batch_size=2) as ex:
        assert len(list(ex.records(limit=3))) == 3


def test_tenant_and_facility_filters(org: MockOrg) -> None:
    cfg = EtlConfig(_env_file=None, tenant_id="T1", facility_id="F1", status_codes=["RE"])
    assert cfg.match() == (("tenant_id", "T1"), ("facility_id", "F1"), ("status_code", ("RE",)))
    with org.extractor(batch_size=3, cfg=cfg) as ex:
        keys = [r.key for r in ex.records()]
        assert ex.count() == 10
    assert "ORD-0099" not in keys and len(keys) == 5  # the other tenant is never read


def test_source_records_cannot_be_changed() -> None:
    raw = _lis(1, CBC)
    frozen = freeze(raw)
    assert isinstance(frozen, MappingProxyType)
    with pytest.raises(TypeError):
        frozen["order_id"] = "x"  # type: ignore[index]
    with pytest.raises(TypeError):
        frozen["parameters"][0]["value"] = "x"  # type: ignore[index]
    with pytest.raises(AttributeError):
        frozen["parameters"].append({})  # tuple
    raw["parameters"][0]["value"] = "changed"  # a deep copy: later changes to the source do not leak in
    assert frozen["parameters"][0]["value"] == "9.1"


# ---------- transform ----------


def _rec(*docs: dict[str, Any]) -> SourceRecord:
    return SourceRecord(docs=tuple(freeze(d) for d in docs), batch=1, key=str(docs[0].get("order_id")))


def test_transform_an_lis_order() -> None:
    clean = transform(_rec(_lis(1, CBC), _lis(1, LIPID)), FieldMap(), "org")
    assert clean.source_key == "org:ORD-0001" and clean.source_patient_key == "org:ASNR0000000001"
    assert clean.patient_name == "Patient ASNR0000000001" and "missing_patient_name" in clean.warnings
    assert clean.gender == "unknown" and clean.age is None
    assert clean.sample_date == date(2026, 3, 11)  # the newest of the order's documents
    assert clean.package_name is not None and clean.package_name.endswith("; LIPID PROFILE")
    by_code = {t.analyte_code: t for t in clean.tests}
    assert set(by_code) == {"HB", "WBC", "TC", "TG"}  # empty values (retest advised, blank) are skipped
    assert by_code["HB"].value == 9.1 and (by_code["HB"].ref_low, by_code["HB"].ref_high) == (12, 17)
    assert (by_code["TC"].ref_low, by_code["TC"].ref_high, by_code["TC"].value) == (None, 200, 250)
    assert (by_code["TG"].ref_low, by_code["TG"].ref_high) == (None, 150)


def test_junk_reference_range_falls_back_to_the_catalog() -> None:
    doc = _lis(1, CBC, parameters=[_p("LP22", "Ferritin, Serum", "ng/ml", "ssss", "50")])
    t = transform(_rec(doc), FieldMap(), "org").tests[0]
    assert t.analyte_code == "FERRITIN" and (t.ref_low, t.ref_high, t.ref_text) == (None, None, None)


def test_prolactin_and_crp_are_recognised() -> None:
    """Regression: an LIS order's Prolactin value was imported with no catalog code, so the report dropped it."""
    doc = _lis(1, CBC, parameters=[
        _p("LP28", "Prolactin", "ng/ml", "4.0 - 15.2 ng/mL", "87", flag="H"),
        _p("LP27", "C-Reactive Protein (CRP)", "mg/L", None, "12"),
    ])  # fmt: skip
    by_code = {t.analyte_code: t for t in transform(_rec(doc), FieldMap(), "org").tests}
    assert set(by_code) == {"PRL", "CRP"}
    assert by_code["PRL"].value == 87 and (by_code["PRL"].ref_low, by_code["PRL"].ref_high) == (4.0, 15.2)
    # No printed range: the catalog's range applies.
    assert by_code["CRP"].value == 12 and by_code["CRP"].ref_high is None


def test_transform_other_field_maps() -> None:
    fields = FieldMap(
        group_by="", report_id="report_id", patient_id="patient.id", patient_name="person.fullName",
        patient_dob="person.born", patient_gender="patient.gender", tests="tests",
    )  # fmt: skip
    doc = {
        "report_id": "R-1",
        "patient": {"id": "P-9", "gender": "male"},
        "person": {"fullName": "X Y", "born": "1980-06-15"},
        "entered_on": "2026-03-01",
        "tests": [
            {"name": "Vitamin D", "value": "<5", "unit": "ng/mL"},
            {"name": "HIV", "value": "Negative"},
        ],
    }
    clean = transform(_rec(doc), fields, "org")
    assert clean.patient_name == "X Y" and clean.gender == "male" and clean.age == 45 and not clean.warnings
    vit = next(t for t in clean.tests if t.raw_name == "Vitamin D")
    assert vit.value == 5 and "censored_value" in vit.warnings
    assert all(t.raw_name != "HIV" for t in clean.tests)  # unrecognised, no number: dropped, as for uploads


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"order_id": None}, "missing_report_id"),
        ({"registration_no": None}, "missing_patient_id"),
        ({"registration_no": "R1; drop"}, "invalid_identifier"),
        ({"age": 400}, "invalid_age"),
        ({"entered_on": "2999-01-01"}, "invalid_date"),
        ({"entered_on": "not a date"}, "invalid_date"),
        ({"parameters": []}, "no_results"),
        ({"parameters": [_p("LP21", "Creatinine, Serum", "mg/dl", "0.6 - 1.1", "")]}, "no_results"),
        ({"parameters": "Hb 9"}, "no_results"),
    ],
)
def test_transform_rejects_bad_records(change: dict[str, Any], code: str) -> None:
    with pytest.raises(Invalid) as e:
        transform(_rec(_lis(1, CBC, **change)), FieldMap(), "org")
    assert e.value.code == code and str(e.value) == code  # codes only, never values


def test_one_order_with_two_patients_is_rejected() -> None:
    with pytest.raises(Invalid) as e:
        transform(_rec(_lis(1, CBC), _lis(1, LIPID, registration_no="ASNR9")), FieldMap(), "org")
    assert e.value.code == "conflicting_patient_id"


def test_dates() -> None:
    assert to_date("15/06/2025") == date(2025, 6, 15) == to_date(datetime(2025, 6, 15, tzinfo=UTC))
    assert to_date("2025-06-15T10:00:00Z") == date(2025, 6, 15) and to_date(None) is None


# ---------- load + pipeline ----------


def _project_counts(source: str) -> dict[str, int]:
    db = mongo_database()
    reports = [d["report_id"] for d in loading.imports().find({"_id": {"$regex": f"^{source}:"}})]
    return {
        "imports": len(reports),
        "reports": db["reports"].count_documents({"_id": {"$in": reports}}),
        "results": db["lab_results"].count_documents({"report_id": {"$in": reports}}),
    }


def test_dry_run_imports_nothing(org: MockOrg, cfg: EtlConfig) -> None:
    before = mongo_database()["reports"].count_documents({})
    s = run(cfg, extractor=org.extractor())
    assert s.status == "ok" and s.dry_run and s.read == s.transformed == 6 and s.imported == 0
    assert mongo_database()["reports"].count_documents({}) == before
    assert _project_counts(cfg.source_name)["imports"] == 0
    assert loading.runs().find_one({"_id": s.run_id}) is not None  # only the run summary is written


def test_load_imports_and_rerun_never_duplicates_or_overwrites(org: MockOrg, cfg: EtlConfig) -> None:
    first = run(cfg, load=True, extractor=org.extractor())
    assert first.status == "ok" and first.imported == 6 and first.failed == 0
    # 5 orders x 4 results + the other tenant's CBC (2 results)
    assert _project_counts(cfg.source_name) == {"imports": 6, "reports": 6, "results": 22}

    rid = stable_id("report", f"{cfg.source_name}:ORD-0001")
    with SessionLocal() as db:
        rep = db.get(Report, rid)
        assert rep is not None and rep.status == ReportStatus.EXTRACTED
        results = db.find(LabResult, report_id=rid)
        assert {r.source for r in results} == {ResultSource.ORG_IMPORT} and len(results) == 4
        assert not any(r.confirmed for r in results)
        patient = db.get(Patient, rep.patient_id)
        assert patient is not None and patient.owner_user_id is None
        assert patient.name == "Patient ASNR0000000001" and patient.gender == "unknown"
    entry = loading.imports().find_one({"_id": f"{cfg.source_name}:ORD-0001"})
    assert entry is not None and entry["warnings"] == ["missing_patient_name"]
    # orders from 3 registrations (ASNR…0, …1, …2): patients are reused, not duplicated
    patients = {d["patient_id"] for d in loading.imports().find({"_id": {"$regex": f"^{cfg.source_name}:"}})}
    assert len(patients) == 3

    second = run(cfg, load=True, extractor=org.extractor())
    assert second.imported == 0 and second.duplicates == 6
    assert _project_counts(cfg.source_name) == {"imports": 6, "reports": 6, "results": 22}

    # the LIS corrects a value while the import is still an untouched draft: the draft is refreshed
    org.db["LIS_RESULT"].update_one(
        {"order_id": "ORD-0001", "service_name": LIPID}, {"$set": {"parameters.0.value": "260"}}
    )
    third = run(cfg, load=True, extractor=org.extractor())
    assert third.updated == 1 and third.duplicates == 5 and third.imported == 0
    with SessionLocal() as db:
        tc = db.first(LabResult, report_id=rid, analyte_code="TC")
        assert tc is not None and tc.value == 260 and len(db.find(LabResult, report_id=rid)) == 4
        for r in db.find(LabResult, report_id=rid):
            r.confirmed = True  # staff review it
        db.commit()
    # changed again after staff review: flagged, never written over
    org.db["LIS_RESULT"].update_one(
        {"order_id": "ORD-0001", "service_name": LIPID}, {"$set": {"parameters.0.value": "999"}}
    )
    fourth = run(cfg, load=True, extractor=org.extractor())
    assert fourth.changed_upstream == 1 and fourth.updated == 0
    assert loading.imports().find_one({"_id": f"{cfg.source_name}:ORD-0001"})["upstream_changed"] is True
    with SessionLocal() as db:
        tc = db.first(LabResult, report_id=rid, analyte_code="TC")
        assert tc is not None and tc.value == 260


def test_bad_records_are_counted_and_the_run_goes_on(cfg: EtlConfig) -> None:
    empty = [_p("LP21", "Creatinine, Serum", "mg/dl", "0.6 - 1.1", "")]
    docs = [_lis(1, CBC), _lis(2, CBC, registration_no=None), _lis(3, CBC, parameters=empty), _lis(4, CBC)]
    m = MockOrg(docs)
    try:
        s = run(cfg, load=True, extractor=m.extractor())
    finally:
        m.drop()
    assert s.status == "partial" and s.imported == 2 and s.failed == 2
    assert s.failed_by_code == {"missing_patient_id": 1, "no_results": 1}
    assert sorted(s.failed_source_ids) == ["ORD-0002", "ORD-0003"]
    saved = str(loading.runs().find_one({"_id": s.run_id}))
    assert "ASNR" not in saved and "Staff Name" not in saved and "9.1" not in saved  # no data in the summary


def test_one_run_at_a_time(org: MockOrg, cfg: EtlConfig) -> None:
    loading.ensure_indexes()
    loading.runs().insert_one(
        {"_id": f"lock:{cfg.source_name}", "run_id": "other", "locked_at": datetime.now(UTC)}
    )
    try:
        s = run(cfg, load=True, extractor=org.extractor())
        assert s.status == "busy" and s.read == 0
    finally:
        loading.runs().delete_one({"_id": f"lock:{cfg.source_name}"})


def test_organization_database_receives_zero_writes(org: MockOrg, cfg: EtlConfig) -> None:
    before = _snapshot(org.db)
    ex = org.extractor()
    s = run(cfg, load=True, extractor=ex)
    run(cfg, load=True, extractor=org.extractor())  # and again (the duplicate path)
    assert s.imported == 6
    assert s.org_write_commands == 0 and ex.audit.non_read == []
    assert set(s.org_commands) <= {"find", "getMore", "endSessions", "hello", "isMaster", "ismaster", "ping"}
    assert _snapshot(org.db) == before  # documents, indexes and collections unchanged


def test_imported_report_generates_like_any_other(org: MockOrg, cfg: EtlConfig) -> None:
    run(cfg, load=True, extractor=org.extractor())
    rid = stable_id("report", f"{cfg.source_name}:ORD-0002")

    class NoAI:
        def complete(self, messages: list[dict[str, str]]) -> str:
            raise RuntimeError("offline")  # → the static fallback consultation

    with SessionLocal() as db:
        rep = db.get(Report, rid)
        assert rep is not None
        for r in db.find(LabResult, report_id=rid):
            r.confirmed = True  # the staff review step
        db.commit()
        generate_report(db, rep, client=NoAI())  # type: ignore[arg-type]
        db.commit()
        assert rep.status in (ReportStatus.GENERATED, ReportStatus.AWAITING_DOCTOR_REVIEW)


def test_staff_review_and_generate_an_imported_report_through_the_api(org: MockOrg, cfg: EtlConfig) -> None:
    from app.models import Role
    from tests.unit.test_api_flow import _client, _user

    run(cfg, load=True, extractor=org.extractor())
    rid = stable_id("report", f"{cfg.source_name}:ORD-0003")
    _user("orgstaff@test.local", Role.STAFF)
    _user("orgpatient@test.local", Role.PATIENT)
    patient, _ = _client("orgpatient@test.local")
    assert patient.get(f"/api/v1/reports/{rid}").status_code in (
        403,
        404,
    )  # no owner account: not a patient's

    c, tok = _client("orgstaff@test.local")
    got = c.get(f"/api/v1/reports/{rid}")
    assert got.status_code == 200, got.text
    rows = got.json()["data"]["rows"]
    assert rows and {r["source"] for r in rows} == {"org_import"}
    editable = {"id", "analyteCode", "rawName", "value", "valueText", "unit", "refLow",
                "refHigh", "sampleDate", "isCurrent", "source"}  # fmt: skip
    body = {"rows": [{k: v for k, v in r.items() if k in editable} for r in rows]}
    h = {"X-CSRF-Token": tok}
    assert c.put(f"/api/v1/reports/{rid}/results", json=body, headers=h).status_code == 200
    g = c.post(f"/api/v1/reports/{rid}/generate", headers=h)
    assert g.status_code == 200, g.text
    page = c.get(f"/report/{rid}")
    assert page.status_code == 200 and "Patient ASNR0000000000" in page.text


def test_tests_never_see_the_real_organization_connection() -> None:
    from app.integrations.etl.config import get_etl_config

    get_etl_config.cache_clear()
    assert not get_etl_config().has_url()  # .env.local's MONGODB_URL_ETL is masked by ORG_MONGODB_URL=""


@pytest.mark.parametrize("name", ["172.31.9.6:27017", "mongodb://h/db", "a.b", "a b", ""])
def test_a_host_is_not_accepted_as_the_database_name(name: str) -> None:
    c = EtlConfig(_env_file=None, mongodb_url="mongodb://u:p@h:27017/", mongodb_db=name)
    assert not c.configured() and "p@h" not in (c.problem() or "")


# ---------- LIS data page (/lis): read-only browse + search by registration id ----------


@pytest.fixture
def lis(org: MockOrg, monkeypatch: pytest.MonkeyPatch) -> Iterator[EtlConfig]:
    from app.integrations import lis_browser

    cfg = EtlConfig(_env_file=None, mongodb_url=URL, mongodb_db=org.name, tenant_id="T1")
    monkeypatch.setattr(lis_browser, "get_etl_config", lambda: cfg)
    lis_browser.reset()
    yield cfg
    lis_browser.reset()


def test_lis_browser_refuses_a_user_that_is_not_read_only(lis: EtlConfig) -> None:
    from app.integrations import lis_browser

    page = (
        lis_browser.browse()
    )  # the local test server has no signed-in user: refused, like an admin would be
    assert page.rows == [] and page.error and "not signed in" in page.error


def test_lis_browser_lists_and_searches(
    org: MockOrg, lis: EtlConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.integrations import lis_browser

    monkeypatch.setattr(OrgReader, "verify_read_only", lambda self: [])  # local server has no users
    before = _snapshot(org.db)
    page = lis_browser.browse()
    assert page.error is None and len(page.rows) == 10 and not page.has_next  # tenant T2 filtered out
    assert page.rows[0].order_id == "ORD-0005" and page.rows[0].service_name == LIPID  # newest first
    assert page.rows[0].entered_by_name == "Staff Name" and len(page.rows[0].params) == 5
    hits = lis_browser.browse("asnr0000000001")  # case-insensitive prefix (upper-cased too)
    assert {r.registration_no for r in hits.rows} == {"ASNR0000000001"} and len(hits.rows) == 4
    assert lis_browser.browse("ASNR00000000").rows  # prefix
    assert lis_browser.browse("NOPE").rows == []
    bad = lis_browser.browse('{"$gt": ""}')
    assert bad.error and bad.rows == []  # only plain ids; never a query operator
    monkeypatch.setattr(lis_browser, "PAGE_SIZE", 3)
    p1, p4 = lis_browser.browse(page=1), lis_browser.browse(page=4)
    assert len(p1.rows) == 3 and p1.has_next and len(p4.rows) == 1 and not p4.has_next
    assert lis_browser._reader is not None and lis_browser._reader.audit.write_commands == 0
    assert _snapshot(org.db) == before


def test_lis_page_staff_only(org: MockOrg, lis: EtlConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.models import Role
    from tests.unit.test_api_flow import _client, _user

    monkeypatch.setattr(OrgReader, "verify_read_only", lambda self: [])
    _user("lisstaff@test.local", Role.STAFF)
    _user("lispatient@test.local", Role.PATIENT)
    patient, _ = _client("lispatient@test.local")
    assert patient.get("/lis").status_code == 403
    c, _ = _client("lisstaff@test.local")
    r = c.get("/lis", params={"q": "ASNR0000000002"})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert "ORD-0002" in r.text and "ORD-0005" in r.text and "ORD-0001" not in r.text
    assert 'href="/lis"' in c.get("/reports").text  # the nav link


def test_admin_user_only_with_the_explicit_opt_in() -> None:
    admin = _status(["find", "insert", "dropDatabase"], ["readWriteAnyDatabase", "dbAdminAnyDatabase"])
    with pytest.raises(OrgAccessError):
        check_privileges(admin)  # default: refused
    assert check_privileges(admin, allow_privileged=True) == ["dbAdminAnyDatabase", "readWriteAnyDatabase"]
    with pytest.raises(OrgAccessError):  # never anonymous, even with the opt-in
        check_privileges(_status(["find"], [], users=False), allow_privileged=True)
    cfg = EtlConfig(_env_file=None, mongodb_url="mongodb://u:p@h/", mongodb_db="d")
    assert cfg.org_settings().allow_privileged is False
    cfg = EtlConfig(
        _env_file=None, mongodb_url="mongodb://u:p@h/", mongodb_db="d", allow_privileged_read=True
    )
    assert cfg.org_settings().allow_privileged is True


# ---------- new LIS data later: incremental sync, automatic in the app ----------


def test_incremental_sync_reads_only_new_and_changed_documents(org: MockOrg, cfg: EtlConfig) -> None:
    first = run(cfg, load=True, extractor=org.extractor(), incremental=True)  # no state yet: everything
    assert first.imported == 6 and not first.incremental
    quiet = run(cfg, load=True, extractor=org.extractor(), incremental=True)
    # nothing new: only the order at the last-change boundary is re-read (>=, so nothing is ever missed)
    assert quiet.incremental and quiet.read == 1 and quiet.imported == quiet.updated == 0

    org.db["LIS_RESULT"].insert_many([_lis(6, CBC), _lis(6, LIPID)])  # a new order arrives
    later = datetime(2026, 4, 1, tzinfo=UTC)
    org.db["LIS_RESULT"].update_one(  # a value of an old order is corrected
        {"order_id": "ORD-0002", "service_name": CBC},
        {"$set": {"parameters.0.value": "11.2", "updated_on": later}},
    )
    s = run(cfg, load=True, extractor=org.extractor(), incremental=True)
    # only the new order, the corrected order and the boundary order are read (not the other 4)
    assert s.incremental and s.read == 3 and s.imported == 1 and s.updated == 1 and s.duplicates == 1
    with SessionLocal() as db:
        hb = db.first(
            LabResult, report_id=stable_id("report", f"{cfg.source_name}:ORD-0002"), analyte_code="HB"
        )
        assert hb is not None and hb.value == 11.2
    assert _project_counts(cfg.source_name)["reports"] == 7

    limited = run(cfg, load=True, extractor=org.extractor(), limit=1)  # a limited run keeps the saved state
    assert limited.read == 1
    assert run(cfg, load=True, extractor=org.extractor(), incremental=True).read == 1  # boundary only


def test_automatic_sync_starts_only_when_configured(org: MockOrg, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.integrations.etl import scheduler

    assert scheduler.start(EtlConfig(_env_file=None, sync_minutes=5)) is False  # no source configured
    cfg = EtlConfig(
        _env_file=None, mongodb_url=URL, mongodb_db=org.name, source_name=f"s{uuid.uuid4().hex[:6]}"
    )
    assert scheduler.start(cfg) is False  # ORG_SYNC_MINUTES=0: off
    monkeypatch.setattr(OrgReader, "verify_read_only", lambda self: [])
    before = _snapshot(org.db)
    assert scheduler.sync_once(cfg).startswith("ok:")  # what each tick runs
    assert _project_counts(cfg.source_name)["reports"] == 6
    again = scheduler.sync_once(cfg)
    assert again.startswith("ok:") and "imported=0 updated=0" in again
    assert _snapshot(org.db) == before


def test_generate_smart_report_from_the_lis_page(
    org: MockOrg, lis: EtlConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.models import Role
    from tests.unit.test_api_flow import _client, _user

    monkeypatch.setattr(OrgReader, "verify_read_only", lambda self: [])
    _user("lisgen@test.local", Role.STAFF)
    _user("lisdoc@test.local", Role.DOCTOR, registration_no="REG-9")
    c, tok = _client("lisgen@test.local")
    h = {"X-CSRF-Token": tok}
    page = c.get("/lis").text
    assert "Generate Smart Report" in page and "Sync now" in page

    r = c.post("/lis/orders/ORD-0002/generate", headers=h, follow_redirects=False)
    rid = stable_id("report", f"{lis.source_name}:ORD-0002")
    assert r.status_code == 303 and r.headers["location"] == f"/report/{rid}"
    report = c.get(f"/report/{rid}")
    assert report.status_code == 200 and "Patient ASNR0000000002" in report.text
    assert f'href="/report/{rid}"' in c.get("/lis").text  # now "Open Smart Report"
    again = c.post("/lis/orders/ORD-0002/generate", headers=h, follow_redirects=False)
    assert again.headers["location"] == f"/report/{rid}"  # opened, not generated twice

    org.db["LIS_RESULT"].insert_one(
        _lis(7, CBC, parameters=[_p("LP21", "Creatinine", "mg/dl", "0.6 - 1.1", "")])
    )
    bad = c.post("/lis/orders/ORD-0007/generate", headers=h, follow_redirects=False)
    assert bad.status_code == 303 and bad.headers["location"] == "/lis"
    assert "no test values entered yet" in c.get("/lis").text  # shown once
    assert c.post("/lis/orders/ORD-0002/generate", follow_redirects=False).status_code == 403  # CSRF

    d, dtok = _client("lisdoc@test.local")
    assert d.post("/lis/orders/ORD-0003/generate", headers={"X-CSRF-Token": dtok}).status_code == 403
    assert "Generate Smart Report" not in d.get("/lis").text


def test_sync_now_button(org: MockOrg, lis: EtlConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.integrations.etl import scheduler
    from app.models import Role
    from tests.unit.test_api_flow import _client, _user

    monkeypatch.setattr(OrgReader, "verify_read_only", lambda self: [])
    monkeypatch.setattr(scheduler, "get_etl_config", lambda: lis)
    _user("lissync@test.local", Role.STAFF)
    c, tok = _client("lissync@test.local")
    r = c.post("/lis/sync", headers={"X-CSRF-Token": tok}, follow_redirects=False)
    assert r.status_code == 303
    page = c.get("/lis").text
    assert "ok: read=5" in page and "Last import:" in page  # tenant T1 only: 5 orders
