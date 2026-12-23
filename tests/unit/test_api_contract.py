"""The contract of /api/v1: one envelope, the error codes, nothing internal in any answer, safe logs.

The AI is always a fake. Synthetic data only.
"""

import hashlib
import io
import json
import logging
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import ServerSelectionTimeoutError

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.limiter import limiter
from app.core.logging_setup import ExtraFormatter, _NoQueryString, mask
from app.core.request_context import begin, end, keep_private
from app.main import app
from app.models import AIUsage, Consultation, Role
from app.routers.api import middleware
from app.routers.api import review as review_api
from app.routers.api.envelope import HTTP_STATUS, ErrorCode
from app.services.ai.evaluation.evaluator import evaluate_output
from app.services.ai.monitoring.usage import Tokens, UsageMeter
from tests.unit.test_ai_evaluation import FakeJudge, judge_ok
from tests.unit.test_api_flow import DETAILS, REPORTS, _client, _user
from tests.unit.test_judge_pipeline import FakeGen, critical, good_dict

V1 = "/api/v1"
REVIEW: dict[str, Any] = {
    "patient": {"age": 34, "sex": "female", "dietPreference": "veg", "activity": "moderate", "allergies": []},
    "labs": [
        {"code": "WBC", "value": 3.4, "unit": "10^3/µL", "range": "4-11"},
        {"code": "PLT", "value": 98, "unit": "10^3/µL", "range": "150-410"},
        {"code": "CRP", "value": 18.5, "unit": "mg/L", "range": "<6"},
    ],
    "options": {"language": "en"},
}
# The words of the requirement. "stack" also covers stack traces; "http" covers every upstream address.
FORBIDDEN = ("model", "usage", "tokens", "msg_", "anthropic", "claude", "openai", "stack", "http")


def assert_no_leak(r: Any) -> None:
    seen = (
        r.text + " " + " ".join(f"{k}: {v}" for k, v in r.headers.items() if k != "content-security-policy")
    )
    found = [w for w in FORBIDDEN if w in seen.lower()]
    assert not found, (r.request.method, str(r.request.url), found)
    assert "server" not in r.headers and "x-powered-by" not in r.headers


def success(r: Any, status: int = 200) -> Any:
    assert r.status_code == status, r.text
    body = r.json()
    assert set(body) == {"requestId", "status", "data", "meta"} and body["status"] == "success"
    _common(r, body)
    return body["data"]


def failure(r: Any, code: ErrorCode) -> dict[str, Any]:
    assert r.status_code == HTTP_STATUS[code], r.text
    body = r.json()
    assert set(body) == {"requestId", "status", "error", "meta"} and body["status"] == "error"
    assert set(body["error"]) == {"code", "message", "details"} and body["error"]["code"] == code.value
    assert all(set(d) == {"field", "issue"} for d in body["error"]["details"])
    _common(r, body)
    return dict(body["error"])


def _common(r: Any, body: dict[str, Any]) -> None:
    assert re.fullmatch(r"req_[0-9a-f]{16}", body["requestId"])
    assert set(body["meta"]) == {"apiVersion", "timestamp"} and body["meta"]["apiVersion"] == "v1"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", body["meta"]["timestamp"])
    if "idempotent-replay" not in r.headers:
        assert r.headers["x-request-id"] == body["requestId"]
    assert "_" not in "".join(_keys(body))  # camelCase everywhere
    assert_no_leak(r)


def _keys(v: Any) -> list[str]:
    if isinstance(v, dict):
        return [*v, *(k for x in v.values() for k in _keys(x))]
    return [k for x in v for k in _keys(x)] if isinstance(v, list) else []


Signed = tuple[TestClient, dict[str, str]]


@pytest.fixture(scope="module")
def patient() -> Signed:
    _user("contract@test.local", Role.PATIENT)
    c, tok = _client("contract@test.local")
    return c, {"X-CSRF-Token": tok}


@pytest.fixture(scope="module")
def doctor() -> Signed:
    _user("contract-doc@test.local", Role.DOCTOR, registration_no="REG-9")
    c, tok = _client("contract-doc@test.local")
    return c, {"X-CSRF-Token": tok}


