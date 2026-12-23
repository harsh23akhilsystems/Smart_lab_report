"""Doctor dashboard: queue, review, advice edits, approve and reopen."""

from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.core.security import CSRF, DB, hospital_filter
from app.core.security import require_role as _rr
from app.models import Consultation, Report, ReportStatus, Role, User
from app.services.ai.advice.doctor_edit import advice_from_form, changed_fields, medicine_warnings
from app.services.ai.advice.schemas import LIFESTYLE_ORDER, MEAL_SLOTS, ConsultationOutput
from app.services.ai.advice.service import active_consultation
from app.services.ai.evaluation import gate
from app.services.hospitals.service import report_in_scope
from app.services.rules.models import RulesResult
from app.web import templates

router = APIRouter(prefix="/doctor")
Doctor = Annotated[User, Depends(_rr(Role.DOCTOR))]


def _report(db: DB, report_id: str, user: User) -> Report:
    r = db.get(Report, report_id)
    if r is None or not report_in_scope(user, r):
        raise HTTPException(404, "Report not found.")
    return r


@router.get("", response_class=HTMLResponse)
def queue(request: Request, user: Doctor, db: DB) -> Response:
    mine = hospital_filter(user)  # only the doctor's own hospitals (and reports without a hospital)
    pending = db.find(Report, order="generated_at", status=ReportStatus.AWAITING_DOCTOR_REVIEW, **mine)
    recent = db.find(Report, order="-approved_at", limit=20, status=ReportStatus.DOCTOR_APPROVED, **mine)
    rows = []
    for r in pending:
        rules = RulesResult.model_validate(r.rules_snapshot) if r.rules_snapshot else None
        rows.append({"r": r, "rules": rules})
    return templates.TemplateResponse(
        request,
        "doctor/queue.html",
        {"rows": rows, "recent": recent, "profile_ok": bool(user.registration_no)},
    )


def _advice_form(out: ConsultationOutput) -> dict[str, Any]:
    return {
        "weight_summary": out.weightManagement.summary,
        "weight_tips": "\n".join(out.weightManagement.tips),
        # One card per line: category :: title :: why :: food, food :: swap-from (older reports: principles)
        "diet_cards": "\n".join(
            [
                " :: ".join([c.category, c.title, c.why, ", ".join(c.foods), c.swapFrom]).rstrip(" :")
                for c in out.dietCards
            ]
            or [f"include :: {p.title} :: {p.detail}" for p in out.diet.principles]
        ),
        "meals": {
            m.meal: "; ".join(f"{d.name} :: {d.note}" if d.note else d.name for d in m.dishes)
            or "; ".join(m.items)
            for m in out.diet.sampleDayPlan
        },
        "eat": "\n".join(f"{e.item} :: {e.reason}" for e in out.eat),
        "avoid": "\n".join(f"{e.item} :: {e.reason}" for e in out.avoid),
        "lifestyle": {c: "\n".join(t.tip for t in out.lifestyle if t.category == c) for c in LIFESTYLE_ORDER},
    }


@router.get("/reports/{report_id}", response_class=HTMLResponse)
def review(request: Request, report_id: str, user: Doctor, db: DB) -> Response:
    report = _report(db, report_id, user)
    if report.rules_snapshot is None:
        raise HTTPException(409, "This report has not been generated yet.")
    rules = RulesResult.model_validate(report.rules_snapshot)
    cons = active_consultation(db, report.id)
    out = ConsultationOutput.model_validate(cons.output) if cons else None
    by = {r.code: r for r in rules.results}
    return templates.TemplateResponse(
        request,
        "doctor/review.html",
        {
            "report": report,
            "patient": report.patient,
            "rules": rules,
            "oor": [by[c] for c in rules.out_of_range],
            "considerations": out.doctorOnlyConsiderations if out else [],
            "cons": cons,
            "advice_status": None
            if cons is None
            else gate.advice_status(cons.is_fallback, cons.evaluation_decision, cons.evaluation),
            "advice_status_text": gate.ADVICE_STATUS_TEXT,
            "advice": _advice_form(out) if out else None,
            "meal_slots": MEAL_SLOTS,
            "lifestyle_order": LIFESTYLE_ORDER,
            "profile_ok": bool(user.registration_no),
            "msg": request.query_params.get("msg"),
            "warn": request.query_params.getlist("warn"),
        },
    )


@router.post("/reports/{report_id}/advice", dependencies=[CSRF])
async def save_advice(request: Request, report_id: str, user: Doctor, db: DB) -> Response:
    report = _report(db, report_id, user)
    cons = active_consultation(db, report.id)
    if cons is None:
        raise HTTPException(409, "No advice to edit yet.")
    old = ConsultationOutput.model_validate(cons.output)
    form = {k: str(v or "") for k, v in (await request.form()).items()}
    validated = advice_from_form(form, old)
    warnings = medicine_warnings(validated)  # the guard warns on doctor text, it does not strip it

    changed = changed_fields(old, validated)
    if changed:
        cons.is_active = False
        db.add(
            Consultation(
                report_id=report.id,
                output=validated.model_dump(mode="json"),
                input_hash=cons.input_hash,
                model=cons.model,
                prompt_version=cons.prompt_version,
                is_fallback=cons.is_fallback,
                guard_triggered=bool(warnings),
                doctor_edited=True,
                is_active=True,
            )
        )
    db.commit()
    q = urlencode([("msg", "Advice saved"), *(("warn", w) for w in warnings[:5])])
    return RedirectResponse(f"/doctor/reports/{report.id}?{q}#advice", status_code=303)


@router.post("/reports/{report_id}/approve", dependencies=[CSRF])
def approve(report_id: str, user: Doctor, db: DB) -> Response:
    report = _report(db, report_id, user)
    if not user.registration_no:
        return RedirectResponse("/doctor/profile?msg=Add+your+registration+number+first", status_code=303)
    if report.status != ReportStatus.AWAITING_DOCTOR_REVIEW:
        raise HTTPException(409, "This report is not awaiting review.")
    report.status, report.approved_at = ReportStatus.DOCTOR_APPROVED, datetime.now(UTC)
    db.commit()
    return RedirectResponse("/doctor?msg=Report+approved", status_code=303)


@router.post("/reports/{report_id}/reopen", dependencies=[CSRF])
def reopen(report_id: str, user: Doctor, db: DB) -> Response:
    report = _report(db, report_id, user)
    if report.status != ReportStatus.DOCTOR_APPROVED:
        raise HTTPException(409, "Only approved reports can be reopened.")
    report.status, report.approved_at = ReportStatus.AWAITING_DOCTOR_REVIEW, None
    db.commit()
    return RedirectResponse(f"/doctor/reports/{report.id}?msg=Report+reopened", status_code=303)


@router.get("/profile", response_class=HTMLResponse)
def profile(request: Request, user: Doctor) -> Response:
    return templates.TemplateResponse(
        request,
        "doctor/profile.html",
        {"msg": request.query_params.get("msg")},
    )


@router.post("/profile", dependencies=[CSRF])
async def save_profile(request: Request, user: Doctor, db: DB) -> Response:
    form = await request.form()
    name = str(form.get("name") or "").strip()[:120]
    reg = str(form.get("registration_no") or "").strip()[:64]
    if name:
        user.name = name
    user.registration_no = reg or None
    db.commit()
    return RedirectResponse("/doctor/profile?msg=Profile+saved", status_code=303)
