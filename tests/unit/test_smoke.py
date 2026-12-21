from fastapi.testclient import TestClient

from app.main import app


def test_healthz() -> None:
    assert TestClient(app).get("/healthz").json()["data"] == {"healthy": True}


def test_home_renders_brand_and_no_secrets() -> None:
    html = TestClient(app).get("/").text  # signed out: the sign-in page (there is no landing page)
    assert "Augastam" in html
    assert "sk-ant-" not in html  # Anthropic keys start with sk-ant- and must never reach the browser
