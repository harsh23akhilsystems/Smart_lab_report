"""/admin/parameters: admin only, every setting listed, secret values never shown."""

import html
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.main import app
from app.services.local_users import ensure_local_users
from app.services.parameters_help import GROUPS, build_groups

SECRET = "sk-test-SHOULD-NOT-APPEAR-123456"


@pytest.fixture
def no_auth(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(get_settings(), "auth_disabled", True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    with SessionLocal() as db:
        ensure_local_users(db)
    yield


def _switch(c: TestClient, role: str) -> None:
    home = c.get("/")
    tok = re.search(r'name="csrf-token" content="([^"]+)"', home.text).group(1)  # type: ignore[union-attr]
    c.post("/switch-role", data={"role": role, "csrf_token": tok}, follow_redirects=False)


def test_admin_sees_every_parameter_and_no_secret(no_auth: None) -> None:
    c = TestClient(app)
    _switch(c, "admin")
    r = c.get("/admin/parameters")
    assert r.status_code == 200
    for _, _, params in GROUPS:
        for p in params:
            assert f"<code>{html.escape(p.names[0])}</code>" in r.text, p.names[0]
    assert SECRET not in r.text
    assert "set (hidden)" in r.text  # the key is set, but only shown as set


def test_other_roles_cannot_open_it(no_auth: None) -> None:
    c = TestClient(app)
    for role in ("patient", "doctor", "staff"):
        _switch(c, role)
        assert c.get("/admin/parameters").status_code == 403, role


def test_build_groups_hides_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRET_KEY", SECRET)
    rows = {row.name: row for _, _, group in build_groups() for row in group}
    assert rows["SECRET_KEY"].current == "set (hidden)"
    assert rows["APP_ENV"].is_set
