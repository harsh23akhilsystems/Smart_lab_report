"""The AI providers, in one table. To add a provider: write its ChatClient, add its settings to
app/config.py (`AI_PROVIDERS` + key/model fields) and add one `Provider` row below. Nothing else changes:
the app, the value reader and `make ai-check` all build their client from this table.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from app.config import Settings
from app.services.ai.client import ChatClient, GroqChat, OpenAIChat

Purpose = Literal["consultation", "extract"]


@dataclass(frozen=True)
class Provider:
    name: str
    key_env: str  # the .env.local variable that holds this provider's key
    build: Callable[[Settings, Purpose], ChatClient]


def _anthropic(s: Settings, purpose: Purpose) -> ChatClient:
    from app.services.ai.anthropic_chat import AnthropicChat  # optional dependency, imported on use

    if purpose == "extract":
        return AnthropicChat(timeout=s.anthropic_timeout_seconds, effort=s.anthropic_extract_effort)
    return AnthropicChat(timeout=s.anthropic_consultation_timeout_seconds, effort=s.anthropic_effort)


def _openai(s: Settings, purpose: Purpose) -> ChatClient:
    if purpose == "extract":
        return OpenAIChat(reasoning_effort=s.ai_extract_reasoning_effort or None)
    return OpenAIChat(
        timeout=s.ai_consultation_timeout_seconds,
        reasoning_effort=s.ai_consultation_reasoning_effort or None,
    )


def _groq(s: Settings, purpose: Purpose) -> ChatClient:
    return GroqChat() if purpose == "extract" else GroqChat(timeout=s.groq_consultation_timeout_seconds)


PROVIDERS: dict[str, Provider] = {
    p.name: p
    for p in (
        Provider("anthropic", "ANTHROPIC_API_KEY", _anthropic),
        Provider("openai", "OPENAI_API_KEY", _openai),
        Provider("groq", "GROQ_API_KEY", _groq),
    )
}


def provider(s: Settings) -> Provider:
    return PROVIDERS[s.ai_provider]
