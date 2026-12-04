"""Log format that also prints the structured `extra={...}` fields we attach to log calls.

The default format shows only the message ("ai.param_unsupported"), hiding the details (param, outcome,
latency_ms, error). Extras are curated at each call site and must never contain report contents, AI
prompts/outputs or secrets (CLAUDE.md Rule 5).
"""

import logging

_STANDARD = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message", "asctime"}


class ExtraFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        extras = {k: v for k, v in record.__dict__.items() if k not in _STANDARD and not k.startswith("_")}
        if not extras:
            return base
        return base + " | " + " ".join(f"{k}={v!r}" for k, v in extras.items())


def setup_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(ExtraFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
