"""Anthropic Claude provider (AI_PROVIDER=anthropic). Server-side; never logs prompts, outputs or the key.

Same `complete(messages) -> str` surface as the ChatClient protocol, so `call_json` validates the JSON
(and retries once with the validation error).

Claude Opus 5.5 notes:
- Thinking is always on; `output_config.effort` controls how much it thinks (low for copy tasks).
- Sampling parameters (temperature/seed) are not accepted. Determinism comes from the per-report
  cache (`Consultation` row, keyed by input hash): re-rendering never calls the model again.
- Server-side refusal fallback is enabled (`fallbacks="default"`), so a safety decline is retried on
  another model inside the same call; if the whole chain declines we raise and the static fallback
  content is used.
"""

import re
import threading
import time
from typing import Any, cast

from anthropic.types.beta import BetaMessageParam, BetaOutputConfigParam

from app.core.config import get_settings
from app.services.ai.monitoring.inspector import inspector_enabled, mask_headers
from app.services.ai.monitoring.usage import UsageMeter, anthropic_tokens

FALLBACK_BETA = "server-side-fallback-2026-07-01"
_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.S)


class AnthropicRefusal(RuntimeError):
    """The model (and its fallback) declined the request."""


def _http_info(request: Any, response: Any, t0: float) -> dict[str, Any]:
    """Method, URL, masked request headers, status, response headers, request id and time of one exchange."""
    headers = dict(response.headers) if response is not None else {}
    return {
        "method": request.method,
        "url": str(request.url),
        "request_headers": mask_headers(request.headers),
        "status_code": response.status_code if response is not None else None,
        "response_headers": mask_headers(headers),
        "request_id": headers.get("request-id"),
        "elapsed_ms": int((time.monotonic() - t0) * 1000),
    }


def _json_text(text: str) -> str:
    """Claude sometimes wraps JSON in a ``` fence; return the bare JSON text."""
    m = _FENCE.match(text)
    return m.group(1) if m else text.strip()


def reply_text(content: Any) -> str:
    """The reply's text, whether each text block's `text` is a string or an already-parsed object."""
    import json

    parts: list[str] = []
    for b in content or []:
        btype = b.get("type") if isinstance(b, dict) else getattr(b, "type", None)
        if btype != "text":
            continue
        t = b.get("text") if isinstance(b, dict) else getattr(b, "text", None)
        parts.append(t if isinstance(t, str) else json.dumps(t, ensure_ascii=False))
    return "".join(parts)


class AnthropicChat:
    def __init__(
        self,
        *,
        timeout: float | None = None,
        effort: str | None = None,
        model: str | None = None,
        max_tokens: int | None = None,
        output_schema: dict[str, Any] | None = None,
        cache_system: bool = False,
        server_fallback: bool = True,
    ) -> None:
        from anthropic import Anthropic

        s = get_settings()
        if not s.anthropic_enabled or s.anthropic_api_key is None:
            raise RuntimeError("ANTHROPIC_API_KEY not configured")
        self._client = Anthropic(
            api_key=s.anthropic_api_key.get_secret_value(),
            timeout=timeout or s.ai_timeout_seconds,
            max_retries=0,  # call_json/_transport own the retry policy
        )
        self.model = model or s.anthropic_model
        self.effort = effort or s.anthropic_effort
        self.max_tokens = max_tokens or s.anthropic_max_tokens
        # Structured output: the API enforces this JSON schema on the reply (output_config.format).
        self.output_schema = output_schema
        self.cache_system = cache_system  # mark the (fixed) system prompt with cache_control
        # Server-side refusal fallback (betas + fallbacks). Off for the judge: its request carries only
        # model, max_tokens, system, messages and output_config; a refusal fails closed (advice held).
        self.server_fallback = server_fallback
        self.meter = UsageMeter()  # tokens per request → ai_usage table
        self._last = threading.local()  # last raw response per thread (dev-only AI inspector)

    def request_body(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        """The exact request body sent to the Messages API (the key travels in a header, never here)."""
        text = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        output_config: dict[str, Any] = {"effort": self.effort}
        schema = getattr(self, "output_schema", None)
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        else:  # the schema is in the prompt: ask for bare JSON
            text += "\n\nReturn only the JSON object: no prose, no Markdown fences."
        system: str | list[dict[str, Any]] = text
        if getattr(self, "cache_system", False):
            system = [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": [
                {"role": m["role"], "content": m["content"]}
                for m in messages
                if m["role"] in ("user", "assistant")
            ],
            "output_config": output_config,
        }
        if getattr(self, "server_fallback", True):
            body["betas"], body["fallbacks"] = [FALLBACK_BETA], "default"
        return body

    def take_exchange(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """The last raw response and HTTP details in this thread (dev-only AI inspector), and forget them."""
        out = (getattr(self._last, "response", None), getattr(self._last, "http", None))
        self._last.response = self._last.http = None
        return out

    def _create(self, body: dict[str, Any]) -> Any:
        kwargs: dict[str, Any] = {
            "model": body["model"],
            "max_tokens": body["max_tokens"],
            "system": body["system"],
            "messages": [cast(BetaMessageParam, m) for m in body["messages"]],
            "output_config": cast(BetaOutputConfigParam, body["output_config"]),
        }
        if "betas" in body:
            kwargs["betas"], kwargs["fallbacks"] = body["betas"], body["fallbacks"]
        if not inspector_enabled():
            return self._client.beta.messages.create(**kwargs)
        # Same single request, read through the raw response so the inspector sees the real HTTP exchange.
        from anthropic import APIStatusError

        t0 = time.monotonic()
        try:
            raw = self._client.beta.messages.with_raw_response.create(**kwargs)
        except APIStatusError as e:
            self._last.http = _http_info(e.response.request, e.response, t0)
            try:
                self._last.response = e.response.json()
            except Exception:
                self._last.response = {"body": e.response.text[:4000]}
            raise
        except Exception as e:  # timeout / connection: no HTTP response
            self._last.http = {
                "method": "POST",
                "url": str(self._client.base_url) + "v1/messages",
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
                "error": type(e).__name__,
            }
            raise
        resp = raw.parse()
        self._last.http = _http_info(raw.http_request, raw.http_response, t0)
        self._last.response = resp.to_dict()
        return resp

    def complete(self, messages: list[dict[str, str]]) -> str:
        resp = self._create(self.request_body(messages))
        self.meter.add(anthropic_tokens(resp))  # counted even when declined: the tokens were used
        if resp.stop_reason == "refusal":
            raise AnthropicRefusal("model declined the request")
        return _json_text(reply_text(resp.content))
