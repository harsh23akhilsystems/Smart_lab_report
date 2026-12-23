"""The "Request & Response" panel: GET /api/v1/reports/{id}/activity, its records and who sees it.

The AI is always a fake. Synthetic data only.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models import AIActivity, Consultation, Role
from app.routers.api.envelope import ErrorCode
from app.services.ai.advice import service as svc
from tests.unit.test_ai_evaluation import FakeJudge, judge_ok
from tests.unit.test_api_contract import V1, Broken, MeteredGen, Signed, failure, success
from tests.unit.test_api_flow import DETAILS, _client, _user
from tests.unit.test_judge_pipeline import CASE, critical

FORBIDDEN = ("model", "token", "usage", "msg_", "claude", "anthropic", "openai", "prompt", "http")
ROOT = Path(__file__).parents[2]


def assert_safe(text: str) -> None:
    found = [w for w in FORBIDDEN if w in text.lower()]
    assert not found, found


def _signed(email: str, role: Role) -> Signed:
    _user(email, role, registration_no="R-1" if role == Role.DOCTOR else None)
    c, tok = _client(email)
    return c, {"X-CSRF-Token": tok}


@pytest.fixture(scope="module")
def patient() -> Signed:
    return _signed("act-p@test.local", Role.PATIENT)


@pytest.fixture(scope="module")
def staff() -> Signed:
    return _signed("act-s@test.local", Role.STAFF)


@pytest.fixture(autouse=True)
def _evaluate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "ai_eval_enabled", True)


def use_ai(monkeypatch: pytest.MonkeyPatch, writer: Any, judge: Any) -> None:
    monkeypatch.setattr(
        svc, "default_client", lambda purpose="consultation": judge if purpose == "judge" else writer
    )


def generate(who: Signed, **details: Any) -> str:
    c, h = who
    p = CASE["patient"]
    body = {**DETAILS, "age": p["age"], "gender": p["gender"], "problems": [], **details}
    rid = success(c.post(f"{V1}/reports", json=body, headers=h))["id"]
    rows = [
        {"analyteCode": r["code"], "rawName": r["code"], "value": r["value"], "unit": r.get("unit"),
         "refLow": r.get("ref_low"), "refHigh": r.get("ref_high"), "sampleDate": "2026-12-12"}
        for r in CASE["results"]
    ]  # fmt: skip
    success(c.put(f"{V1}/reports/{rid}/results", json={"rows": rows}, headers=h))
    success(c.post(f"{V1}/reports/{rid}/generate", headers=h))
    return str(rid)


def activity(staff: Signed, rid: str) -> list[dict[str, Any]]:
    r = staff[0].get(f"{V1}/reports/{rid}/activity")
    data = success(r)
    assert_safe(r.text)
    assert set(data) == {"activity"}
    for rec in data["activity"]:
        assert set(rec) == {"requestId", "step", "status", "startedAt", "durationMs", "attempt", "request",
                            "response", "error", "rebuilt"}  # fmt: skip
        assert set(rec["request"]) == {"patient", "labs", "language", "reportDate", "urgency"}
        assert set(rec["request"]["patient"]) == {"age", "sex", "dietPreference", "activity", "allergies"}
        assert set(rec["response"]) == {"result", "checks"}
        assert set(rec["response"]["checks"]) == {"formatValid", "numbersMatchData"}
        assert rec["error"] is None or set(rec["error"]) == {"code", "message"}
    return list(data["activity"])


def test_one_record_per_step(patient: Signed, staff: Signed, monkeypatch: pytest.MonkeyPatch) -> None:
    use_ai(monkeypatch, MeteredGen(), FakeJudge(judge_ok(9)))
    rid = generate(patient)
    advice, review = activity(staff, rid)
    assert (advice["step"], review["step"]) == ("Advice generation", "Quality review")
    for rec in (advice, review):
        assert rec["status"] == "success" and rec["error"] is None and rec["attempt"] == 1
        assert re.fullmatch(r"req_[0-9a-f]{16}", rec["requestId"]) and rec["durationMs"] >= 0
        assert rec["response"]["checks"] == {"formatValid": True, "numbersMatchData": True}
        assert rec["rebuilt"] is False
    labs = {lab["code"]: lab for lab in advice["request"]["labs"]}
    assert labs["CRP"] == {"code": "CRP", "value": 18.4, "unit": "mg/L", "range": labs["CRP"]["range"],
                           "status": "HIGH"}  # fmt: skip
    assert advice["request"]["reportDate"] == "2026-12-12"
    assert advice["request"]["urgency"] == "see_doctor_soon"
    assert advice["response"]["result"]["parameterExplanations"][0]["code"] == "WBC"
    assert "doctorOnlyConsiderations" not in json.dumps(advice)
    assert review["response"]["result"]["verdict"] == "pass"


def test_people_and_internals_never_reach_a_record(
    patient: Signed, staff: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    gen = MeteredGen()
    gen.advice["lifestyle"][2]["tip"] = "Asha, get prompt help from the Claude model, see https://x.example."
    leak = {**critical("diet"), "severity": "low", "description": "Verma: the model used 900 tokens."}
    use_ai(monkeypatch, gen, FakeJudge(judge_ok(9, [leak])))
    rid = generate(patient, name="Asha Verma", allergies=["nuts, call Asha 98765 43210"])
    recs = activity(staff, rid)
    with SessionLocal() as db:
        stored = json.dumps([r.record for r in db.find(AIActivity, report_id=rid)])
    for text in (json.dumps(recs), stored):  # neither shown nor stored
        assert_safe(text)
        for private in ("asha", "verma", "98765", "43210"):
            assert private not in text.lower()
    assert "nuts" in recs[0]["request"]["patient"]["allergies"][0]


def test_blocked_advice_is_explained_but_not_shown(
    patient: Signed, staff: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_ai(monkeypatch, MeteredGen(), FakeJudge(judge_ok(9, [critical("diet")])))
    rid = generate(patient)
    advice, review = activity(staff, rid)
    assert advice["status"] == "failed" and advice["response"]["result"] is None
    assert "did not approve" in advice["error"]["message"]
    assert review["status"] == "success" and review["response"]["result"]["verdict"] == "block"


@pytest.mark.parametrize(
    ("error", "attempt", "words"),
    [(TimeoutError("x"), 1, "no answer in time"), (RuntimeError("https://api.x: key"), 2, "retried once")],
)
def test_failed_steps_have_a_simple_message(
    patient: Signed, staff: Signed, monkeypatch: pytest.MonkeyPatch,
    error: Exception, attempt: int, words: str,
) -> None:  # fmt: skip
    use_ai(monkeypatch, Broken(error), FakeJudge(judge_ok()))
    (only,) = activity(staff, generate(patient))
    use_ai(monkeypatch, MeteredGen(), Broken(error))
    advice, review = activity(staff, generate(patient))
    for rec in (only, review):
        assert rec["status"] == "failed" and rec["attempt"] == attempt and words in rec["error"]["message"]
        assert rec["error"]["code"] == "SERVICE_UNAVAILABLE" and rec["response"]["result"] is None
        assert rec["response"]["checks"] == {"formatValid": None, "numbersMatchData": None}
    assert "could not be reviewed" in advice["error"]["message"]


def test_invalid_answer_is_a_format_failure(
    patient: Signed, staff: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    class NotJson:
        def complete(self, messages: list[dict[str, str]]) -> str:
            return "raw words that must not be stored"

    use_ai(monkeypatch, MeteredGen(), NotJson())
    review = activity(staff, generate(patient))[1]
    assert review["error"] == {"code": "PROCESSING_FAILED", "message": "Review failed, retried once."}
    assert review["response"]["checks"]["formatValid"] is False and "raw words" not in json.dumps(review)


@pytest.mark.parametrize("blocked", [False, True])
def test_old_reports_are_rebuilt(
    patient: Signed, staff: Signed, monkeypatch: pytest.MonkeyPatch, blocked: bool
) -> None:
    use_ai(monkeypatch, MeteredGen(), FakeJudge(judge_ok(9, [critical("diet")] if blocked else [])))
    rid = generate(patient)
    before = activity(staff, rid)
    with SessionLocal() as db:  # as a report made before the records existed
        for r in db.find(AIActivity, report_id=rid):
            db.delete(r)
        db.commit()
    after = activity(staff, rid)
    assert [r["step"] for r in after] == [r["step"] for r in before] and all(r["rebuilt"] for r in after)
    for old, new in zip(before, after, strict=True):
        assert (new["request"], new["response"], new["error"]) == (
            old["request"],
            old["response"],
            old["error"],
        )
        assert new["requestId"] is None and new["durationMs"] is None


def test_no_ai_means_no_records(patient: Signed, staff: Signed) -> None:
    assert activity(staff, generate(patient)) == []


def test_records_are_deleted_with_the_report(
    patient: Signed, staff: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_ai(monkeypatch, MeteredGen(), FakeJudge(judge_ok(9)))
    rid = generate(patient)
    success(patient[0].delete(f"{V1}/reports/{rid}", headers=patient[1]))
    with SessionLocal() as db:
        assert not db.find(AIActivity, report_id=rid) and not db.find(Consultation, report_id=rid)


def test_only_staff_and_admins(patient: Signed, staff: Signed, monkeypatch: pytest.MonkeyPatch) -> None:
    rid = generate(patient)
    admin = _signed("act-a@test.local", Role.ADMIN)
    doctor = _signed("act-d@test.local", Role.DOCTOR)
    assert not get_settings().inspector_on  # the panel does not depend on the raw developer tool
    for c, _ in (staff, admin):
        page = c.get(f"/report/{rid}").text
        assert 'id="activity"' in page and "js/activity.js" in page and 'id="ai-inspector"' not in page
        success(c.get(f"{V1}/reports/{rid}/activity"))
    for c, _ in (patient, doctor):
        assert 'id="activity"' not in c.get(f"/report/{rid}").text
        failure(c.get(f"{V1}/reports/{rid}/activity"), ErrorCode.FORBIDDEN)
    assert 'id="activity"' not in staff[0].get(f"/report/{rid}/print").text
    failure(staff[0].get(f"{V1}/reports/unknown/activity"), ErrorCode.NOT_FOUND)


def test_panel_source_is_clean(staff: Signed, patient: Signed) -> None:
    page = staff[0].get(f"/report/{generate(patient)}").text
    m = re.search(r'<aside id="activity".*?</aside>', page, re.S)
    assert m
    assert_safe(m.group(0))
    js = (ROOT / "src/app/static/js/activity.js").read_text()
    assert_safe(js)
    assert "innerHTML =" not in js and "eval(" not in js
