"""The AI provider: Anthropic Claude, the only one this app uses.

The app, the value reader and `make ai-check` all build their client through `provider()`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from app.core.config import Settings
from app.services.ai.providers.client import ChatClient

Purpose = Literal["consultation", "extract", "judge"]


@dataclass(frozen=True)
class Provider:
    name: str
    key_env: str  # the .env.local variable that holds this provider's key
    build: Callable[[Settings, Purpose], ChatClient]


def _anthropic(s: Settings, purpose: Purpose) -> ChatClient:
    from app.services.ai.providers.anthropic_chat import AnthropicChat  # optional dependency, imported on use

    if purpose == "extract":
        return AnthropicChat(timeout=s.anthropic_timeout_seconds, effort=s.anthropic_extract_effort)
    if purpose == "judge":  # the independent evaluator: its own model, never the generator's
        from app.services.ai.evaluation.llm_judge import JUDGE_EFFORT, JUDGE_JSON_SCHEMA, JUDGE_MAX_TOKENS

        return AnthropicChat(
            timeout=s.ai_judge_timeout_seconds,
            effort=JUDGE_EFFORT,
            model=s.ai_judge_model,
            max_tokens=JUDGE_MAX_TOKENS,
            output_schema=JUDGE_JSON_SCHEMA,
            cache_system=True,
            server_fallback=False,
        )
    return AnthropicChat(timeout=s.anthropic_consultation_timeout_seconds, effort=s.anthropic_effort)


PROVIDERS: dict[str, Provider] = {
    "anthropic": Provider("anthropic", "ANTHROPIC_API_KEY", _anthropic),
}


def provider(s: Settings) -> Provider:
    return PROVIDERS[s.ai_provider]
