"""Build a Smart Report from tests/fixtures/sample-report.json and export its PDF.

  uv run python -m app.cli.test_report --fixture tests/fixtures/sample-report.json [--ai] [--lang hi]

Uses fallback advice unless --ai is given (and the AI provider key is set). Prints a summary, not report text.
"""

import argparse
import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path

from app.core.config import PROJECT_ROOT
from app.core.db import SessionLocal
from app.models import LabResult, Patient, Report, ResultSource
from app.services.pdf.export import export_pdf, section_pages
from app.services.report.generate import generate_report, new_public_ref, render_context


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", default="tests/fixtures/sample-report.json")
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--lang", default="en", choices=["en", "hi"])
    ap.add_argument("--out", default=str(PROJECT_ROOT / "generated_pdfs"))
    args = ap.parse_args()

    fx = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
    p = fx["patient"]
    with SessionLocal() as db:
        patient = Patient(
            name=p["name"],
            age=p["age"],
            gender=p["gender"],
            height_cm=p["height_cm"],
            weight_kg=p["weight_kg"],
            waist_cm=p.get("waist_cm"),
            diet_preference=p["diet_preference"],
            region=p.get("region"),
            allergies=p.get("allergies", []),
            consent_at=datetime.now(UTC),
        )
        report = Report(
            public_ref=new_public_ref(db),
            patient_id=patient.id,
            problems=p.get("problems", []),
            activity_level=p["activity"],
            language=args.lang,
            package_name="Full Body Checkup",
        )
        db.add_all([patient, report])
        db.flush()
        cur, prev = date.fromisoformat(fx["reportDate"]), date.fromisoformat(fx["previousDate"])
        for i, r in enumerate(fx["current"]):
            db.add(
                LabResult(
                    report_id=report.id,
                    analyte_code=r["code"],
                    raw_name=r.get("name", r["code"]),
                    value=r["value"],
                    unit=r["unit"],
                    sample_date=cur,
                    source=ResultSource.MANUAL,
                    confirmed=True,
                    is_current=True,
                    row_order=i,
                )
            )
        for i, r in enumerate(fx["previous"]):
            db.add(
                LabResult(
                    report_id=report.id,
                    analyte_code=r["code"],
                    raw_name=r["code"],
                    value=r["value"],
                    unit=r["unit"],
                    sample_date=prev,
                    source=ResultSource.MANUAL,
                    confirmed=True,
                    is_current=False,
                    row_order=100 + i,
                )
            )
        db.flush()
        db.refresh(report)
        rules = generate_report(db, report, use_default_client=args.ai)
        db.commit()

        def build(page_map: dict[str, int] | None) -> dict:  # type: ignore[type-arg]
            return render_context(db, report, lang=args.lang, mode="print", page_map=page_map)

        pdf = asyncio.run(export_pdf(build))
        cons = report.consultations[-1]
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{report.public_ref}.pdf"
        path.write_bytes(pdf)

    import io

    from pypdf import PdfReader

    n = len(PdfReader(io.BytesIO(pdf)).pages)
    print(f"report id      : {report.id} ({report.public_ref})")
    print(f"out of range   : {rules.out_of_range}")
    print(f"health score   : {rules.health_score.score} ({rules.health_score.label})")
    print(
        f"advice         : {'fallback' if cons.is_fallback else cons.model}; "
        f"guard triggered: {cons.guard_triggered}"
    )
    print(f"pages          : {n}")
    print(f"section pages  : {section_pages(pdf)}")
    print(f"pdf            : {path}")


if __name__ == "__main__":
    main()
