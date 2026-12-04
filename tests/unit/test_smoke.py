from fastapi.testclient import TestClient

from app.main import app


def test_healthz() -> None:
    assert TestClient(app).get("/healthz").json() == {"status": "ok"}


def test_home_renders_brand_and_no_secrets() -> None:
    html = TestClient(app).get("/").text
    assert "Smart Lab Intelligence" in html
    assert "gsk_" not in html  # Groq keys start with gsk_ and must never reach the browser
