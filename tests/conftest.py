"""Test setup: a throwaway MongoDB database (dropped at the end), no AI key (AI falls back), rate limits off.

Needs a MongoDB server at TEST_MONGODB_URL (default mongodb://localhost:27017/).

Environment is set BEFORE any app module is imported.
"""

import os
import time
import types
import uuid

os.environ.update(
    {
        "APP_ENV": "test",
        "MONGODB_URL": os.environ.get("TEST_MONGODB_URL", "mongodb://localhost:27017/"),
        "MONGODB_DB": f"slr_test_{uuid.uuid4().hex[:10]}",
        "LATENCY_TRACE": "false",  # never write latency traces from tests
        "ANTHROPIC_API_KEY": "",  # tests never call the real AI
        "AI_EVAL_ENABLED": "false",  # existing tests use fake generators; evaluation tests enable it explicitly
        "AI_PROVIDER": "anthropic",
        "SECRET_KEY": "test-secret-key-not-for-production",
        "AUTH_DISABLED": "false",
        "ORG_MONGODB_URL": "",  # the organization connection is never used by tests
        "MONGODB_URL_ETL": "",
        "DEMO_MODE": "false",
    }
)

import json
from collections.abc import Iterator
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
def _test_database() -> Iterator[None]:
    import app.models  # noqa: F401
    from app.core.db import ensure_indexes, mongo_database

    ensure_indexes()
    yield
    mongo_database().client.drop_database(os.environ["MONGODB_DB"])


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.services.ai.providers.client as client

    # Only the AI client's own `time` (a stand-in module): patching `client.time.sleep` would switch off
    # time.sleep for the whole process, and pymongo's background threads would then spin and starve the tests.
    fake_time = types.SimpleNamespace(sleep=lambda _s: None, monotonic=time.monotonic, time=time.time)
    monkeypatch.setattr(client, "time", fake_time)


@pytest.fixture
def sample_fixture() -> dict[str, Any]:
    return load_fixture()


@pytest.fixture
def sample_input(sample_fixture: dict[str, Any]) -> RulesInput:
    return fixture_to_rules_input(sample_fixture)
