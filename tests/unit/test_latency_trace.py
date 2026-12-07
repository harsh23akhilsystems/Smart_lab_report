"""Latency traces: stages and AI notes are collected per request and saved only when MongoDB is set."""

from types import SimpleNamespace
from typing import Any

import pytest

from app.config import get_settings
from app.services import latency_trace
from app.services.timing import note, stage


def test_collects_stages_and_ai_notes(monkeypatch: pytest.MonkeyPatch) -> None:
    saved: list[dict[str, Any]] = []
    monkeypatch.setattr(get_settings(), "mongodb_url", "mongodb://example.invalid/")
    monkeypatch.setattr(latency_trace._writer, "submit", lambda fn, doc: saved.append(doc))
    with latency_trace.collect("quick_report") as trace:
        with stage("quick.parse", lines=3):
            pass
        with stage("report.consultation"):
            note(advice_cache="miss", ai_advice_ms=1234)
        trace.set_report(SimpleNamespace(id="r1", public_ref="AGL-1"))
    doc = saved[0]
    assert doc["kind"] == "quick_report" and doc["report_id"] == "r1" and doc["public_ref"] == "AGL-1"
    assert [s["stage"] for s in doc["stages"]] == ["quick.parse", "report.consultation"]
    assert doc["stages"][0]["lines"] == 3 and set(doc["ms_by_stage"]) == {
        "quick.parse",
        "report.consultation",
    }
    assert doc["ai"] == {"advice_cache": "miss", "ai_advice_ms": 1234} and doc["ok"] is True


def test_nothing_saved_without_mongodb(monkeypatch: pytest.MonkeyPatch) -> None:
    saved: list[Any] = []
    monkeypatch.setattr(latency_trace._writer, "submit", lambda fn, doc: saved.append(doc))
    assert not get_settings().mongodb_url  # tests never write traces
    with latency_trace.collect("generate"), stage("report.rules"):
        pass
    assert saved == []


def test_failed_request_is_marked(monkeypatch: pytest.MonkeyPatch) -> None:
    saved: list[dict[str, Any]] = []
    monkeypatch.setattr(get_settings(), "mongodb_url", "mongodb://example.invalid/")
    monkeypatch.setattr(latency_trace._writer, "submit", lambda fn, doc: saved.append(doc))
    with pytest.raises(ValueError), latency_trace.collect("generate"), stage("report.rules"):
        raise ValueError("boom")
    assert saved[0]["ok"] is False and saved[0]["stages"][0]["ok"] is False


def test_stage_outside_a_trace_still_works() -> None:
    with stage("pdf.export"):
        note(anything=1)  # no active trace → ignored


def test_trace_has_tenant_status_model_latency_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.quick import QuickError

    s = get_settings()
    saved: list[dict[str, Any]] = []
    monkeypatch.setattr(s, "mongodb_url", "mongodb://example.invalid/")
    monkeypatch.setattr(s, "tenant_id", "lab-group-1")
    monkeypatch.setattr(s, "facility_id", "branch-7")
    monkeypatch.setattr(latency_trace._writer, "submit", lambda fn, doc: saved.append(doc))
    # 1) finished, but the AI failed → status fallback, AI error types recorded
    with latency_trace.collect("generate"), stage("report.consultation"):
        note(ai_model="claude-opus-5-5", ai_advice_outcome="fallback",
             ai_advice_errors={"AdviceFoods7": "APITimeoutError"})  # fmt: skip
    # 2) user-facing error → message kept
    with pytest.raises(QuickError), latency_trace.collect("quick_report"):
        raise QuickError("No test values were found.")
    # 3) unexpected error → type only (its text might contain report data)
    with pytest.raises(KeyError), latency_trace.collect("pdf_export"):
        raise KeyError("Aarav Sharma")
    fb, user_err, other = saved
    for d in saved:
        assert d["tenant_id"] == "lab-group-1" and d["facility_id"] == "branch-7"
        assert isinstance(d["latency_ms"], int) and d["latency_ms"] == d["total_ms"]
    assert fb["status"] == "fallback" and fb["model"] == "claude-opus-5-5"
    assert fb["error"] == {"type": "ai_fallback", "parts": {"AdviceFoods7": "APITimeoutError"}}
    assert user_err["status"] == "error"
    assert user_err["error"] == {"type": "QuickError", "message": "No test values were found."}
    assert other["error"] == {"type": "KeyError", "message": ""} and "Aarav" not in str(other)


def test_trace_is_appended_to_its_report_document() -> None:
    """One collection: each request is pushed into report_trace/<report id>; no report → one shared doc."""
    doc = {
        "report_id": "r1",
        "public_ref": "AGL-1",
        "tenant_id": "t",
        "facility_id": "f",
        "kind": "generate",
        "total_s": 2.5,
        "status": "success",
    }
    flt, upd = latency_trace.save_update(doc)
    assert latency_trace.COLLECTION == "report_trace" and flt == {"_id": "r1"}
    entry = upd["$push"]["latency"]
    assert entry == {"kind": "generate", "total_s": 2.5, "status": "success"}
    assert upd["$max"] == {"slowest_request_s": 2.5} and upd["$set"] == {"public_ref": "AGL-1"}
    assert upd["$setOnInsert"] == {"tenant_id": "t", "facility_id": "f"}
    flt, upd = latency_trace.save_update({**doc, "report_id": None, "public_ref": None})
    assert flt == {"_id": latency_trace.NO_REPORT_ID} and "$set" not in upd
