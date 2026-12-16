"""End-to-end API flow with FastAPI TestClient (no browser): roles, CSRF, wizard, report, doctor."""

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import Consultation, Report, Role, User
from app.security import hash_password
from app.services.report.generate import render_context
from app.services.report.sections import SECTIONS

REPORTS = Path(__file__).parents[1] / "fixtures" / "reports"
PW = "test-password-123"

DETAILS: dict[str, Any] = {
    "name": "Sample Patient A",
    "age": 70,
    "gender": "female",
    "heightCm": 152,
    "weightKg": 62.6,
    "waistCm": 92,
    "phone": "9000000000",
    "email": "sample@example.com",
    "dietPreference": "veg",
    "region": "North Indian",
    "allergies": [],
    "isPregnant": False,
    "consent": True,
    "language": "en",
    "packageName": "Full Body Checkup",
    "problems": ["thyroid", "high_cholesterol"],
    "problemsOther": "",
    "currentMedicines": "SECRET-MED-LIST thyroid tablet",
    "activity": "light",
}


def _user(email: str, role: Role, **kw: Any) -> None:
    with SessionLocal() as db:
        if db.first(User, email=email) is None:
            db.add(
                User(
                    email=email,
                    name=email.split("@")[0],
                    role=role,
                    password_hash=hash_password(PW),
                    **kw,
                )
            )
            db.commit()


def _client(email: str) -> tuple[TestClient, str]:
    c = TestClient(app)
    page = c.get("/login").text
    tok = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)  # type: ignore[union-attr]
    r = c.post("/login", data={"email": email, "password": PW, "csrf_token": tok}, follow_redirects=False)
    assert r.status_code == 303, r.text
    page = c.get("/reports").text
    tok = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)  # type: ignore[union-attr]
    return c, tok


@pytest.fixture(scope="module")
def users() -> None:
    _user("p1@test.local", Role.PATIENT)
    _user("p2@test.local", Role.PATIENT)
    _user("staff@test.local", Role.STAFF)
    _user("doc@test.local", Role.DOCTOR, registration_no="REG-1")


@pytest.fixture(scope="module")
def generated(users: None) -> dict[str, Any]:
    c, tok = _client("p1@test.local")
    h = {"X-CSRF-Token": tok}
    rid = c.post("/api/v1/reports", json=DETAILS, headers=h).json()["data"]["id"]
    with (REPORTS / "sample-lab.pdf").open("rb") as f:
        r = c.post(
            f"/api/v1/reports/{rid}/upload",
            files={"file": ("lab.pdf", f, "application/pdf")},
            data={"isCurrent": "true"},
            headers=h,
        )
    assert r.status_code == 201, r.text
    with (REPORTS / "sample-lab-previous.pdf").open("rb") as f:
        r = c.post(
            f"/api/v1/reports/{rid}/upload",
            files={"file": ("prev.pdf", f, "application/pdf")},
            data={"isCurrent": "false", "sampleDate": "2026-05-18"},
            headers=h,
        )
    assert r.status_code == 201, r.text
    rows = r.json()["data"]["rows"]  # the rows of both files so far
    assert len([r for r in rows if r["isCurrent"]]) >= 17
    assert len([r for r in rows if not r["isCurrent"]]) == 5
    editable = {
        "id",
        "analyteCode",
        "rawName",
        "value",
        "valueText",
        "unit",
        "refLow",
        "refHigh",
        "sampleDate",
        "isCurrent",
        "source",
    }  # what wizard.js sends back
    rows = [{k: v for k, v in r.items() if k in editable} for r in rows]
    saved = c.put(f"/api/v1/reports/{rid}/results", json={"rows": rows}, headers=h)
    assert saved.status_code == 200, saved.text
    g = c.post(f"/api/v1/reports/{rid}/generate", headers=h)
    assert g.status_code == 200, g.text
    return {"client": c, "tok": tok, "id": rid}


