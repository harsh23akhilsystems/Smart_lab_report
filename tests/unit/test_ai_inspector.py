"""Dev-only AI inspector: exact request bodies + raw responses, development only, never for patients."""

import json
import re
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.core.db import SessionLocal
from app.main import app
from app.models import Role, User
from app.routers.pages import reports as pages
from app.services.ai.monitoring import inspector
from app.services.ai.providers.client import call_json
from app.services.local_users import ensure_local_users


class _Out(BaseModel):
    ok: bool


class _FakeChat:
    """Answers with the given texts in turn; exposes the same inspector hooks as AnthropicChat."""

    model = "fake-model"

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self._last: dict[str, Any] | None = None

    def request_body(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        return {"model": self.model, "messages": messages}

    def take_exchange(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        r, self._last = self._last, None
        return r, {"method": "POST", "status_code": 200}

    def complete(self, messages: list[dict[str, str]]) -> str:
        text = self.answers.pop(0)
        self._last = {"stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}
        return text


@pytest.fixture
def inspector_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    s = get_settings()
    monkeypatch.setattr(s, "app_env", "development")
    monkeypatch.setattr(s, "ai_inspector", True)
    inspector.clear()
    yield
    inspector.clear()


MSGS = [{"role": "system", "content": "rules"}, {"role": "user", "content": "{}"}]


def test_off_by_default_outside_development() -> None:
    assert not get_settings().inspector_on  # tests run as app_env=test
    res = call_json(_FakeChat('{"ok": true}'), MSGS, _Out)
    assert res.outcome == "ok" and res.exchanges == []


def test_records_each_request_including_the_corrective_retry(inspector_on: None) -> None:
    res = call_json(_FakeChat('{"wrong": 1}', '{"ok": true}'), MSGS, _Out)
    assert res.outcome == "retry_ok" and len(res.exchanges) == 2
    first, retry = res.exchanges
    assert first.request == {"model": "fake-model", "messages": MSGS}
    assert first.response is not None and first.response["content"][0]["text"] == '{"wrong": 1}'
    assert "failed validation" in retry.request["messages"][-1]["content"]


def test_never_on_outside_development() -> None:
    assert not Settings(app_env="production", ai_inspector=True).inspector_on  # type: ignore[call-arg]
    assert not Settings(app_env="development", auth_disabled=True).inspector_on  # type: ignore[call-arg]
    assert not Settings(app_env="development", auth_disabled=True, ai_inspector=False).inspector_on  # type: ignore[call-arg]
    s = Settings(
        app_env="production",
        ai_inspector=True,
        secret_key="x" * 40,  # type: ignore[arg-type]
        app_base_url="https://example.com",
    )  # type: ignore[call-arg]
    with pytest.raises(RuntimeError, match="AI_INSPECTOR"):
        s.validate_for_production()


def _switch(c: TestClient, role: str) -> None:
    tok = re.search(r'name="csrf-token" content="([^"]+)"', c.get("/").text).group(1)  # type: ignore[union-attr]
    c.post("/switch-role", data={"role": role, "csrf_token": tok}, follow_redirects=False)


def test_panel_and_route_for_staff_only(inspector_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "auth_disabled", True)
    monkeypatch.setattr(s, "demo_mode", True)
    with SessionLocal() as db:
        ensure_local_users(db)
    c = TestClient(app)
    _switch(c, "staff")
    tok = re.search(r'name="csrf-token" content="([^"]+)"', c.get("/").text).group(1)  # type: ignore[union-attr]
    page = c.post("/demo/sample-report", data={"csrf_token": tok})
    report_id = str(page.url).rstrip("/").split("/report/")[1].split("?")[0]
    exch = inspector.Exchange(request={"model": "m", "messages": MSGS}, response={"content": []})
    inspector.save(report_id, [inspector.InspectedCall("judge", None, "ok", 1234, [exch])])

    assert 'id="ai-inspector"' in c.get(f"/report/{report_id}").text
    data = c.get(f"/report/{report_id}/ai-calls").json()
    assert data["calls"][0]["purpose"] == "judge"
    assert data["calls"][0]["attempts"][0]["request"]["messages"] == MSGS
    assert "x-api-key" not in json.dumps(data).lower()

    patient = User(email="p@x", password_hash="", name="P", role=Role.PATIENT)
    assert pages._may_inspect(patient)  # sign-in off: every "View as" role is the developer
    monkeypatch.setattr(s, "auth_disabled", False)  # real sign-in: a patient never sees AI responses
    assert not pages._may_inspect(patient)
    assert pages._may_inspect(User(email="s@x", password_hash="", name="S", role=Role.STAFF))
    monkeypatch.setattr(s, "auth_disabled", True)

    monkeypatch.setattr(s, "ai_inspector", False)
    _switch(c, "staff")
    assert c.get(f"/report/{report_id}/ai-calls").status_code == 404
    assert 'id="ai-inspector"' not in c.get(f"/report/{report_id}").text


def test_rebuilds_requests_when_memory_is_empty(inspector_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """After a restart/reload the boxes still show each request (rebuilt exactly) and the saved advice."""
    from app.services.ai.advice.service import active_consultation
    from app.services.ai.monitoring.inspector_rebuild import rebuilt_calls

    s = get_settings()
    monkeypatch.setattr(s, "auth_disabled", True)
    monkeypatch.setattr(s, "demo_mode", True)
    with SessionLocal() as db:
        ensure_local_users(db)
    c = TestClient(app)
    _switch(c, "staff")
    tok = re.search(r'name="csrf-token" content="([^"]+)"', c.get("/").text).group(1)  # type: ignore[union-attr]
    page = c.post("/demo/sample-report", data={"csrf_token": tok})
    report_id = str(page.url).rstrip("/").split("/report/")[1].split("?")[0]
    assert c.get(f"/report/{report_id}/ai-calls").json() == {"calls": [], "rebuilt": False}  # fallback advice

    with SessionLocal() as db:  # pretend the saved advice was written by the AI
        cons = active_consultation(db, report_id)
        assert cons is not None
        cons.is_fallback = False
        db.commit()
    data = c.get(f"/report/{report_id}/ai-calls").json()
    assert data["rebuilt"] is True and len(data["calls"]) >= 7
    first = data["calls"][0]["attempts"][0]
    assert first["request"]["messages"][0]["role"] == "system" and "saved_advice" in first["response"]
    with SessionLocal() as db:
        from app.models import Report

        report = db.get(Report, report_id)
        assert report is not None and len(rebuilt_calls(db, report)) == len(data["calls"])


# --- The real Anthropic SDK path over a mocked HTTP transport: real headers, status, request id. ---

KEY = "sk-ant-test-0123456789abcdef"


def _chat(handler: Any) -> Any:
    import threading

    import httpx2 as httpx
    from anthropic import Anthropic

    from app.services.ai.monitoring.usage import UsageMeter
    from app.services.ai.providers.anthropic_chat import AnthropicChat

    chat = object.__new__(AnthropicChat)
    chat._client = Anthropic(
        api_key=KEY, http_client=httpx.Client(transport=httpx.MockTransport(handler)), max_retries=0
    )
    chat.model, chat.effort, chat.max_tokens = "claude-test", "low", 100
    chat.meter, chat._last = UsageMeter(), threading.local()
    return chat


def _message(text: str) -> dict[str, Any]:
    return {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-test",
        "content": [{"type": "text", "text": text}], "stop_reason": "end_turn", "stop_sequence": None,
        "usage": {"input_tokens": 5, "output_tokens": 3},
    }  # fmt: skip


def test_real_http_exchange_success(inspector_on: None) -> None:
    import httpx2 as httpx

    sent: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        sent.append(req)
        return httpx.Response(200, json=_message('{"ok": true}'), headers={"request-id": "req_abc123"})

    res = call_json(_chat(handler), MSGS, _Out)
    assert res.outcome == "ok" and len(sent) == 1  # one request: the inspector adds no API call
    ex = res.exchanges[0]
    assert ex.state == "ok" and ex.http["method"] == "POST" and ex.http["url"].endswith("/v1/messages")
    assert ex.http["status_code"] == 200 and ex.http["request_id"] == "req_abc123"
    assert isinstance(ex.http["elapsed_ms"], int)
    assert ex.response is not None and ex.response["content"][0]["text"] == '{"ok": true}'
    assert json.loads(sent[0].content)["model"] == ex.request["model"]  # the body shown = the body sent
    shown = json.dumps(ex.http)
    assert KEY not in shown and KEY[:8] not in shown  # no part of the key is shown
    auth = {k: v for k, v in ex.http["request_headers"].items() if k in ("authorization", "x-api-key")}
    assert auth and all(v.endswith("••••(masked)") for v in auth.values())
    assert KEY in sent[0].headers.get("authorization", "") + sent[0].headers.get(
        "x-api-key", ""
    )  # sent for real


def test_real_http_failure_shows_status_and_error_body(inspector_on: None) -> None:
    import httpx2 as httpx

    err = {"type": "error", "error": {"type": "invalid_request_error", "message": "max_tokens too large"}}

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json=err, headers={"request-id": "req_bad"})

    res = call_json(_chat(handler), MSGS, _Out)
    assert res.outcome == "fallback"
    ex = res.exchanges[0]
    assert ex.state == "error" and ex.http["status_code"] == 400 and ex.http["request_id"] == "req_bad"
    assert ex.response == err and ex.error is not None and ex.error.startswith("BadRequestError")
    assert res.inspected is not None and res.inspected.outcome == "fallback"


def test_invalid_reply_shows_the_validation_error(inspector_on: None) -> None:
    res = call_json(_FakeChat("not json", '{"ok": "maybe"}'), MSGS, _Out)
    assert res.outcome == "fallback" and len(res.exchanges) == 2
    first, retry = res.exchanges
    assert (
        first.state == "error"
        and first.validation_error is not None
        and "invalid JSON" in first.validation_error
    )
    assert retry.validation_error is not None and "ok" in retry.validation_error


def test_calls_show_live_while_in_flight_and_each_run_is_kept(inspector_on: None) -> None:
    seen_states: list[str] = []

    class _Slow(_FakeChat):
        def complete(self, messages: list[dict[str, str]]) -> str:
            seen_states.extend(
                e["state"] for c in inspector.as_json(inspector.calls_for("r1")) for e in c["attempts"]
            )
            return super().complete(messages)

    with inspector.watching("r1"):
        call_json(_Slow('{"ok": true}'), MSGS, _Out)
    assert seen_states == ["pending"]  # shown before the response arrived
    with inspector.watching("r1"):
        call_json(_FakeChat('{"ok": true}'), MSGS, _Out)
    calls = inspector.as_json(inspector.calls_for("r1"))
    assert len(calls) == 2 and calls[0]["run"] != calls[1]["run"]
    assert all(c["attempts"][0]["state"] == "ok" and c["outcome"] == "ok" for c in calls)
    inspector.save("r1", [])  # the usage ledger saving the same calls does not duplicate them
    assert len(inspector.calls_for("r1")) == 2
