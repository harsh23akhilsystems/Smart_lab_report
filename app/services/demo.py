"""Demo shortcuts (DEMO_MODE=true): a pre-filled demo patient and a one-click sample report.

Later the patient details will come from the clinic database instead of DEMO_PATIENT.
"""

import hashlib
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.models import LabResult, Patient, Report, ResultSource, UploadedFile, User
from app.services.extraction.pipeline import extract
from app.services.report.generate import generate_report, new_public_ref
from app.services.storage import get_storage

DEMO_DIR = Path(__file__).resolve().parents[1] / "data" / "demo"

# Same shape as the wizard form (app/schemas.WizardDetails).
DEMO_PATIENT: dict[str, Any] = {
    "name": "Demo Patient",
    "age": 70,
    "gender": "female",
    "height_cm": 152,
    "weight_kg": 62.6,
    "waist_cm": 92,
    "phone": "",
    "email": "",
    "diet_preference": "veg",
    "region": "North Indian",
    "allergies": [],
    "is_pregnant": False,
    "consent": True,
    "language": "en",
    "package_name": "Full Body Checkup",
    "problems": ["thyroid", "high_cholesterol"],
    "problems_other": "",
    "current_medicines": "",
    "activity": "light",
}

DEMO_FILES = (("current.pdf", True, None), ("previous.pdf", False, date(2026, 5, 18)))


def create_sample_report(db: Session, user: User) -> Report:
    """Builds a full report from the bundled sample PDFs, exactly like the wizard would."""
    # Personal details printed on the sample PDF win over the demo defaults (same rule as uploads).
    from app.services.extraction.patient_info import extract_patient_info
    from app.services.extraction.pipeline import read_lines

    lines, _ = read_lines((DEMO_DIR / DEMO_FILES[0][0]).read_bytes())
    info = extract_patient_info("\n".join(ln for ln, _, _ in lines))
    d = {**DEMO_PATIENT, **{k: v for k, v in vars(info).items() if v is not None}}
    patient = Patient(
        owner_user_id=user.id,
        name=d["name"],
        age=d["age"],
        gender=d["gender"],
        height_cm=d["height_cm"],
        weight_kg=d["weight_kg"],
        waist_cm=d["waist_cm"],
        diet_preference=d["diet_preference"],
        region=d["region"],
        allergies=d["allergies"],
        consent_at=datetime.now(UTC),
    )
    report = Report(
        public_ref=new_public_ref(db),
        patient=patient,
        problems=d["problems"],
        activity_level=d["activity"],
        language=d["language"],
        package_name=d["package_name"],
    )
    db.add_all([patient, report])
    db.flush()

    order = 0
    for name, is_current, sample_date in DEMO_FILES:
        data = (DEMO_DIR / name).read_bytes()
        res = extract(data)
        f = UploadedFile(
            report_id=report.id,
            original_name=f"sample-{name}",
            mime_type="application/pdf",
            size_bytes=len(data),
            storage_key=get_storage().put(data),
            sha256=hashlib.sha256(data).hexdigest(),
            sample_date=sample_date or res.sample_date,
            is_current=is_current,
            extraction_method=res.method,
        )
        db.add(f)
        db.flush()
        for er in res.rows:
            if er.code is None:
                continue
            order += 1
            r = er.row
            db.add(
                LabResult(
                    report_id=report.id,
                    file_id=f.id,
                    analyte_code=er.code,
                    raw_name=r.raw_name,
                    value=r.value,
                    value_text=r.value_text,
                    unit=r.unit,
                    ref_low=r.ref_low,
                    ref_high=r.ref_high,
                    ref_text=r.ref_text,
                    sample_date=f.sample_date,
                    source=ResultSource.PDF_TEXT,
                    confirmed=True,
                    is_current=is_current,
                    row_order=order,
                )
            )
    db.flush()
    db.refresh(report)
    generate_report(db, report, user)
    return report
