"""AI provider selection (OpenAI default) and resilience to unsupported model parameters."""

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.config import get_settings
from app.services.ai import client as client_mod
from app.services.ai.service import default_client


def test_no_key_means_no_ai_client() -> None:
    s = get_settings()
    assert s.ai_provider == "openai" and not s.ai_enabled
    assert default_client() is None  # → built-in reader + static fallback advice


def test_openai_selected_when_key_present(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "openai_api_key", SecretStr("sk-test-not-real"))
    monkeypatch.setattr(s, "openai_model", "gpt-6-luna")
    c = default_client()
    assert isinstance(c, client_mod.OpenAIChat) and c.model == "gpt-6-luna"
    assert s.ai_model == "gpt-6-luna"


def test_clients_tuned_per_purpose(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "openai_api_key", SecretStr("sk-test-not-real"))
    extract = default_client("extract")
    advice = default_client()
    assert isinstance(extract, client_mod.OpenAIChat) and isinstance(advice, client_mod.OpenAIChat)
    assert extract._params["reasoning_effort"] == "none"  # reading values needs no reasoning
    # reasoning off for the advice too, so the model accepts temperature 0.2 + seed (determinism)
    assert advice._params["reasoning_effort"] == "none"
    assert advice._params["temperature"] <= 0.2
    assert advice._client.timeout == s.ai_consultation_timeout_seconds  # long JSON must not time out
    assert extract._client.timeout == s.ai_timeout_seconds


def test_groq_still_selectable(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "ai_provider", "groq")
    monkeypatch.setattr(s, "groq_api_key", SecretStr("gsk-test-not-real"))
    assert isinstance(default_client(), client_mod.GroqChat)


def test_unsupported_params_are_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    from openai import BadRequestError

    s = get_settings()
    monkeypatch.setattr(s, "openai_api_key", SecretStr("sk-test-not-real"))
    monkeypatch.setattr(client_mod, "_UNSUPPORTED", {})
    chat = client_mod.OpenAIChat()
    calls: list[dict[str, Any]] = []

    def fake_create(**kw: Any) -> Any:
        calls.append(kw)
        if "temperature" in kw:
            req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
            resp = httpx.Response(400, request=req)
            raise BadRequestError(
                "Unsupported value: 'temperature' does not support 0.2", response=resp, body=None
            )
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))])

    monkeypatch.setattr(chat._client.chat.completions, "create", fake_create)
    assert chat.complete([{"role": "user", "content": "x"}]) == '{"ok": true}'
    assert "temperature" in calls[0] and "temperature" not in calls[1]
    assert calls[1]["response_format"] == {"type": "json_object"}  # other settings kept


def test_unsupported_params_remembered_across_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    """A client is built per request; the rejected param must not cost a failed call every time."""
    s = get_settings()
    monkeypatch.setattr(s, "openai_api_key", SecretStr("sk-test-not-real"))
    monkeypatch.setattr(client_mod, "_UNSUPPORTED", {(s.openai_model, None): {"temperature"}})
    assert "temperature" not in client_mod.OpenAIChat()._params
    assert "temperature" in client_mod.OpenAIChat(reasoning_effort="none")._params  # other key


