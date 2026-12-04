"""Different patients → different, correct reports.

The older fixtures all use one sample patient (TSH 13.4, cholesterol 302 …). These synthetic patients
check that every value, status, summary and diet choice follows the input, end to end through the
quick flow (parser → rules → fallback advice → report view), with no AI.
"""

import re
from typing import Any

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Role, User
from app.security import hash_password
from app.services.quick import build_quick_report
from app.services.report.generate import render_context

PATIENTS: dict[str, dict[str, Any]] = {
    "healthy": {
        "text": "Hemoglobin 14.2 g/dL 13 - 17\nTSH 2.1 µIU/mL 0.27 - 4.20\nHbA1c 5.1 %\nCreatinine 0.9 mg/dL",
        "details": {"name": "QA Healthy", "age": 32, "gender": "male"},
        "values": {"HB": 14.2, "TSH": 2.1, "HBA1C": 5.1, "CREAT": 0.9},
        "oor": set(),
    },
    "diabetic": {
        "text": "HbA1c 8.6 %\nFasting blood sugar 182 mg/dL 70 - 100\nTriglycerides 260 mg/dL < 150",
        "details": {"name": "QA Sugar", "age": 55, "gender": "female", "diet_preference": "nonveg"},
        "values": {"HBA1C": 8.6, "FBS": 182.0, "TG": 260.0},
        "oor": {"HBA1C", "FBS", "TG"},
    },
    "kidney": {
        "text": "Creatinine 2.4 mg/dL 0.7 - 1.3\neGFR 28 mL/min/1.73m²\nPotassium 5.9 mEq/L 3.5 - 5.1\nUrea 78 mg/dL 17 - 43",
        "details": {"name": "QA Kidney", "age": 66, "gender": "male"},
        "values": {"CREAT": 2.4, "EGFR": 28.0, "K": 5.9, "UREA": 78.0},
        "oor": {"CREAT", "EGFR", "K", "UREA"},
    },
    "anaemia_vegan": {
        "text": "Hemoglobin 9.1 g/dL 12 - 15\nVitamin B12 150 pg/mL 211 - 946\nFerritin 8 ng/mL 13 - 150",
        "details": {"name": "QA Vegan", "age": 28, "gender": "female", "diet_preference": "vegan"},
        "values": {"HB": 9.1, "B12": 150.0, "FERRITIN": 8.0},
        "oor": {"HB", "B12", "FERRITIN"},
    },
}


def _user(db: Any) -> User:
    u = db.scalar(select(User).where(User.email == "varied@test.local"))
    if u is None:
        u = User(
            email="varied@test.local", name="QA", role=Role.PATIENT, password_hash=hash_password("x" * 12)
        )
        db.add(u)
        db.commit()
    return u


def _build(key: str) -> tuple[Any, Any]:
    p = PATIENTS[key]
    db = SessionLocal()
    res = build_quick_report(db, _user(db), details=p["details"], file=None, text=p["text"], client=None)
    db.commit()
    return db, res.report


@pytest.mark.parametrize("key", list(PATIENTS))
def test_each_patient_gets_their_own_values_and_status(key: str) -> None:
    p = PATIENTS[key]
    db, report = _build(key)
    try:
        snap = report.rules_snapshot
        assert snap is not None
        got = {r["code"]: r["value"] for r in snap["results"]}
        for code, value in p["values"].items():
            assert got.get(code) == pytest.approx(value), code
        assert set(snap["out_of_range"]) == p["oor"]
        assert report.patient.name == p["details"]["name"]
        v = render_context(db, report, lang="en", mode="web")["v"]
        rated = sum(r.status.value != "UNKNOWN" for r in v.rules.results)
        assert v.overview.abnormal == len(p["oor"])
        assert str(rated) in v.overview.summary  # summary total matches the ring
    finally:
        db.close()


def test_different_patients_get_different_reports() -> None:
    summaries, diets = set(), []
    for key in PATIENTS:
        db, report = _build(key)
        try:
            v = render_context(db, report, lang="en", mode="web")["v"]
            summaries.add(v.overview.summary)
            diets.append(tuple(c["title"] for c in v.diet["cards"]))
        finally:
            db.close()
    assert len(summaries) == len(PATIENTS)
    assert len(set(diets)) > 1


def test_kidney_patient_gets_doctor_guided_diet() -> None:
    db, report = _build("kidney")
    try:
        d = render_context(db, report, lang="en", mode="web")["v"].diet
        assert d["doctor_guided"]
        assert not {c["category"] for c in d["cards"]} & {"protein", "hydration"}
    finally:
        db.close()


def test_vegan_patient_sees_no_dairy_or_egg_foods() -> None:
    db, report = _build("anaemia_vegan")
    try:
        d = render_context(db, report, lang="en", mode="web")["v"].diet
        words = " ".join(
            [c["title"] + " " + " ".join(c["foods"]) for c in d["cards"]]
            + [dish["name"] for m in d["meals"] for dish in m["dishes"]]
        ).lower()
        for banned in (
            "paneer",
            r"(?<!soy )(?<!almond )(?<!oat )milk",
            "curd",
            r"\begg",
            "ghee",
            "chicken",
            "fish",
        ):
            assert not re.search(banned, words), banned
    finally:
        db.close()
