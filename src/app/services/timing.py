"""Stage timing logs: `with stage("quick.read_file"): ...` → `perf.stage | stage='quick.read_file' ms=123`.

Logs only the stage name, the duration and optional counts, never report contents. When a latency trace
is active (`app.services.latency_trace.collect`), the same timings are also added to it.
"""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

log = logging.getLogger("app.perf")

# The latency trace being collected for the current request (None = not collecting).
current_trace: ContextVar[Any] = ContextVar("current_trace", default=None)


@contextmanager
def stage(name: str, **counts: int) -> Iterator[None]:
    t0 = time.monotonic()
    ok = True
    try:
        yield
    except BaseException:
        ok = False
        raise
    finally:
        ms = int((time.monotonic() - t0) * 1000)
        log.info("perf.stage", extra={"stage": name, "ms": ms, "ok": ok, **counts})
        trace = current_trace.get()
        if trace is not None:
            trace.add_stage(name, ms, ok, counts)


def note(**fields: Any) -> None:
    """Attach extra numbers (e.g. AI part latencies, cache hits) to the active latency trace."""
    trace = current_trace.get()
    if trace is not None:
        trace.add_note(fields)
