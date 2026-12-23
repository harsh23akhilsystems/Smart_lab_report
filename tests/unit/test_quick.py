"""One-step demo flow: any report / typed values → AI reads data → fixed Smart Report."""

import dataclasses
import json
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.main import app
from app.models import Report, ResultSource, Role, User
from app.routers.pages import reports as pages
from app.services.ai.reading.extract_values import ai_extract
from app.services.quick import QuickError, build_quick_report, typed_lines

REPORTS = Path(__file__).parents[1] / "fixtures" / "reports"


class FakeAI:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.seen: list[str] = []

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.seen.append(messages[-1]["content"])
        return json.dumps(self.payload)


def _user(db: Any) -> User:
    u = db.first(User, email="quick@test.local")
    if u is None:
        u = User(
            email="quick@test.local", name="Quick", role=Role.PATIENT, password_hash=hash_password("x" * 12)
        )
        db.add(u)
        db.commit()
    return u


def test_typed_lines_split() -> None:
    assert typed_lines("TSH 13.4, LDL 184; Platelets 2,50,000 /cumm\nHbA1c 5.5") == [
        "TSH 13.4",
        "LDL 184",
        "Platelets 2,50,000 /cumm",
        "HbA1c 5.5",
    ]


def test_typed_values_without_ai_build_full_report() -> None:
    with SessionLocal() as db:
        res = build_quick_report(
            db,
            _user(db),
            details={},
            file=None,
            text="TSH 13.4\nTotal cholesterol 302\nLDL 184 mg/dL\nVitamin D 18 ng/mL\nHbA1c 5.5",
            client=None,
        )
        db.commit()
        snap = res.report.rules_snapshot
        assert snap is not None and res.found == 5 and not res.ai_used
        assert {"TSH", "TC", "LDL", "VITD"} <= set(snap["out_of_range"])
        assert "HBA1C" not in snap["out_of_range"]
        pt = res.report.patient  # nothing typed, nothing printed → nothing invented
        assert (pt.name, pt.age, pt.gender, pt.height_cm, pt.weight_kg) == (
            "Patient",
            None,
            "unknown",
            None,
            None,
        )
        assert snap["weight"] is None  # no BMI without height/weight
        assert res.report.problems == []


def test_ai_reads_unusual_layout_and_cannot_invent_values() -> None:
    text = (
        "PATIENT: Ravi Kumar  Mobile 9876543210\n"
        "Thyroid Stimulating Hormone\n  Observed value ....... 13.4   (ref 0.27 to 4.20)\n"
        "Serum 25 Hydroxy Cholecalciferol\n  Observed value ....... 18.0 ng/mL\n"
    )
    ai = FakeAI(
        {
            "results": [
                {
                    "test": "Thyroid Stimulating Hormone",
                    "code": "TSH",
                    "value": "13.4",
                    "unit": "µIU/mL",
                    "low": "0.27",
                    "high": "4.20",
                },
                {
                    "test": "25 Hydroxy Vitamin D",
                    "code": "VITD",
                    "value": "18.0",
                    "unit": "ng/mL",
                    "low": "",
                    "high": "",
                },
                {
                    "test": "LDL",
                    "code": "LDL",
                    "value": "999",
                    "unit": "mg/dL",
                    "low": "",
                    "high": "",
                },  # not in text
                {
                    "test": "Mystery marker",
                    "code": "XYZ",
                    "value": "4.2",
                    "unit": "",
                    "low": "",
                    "high": "",
                },  # unknown
            ]
        }
    )
    rows = {code: row for row, code in ai_extract(ai, text, "Ravi Kumar")}
    assert set(rows) == {"TSH", "VITD"}
    assert rows["TSH"].value == 13.4 and (rows["TSH"].ref_low, rows["TSH"].ref_high) == (0.27, 4.2)
    sent = ai.seen[0]
    assert "Ravi" not in sent and "9876543210" not in sent  # de-identified before the AI call

    with SessionLocal() as db:
        res = build_quick_report(
            db, _user(db), details={"name": "Ravi Kumar"}, file=None, text=text, client=ai
        )
        db.commit()
        assert res.by_ai == 2
        sources = {r.analyte_code: r.source for r in res.report.results}
        assert sources["TSH"] == ResultSource.AI_STRUCTURED
        assert "TSH" in (res.report.rules_snapshot or {})["out_of_range"]


def test_empty_input_is_rejected() -> None:
    with SessionLocal() as db, pytest.raises(QuickError):
        build_quick_report(db, _user(db), details={}, file=None, text="  ", client=None)


