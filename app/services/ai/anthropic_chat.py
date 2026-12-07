"""Anthropic Claude provider (AI_PROVIDER=anthropic). Server-side; never logs prompts, outputs or the key.

Same `complete(messages) -> str` surface as OpenAIChat/GroqChat, so `call_json` validates the JSON
(and retries once with the validation error) exactly as for the other providers.

Claude Opus 5.5 notes:
- Thinking is always on; `output_config.effort` controls how much it thinks (low for copy tasks).
- Sampling parameters (temperature/seed) are not accepted. Determinism comes from the per-report
  cache (`Consultation` row, keyed by input hash): re-rendering never calls the model again.
- Server-side refusal fallback is enabled (`fallbacks="default"`), so a safety decline is retried on
  another model inside the same call; if the whole chain declines we raise and the static fallback
  content is used.
"""

import re
from typing import cast

from anthropic.types.beta import BetaMessageParam, BetaOutputConfigParam

from app.config import get_settings
from app.services.ai.usage import UsageMeter, anthropic_tokens

FALLBACK_BETA = "server-side-fallback-2026-07-01"
_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.S)


class AnthropicRefusal(RuntimeError):
    """The model (and its fallback) declined the request."""


def _json_text(text: str) -> str:
    """Claude sometimes wraps JSON in a ``` fence; return the bare JSON text."""
    m = _FENCE.match(text)
    return m.group(1) if m else text.strip()


class AnthropicChat:
    def __init__(self, *, timeout: float | None = None, effort: str | None = None) -> None:
        from anthropic import Anthropic

        s = get_settings()
        if not s.anthropic_enabled or s.anthropic_api_key is None:
            raise RuntimeError("ANTHROPIC_API_KEY not configured")
        self._client = Anthropic(
            api_key=s.anthropic_api_key.get_secret_value(),
            timeout=timeout or s.ai_timeout_seconds,
            max_retries=0,  # call_json/_transport own the retry policy
        )
        self.model = s.anthropic_model
        self.effort = effort or s.anthropic_effort
        self.max_tokens = s.anthropic_max_tokens
        self.meter = UsageMeter()  # tokens per request → ai_usage table

    def complete(self, messages: list[dict[str, str]]) -> str:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        system += "\n\nReturn only the JSON object: no prose, no Markdown fences."
        turns = [
            cast(BetaMessageParam, {"role": m["role"], "content": m["content"]})
            for m in messages
            if m["role"] in ("user", "assistant")
        ]
        resp = self._client.beta.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=turns,
            output_config=cast(BetaOutputConfigParam, {"effort": self.effort}),
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        self.meter.add(anthropic_tokens(resp))  # counted even when declined: the tokens were used
        if resp.stop_reason == "refusal":
            raise AnthropicRefusal("model declined the request")
        text = "".join(b.text for b in resp.content if b.type == "text")
        return _json_text(text)
