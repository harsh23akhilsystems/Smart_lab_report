"""Sign-in-free local mode: auto sign-in as patient, role switcher, never allowed in production."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.db import SessionLocal
from app.main import app
from app.routers.pages import reports as pages
from app.services.local_users import ensure_local_users


@pytest.fixture
def no_auth(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(get_settings(), "auth_disabled", True)
    with SessionLocal() as db:
        ensure_local_users(db)
    yield


def test_opens_without_sign_in_and_switches_role(no_auth: None) -> None:
    c = TestClient(app)
    home = c.get("/")
    assert home.status_code == 200 and "View as" in home.text
    assert (
        'id="quick-root"' in home.text or "New Smart Report" in home.text
    )  # React screen (wizard if unbuilt)
    assert c.get("/login", follow_redirects=False).headers["location"] == "/"
    tok = re.search(r'name="csrf-token" content="([^"]+)"', home.text).group(1)  # type: ignore[union-attr]
    r = c.post("/switch-role", data={"role": "doctor", "csrf_token": tok}, follow_redirects=False)
    assert r.headers["location"] == "/doctor"
    assert "Doctor review queue" in c.get("/doctor").text


def test_switch_role_ignored_when_auth_enabled() -> None:
    c = TestClient(app)
    r = c.post("/switch-role", data={"role": "admin"}, follow_redirects=False)
    assert r.status_code in (303, 403)
    assert c.get("/doctor", headers={"accept": "application/json"}).status_code == 401


def test_auth_disabled_refused_in_production() -> None:
    s = Settings(
        app_env="production",
        auth_disabled=True,
        secret_key="x" * 40,  # type: ignore[arg-type]
        app_base_url="https://example.com",
    )  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="AUTH_DISABLED"):
        s.validate_for_production()


def test_demo_one_click_sample_report(no_auth: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    monkeypatch.setattr(pages, "REACT_HOME", Path("/not-built"))  # no React build → the plain HTML form
    c = TestClient(app)
    home = c.get("/")
    assert "See a sample report" in home.text and 'id="q-text"' in home.text  # one-step demo page
    wizard = c.get("/?mode=wizard")
    # the wizard is for real patients: never pre-filled with the demo patient's details
    assert 'id="demo-patient"' not in wizard.text and "62.6" not in wizard.text
    tok = re.search(r'name="csrf-token" content="([^"]+)"', home.text).group(1)  # type: ignore[union-attr]
    r = c.post("/demo/sample-report", data={"csrf_token": tok})
    assert r.status_code == 200 and "/report/" in str(r.url)
    assert r.text.count('data-section="') == 17  # demo patient has height + weight → weight section shown
    assert "Thyroid" in r.text and "Your doctor will add medicine advice here" not in r.text