def test_quick_api_with_uploaded_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "auth_disabled", True)
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    monkeypatch.setattr(pages, "REACT_HOME", Path("/not-built"))  # no React build → the plain HTML form
    from app.services.local_users import ensure_local_users

    with SessionLocal() as db:
        ensure_local_users(db)
    c = TestClient(app)
    home = c.get("/")
    assert "Any lab report" in home.text and 'id="q-text"' in home.text
    tok = re.search(r'name="csrf-token" content="([^"]+)"', home.text).group(1)  # type: ignore[union-attr]
    with (REPORTS / "sample-lab.pdf").open("rb") as f:
        r = c.post(
            "/api/v1/quick-report",
            files={"file": ("lab.pdf", f, "application/pdf")},
            data={"text": "", "age": "45", "gender": "male"},
            headers={"X-CSRF-Token": tok},
        )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["found"] >= 15
    page = c.get(body["url"])
    assert page.text.count('data-section="') == 16  # no height/weight → no weight section
    assert 'data-section="weight"' not in page.text
    with SessionLocal() as db:
        rep = db.get(Report, body["url"].rsplit("/", 1)[1])
        assert rep is not None and rep.patient.age == 45 and rep.patient.gender == "male"  # typed wins
        assert rep.patient.name == "Sample Patient A"  # read from the uploaded report
    assert body["patient"] == {"name": "Sample Patient A", "age": 45, "gender": "male"}
    bad = c.post("/api/v1/quick-report", data={"text": ""}, headers={"X-CSRF-Token": tok})
    assert bad.status_code == 400


def test_home_uses_react_screen_when_built(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    built = tmp_path / "home.js"
    built.write_text("")
    monkeypatch.setattr(get_settings(), "auth_disabled", True)
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    monkeypatch.setattr(pages, "REACT_HOME", built)
    from app.services.local_users import ensure_local_users

    with SessionLocal() as db:
        ensure_local_users(db)
    html = TestClient(app).get("/").text
    assert 'id="quick-root"' in html and "/static/react/home.js" in html
    assert 'id="q-text"' not in html and "js/quick.js" not in html
    props = json.loads(re.search(r'id="quick-props">(.*?)</script>', html).group(1))  # type: ignore[union-attr]
    assert props["maxUploadMb"] == get_settings().max_upload_mb and "thyroid" in props["problems"]
    assert props["demo"] is True  # DEMO_MODE keeps the sample report button


def test_no_landing_page_signed_out_goes_to_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "auth_disabled", False)
    r = TestClient(app).get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    page = TestClient(app).get("/").text  # the sign-in form, not the old marketing page
    assert (
        'name="password"' in page
        and "Colour-coded results" not in page
        and "Trends &amp; body map" not in page
    )