def test_csrf_required(users: None) -> None:
    c, _ = _client("p1@test.local")
    assert c.post("/api/v1/reports", json=DETAILS).status_code == 403


def test_consent_required(users: None) -> None:
    c, tok = _client("p1@test.local")
    r = c.post("/api/v1/reports", json={**DETAILS, "consent": False}, headers={"X-CSRF-Token": tok})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_upload_rejects_non_report_files(generated: dict[str, Any]) -> None:
    c, h = generated["client"], {"X-CSRF-Token": generated["tok"]}
    r = c.post(
        f"/api/v1/reports/{generated['id']}/upload",
        files={"file": ("x.pdf", b"MZ-not-a-pdf", "application/pdf")},
        headers=h,
    )
    assert r.status_code == 400


def test_report_has_18_sections_in_order(generated: dict[str, Any]) -> None:
    html = generated["client"].get(f"/report/{generated['id']}").text
    found = re.findall(r'data-section="([a-z_]+)"', html)
    assert found == [s.key for s in SECTIONS]


def test_flags_from_uploaded_pdf_match_fixture(generated: dict[str, Any]) -> None:
    with SessionLocal() as db:
        rep = db.get(Report, generated["id"])
        assert rep is not None and rep.rules_snapshot is not None
        oor = set(rep.rules_snapshot["out_of_range"])
        assert rep.status.value == "AWAITING_DOCTOR_REVIEW"
    # The lab's own printed ranges are used here (report range preferred), so Vitamin D uses 75–250 nmol/L.
    assert {"TC", "TG", "LDL", "VLDL", "NONHDL", "AST_ALT", "TSH", "FT4", "VITD", "MCHC"} <= oor
    assert not {"HDL", "HBA1C", "CREAT", "B12"} & oor


def test_patient_report_hides_doctor_only_data(generated: dict[str, Any]) -> None:
    with SessionLocal() as db:
        (cons,) = db.find(Consultation, report_id=generated["id"], is_active=True)
        out = dict(cons.output)
        out["doctorOnlyConsiderations"] = [{"point": "SECRET-DOCTOR-NOTE", "linkedTo": ["TSH"]}]
        cons.output = out
        db.commit()
    html = generated["client"].get(f"/report/{generated['id']}").text
    assert "SECRET-DOCTOR-NOTE" not in html
    assert "SECRET-MED-LIST" not in html
    assert "Your doctor will add medicine advice here" not in html  # prescription section removed
    assert "Downloaded" in html and "Consultation" in html  # cover lines (Downloaded: no until a PDF is made)
    assert "gsk_" not in html


def test_same_input_same_report(generated: dict[str, Any]) -> None:
    c, h = generated["client"], {"X-CSRF-Token": generated["tok"]}
    with SessionLocal() as db:
        before = db.get(Report, generated["id"]).rules_snapshot  # type: ignore[union-attr]
        n_cons = len(db.find(Consultation, report_id=generated["id"]))
    assert c.post(f"/api/v1/reports/{generated['id']}/generate", headers=h).status_code == 200
    with SessionLocal() as db:
        assert db.get(Report, generated["id"]).rules_snapshot == before  # type: ignore[union-attr]
        n_after = len(db.find(Consultation, report_id=generated["id"]))
    assert n_after == n_cons  # cached advice reused, no new AI call


def test_other_patient_cannot_see_report(generated: dict[str, Any]) -> None:
    c, _ = _client("p2@test.local")
    assert c.get(f"/report/{generated['id']}", headers={"accept": "application/json"}).status_code == 404
    assert c.get(f"/api/v1/reports/{generated['id']}").status_code == 404


