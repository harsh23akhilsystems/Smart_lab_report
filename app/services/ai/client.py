"""AI calls (OpenAI by default, Groq optional) with timeout, retry and strict validation.

Server-side only. ai-consultation.md §1, §5.

Never logs prompts, outputs or the key.
"""

import json
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from app.config import get_settings
from app.services.ai.usage import Tokens, UsageMeter, openai_tokens, take_tokens

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
Outcome = Literal["ok", "retry_ok", "fallback"]
MAX_TEMPERATURE = 0.2
SEED = 7


class ChatClient(Protocol):
    """Minimal chat surface we use (OpenAI / Groq) — lets tests inject a fake."""

    def complete(self, messages: list[dict[str, str]]) -> str: ...


class GroqChat:
    def __init__(self, *, timeout: float | None = None) -> None:
        from groq import Groq

        s = get_settings()
        if not s.groq_enabled or s.groq_api_key is None:
            raise RuntimeError("GROQ_API_KEY not configured")
        self._client = Groq(
            api_key=s.groq_api_key.get_secret_value(),
            timeout=timeout or s.groq_timeout_seconds,
            max_retries=0,
        )
        self.model = s.groq_model
        self.temperature = min(s.groq_temperature, MAX_TEMPERATURE)
        self.meter = UsageMeter()

    def complete(self, messages: list[dict[str, str]]) -> str:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "response_format": {"type": "json_object"},
            "seed": SEED,
        }
        resp = self._client.chat.completions.create(**kwargs)
        self.meter.add(openai_tokens(resp))
        return resp.choices[0].message.content or ""


# Params a model rejected, remembered for the whole process (a client is built per request, so
# without this every report paid one extra failed 400 round trip).
_UNSUPPORTED: dict[tuple[str, str | None], set[str]] = {}  # (model, reasoning_effort) → params


class OpenAIChat:
    """OpenAI chat completions in JSON mode.

    Some models do not accept `temperature`, `seed` or `response_format`; when the API rejects one of
    them we drop it and retry once (remembered for later calls). Output is still schema-validated.
    """

    def __init__(self, *, timeout: float | None = None, reasoning_effort: str | None = None) -> None:
        from openai import OpenAI

        s = get_settings()
        if not s.openai_enabled or s.openai_api_key is None:
            raise RuntimeError("OPENAI_API_KEY not configured")
        self._client = OpenAI(
            api_key=s.openai_api_key.get_secret_value(),
            base_url=s.openai_base_url or None,
            timeout=timeout or s.ai_timeout_seconds,
            max_retries=0,
        )
        self.model = s.openai_model
        self._params: dict[str, Any] = {
            "temperature": min(s.ai_temperature, MAX_TEMPERATURE),
            "seed": SEED,
            "response_format": {"type": "json_object"},
        }
        if reasoning_effort:
            self._params["reasoning_effort"] = reasoning_effort  # dropped if the model rejects it
        self._key = (self.model, reasoning_effort)
        self.meter = UsageMeter()
        for k in _UNSUPPORTED.get(self._key, ()):
            self._params.pop(k, None)

    def complete(self, messages: list[dict[str, str]]) -> str:
        from openai import BadRequestError

        # Snapshot: the advice parts share this client from parallel threads, so judge the 400
        # against the params THIS request sent (another thread may already have dropped them).
        sent = dict(self._params)
        try:
            resp = self._client.chat.completions.create(
                model=self.model,
                messages=messages,  # type: ignore[arg-type]
                **sent,
            )
            self.meter.add(openai_tokens(resp))
            return resp.choices[0].message.content or ""
        except BadRequestError as e:
            # The API names the rejected parameter in `param`; fall back to the message text.
            api_param = getattr(e, "param", None)
            msg = str(e).lower()
            dropped = [k for k in sent if k == api_param] or [k for k in sent if k in msg]
            log.warning(
                "ai.bad_request",
                extra={
                    "model": self.model,
                    "status": getattr(e, "status_code", 400),
                    "code": getattr(e, "code", None),
                    "param": api_param,
                    "api_message": _api_message(e),
                    "will_retry_without": dropped or None,
                },
            )
            if not dropped:
                raise
            for k in dropped:
                if self._params.pop(k, None) is not None:  # log once, not once per thread
                    log.info(
                        "ai.param_unsupported",
                        extra={
                            "model": self.model,
                            "param": k,
                            "value": sent[k],
                            "code": getattr(e, "code", None),
                        },
                    )
                _UNSUPPORTED.setdefault(self._key, set()).add(k)
            retry = {k: v for k, v in sent.items() if k not in dropped}
            resp = self._client.chat.completions.create(
                model=self.model,
                messages=messages,  # type: ignore[arg-type]  # plain role/content dicts
                **retry,
            )
            self.meter.add(openai_tokens(resp))
            return resp.choices[0].message.content or ""


