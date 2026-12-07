"""Token usage of every AI request, saved in the `ai_usage` table (one row per call_json call).

How it flows:
1. Each provider client has a `UsageMeter`. After every API response it adds the tokens the provider
   reported (`input`, `output`, `cached_input`). The meter is per thread, because the advice parts share
   one client from parallel threads.
2. `call_json` takes the meter's total for its own request (first call + any retries) → `CallResult.tokens`.
3. Code that knows what the call was for (`consultation` part, `extract`, `structure`) calls `record()`.
4. The caller that knows the report wraps the work in `track()` and then calls `save()`.

Only counts, model names and purposes are stored: never prompts, outputs or patient data.
Tokens are the provider's own numbers. Input = all prompt tokens (cached ones included);
output includes the model's thinking/reasoning tokens (they are billed as output).
"""

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.config import get_settings
from app.services.timing import note

log = logging.getLogger(__name__)
UsagePurpose = Literal["consultation", "extract", "structure"]


@dataclass(frozen=True)
class Tokens:
    input: int = 0
    output: int = 0
    cached_input: int = 0  # part of `input` served from the provider's prompt cache
    requests: int = 0  # API responses received (first call + retries)
    model: str = ""  # the model that answered (may differ from the configured one after a fallback)

    def __add__(self, other: "Tokens") -> "Tokens":
        return Tokens(
            self.input + other.input,
            self.output + other.output,
            self.cached_input + other.cached_input,
            self.requests + other.requests,
            other.model or self.model,
        )

    @property
    def total(self) -> int:
        return self.input + self.output


def _int(v: Any) -> int:
    return v if isinstance(v, int) else 0


def anthropic_tokens(resp: Any) -> Tokens:
    """Anthropic reports cache reads/writes separately from `input_tokens`; all three are input."""
    u = getattr(resp, "usage", None)
    cached = _int(getattr(u, "cache_read_input_tokens", 0))
    written = _int(getattr(u, "cache_creation_input_tokens", 0))
    return Tokens(
        input=_int(getattr(u, "input_tokens", 0)) + cached + written,
        output=_int(getattr(u, "output_tokens", 0)),
        cached_input=cached,
        requests=1,
        model=str(getattr(resp, "model", "") or ""),
    )


def openai_tokens(resp: Any) -> Tokens:
    """OpenAI and Groq (chat completions): `prompt_tokens` already includes cached tokens."""
    u = getattr(resp, "usage", None)
    details = getattr(u, "prompt_tokens_details", None)
    return Tokens(
        input=_int(getattr(u, "prompt_tokens", 0)),
        output=_int(getattr(u, "completion_tokens", 0)),
        cached_input=_int(getattr(details, "cached_tokens", 0)),
        requests=1,
        model=str(getattr(resp, "model", "") or ""),
    )


class UsageMeter:
    """Running token total per thread, for one client."""

    def __init__(self) -> None:
        self._local = threading.local()

    def add(self, tokens: Tokens) -> None:
        self._local.total = getattr(self._local, "total", Tokens()) + tokens

    def take(self) -> Tokens:
        """The total since the last take() in this thread, and reset."""
        total: Tokens = getattr(self._local, "total", Tokens())
        self._local.total = Tokens()
        return total


def take_tokens(client: object) -> Tokens:
    meter = getattr(client, "meter", None)
    return meter.take() if isinstance(meter, UsageMeter) else Tokens()


@dataclass
class UsageRecord:
    purpose: UsagePurpose
    part: str | None
    outcome: str
    latency_ms: int
    tokens: Tokens = field(default_factory=Tokens)


_ledger: ContextVar[list[UsageRecord] | None] = ContextVar("ai_usage_ledger", default=None)


@contextmanager
def track() -> Iterator[list[UsageRecord]]:
    """Collect the AI calls made inside this block (this thread, or a thread that copied its context)."""
    records: list[UsageRecord] = []
    token = _ledger.set(records)
    try:
        yield records
    finally:
        _ledger.reset(token)


def record(purpose: UsagePurpose, part: str | None, result: Any) -> None:
    """Add one call_json result to the active ledger (no ledger → nothing is kept, e.g. in tests)."""
    records = _ledger.get()
    if records is not None and result.tokens.requests:
        records.append(UsageRecord(purpose, part, result.outcome, result.latency_ms, result.tokens))


def save(db: Session, report_id: str | None, records: list[UsageRecord]) -> None:
    """One `ai_usage` row per call, plus the totals on the latency trace (MongoDB report_trace)."""
    if not records:
        return
    from app.models import AIUsage

    s = get_settings()
    for r in records:
        db.add(
            AIUsage(
                report_id=report_id,
                purpose=r.purpose,
                part=r.part,
                provider=s.ai_provider,
                model=(r.tokens.model or s.ai_model or "")[:64],
                outcome=r.outcome,
                requests=r.tokens.requests,
                input_tokens=r.tokens.input,
                output_tokens=r.tokens.output,
                cached_input_tokens=r.tokens.cached_input,
                latency_ms=r.latency_ms,
            )
        )
    for purpose in dict.fromkeys(r.purpose for r in records):
        total = sum((r.tokens for r in records if r.purpose == purpose), Tokens())
        totals = {
            "input": total.input,
            "output": total.output,
            "cached_input": total.cached_input,
            "requests": total.requests,
        }
        note(**{f"ai_tokens_{purpose}": totals})
        log.info("ai.tokens", extra={"purpose": purpose, **totals})