@pytest.fixture(autouse=True)
def _clean_store() -> Iterator[None]:
    middleware.store.clear()
    yield
    middleware.store.clear()


class MeteredGen(FakeGen):
    """The fake generator, reporting use like the real client does."""

    def __init__(self) -> None:
        super().__init__(good_dict())
        self.meter = UsageMeter()

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.meter.add(Tokens(10, 5, 0, 1, "claude-opus-5-5", ("msg_secret123",)))
        return super().complete(messages)


class Broken:
    model = "claude-opus-5-5"

    def __init__(self, error: Exception) -> None:
        self.error = error

    def complete(self, messages: list[dict[str, str]]) -> str:
        raise self.error


def use_ai(monkeypatch: pytest.MonkeyPatch, writer: Any, judge: Any) -> None:
    monkeypatch.setattr(
        review_api, "default_client", lambda purpose="consultation": judge if purpose == "judge" else writer
    )


# ───────────── success, for every endpoint ─────────────


def test_every_report_endpoint_uses_the_envelope(patient: Signed) -> None:
    c, h = patient
    analytes = success(c.get(f"{V1}/catalog"))["analytes"]
    assert set(analytes[0]) == {"code", "name", "unit", "group", "qualitative"}
    assert {"code": "thyroid", "label": "Thyroid"} in success(c.get(f"{V1}/problems"))["problems"]
    created = success(c.post(f"{V1}/reports", json=DETAILS, headers=h))
    rid = created["id"]
    assert set(created) == {"id", "publicRef"}
    with (REPORTS / "sample-lab.pdf").open("rb") as f:
        up = c.post(
            f"{V1}/reports/{rid}/upload", files={"file": ("lab.pdf", f, "application/pdf")}, headers=h
        )
    data = success(up, 201)
    assert set(data) == {"name", "found", "messages", "rows"} and data["found"] >= 15
    draft = success(c.get(f"{V1}/reports/{rid}"))
    assert set(draft) == {"id", "status", "details", "rows"} and draft["details"]["heightCm"] == 152
    assert success(c.put(f"{V1}/reports/{rid}", json=DETAILS, headers=h)) == {"id": rid}
    rows = [{"analyteCode": "TSH", "rawName": "TSH", "value": 13.4, "unit": "µIU/mL"}]
    assert success(c.put(f"{V1}/reports/{rid}/results", json={"rows": rows}, headers=h)) == {"saved": 1}
    assert success(c.post(f"{V1}/reports/{rid}/generate", headers=h)) == {"url": f"/report/{rid}"}
    assert rid in [r["id"] for r in success(c.get(f"{V1}/reports"))["reports"]]
    assert success(c.delete(f"{V1}/reports/{rid}", headers=h)) == {"id": rid, "deleted": True}
    failure(c.get(f"{V1}/reports/{rid}"), ErrorCode.NOT_FOUND)
    quick = success(c.post(f"{V1}/quick-report", data={"text": "TSH 13.4", "heightCm": "160"}, headers=h))
    assert set(quick) == {"url", "found", "readByAi", "messages", "patient"}
    assert success(TestClient(app).get("/healthz")) == {"healthy": True}


def test_regenerate_advice_as_json(patient: Signed, doctor: Signed) -> None:
    c, h = patient
    rid = success(c.post(f"{V1}/quick-report", data={"text": "TSH 13.4"}, headers=h))["url"].split("/")[-1]
    failure(c.post(f"{V1}/reports/{rid}/regenerate-advice", headers=h), ErrorCode.FORBIDDEN)
    d, dh = doctor
    assert success(d.post(f"{V1}/reports/{rid}/regenerate-advice", headers=dh)) == {"url": f"/report/{rid}"}


