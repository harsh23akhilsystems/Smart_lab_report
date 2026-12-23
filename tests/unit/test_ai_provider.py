"""AI provider selection (Anthropic Claude, the only provider) and its request shape."""

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from app.core.config import get_settings
from app.services.ai.advice.service import default_client


def test_no_key_means_no_ai_client(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "anthropic_api_key", None)
    assert s.ai_provider == "anthropic" and not s.ai_enabled
    assert default_client() is None  # → built-in reader + static fallback advice


def test_log_format_shows_extra_fields() -> None:
    import logging

    from app.core.logging_setup import ExtraFormatter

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
    from app.services.ai.providers.anthropic_chat import AnthropicChat

    s = _anthropic(monkeypatch)
    extract, advice = default_client("extract"), default_client()
    assert isinstance(extract, AnthropicChat) and isinstance(advice, AnthropicChat)
    assert s.ai_enabled and s.ai_model == "claude-opus-5-5" == advice.model
    assert extract.effort == "low" and advice.effort == "low"
    assert advice._client.timeout == s.anthropic_consultation_timeout_seconds
    assert advice._client.max_retries == 0  # our own retry policy only


def test_anthropic_request_shape_and_json_unwrap(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.ai.providers.anthropic_chat import AnthropicChat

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
    assert seen["fallbacks"] == "default" and seen["output_config"] == {"effort": "low"}


def test_anthropic_refusal_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.ai.providers.anthropic_chat import AnthropicChat, AnthropicRefusal

    _anthropic(monkeypatch)
    c = AnthropicChat()
    monkeypatch.setattr(
        c._client.beta.messages,
        "create",
        lambda **kw: SimpleNamespace(stop_reason="refusal", content=[]),
    )
    with pytest.raises(AnthropicRefusal):
        c.complete([{"role": "user", "content": "U"}])
