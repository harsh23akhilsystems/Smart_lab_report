"""Report generation: confirmed results → rules snapshot → consultation → status.

Also loads everything needed to render a report (no AI calls on render).
"""

import secrets
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Consultation,
    LabResult,
    Prescription,
    Report,
    ReportStatus,
    User,
)
from app.services.ai.client import ChatClient
from app.services.ai.service import active_consultation, get_or_create_consultation
from app.services.audit import audit
from app.services.report.context import build_patient_context
from app.services.rules.engine import run_rules
from app.services.rules.models import PatientInput, ResultInput, RulesInput, RulesResult
from app.services.storage import get_storage
from app.services.timing import stage


class GenerationError(Exception):
    """User-facing problem (message safe to show)."""


def new_public_ref(db: Session) -> str:
    year = datetime.now(UTC).year
    for _ in range(20):
        ref = f"AGL-{year}-{secrets.randbelow(900000) + 100000}"
        if not db.scalar(select(func.count()).select_from(Report).where(Report.public_ref == ref)):
            return ref
    raise RuntimeError("could not allocate report reference")


def rules_input_for(report: Report) -> RulesInput:
    p = report.patient
    results = [
        ResultInput(
            code=r.analyte_code,
            value=r.value,
            value_text=r.value_text,
            unit=r.unit,
            ref_low=r.ref_low,
            ref_high=r.ref_high,
            sample_date=r.sample_date,
            is_current=r.is_current,
        )
        for r in sorted(report.results, key=lambda r: (not r.is_current, r.row_order))
        if r.confirmed and r.analyte_code
    ]
    return RulesInput(
        patient=PatientInput(
            age=p.age,
            gender=p.gender,
            height_cm=p.height_cm,
            weight_kg=p.weight_kg,
            waist_cm=p.waist_cm,
            activity=report.activity_level,
        ),
        results=results,
    )


def generate_report(
    db: Session,
    report: Report,
    actor: User | None,
    *,
    force_ai: bool = False,
    client: ChatClient | None = None,
    use_default_client: bool = True,
) -> RulesResult:
    inp = rules_input_for(report)
    if not any(r.is_current for r in inp.results):
        raise GenerationError("Please confirm at least one current test result before generating.")
    with stage("report.rules", results=len(inp.results)):
        rules = run_rules(inp)
    snapshot = rules.model_dump(mode="json")
    was_approved = report.status == ReportStatus.DOCTOR_APPROVED
    values_changed = report.rules_snapshot is not None and report.rules_snapshot != snapshot

    report.rules_snapshot = snapshot
    report.status = ReportStatus.GENERATED
    report.generated_at = report.generated_at or datetime.now(UTC)
    before = active_consultation(db, report.id)
    with stage("report.consultation"):
        cons = get_or_create_consultation(
            db, report, rules, force=force_ai, client=client, use_default_client=use_default_client
        )
    # New advice (e.g. the patient changed diet or allergies) has not been reviewed by the doctor.
    advice_changed = before is not None and cons is not None and cons.id != before.id

    if values_changed:
        audit(
            db,
            actor,
            "report.values_changed",
            "report",
            report.id,
            {"out_of_range": rules.out_of_range},
        )
    if was_approved and not values_changed and not advice_changed and not force_ai:
        report.status = ReportStatus.DOCTOR_APPROVED  # nothing changed → keep approval
    else:
        if was_approved:
            audit(
                db,
                actor,
                "report.reopen",
                "report",
                report.id,
                {"from": "DOCTOR_APPROVED", "to": "AWAITING_DOCTOR_REVIEW"},
            )
            report.approved_at = None
        report.status = ReportStatus.AWAITING_DOCTOR_REVIEW
    if force_ai:
        audit(db, actor, "consultation.regenerate", "report", report.id, None)
    db.flush()
    return rules


def current_prescription(db: Session, report_id: str) -> Prescription | None:
    return db.scalars(
        select(Prescription)
        .where(Prescription.report_id == report_id)
        .order_by(Prescription.created_at.desc())
    ).first()


def render_context(
    db: Session,
    report: Report,
    *,
    lang: str,
    mode: Literal["web", "print"],
    page_map: dict[str, int] | None = None,
) -> dict[str, Any]:
    if report.rules_snapshot is None:
        raise GenerationError("This report has not been generated yet.")
    rules = RulesResult.model_validate(report.rules_snapshot)
    cons: Consultation | None = active_consultation(db, report.id)
    rx = current_prescription(db, report.id)
    sig = None
    if rx is not None and rx.signed_at is not None and rx.signature_path:
        try:
            sig = get_storage().get(rx.signature_path)
        except Exception:
            sig = None
    return build_patient_context(
        report,
        rules,
        cons,
        rx,
        lang=lang,
        mode=mode,
        signature_png=sig,
        page_map=page_map,
    )


def delete_report(db: Session, report: Report, actor: User) -> None:
    storage = get_storage()
    for f in report.files:
        storage.delete(f.storage_key)
    for model in (LabResult, Consultation, Prescription):
        for row in db.scalars(select(model).where(model.report_id == report.id)):
            db.delete(row)
    for f in list(report.files):
        db.delete(f)
    audit(db, actor, "report.delete", "report", report.id, None)
    patient = report.patient
    db.delete(report)
    db.flush()
    if not patient.reports:
        db.delete(patient)