def test_body_map_style_switch(generated: dict[str, Any]) -> None:
    c, rid = generated["client"], generated["id"]
    page = c.get(f"/report/{rid}").text
    assert 'id="bm-styles"' in page and page.count("data-bm-style=") == 3
    assert f'data-report-id="{rid}"' in page
    holo = c.get(f"/report/{rid}/body-map?style=hologram")
    assert holo.status_code == 200 and holo.headers["cache-control"] == "private, no-store"
    assert holo.text in page  # the switch's "hologram" is exactly the figure on the page
    ill = c.get(f"/report/{rid}/body-map?style=illustration").text
    assert "BodyParts3D" in ill and 'data-cat="' in ill
    for removed in ("anatomical", "realistic", "statusmap", "regions"):
        assert c.get(f"/report/{rid}/body-map?style={removed}").status_code == 404
    assert c.get(f"/report/{rid}/body-map?style=nope").status_code == 404
    other, _ = _client("p2@test.local")
    assert other.get(f"/report/{rid}/body-map?style=hologram").status_code == 404
    assert 'id="bm-styles"' not in c.get(f"/report/{rid}/print").text  # the PDF keeps the hologram only


def test_patient_cannot_use_doctor_pages(generated: dict[str, Any]) -> None:
    c, tok = generated["client"], generated["tok"]
    assert c.get("/doctor", headers={"accept": "application/json"}).status_code == 403
    r = c.post(
        f"/doctor/reports/{generated['id']}/approve",
        data={"csrf_token": tok},
        follow_redirects=False,
    )
    assert r.status_code == 403


def test_doctor_approves(generated: dict[str, Any]) -> None:
    d, tok = _client("doc@test.local")
    page = d.get(f"/doctor/reports/{generated['id']}").text
    assert "AI-generated, for clinician review only" in page
    assert "SECRET-DOCTOR-NOTE" in page and "SECRET-MED-LIST" in page
    assert "Prescription" not in page  # prescriptions are removed
    # Not visible to the patient before approval: "Consultation: no"
    before = generated["client"].get(f"/report/{generated['id']}").text
    assert "Consultation" in before
    r = d.post(
        f"/doctor/reports/{generated['id']}/approve",
        data={"csrf_token": tok},
        follow_redirects=False,
    )
    assert r.status_code == 303
    html = generated["client"].get(f"/report/{generated['id']}").text
    assert "REG-1" not in html  # the registration number is not printed on the patient report
    with SessionLocal() as db:
        rep = db.get(Report, generated["id"])
        assert rep is not None and rep.approved_at is not None
        assert rep.status.value == "DOCTOR_APPROVED"
        # Cover lines: "Consultation" follows approval, "Downloaded" follows the first PDF download.
        assert render_context(db, rep, lang="en", mode="web")["v"].consulted is True
        assert render_context(db, rep, lang="en", mode="web")["v"].downloaded is False
        rep.downloaded_at = datetime.now(UTC)  # what the first PDF download records
        db.commit()
        assert render_context(db, rep, lang="en", mode="print")["v"].downloaded is True


def test_pdf_download_requires_signed_link(generated: dict[str, Any]) -> None:
    c = generated["client"]
    r = c.get(f"/report/{generated['id']}/download", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/files/report/")
    assert c.get("/files/report/forged-token", headers={"accept": "application/json"}).status_code == 404


def test_security_headers(users: None) -> None:
    r = TestClient(app).get("/login")
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"


def test_delete_report_removes_results(users: None) -> None:
    c, tok = _client("p1@test.local")
    h = {"X-CSRF-Token": tok}
    rid = c.post("/api/v1/reports", json=DETAILS, headers=h).json()["data"]["id"]
    with (REPORTS / "sample-lab.pdf").open("rb") as f:
        up = c.post(
            f"/api/v1/reports/{rid}/upload", files={"file": ("lab.pdf", f, "application/pdf")}, headers=h
        )
    assert up.status_code == 201 and up.json()["data"]["rows"]
    r = c.post(f"/api/reports/{rid}/delete", data={"csrf_token": tok}, follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        assert db.get(Report, rid) is None
        assert db.find(Consultation, report_id=rid) == []
