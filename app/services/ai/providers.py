"""The AI provider: Anthropic Claude, the only one this app uses.

The app, the value reader and `make ai-check` all build their client through `provider()`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from app.config import Settings
from app.services.ai.client import ChatClient

Purpose = Literal["consultation", "extract", "judge"]


@dataclass(frozen=True)
class Provider:
    name: str
    key_env: str  # the .env.local variable that holds this provider's key
    build: Callable[[Settings, Purpose], ChatClient]


def _anthropic(s: Settings, purpose: Purpose) -> ChatClient:
    from app.services.ai.anthropic_chat import AnthropicChat  # optional dependency, imported on use

    if purpose == "extract":
        return AnthropicChat(timeout=s.anthropic_timeout_seconds, effort=s.anthropic_extract_effort)
    if purpose == "judge":  # the independent evaluator: its own model, never the generator's
        return AnthropicChat(timeout=s.ai_judge_timeout_seconds, effort="low", model=s.ai_judge_model)
    return AnthropicChat(timeout=s.anthropic_consultation_timeout_seconds, effort=s.anthropic_effort)


PROVIDERS: dict[str, Provider] = {
    "anthropic": Provider("anthropic", "ANTHROPIC_API_KEY", _anthropic),
}


def provider(s: Settings) -> Provider:
    return PROVIDERS[s.ai_provider]
