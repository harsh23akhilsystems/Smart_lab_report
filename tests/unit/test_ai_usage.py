"""Token usage: every AI request's input/output tokens are saved in ai_usage, linked to its report."""

import json
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel, SecretStr
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import AIUsage, Role, User
from app.security import hash_password
from app.services.ai import service, usage
from app.services.ai.client import call_json
from app.services.ai.usage import Tokens, UsageMeter, anthropic_tokens, openai_tokens


class MeteredAI:
    """Fake provider: answers in order (last answer repeats) and reports 100 in / 20 out per response."""

    model = "fake-model"

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.meter = UsageMeter()

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.meter.add(Tokens(input=100, output=20, cached_input=40, requests=1, model="fake-model"))
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class _Ok(BaseModel):
    ok: bool


def test_provider_usage_is_normalised() -> None:
    anthropic = SimpleNamespace(
        model="claude-opus-5-5",
        usage=SimpleNamespace(
            input_tokens=50, output_tokens=900, cache_read_input_tokens=1000, cache_creation_input_tokens=200
        ),
    )
    # Anthropic counts cache reads/writes apart from input_tokens: all of them are input.
    assert anthropic_tokens(anthropic) == Tokens(1250, 900, 1000, 1, "claude-opus-5-5")
    openai = SimpleNamespace(
        model="gpt",
        usage=SimpleNamespace(
            prompt_tokens=300, completion_tokens=40, prompt_tokens_details=SimpleNamespace(cached_tokens=128)
        ),
    )
    assert openai_tokens(openai) == Tokens(300, 40, 128, 1, "gpt")
    assert openai_tokens(SimpleNamespace(usage=None)) == Tokens(requests=1)  # Groq without details


def test_call_json_counts_the_corrective_retry_too() -> None:
    res = call_json(MeteredAI("not json", '{"ok": true}'), [{"role": "user", "content": "x"}], _Ok)
    assert res.outcome == "retry_ok"
    assert res.tokens == Tokens(input=200, output=40, cached_input=80, requests=2, model="fake-model")
    # a client without a meter (tests, older fakes) → zero tokens, nothing breaks
    plain = SimpleNamespace(complete=lambda m: '{"ok": true}')
    assert call_json(plain, [], _Ok).tokens == Tokens()


def test_declined_anthropic_request_is_still_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.ai.anthropic_chat import AnthropicChat, AnthropicRefusal

    s = get_settings()
    monkeypatch.setattr(s, "ai_provider", "anthropic")
    monkeypatch.setattr(s, "anthropic_api_key", SecretStr("sk-ant-test-not-real"))
    c = AnthropicChat()
    resp = SimpleNamespace(
        stop_reason="refusal", content=[], model="m", usage=SimpleNamespace(input_tokens=7, output_tokens=3)
    )
    monkeypatch.setattr(c._client.beta.messages, "create", lambda **kw: resp)
    with pytest.raises(AnthropicRefusal):
        c.complete([{"role": "user", "content": "U"}])
    assert c.meter.take() == Tokens(7, 3, 0, 1, "m")


def _user(db: Any) -> User:
    u = db.scalar(select(User).where(User.email == "usage@test.local"))
    if u is None:
        u = User(email="usage@test.local", name="U", role=Role.PATIENT, password_hash=hash_password("x" * 12))
        db.add(u)
        db.commit()
    return u


def test_quick_report_saves_tokens_per_request(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.quick import build_quick_report

    reader = MeteredAI(
        json.dumps({"results": [{"test": "Vitamin B12", "code": "B12", "value": "150", "unit": "pg/mL"}]})
    )
    adviser = MeteredAI("{}")  # never valid advice → retry → static fallback, tokens still spent
    monkeypatch.setattr(service, "default_client", lambda purpose="consultation": adviser)
    with SessionLocal() as db:
        res = build_quick_report(
            db,
            _user(db),
            details={"name": "", "age": 51, "gender": "female", "problems": None},
            file=None,
            text="TSH 9.1\nSerum cobalamin level ..... 150 pg/mL (usage-test)",
            client=reader,
        )
        rows = db.scalars(select(AIUsage).where(AIUsage.report_id == res.report.id)).all()
        extract = [r for r in rows if r.purpose == "extract"]
        advice = [r for r in rows if r.purpose == "consultation"]
        assert len(extract) == 1 and extract[0].input_tokens == 100 and extract[0].output_tokens == 20
        assert len(advice) == len(
            service._advice_jobs(service.consultation_input_for(res.report, _rules(res)))
        )
        assert any(r.outcome == "fallback" for r in advice)  # "{}" is not valid for every part
        for r in advice:  # a part that failed validation also paid for its corrective retry
            n = 1 if r.outcome == "ok" else 2
            assert (r.requests, r.input_tokens, r.output_tokens, r.cached_input_tokens) == (
                n,
                100 * n,
                20 * n,
                40 * n,
            )
            assert r.model == "fake-model" and r.part
        assert {r.provider for r in rows} == {get_settings().ai_provider}
        db.rollback()


def _rules(res: Any) -> Any:
    from app.services.rules.models import RulesResult

    return RulesResult.model_validate(res.report.rules_snapshot)


def test_nothing_recorded_outside_a_tracked_block() -> None:
    res = call_json(MeteredAI('{"ok": true}'), [], _Ok)
    usage.record("extract", None, res)  # no ledger → ignored
    with usage.track() as calls:
        usage.record("extract", None, res)
    assert len(calls) == 1 and calls[0].tokens.total == 120


def test_mongo_report_trace_gets_token_totals() -> None:
    from scripts.mongo_sync import _ai_tokens

    calls = [
        {"purpose": "extract", "model": "m", "input_tokens": 10, "output_tokens": 2, "requests": 1},
        {"purpose": "consultation", "model": "m", "input_tokens": 30, "output_tokens": 8, "requests": 2},
    ]
    t = _ai_tokens(calls)
    assert (t["input"], t["output"], t["requests"]) == (40, 10, 3)
    assert t["by_purpose"]["consultation"]["output"] == 8 and t["models"] == ["m"]