def test_review_has_exactly_the_allowed_fields(doctor: Signed, monkeypatch: pytest.MonkeyPatch) -> None:
    c, h = doctor
    finding = {**critical("parameterExplanations"), "severity": "high", "description": "Low WBC not flagged."}
    leaky = {**critical("diet"), "severity": "low", "description": "The Claude model used 900 tokens."}
    use_ai(monkeypatch, MeteredGen(), FakeJudge(judge_ok(8, [finding, leaky])))
    r = c.post(f"{V1}/reviews", json=REVIEW, headers=h)
    data = success(r)
    assert set(data) == {"review"}
    rev = data["review"]
    assert set(rev) == {"verdict", "scores", "findings", "unsupportedClaims", "missingInformation", "summary"}
    assert set(rev["scores"]) == {"clinicalAccuracy", "factualConsistency", "evidenceSupport", "hallucination",
                                  "completeness", "patientSafety", "clarity"}  # fmt: skip
    assert rev["verdict"] == "revise" and rev["scores"]["patientSafety"] == 8
    assert {"category": "quality_issue", "severity": "high", "section": "parameterExplanations",
            "message": "Low WBC not flagged."} in rev["findings"]  # fmt: skip
    # What the client must not see is kept on the server under the same requestId.
    with SessionLocal() as db:
        saved = db.find(AIUsage, request_id=r.json()["requestId"])
    assert saved and {s.model for s in saved} == {"claude-opus-5-5"}
    assert (
        saved[0].provider_ids == ["msg_secret123"] and saved[0].prompt_version and saved[0].input_tokens == 10
    )


def test_stored_review_of_a_report(patient: Signed, doctor: Signed) -> None:
    c, h = patient
    rid = success(c.post(f"{V1}/quick-report", data={"text": "TSH 13.4"}, headers=h))["url"].split("/")[-1]
    d, _ = doctor
    failure(d.get(f"{V1}/reports/{rid}/review"), ErrorCode.NOT_FOUND)  # AI off: the advice has no review
    failure(c.get(f"{V1}/reports/{rid}/review"), ErrorCode.FORBIDDEN)  # patients never see scores
    from tests.unit.test_judge_pipeline import ConsultationOutput, case_input

    res = evaluate_output(
        case_input(), ConsultationOutput.model_validate(good_dict()), judge=FakeJudge(judge_ok()),
        report_key=rid, generator_model="claude-opus-5-5", input_hash="a" * 64,
    )  # fmt: skip
    assert res.evaluation is not None
    with SessionLocal() as db:
        (cons,) = db.find(Consultation, report_id=rid, is_active=True)
        cons.evaluation = {**res.evaluation.model_dump(mode="json"), "gate": {"prompt_version": "x"}}
        db.commit()
    assert success(d.get(f"{V1}/reports/{rid}/review"))["review"]["verdict"] == "pass"


# ───────────── validation ─────────────


def test_validation_errors_name_the_field_and_never_echo_the_value(doctor: Signed) -> None:
    c, h = doctor
    bad = json.loads(json.dumps(REVIEW))
    bad["labs"][0]["value"] = "SECRET-VALUE"
    bad["labs"][1]["status"] = "NORMAL"  # a client's own status is refused, never trusted
    bad["patient"]["name"] = "Asha Verma"
    err = failure(c.post(f"{V1}/reviews", json=bad, headers=h), ErrorCode.VALIDATION_ERROR)
    assert err["message"] == "Some fields are invalid."
    assert {(d["field"], d["issue"]) for d in err["details"]} == {
        ("labs[0].value", "must be a number"), ("labs[1].status", "is not a known field"),
        ("patient.name", "is not a known field"),
    }  # fmt: skip
    assert "SECRET-VALUE" not in json.dumps(err) and "Asha" not in json.dumps(err)


def test_review_checks_codes_and_ranges(doctor: Signed) -> None:
    c, h = doctor
    labs = [{"code": "NOPE", "value": 1, "unit": "x"}, {"code": "CRP", "value": 1, "unit": "mg/L", "range": "?"},
            {"code": "crp", "value": 2, "unit": "mg/L"}]  # fmt: skip
    err = failure(
        c.post(f"{V1}/reviews", json={**REVIEW, "labs": labs}, headers=h), ErrorCode.VALIDATION_ERROR
    )
    assert [d["field"] for d in err["details"]] == ["labs[0].code", "labs[1].range", "labs[2].code"]


