"""EXPERIMENTAL theme preview, switchable per browser, development only. The default theme is untouched.

    /theme-preview?next=/reports      switch the preview ON in this browser (a cookie), then go to `next`
    /theme-preview/off?next=/reports  switch it OFF (back to the approved theme)

While it is on, every HTML page gets one extra stylesheet (src/app/static/css/theme-preview.css), loaded
after the normal one, plus a small banner to switch back. Nothing else changes: same templates, data,
APIs and calculations. PDFs are rendered on the server without this cookie, so they always use the
approved theme. Not available in production (APP_ENV=production): the routes 404 and nothing is injected.

To remove the experiment completely: delete this file and theme-preview.css, and the two lines that
mention `theme_preview` in src/app/main.py.
"""

from collections.abc import Awaitable, Callable
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from app.core.config import get_settings

COOKIE = "theme_preview"
STYLESHEET = '<link rel="stylesheet" href="/static/css/theme-preview.css">'

router = APIRouter(prefix="/theme-preview", include_in_schema=False)


def _available() -> bool:
    return get_settings().app_env != "production"


def _safe_next(next_path: str) -> str:
    """Only local paths (no open redirect)."""
    return next_path if next_path.startswith("/") and not next_path.startswith("//") else "/reports"


@router.get("")
def preview_on(next: str = "/reports") -> Response:
    if not _available():
        raise HTTPException(404)
    resp = RedirectResponse(_safe_next(next), status_code=303)
    resp.set_cookie(COOKIE, "1", max_age=7 * 24 * 3600, httponly=True, samesite="lax")
    return resp


@router.get("/off")
def preview_off(next: str = "/reports") -> Response:
    resp = RedirectResponse(_safe_next(next), status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


def _banner(path: str) -> str:
    here = quote(path, safe="/")
    return (
        '<div class="tp-banner no-print" role="status">'
        '<span class="tp-tag">Experimental</span>'
        "<span>Theme preview: royal / navy / emerald on light grey. Your approved theme is unchanged.</span>"
        f'<a href="/theme-preview/off?next={here}">Show original theme</a>'
        "</div>"
    )


def _inject(html: str, path: str) -> str:
    html = html.replace("</head>", STYLESHEET + "</head>", 1)
    start = html.find("<body")
    end = html.find(">", start) + 1 if start != -1 else 0
    return html[:end] + _banner(path) + html[end:] if start != -1 else html


async def theme_preview_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    resp = await call_next(request)
    if (
        request.cookies.get(COOKIE) != "1"
        or not _available()
        or not resp.headers.get("content-type", "").startswith("text/html")
    ):
        return resp
    body = b"".join([chunk async for chunk in resp.body_iterator])  # type: ignore[attr-defined]
    html = _inject(body.decode("utf-8"), request.url.path)
    headers = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
    return Response(html, status_code=resp.status_code, headers=headers, media_type="text/html")
