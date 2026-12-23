"""Automatic LIS sync inside the app: every ORG_SYNC_MINUTES, import new / changed organization documents.

A background thread started with the app (src/app/main.py). Each tick is one incremental load run
(`pipeline.run(load=True, incremental=True)`): only documents with a newer `_id` or a newer last-change time
than the saved state are read, so new LIS results reach the project database within one interval. Runs are
idempotent and locked per source, so several app workers never import twice. Separate from report
generation: a failing sync never affects a request. Off when ORG_SYNC_MINUTES is 0 or the source is not set.
"""

import logging
import threading

from app.integrations.etl.config import EtlConfig, get_etl_config
from app.integrations.etl.pipeline import run

log = logging.getLogger("app.etl.sync")
FIRST_DELAY_S = 20  # let the app finish starting first

_stop = threading.Event()
_thread: threading.Thread | None = None


def sync_once(cfg: EtlConfig | None = None) -> str:
    """One incremental load; returns a one-line summary (counts only)."""
    s = run(cfg or get_etl_config(), load=True, incremental=True)
    return f"{s.status}: {s.lines()[1]}" + (f" ({s.error})" if s.error else "")


def _loop(cfg: EtlConfig, every_s: float) -> None:
    delay: float = FIRST_DELAY_S
    while not _stop.wait(delay):
        try:
            log.info("LIS sync %s", sync_once(cfg))
        except Exception:  # never let the thread die; never log record contents
            log.exception("LIS sync failed")
        delay = every_s


def start(cfg: EtlConfig | None = None) -> bool:
    """Start the sync thread when ORG_SYNC_MINUTES > 0 and the source is set. True if started."""
    global _thread
    cfg = cfg or get_etl_config()
    if cfg.sync_minutes <= 0 or not cfg.configured():
        return False
    if _thread is not None and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(
        target=_loop, args=(cfg, cfg.sync_minutes * 60.0), name="lis-sync", daemon=True
    )
    _thread.start()
    log.info("LIS sync every %d min", cfg.sync_minutes)
    return True


def stop() -> None:
    _stop.set()
