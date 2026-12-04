"""Test setup: isolated temp database + storage, no Groq key (AI falls back), rate limits off.

Environment is set BEFORE any app module is imported.
"""

import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="augastam-test-")
os.environ.update(
    {
        "APP_ENV": "test",
        "DATABASE_URL": f"sqlite:///{_TMP}/test.db",
        "UPLOAD_DIR": f"{_TMP}/uploads",
        "GROQ_API_KEY": "",
        "OPENAI_API_KEY": "",
        "AI_PROVIDER": "openai",
        "MONGODB_URL": "",  # never write latency traces from tests
        "SECRET_KEY": "test-secret-key-not-for-production",
        "FILE_ENCRYPTION_KEY": "",
        "AUTH_DISABLED": "false",
        "DEMO_MODE": "false",
    }
)

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.services.rules.models import PatientInput, ResultInput, RulesInput

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str = "sample-report.json") -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def fixture_to_rules_input(fx: dict[str, Any]) -> RulesInput:
    p = fx["patient"]
    cur_d, prev_d = date.fromisoformat(fx["reportDate"]), date.fromisoformat(fx["previousDate"])
    results = [
        ResultInput(code=r["code"], value=r["value"], unit=r["unit"], sample_date=cur_d)
        for r in fx["current"]
    ] + [
        ResultInput(code=r["code"], value=r["value"], unit=r["unit"], sample_date=prev_d, is_current=False)
        for r in fx["previous"]
    ]
    patient = PatientInput(
        age=p["age"],
        gender=p["gender"],
        height_cm=p["height_cm"],
        weight_kg=p["weight_kg"],
        waist_cm=p.get("waist_cm"),
        activity=p["activity"],
    )
    return RulesInput(patient=patient, results=results)


@pytest.fixture(scope="session", autouse=True)
def _create_schema() -> None:
    import app.models  # noqa: F401
    from app.db import Base, engine

    Base.metadata.create_all(engine)


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.services.ai.client as client

    monkeypatch.setattr(client.time, "sleep", lambda _s: None)


@pytest.fixture
def sample_fixture() -> dict[str, Any]:
    return load_fixture()


@pytest.fixture
def sample_input(sample_fixture: dict[str, Any]) -> RulesInput:
    return fixture_to_rules_input(sample_fixture)