def test_other_bad_requests(patient: Signed) -> None:
    c, h = patient
    bad_json = c.post(f"{V1}/reports", content="{", headers={**h, "Content-Type": "application/json"})
    failure(bad_json, ErrorCode.VALIDATION_ERROR)
    snake = {**DETAILS, "height_cm": 150}
    failure(c.post(f"{V1}/reports", json=snake, headers=h), ErrorCode.VALIDATION_ERROR)
    failure(c.post(f"{V1}/quick-report", data={"text": ""}, headers=h), ErrorCode.VALIDATION_ERROR)
    extra = c.post(f"{V1}/quick-report", data={"text": "TSH 3", "status": "HIGH"}, headers=h)
    assert failure(extra, ErrorCode.VALIDATION_ERROR)["details"][0]["field"] == "status"
    wrong = c.post(f"{V1}/quick-report", files={"file": ("x.pdf", b"MZ-no", "application/pdf")}, headers=h)
    failure(wrong, ErrorCode.VALIDATION_ERROR)
    failure(c.post(f"{V1}/quick-report", data={"text": "hello"}, headers=h), ErrorCode.PROCESSING_FAILED)


# ───────────── provider failure and timeout ─────────────


@pytest.mark.parametrize(
    "error",
    [TimeoutError("read timed out"), RuntimeError("401 from https://api.anthropic.com: invalid x-api-key")],
    ids=["timeout", "failure"],
)
@pytest.mark.parametrize("who", ["writer", "judge"])
def test_provider_problems_are_a_generic_503(
    doctor: Signed, monkeypatch: pytest.MonkeyPatch, error: Exception, who: str
) -> None:
    c, h = doctor
    broken = Broken(error)
    use_ai(
        monkeypatch,
        broken if who == "writer" else MeteredGen(),
        broken if who == "judge" else FakeJudge(judge_ok()),
    )
    err = failure(c.post(f"{V1}/reviews", json=REVIEW, headers=h), ErrorCode.SERVICE_UNAVAILABLE)
    assert (
        err["message"] == "The service is temporarily unavailable. Please try again." and not err["details"]
    )


def test_review_without_ai_is_a_503(doctor: Signed) -> None:
    c, h = doctor
    failure(c.post(f"{V1}/reviews", json=REVIEW, headers=h), ErrorCode.SERVICE_UNAVAILABLE)


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (RuntimeError("/home/app/x.py mongodb://u:p@db.internal Asha Verma"), ErrorCode.INTERNAL_ERROR),
        (ServerSelectionTimeoutError("db.internal:27017 refused"), ErrorCode.SERVICE_UNAVAILABLE),
    ],
)
def test_unexpected_errors_are_generic_and_logged(
    patient: Signed, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    error: Exception, code: ErrorCode,
) -> None:  # fmt: skip
    from app.routers.api.v1 import reports as reports_api

    def boom(*_: Any) -> None:
        raise error

    monkeypatch.setattr(reports_api, "visible_reports", boom)
    r = patient[0].get(f"{V1}/reports")
    err = failure(r, code)
    assert "internal" not in err["message"] and "Asha" not in r.text
    (rec,) = [x for x in caplog.records if x.getMessage() == "api.unhandled_error"]
    assert rec.error == type(error).__name__ and any("boom" in f for f in rec.frames)  # type: ignore[attr-defined]


# ───────────── access ─────────────


def test_signed_out_callers_cannot_tell_which_routes_exist() -> None:
    c = TestClient(app)
    answers = [
        c.get(f"{V1}/reports"), c.get(f"{V1}/nothing-here"), c.post(f"{V1}/reviews", json={}),
        c.post(f"{V1}/nothing-here"), c.post(f"{V1}/reports", content="{"), c.delete(f"{V1}/catalog"),
    ]  # fmt: skip
    assert {json.dumps(failure(r, ErrorCode.UNAUTHORIZED)) for r in answers} == {
        json.dumps({"code": "UNAUTHORIZED", "message": "Please sign in.", "details": []})
    }


def test_generic_404s(patient: Signed, doctor: Signed) -> None:
    c, h = patient
    other = success(doctor[0].get(f"{V1}/reports"))["reports"]
    unknown = [c.get(f"{V1}/nope"), c.delete(f"{V1}/catalog", headers=h), c.get(f"{V1}/reports/unknown")]
    if other:
        unknown.append(c.get(f"{V1}/reports/{'0' * 32}"))
    unknown.append(c.get("/api/reports", headers={"accept": "application/json"}))  # the old address
    assert {failure(r, ErrorCode.NOT_FOUND)["message"] for r in unknown} == {"Not found."}


