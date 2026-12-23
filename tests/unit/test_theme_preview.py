"""Experimental theme preview: opt-in per browser, off by default, never in production or PDFs."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app

SHEET = "/static/css/theme-preview.css"


def test_off_by_default_and_switchable() -> None:
    c = TestClient(app)
    assert SHEET not in c.get("/login").text  # approved theme unless switched on
    r = c.get("/theme-preview?next=/login", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    page = c.get("/login").text
    assert SHEET in page and "tp-banner" in page and "/theme-preview/off?next=/login" in page
    assert page.index("/static/css/app.css") < page.index(SHEET)  # loaded after the normal stylesheet
    c.get("/theme-preview/off?next=/login")
    assert SHEET not in c.get("/login").text


def test_json_untouched_and_no_open_redirect() -> None:
    c = TestClient(app)
    c.get("/theme-preview")
    r = c.get("/healthz")  # preview cookie set: non-HTML responses are passed through as they are
    assert r.headers["content-type"].startswith("application/json")
    assert r.json()["data"] == {"healthy": True}
    r = c.get("/theme-preview?next=//evil.example", follow_redirects=False)
    assert r.headers["location"] == "/reports"


def test_not_available_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "app_env", "production")
    c = TestClient(app)
    tls = {"X-Forwarded-Proto": "https"}
    assert c.get("/theme-preview", headers=tls, follow_redirects=False).status_code == 404
    c.cookies.set("theme_preview", "1")
    assert SHEET not in c.get("/login", headers=tls).text


def test_pdf_html_never_gets_the_preview() -> None:
    """PDFs are rendered from templates on the server (no request, no cookie)."""
    from app.services.pdf.export import inline_css
    from app.web import templates

    ctx: dict[str, Any] = {"title": "x"}
    html = templates.get_template("base.html").render({**ctx, "inline_css": inline_css()})
    assert SHEET not in html
