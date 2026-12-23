"""AI calls (Anthropic Claude) with timeout, retry and strict validation.

Server-side only. ai-consultation.md §1, §5.

Never logs prompts, outputs or the key.
"""

import json
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from app.services.ai.monitoring.inspector import Exchange, InspectedCall, start_call
from app.services.ai.monitoring.usage import Tokens, take_tokens

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
Outcome = Literal["ok", "retry_ok", "fallback"]


class ChatClient(Protocol):
    """Minimal chat surface we use (Anthropic) — lets tests inject a fake."""

    def complete(self, messages: list[dict[str, str]]) -> str: ...


def parse_reply(raw: object) -> object:
    """JSON from a reply that is a string (possibly in a ``` fence), bytes, or an already-parsed object."""
    if isinstance(raw, dict | list):
        return raw
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if not isinstance(raw, str):
        raise json.JSONDecodeError("reply is not text", str(type(raw).__name__), 0)
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    return json.loads(text)


@dataclass
class CallResult:
    value: BaseModel | None
    outcome: Outcome
    latency_ms: int
    error: str | None = None  # error type when outcome is "fallback" (e.g. APITimeoutError)
    tokens: Tokens = field(default_factory=Tokens)  # all API responses of this call, retries included
    exchanges: list[Exchange] = field(default_factory=list)  # dev-only AI inspector; empty when it is off
    attempts: int = 1  # requests sent, retries included
    inspected: InspectedCall | None = None  # the same call as the inspector shows it (None when it is off)


def _is_timeout(e: Exception) -> bool:
    # TimeoutError, httpx.*Timeout, the SDK's APITimeoutError
    return isinstance(e, TimeoutError) or "Timeout" in type(e).__name__


def _complete(
    client: ChatClient, messages: list[dict[str, str]], seen: list[Exchange] | None, sent: list[None]
) -> str:
    """One API request. With the inspector on, it is shown the moment it is sent (in `seen`, which is
    live) and completed with the real HTTP response, or the error, when that arrives."""
    sent.append(None)
    if seen is None:
        return client.complete(messages)
    build = getattr(client, "request_body", None)
    ex = Exchange(request=build(messages) if callable(build) else {"messages": messages})
    seen.append(ex)
    take = getattr(client, "take_exchange", None)
    try:
        text = client.complete(messages)
    except Exception as e:
        response, http = take() if callable(take) else (None, None)  # an HTTP error still has a response
        ex.finish(response, http, error=f"{type(e).__name__}: {str(e)[:300]}")
        raise
    response, http = take() if callable(take) else (None, None)
    ex.finish(response or {"text": text}, http)
    return text


def _transport(
    client: ChatClient, messages: list[dict[str, str]], seen: list[Exchange] | None, sent: list[None]
) -> str:
    """One call + one transport retry with jittered backoff.

    A timeout is not retried: the same request would take just as long again, doubling the wait
    before the static fallback.
    """
    try:
        return _complete(client, messages, seen, sent)
    except Exception as e:  # network, 5xx, rate limit, timeout
        log.warning("ai.transport_error", extra={"error": type(e).__name__})
        if _is_timeout(e):
            raise
        time.sleep(0.5 + random.uniform(0, 0.25))  # noqa: S311 — jitter, not crypto
        return _complete(client, messages, seen, sent)


def call_json(client: ChatClient, messages: list[dict[str, str]], model: type[T]) -> CallResult:
    """Call → parse → validate; on invalid output one corrective retry; else outcome=fallback.

    `tokens` on the result = every API response this call received
    (see src/app/services/ai/monitoring/usage.py).
    """
    t0 = time.monotonic()
    take_tokens(client)  # start from zero in this thread
    inspected = start_call(getattr(client, "purpose", "ai"), model.__name__)
    seen: list[Exchange] | None = inspected.exchanges if inspected else None
    sent: list[None] = []  # one entry per request sent

    def done(value: BaseModel | None, outcome: Outcome, error: str | None = None) -> CallResult:
        ms = int((time.monotonic() - t0) * 1000)
        if inspected is not None:
            inspected.outcome, inspected.latency_ms = outcome, ms
        return CallResult(value, outcome, ms, error, take_tokens(client), seen or [], len(sent), inspected)

    def invalid(e: Exception) -> None:  # the reply arrived but is not valid JSON for the schema
        if seen and isinstance(e, json.JSONDecodeError | ValidationError):
            seen[-1].validation_error = _short_error(e)

    try:
        raw = _transport(client, messages, seen, sent)
    except Exception as e:
        log.warning("ai.unavailable", extra={"error": type(e).__name__})
        return done(None, "fallback", type(e).__name__)

    err = ""
    try:
        return done(model.model_validate(parse_reply(raw)), "ok")
    except (json.JSONDecodeError, ValidationError) as e:
        err = _short_error(e)
        invalid(e)

    retry_msgs = [
        *messages,
        {"role": "assistant", "content": (raw if isinstance(raw, str) else json.dumps(raw))[:6000]},
        {
            "role": "user",
            "content": f"Your JSON failed validation: {err}. Return corrected JSON only.",
        },
    ]
    try:
        raw2 = _transport(client, retry_msgs, seen, sent)
        return done(model.model_validate(parse_reply(raw2)), "retry_ok")
    except Exception as e:
        invalid(e)
        log.warning("ai.invalid_after_retry", extra={"error": type(e).__name__})
        return done(None, "fallback", "invalid_output:" + type(e).__name__)


def _short_error(e: Exception) -> str:
    if isinstance(e, ValidationError):
        parts = [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()[:8]]
        return "; ".join(parts)
    return f"invalid JSON ({e})"[:300]