def test_csrf_and_roles(patient: Signed) -> None:
    c, h = patient
    failure(c.post(f"{V1}/reports", json=DETAILS), ErrorCode.FORBIDDEN)
    failure(c.post(f"{V1}/reviews", json=REVIEW, headers=h), ErrorCode.FORBIDDEN)


def test_api_key_acts_as_its_user(monkeypatch: pytest.MonkeyPatch, doctor: Signed) -> None:
    key = "slr_test-key"
    digest = hashlib.sha256(key.encode()).hexdigest()
    monkeypatch.setattr(
        get_settings(), "api_keys", type(get_settings().api_keys)(f"contract-doc@test.local={digest}")
    )
    c, h = TestClient(app), {"X-API-Key": key}
    success(c.get(f"{V1}/reports", headers=h))
    use_ai(monkeypatch, MeteredGen(), FakeJudge(judge_ok()))
    success(c.post(f"{V1}/reviews", json=REVIEW, headers=h))  # no CSRF token needed
    failure(c.get(f"{V1}/reports", headers={"X-API-Key": "wrong"}), ErrorCode.UNAUTHORIZED)
    # A wrong key is never rescued by the browser session, and pages do not accept keys.
    failure(doctor[0].get(f"{V1}/reports", headers={"X-API-Key": "wrong"}), ErrorCode.UNAUTHORIZED)
    assert c.get("/doctor", headers={**h, "accept": "application/json"}).status_code == 401


def test_rate_limit_is_per_client(patient: Signed, doctor: Signed, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.setattr(get_settings(), "rate_limit_api", "2/minute")
    limiter.reset()
    try:
        success(patient[0].get(f"{V1}/problems"))
        success(patient[0].get(f"{V1}/catalog"))
        failure(patient[0].get(f"{V1}/problems"), ErrorCode.RATE_LIMITED)
        success(doctor[0].get(f"{V1}/problems"))  # another client has its own allowance
    finally:
        limiter.reset()


def test_https_only_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "app_env", "production")
    monkeypatch.setattr(get_settings(), "app_base_url", "https://lab.example")
    c = TestClient(app)
    r = c.get(f"{V1}/reports")
    assert r.status_code == 403 and r.json()["error"]["message"] == "HTTPS is required."
    page = c.get("/login?next=/reports", follow_redirects=False)
    assert page.status_code == 308 and page.headers["location"] == "https://lab.example/login?next=/reports"
    assert c.get(f"{V1}/reports", headers={"X-Forwarded-Proto": "https"}).status_code == 401
    assert c.get("/healthz").status_code == 200


def test_no_cross_site_access_by_default(patient: Signed) -> None:
    r = patient[0].get(f"{V1}/problems", headers={"Origin": "https://evil.example"})
    assert not [k for k in r.headers if k.startswith("access-control-")]


# ───────────── Idempotency-Key ─────────────


def test_same_key_runs_the_request_once(patient: Signed) -> None:
    c, h = patient
    h = {**h, "Idempotency-Key": "create-0001"}
    first, second = (c.post(f"{V1}/reports", json=DETAILS, headers=h) for _ in range(2))
    assert success(first) == success(second) and second.headers["idempotent-replay"] == "true"
    other = c.post(f"{V1}/reports", json={**DETAILS, "age": 41}, headers=h)
    failure(other, ErrorCode.CONFLICT)
    failure(
        c.post(f"{V1}/reports", json=DETAILS, headers={**h, "Idempotency-Key": "x"}),
        ErrorCode.VALIDATION_ERROR,
    )