def _api_message(e: Exception) -> str:
    """The provider's error text (about our request parameters; it never echoes the prompt)."""
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        inner = body.get("error", body)
        if isinstance(inner, dict) and inner.get("message"):
            return str(inner["message"])[:300]
    return str(getattr(e, "message", e))[:300]


@dataclass
class CallResult:
    value: BaseModel | None
    outcome: Outcome
    latency_ms: int
    error: str | None = None  # error type when outcome is "fallback" (e.g. APITimeoutError)
    tokens: Tokens = field(default_factory=Tokens)  # all API responses of this call, retries included


def _is_timeout(e: Exception) -> bool:
    # TimeoutError, httpx.*Timeout, openai/groq APITimeoutError
    return isinstance(e, TimeoutError) or "Timeout" in type(e).__name__


def _transport(client: ChatClient, messages: list[dict[str, str]]) -> str:
    """One call + one transport retry with jittered backoff.

    A timeout is not retried: the same request would take just as long again, doubling the wait
    before the static fallback.
    """
    try:
        return client.complete(messages)
    except Exception as e:  # network, 5xx, rate limit, timeout
        log.warning("ai.transport_error", extra={"error": type(e).__name__})
        if _is_timeout(e):
            raise
        time.sleep(0.5 + random.uniform(0, 0.25))  # noqa: S311 — jitter, not crypto
        return client.complete(messages)


def call_json(client: ChatClient, messages: list[dict[str, str]], model: type[T]) -> CallResult:
    """Call → parse → validate; on invalid output one corrective retry; else outcome=fallback.

    `tokens` on the result = every API response this call received (see app/services/ai/usage.py).
    """
    t0 = time.monotonic()
    take_tokens(client)  # start from zero in this thread

    def done(value: BaseModel | None, outcome: Outcome, error: str | None = None) -> CallResult:
        ms = int((time.monotonic() - t0) * 1000)
        return CallResult(value, outcome, ms, error, take_tokens(client))

    try:
        raw = _transport(client, messages)
    except Exception as e:
        log.warning("ai.unavailable", extra={"error": type(e).__name__})
        return done(None, "fallback", type(e).__name__)

    err = ""
    try:
        return done(model.model_validate(json.loads(raw)), "ok")
    except (json.JSONDecodeError, ValidationError) as e:
        err = _short_error(e)

    retry_msgs = [
        *messages,
        {"role": "assistant", "content": raw[:6000]},
        {
            "role": "user",
            "content": f"Your JSON failed validation: {err}. Return corrected JSON only.",
        },
    ]
    try:
        raw2 = _transport(client, retry_msgs)
        return done(model.model_validate(json.loads(raw2)), "retry_ok")
    except Exception as e:
        log.warning("ai.invalid_after_retry", extra={"error": type(e).__name__})
        return done(None, "fallback", "invalid_output:" + type(e).__name__)


def _short_error(e: Exception) -> str:
    if isinstance(e, ValidationError):
        parts = [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()[:8]]
        return "; ".join(parts)
    return f"invalid JSON ({e})"[:300]