def test_parallel_parts_share_param_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Another thread already dropped the rejected param: this request must resend at once,
    not treat the 400 as a transport error (which cost a backoff sleep and a warning)."""
    from openai import BadRequestError

    s = get_settings()
    monkeypatch.setattr(s, "openai_api_key", SecretStr("sk-test-not-real"))
    monkeypatch.setattr(client_mod, "_UNSUPPORTED", {})
    chat = client_mod.OpenAIChat()
    calls: list[dict[str, Any]] = []

    def fake_create(**kw: Any) -> Any:
        calls.append(kw)
        if "temperature" in kw:
            chat._params.pop("temperature", None)  # the parallel thread got there first
            req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
            raise BadRequestError(
                "Unsupported value: 'temperature'", response=httpx.Response(400, request=req), body=None
            )
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))])

    monkeypatch.setattr(chat._client.chat.completions, "create", fake_create)
    assert chat.complete([{"role": "user", "content": "x"}]) == "{}"
    assert len(calls) == 2 and "temperature" not in calls[1]


def test_bad_request_logs_api_param_and_message(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The real API error (param, code, message) is logged; the param comes from the API field."""
    from openai import BadRequestError

    s = get_settings()
    monkeypatch.setattr(s, "openai_api_key", SecretStr("sk-test-not-real"))
    monkeypatch.setattr(client_mod, "_UNSUPPORTED", {})
    chat = client_mod.OpenAIChat()
    msg = "Unsupported value: 'temperature' does not support 0.2 with this model. Only the default (1) value is supported."
    body = {
        "message": msg,
        "type": "invalid_request_error",
        "param": "temperature",
        "code": "unsupported_value",
    }
    calls: list[dict[str, Any]] = []

    def fake_create(**kw: Any) -> Any:
        calls.append(kw)
        if "temperature" in kw:
            req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
            raise BadRequestError(
                f"Error code: 400 - {msg}", response=httpx.Response(400, request=req), body=body
            )
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))])

    monkeypatch.setattr(chat._client.chat.completions, "create", fake_create)
    with caplog.at_level("INFO", logger="app.services.ai.client"):
        assert chat.complete([{"role": "user", "content": "x"}]) == "{}"
    bad = next(r for r in caplog.records if r.getMessage() == "ai.bad_request")
    assert bad.param == "temperature" and bad.code == "unsupported_value"  # type: ignore[attr-defined]
    assert "Only the default (1) value is supported" in bad.api_message  # type: ignore[attr-defined]
    assert bad.will_retry_without == ["temperature"]  # type: ignore[attr-defined]
    dropped = next(r for r in caplog.records if r.getMessage() == "ai.param_unsupported")
    assert dropped.param == "temperature" and dropped.value == 0.2  # type: ignore[attr-defined]
    assert "seed" in calls[1]  # only the rejected param is removed


def test_log_format_shows_extra_fields() -> None:
    import logging

    from app.logging_setup import ExtraFormatter

    rec = logging.LogRecord("app.x", logging.INFO, "", 0, "ai.param_unsupported", None, None)
    rec.param = "temperature"
    line = ExtraFormatter("%(name)s %(message)s").format(rec)
    assert line == "app.x ai.param_unsupported | param='temperature'"


def _anthropic(monkeypatch: pytest.MonkeyPatch) -> Any:
    s = get_settings()
    monkeypatch.setattr(s, "ai_provider", "anthropic")
    monkeypatch.setattr(s, "anthropic_api_key", SecretStr("sk-ant-test-not-real"))
    return s


def test_anthropic_selected_and_tuned_per_purpose(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.ai.anthropic_chat import AnthropicChat

    s = _anthropic(monkeypatch)
    extract, advice = default_client("extract"), default_client()
    assert isinstance(extract, AnthropicChat) and isinstance(advice, AnthropicChat)
    assert s.ai_enabled and s.ai_model == "claude-opus-5-5" == advice.model
    assert extract.effort == "low" and advice.effort == "medium"
    assert advice._client.timeout == s.anthropic_consultation_timeout_seconds
    assert advice._client.max_retries == 0  # our own retry policy only


def test_anthropic_request_shape_and_json_unwrap(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.ai.anthropic_chat import AnthropicChat

    _anthropic(monkeypatch)
    c = AnthropicChat()
    seen: dict[str, Any] = {}

    def fake_create(**kw: Any) -> Any:
        seen.update(kw)
        block = SimpleNamespace(type="text", text='```json\n{"ok": true}\n```')
        thinking = SimpleNamespace(type="thinking", thinking="")
        return SimpleNamespace(stop_reason="end_turn", content=[thinking, block])

    monkeypatch.setattr(c._client.beta.messages, "create", fake_create)
    out = c.complete([{"role": "system", "content": "SYS"}, {"role": "user", "content": "U"}])
    assert out == '{"ok": true}'
    assert seen["system"].startswith("SYS") and seen["messages"] == [{"role": "user", "content": "U"}]
    assert "temperature" not in seen  # Opus 5.5 rejects sampling params
    assert seen["fallbacks"] == "default" and seen["output_config"] == {"effort": "medium"}


def test_anthropic_refusal_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.ai.anthropic_chat import AnthropicChat, AnthropicRefusal

    _anthropic(monkeypatch)
    c = AnthropicChat()
    monkeypatch.setattr(
        c._client.beta.messages,
        "create",
        lambda **kw: SimpleNamespace(stop_reason="refusal", content=[]),
    )
    with pytest.raises(AnthropicRefusal):
        c.complete([{"role": "user", "content": "U"}])