def test_key_works_for_uploads_and_belongs_to_one_client(patient: Signed, doctor: Signed) -> None:
    c, h = patient
    h = {**h, "Idempotency-Key": "upload-0001"}
    pdf = (REPORTS / "sample-lab.pdf").read_bytes()
    # Each call gets a new multipart boundary; it is still the same request.
    urls = [
        success(c.post(f"{V1}/quick-report", files={"file": ("a.pdf", pdf, "application/pdf")}, headers=h))[
            "url"
        ]
        for _ in range(2)
    ]
    assert urls[0] == urls[1]
    _user("contract2@test.local", Role.PATIENT)
    c2, tok2 = _client("contract2@test.local")
    h2 = {"X-CSRF-Token": tok2, "Idempotency-Key": "upload-0001"}
    mine = success(
        c2.post(f"{V1}/quick-report", files={"file": ("a.pdf", pdf, "application/pdf")}, headers=h2)
    )
    assert mine["url"] != urls[0]


def test_a_failed_request_can_be_retried_with_its_key(
    doctor: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    c, h = doctor
    h = {**h, "Idempotency-Key": "review-0001"}
    failure(c.post(f"{V1}/reviews", json=REVIEW, headers=h), ErrorCode.SERVICE_UNAVAILABLE)
    use_ai(monkeypatch, MeteredGen(), FakeJudge(judge_ok()))
    success(c.post(f"{V1}/reviews", json=REVIEW, headers=h))


# ───────────── nothing internal in the pages, logs or bundle ─────────────


def test_pages_and_scripts_do_not_name_the_provider(patient: Signed, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    monkeypatch.setattr("app.routers.pages.reports.REACT_HOME", Path("/not-built"))
    c, h = patient
    url = success(c.post(f"{V1}/quick-report", data={"text": "TSH 13.4"}, headers=h))["url"]
    for page in ("/", "/?mode=wizard", "/reports", url):
        r = c.get(page)
        assert r.status_code == 200
        assert not re.search(r"anthropic|claude|openai|msg_|sk-ant", r.text, re.I), page
    root = Path(__file__).parents[2]
    for f in [*(root / "src/app/static/js").glob("*.js"), *(root / "frontend/src").rglob("*.ts*")]:
        assert not re.search(
            r"anthropic|claude|openai|sk-ant|https?://(?!www\.w3\.org)", f.read_text(), re.I
        ), f
    inspector = c.get("/static/js/ai-inspector.js")
    assert inspector.status_code == 404  # the developer tool is not served unless it is switched on


def test_logs_carry_the_request_id_and_mask_people(patient: Signed) -> None:
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(ExtraFormatter("%(asctime)s %(levelname)s %(message)s"))
    tokens = begin("req_1234567890abcdef")
    try:
        keep_private("Asha Verma")
        rec = logging.LogRecord("x", 20, "", 0, "call asha verma on +91 98765 43210", None, None)
        rec.to, rec.ref, rec.ms = "asha@example.com", "AGL-2026-515739", 17486
        handler.emit(rec)
    finally:
        end(tokens)
    line = buf.getvalue()
    assert "requestId='req_1234567890abcdef'" in line and "AGL-2026-515739" in line and "ms=17486" in line
    assert re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", line)
    for private in ("verma", "98765", "43210", "asha@"):
        assert private not in line.lower()
    assert (
        mask("9876543210") == mask("09876543210") == "[masked]" and mask("1765432109876") == "1765432109876"
    )
    access = logging.LogRecord("a", 20, "", 0, "%s %s %s", ("ip", "GET", "/lis?q=Asha"), None)
    _NoQueryString().filter(access)
    assert access.getMessage() == "ip GET /lis"


def test_openapi_file_matches_the_code() -> None:
    root = Path(__file__).parents[2]
    sys.path.insert(0, str(root / "scripts"))
    import openapi_spec

    assert openapi_spec.SPEC.read_text(encoding="utf-8") == openapi_spec.text(), "run: make openapi"
    spec = openapi_spec.build()
    for path, ops in spec["paths"].items():
        assert path.startswith(V1)
        for op in ops.values():
            for status, resp in op["responses"].items():
                ref = resp["content"]["application/json"]["schema"]["$ref"]
                assert ("Success_" in ref) if status.startswith("2") else ref.endswith("/Failure"), (
                    path,
                    status,
                )
    assert set(spec["components"]["schemas"]["ErrorCode"]["enum"]) == {c.value for c in ErrorCode}
