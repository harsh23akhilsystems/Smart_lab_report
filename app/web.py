"""Jinja2 environment shared by all HTML routes."""

import hashlib
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.config import BASE_DIR, get_settings
from app.security import csrf_token
from app.services.bodymap.styles import STYLES as BODY_STYLES


def _ctx(request: Request) -> dict[str, Any]:
    return {
        "csrf_token": csrf_token(request),
        "user": getattr(request.state, "user", None),
        "is_dev": get_settings().is_dev,
        "auth_disabled": get_settings().auth_disabled,
        "demo_mode": get_settings().demo_mode,
    }


templates = Jinja2Templates(directory=BASE_DIR / "app" / "templates", context_processors=[_ctx])
env = templates.env
env.autoescape = True


def fmt_num(v: float | int | None, dp: int | None = None) -> str:
    """Display formatting only. Values themselves come from the rules snapshot."""
    if v is None:
        return "—"
    if dp is not None:
        return f"{v:.{dp}f}"
    if float(v).is_integer():
        return f"{int(v)}"
    for d in (1, 2, 3):
        if abs(round(v, d) - v) < 1e-9:
            return f"{v:.{d}f}"
    return f"{v:.2f}"


def fmt_range(lo: float | None, hi: float | None) -> str:
    if lo is None and hi is None:
        return "—"
    if lo is None:
        return f"< {fmt_num(hi)}"
    if hi is None:
        return f"> {fmt_num(lo)}"
    return f"{fmt_num(lo)} – {fmt_num(hi)}"


def fmt_date(d: date | datetime | str | None) -> str:
    if d is None:
        return "—"
    if isinstance(d, str):
        try:
            return date.fromisoformat(d[:10]).strftime("%d %b %Y")
        except ValueError:
            return d
    return d.strftime("%d %b %Y")


env.filters["num"] = fmt_num
env.filters["range"] = fmt_range
env.filters["date"] = fmt_date
env.globals["fmt_range"] = fmt_range
env.globals["BODY_STYLES"] = BODY_STYLES


def static_url(path: str) -> str:
    """/static/<path>?v=<content hash>: the browser reloads a JS/CSS file as soon as it changes."""
    f = BASE_DIR / "app" / "static" / path
    try:
        stat = f.stat()
    except OSError:
        return f"/static/{path}"
    return f"/static/{path}?v={_asset_hash(str(f), stat.st_mtime_ns, stat.st_size)}"


@lru_cache(maxsize=64)
def _asset_hash(f: str, mtime_ns: int, size: int) -> str:
    return hashlib.sha256(Path(f).read_bytes()).hexdigest()[:10]


env.globals["static_url"] = static_url  # web report body map switch
