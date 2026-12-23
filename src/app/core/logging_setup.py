"""Log format that also prints the structured `extra={...}` fields we attach to log calls.

The default format shows only the message ("ai.param_unsupported"), hiding the details (param, outcome,
latency_ms, error). Extras are curated at each call site and must never contain report contents, AI
prompts/outputs or secrets (CLAUDE.md Rule 5).

Safety net on every line: phone numbers, email addresses and the request's patient name are masked. Lines of a
request carry its requestId, the id the client saw, so a report of a problem can be traced.
"""

import logging
import re

from app.core.request_context import private_words, request_id

_STANDARD = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message", "asctime"}
# Indian mobile numbers, with or without +91, and any number written with a country code. Lookarounds keep
# report references, hex ids and timings intact.
_PHONE = re.compile(
    r"(?<![\w.\-])(?:(?:\+?91[ \-]?|0)?[6-9]\d{4}[ \-]?\d{5}|\+\d{1,3}[ \-]?\d(?:[ \-]?\d){6,11})(?![\w.])"
)
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
MASK = "[masked]"


def mask(text: str) -> str:
    text = _EMAIL.sub(MASK, _PHONE.sub(MASK, text))
    for word in sorted(private_words(), key=len, reverse=True):
        text = re.sub(re.escape(word), MASK, text, flags=re.I)
    return text


class ExtraFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        base = self._masked(record, super().format(record))
        extras = {k: v for k, v in record.__dict__.items() if k not in _STANDARD and not k.startswith("_")}
        rid = request_id()
        if rid:
            extras.setdefault("requestId", rid)
        if not extras:
            return base
        return base + " | " + mask(" ".join(f"{k}={v!r}" for k, v in extras.items()))

    def _masked(self, record: logging.LogRecord, line: str) -> str:
        stamp = self.formatTime(record, self.datefmt) if self.usesTime() else ""  # never mask the time
        return stamp + mask(line[len(stamp) :]) if line.startswith(stamp) else mask(line)


class _NoQueryString(logging.Filter):
    """Access log: a search text (?q=patient name) is never written; signed links lose their token."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            path = str(args[2]).split("?", 1)[0]
            args[2] = re.sub(r"^(/files/report/).+", r"\1[token]", path)
            record.args = tuple(args)
        return True


def setup_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(ExtraFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _NoQueryString) for f in access.filters):
        access.addFilter(_NoQueryString())
