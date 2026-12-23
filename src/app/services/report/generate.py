"""Report generation: confirmed results → rules snapshot → consultation → status.

Also loads everything needed to render a report (no AI calls on render).
"""

import secrets
from datetime import UTC, datetime
from typing import Any, Literal

from app.core.db import Session
from app.models import AIActivity, Consultation, LabResult, Report, ReportStatus
from app.services.ai.advice.service import active_consultation, get_or_create_consultation
from app.services.ai.providers.client import ChatClient
from app.services.hospitals.print_template import PrintTemplate
from app.services.hospitals.service import brand_for, stamp_report
from app.services.report.context import build_patient_context
from app.services.rules.engine import run_rules
from app.services.rules.models import PatientInput, ResultInput, RulesInput, RulesResult
from app.services.timing import stage


class GenerationError(Exception):
    """User-facing problem (message safe to show)."""


def new_public_ref(db: Session) -> str:
    year = datetime.now(UTC).year
    for _ in range(20):
        ref = f"AGL-{year}-{secrets.randbelow(900000) + 100000}"
        if not db.exists(Report, public_ref=ref):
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
    stamp_report(db, report)  # the hospital's details as they are now (None: standard branding)
    report.status = ReportStatus.GENERATED
    report.generated_at = report.generated_at or datetime.now(UTC)
    before = active_consultation(db, report.id)
    with stage("report.consultation"):
        cons = get_or_create_consultation(
            db, report, rules, force=force_ai, client=client, use_default_client=use_default_client
        )
    # New advice (e.g. the patient changed diet or allergies) has not been reviewed by the doctor.
    advice_changed = before is not None and cons is not None and cons.id != before.id

    if was_approved and not values_changed and not advice_changed and not force_ai:
        report.status = ReportStatus.DOCTOR_APPROVED  # nothing changed → keep approval
    else:
        if was_approved:
            report.approved_at = None  # reopened: the report shows "Consultation: no" again
        report.status = ReportStatus.AWAITING_DOCTOR_REVIEW
    db.flush()
    return rules


def render_context(
    db: Session,
    report: Report,
    *,
    lang: str,
    mode: Literal["web", "print"],
    page_map: dict[str, int] | None = None,
    template: PrintTemplate | None = None,
) -> dict[str, Any]:
    """The report's template context, built from the report itself: its stored results (`rules_snapshot`),
    its patient and its active advice. The patient template is an allow-list (no doctor-only data)."""
    if report.rules_snapshot is None:
        raise GenerationError("This report has not been generated yet.")
    rules = RulesResult.model_validate(report.rules_snapshot)
    try:
        patient = report.patient
    except LookupError as e:
        raise GenerationError("This report has no patient details.") from e
    cons = active_consultation(db, report.id)
    return build_patient_context(
        report,
        rules,
        cons,
        patient=patient,
        lang=lang,
        mode=mode,
        page_map=page_map,
        brand=brand_for(db, report),
        template=template,
    )


def delete_report(db: Session, report: Report) -> None:
    children: list[LabResult | Consultation | AIActivity] = [
        *report.results,
        *report.consultations,
        *db.find(AIActivity, report_id=report.id),
    ]
    for row in children:
        db.delete(row)
    patient = report.patient
    db.delete(report)
    db.flush()
    if not patient.reports:
        db.delete(patient)