def test_react_is_the_home_screen_outside_demo_mode(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    built = tmp_path / "home.js"
    built.write_text("")
    monkeypatch.setattr(get_settings(), "auth_disabled", True)
    monkeypatch.setattr(get_settings(), "demo_mode", False)
    monkeypatch.setattr(pages, "REACT_HOME", built)
    from app.services.local_users import ensure_local_users

    with SessionLocal() as db:
        ensure_local_users(db)
    c = TestClient(app)
    html = c.get("/").text
    assert 'id="quick-root"' in html and "/static/react/home.js" in html
    props = json.loads(re.search(r'id="quick-props">(.*?)</script>', html).group(1))  # type: ignore[union-attr]
    assert props["demo"] is False  # no "See a sample report" button: /demo/sample-report needs DEMO_MODE
    assert 'id="wizard"' in c.get("/?mode=wizard").text  # the step-by-step wizard is still there
    monkeypatch.setattr(pages, "REACT_HOME", Path("/not-built"))  # no React build, no demo → the wizard
    assert 'id="quick-root"' not in c.get("/").text


def test_sign_in_free_mode_recreates_a_missing_local_user(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.local_users import LOCAL_USERS

    monkeypatch.setattr(get_settings(), "auth_disabled", True)
    with SessionLocal() as db:
        u = db.first(User, email=LOCAL_USERS[Role.PATIENT][0])
        if u is not None:
            db.delete(u)
            db.commit()
    r = TestClient(app).get("/", follow_redirects=False)
    assert r.status_code == 200  # straight into the app, no landing page or sign-in
    with SessionLocal() as db:
        assert db.first(User, email=LOCAL_USERS[Role.PATIENT][0]) is not None


def test_personal_details_come_from_each_report() -> None:
    """Two different uploads → two different covers (the reported bug)."""
    a = "Patient Name: Ravi Kumar   Age/Sex: 45 Y / M\nTSH 13.4\nLDL 184"
    b = "Name : Mrs. SUNITA VERMA   Age : 62 Years   Sex : Female\nHbA1c 7.2"
    with SessionLocal() as db:
        ra = build_quick_report(db, _user(db), details={}, file=None, text=a, client=None)
        rb = build_quick_report(db, _user(db), details={}, file=None, text=b, client=None)
        db.commit()
        assert (ra.report.patient.name, ra.report.patient.age, ra.report.patient.gender) == (
            "Ravi Kumar",
            45,
            "male",
        )
        assert (rb.report.patient.name, rb.report.patient.age, rb.report.patient.gender) == (
            "Sunita Verma",
            62,
            "female",
        )
        typed = build_quick_report(
            db, _user(db), details={"name": "Typed Name", "age": 30}, file=None, text=a, client=None
        )
        assert (typed.report.patient.name, typed.report.patient.age) == ("Typed Name", 30)


def test_patient_info_never_sent_to_ai() -> None:
    ai = FakeAI({"results": []})
    text = "Patient Name: Ravi Kumar   Age/Sex: 45 Y / M   Mobile 9876543210\nTSH 13.4"
    with SessionLocal() as db:
        build_quick_report(db, _user(db), details={}, file=None, text=text, client=ai)
        db.commit()
    assert ai.seen and "Ravi" not in ai.seen[0] and "9876543210" not in ai.seen[0]


def test_now_and_before_columns_make_trends() -> None:
    text = (
        "Patient Ms. Test Person\nTest date 10 Oct 2026\nPrevious test 05 Apr 2026\n"
        "Test Now Before Normal range Status\n"
        "TSH 9.1 µIU/mL 6.2 0.27 – 4.20 High\nHemoglobin 12.1 g/dL 12.4 12.0 – 15.0 Normal"
    )
    with SessionLocal() as db:
        res = build_quick_report(db, _user(db), details={}, file=None, text=text, client=None)
        db.commit()
        assert res.report.patient.name == "Test Person"
        assert res.found == 2 and res.previous == 2
        snap = res.report.rules_snapshot
        assert snap is not None
        tsh = next(r for r in snap["results"] if r["code"] == "TSH")
        assert tsh["trend"]["direction"] == "up" and tsh["trend"]["meaning"] == "worsening"
        assert [h["value"] for h in tsh["trend"]["history"]] == [6.2, 9.1]
        assert tsh["trend"]["history"][0]["date"] == "2026-04-05"


class CountingAI:
    model = "counting-test"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.calls.append(messages[-1]["content"])
        return json.dumps({"results": [{"test": "TSH", "code": "TSH", "value": "13.4", "unit": "uIU/mL"}]})


def test_ai_reader_skips_parsed_codes_and_caches() -> None:
    ai = CountingAI()
    text = "Thyroid profile\nTSH 13.4 uIU/mL\nLDL 184 mg/dL"
    rows = ai_extract(ai, text, None, already={"LDL"})
    assert [code for _row, code in rows] == ["TSH"]
    assert ai.calls[0].startswith("Already read, do NOT return these codes: LDL.")
    assert ai_extract(ai, text, None, already={"LDL"}) == rows and len(ai.calls) == 1  # cached
    ai_extract(ai, text, None, already=set())  # different skip list → new reading
    assert len(ai.calls) == 2 and not ai.calls[1].startswith("Already read")


def test_same_input_reuses_advice_only_for_the_same_patient(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.ai.advice import service

    payload: dict[str, Any] = {}
    calls = {"n": 0}

    def fake_generate(inp: Any, goal: str, client: Any) -> Any:
        calls["n"] += 1
        return real_generate(inp, goal, None)  # fallback text stands in for AI text

    real_generate = service.generate_output
    monkeypatch.setattr(service, "generate_output", fake_generate)

    class _Model:
        model = "shared-test"

        def complete(self, messages: list[dict[str, str]]) -> str:
            return json.dumps(payload)

    monkeypatch.setattr(service, "default_client", lambda purpose="consultation": _Model())
    with SessionLocal() as db:
        u = _user(db)
        details = {"name": "", "age": 40, "gender": "male", "problems": None}
        a = build_quick_report(db, u, details=details, file=None, text="TSH 13.4\nLDL 184", client=None)
        # generate_output returned fallback text → mark it as AI advice so it may be shared
        a.report.consultations[-1].is_fallback = False
        db.flush()
        b = build_quick_report(db, u, details=details, file=None, text="TSH 13.4\nLDL 184", client=None)
        # Another patient record with identical de-identified input: never given someone else's advice.
        assert b.report.patient_id != a.report.patient_id
        assert calls["n"] == 2

        # The same patient's report again (e.g. the same file re-uploaded): the approved advice is reused.
        from app.services.report.generate import generate_report

        c = Report(public_ref="AGL-TEST-SAME", patient_id=a.report.patient_id, problems=[])
        db.add(c)
        db.flush()
        for r in a.report.results:
            db.add(dataclasses.replace(r, id=uuid.uuid4().hex, report_id=c.id))
        db.flush()
        db.refresh(c)
        generate_report(db, c)
        assert calls["n"] == 2  # no new AI call
        assert c.consultations[-1].output == a.report.consultations[-1].output
        db.rollback()
