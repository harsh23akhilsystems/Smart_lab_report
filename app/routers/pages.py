"""HTML pages: home/wizard, report list, smart report (web/print), PDF download."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from app.config import get_settings
from app.i18n import LANGS
from app.limiter import limiter
from app.models import Patient, Report, Role, User
from app.schemas import PROBLEMS
from app.security import (
    CSRF,
    DB,
    CurrentUser,
    can_edit_report,
    get_report_for,
    optional_user,
    read_token,
    sign_token,
)
from app.services.demo import DEMO_PATIENT, create_sample_report
from app.services.latency_trace import collect
from app.services.pdf.export import export_pdf, inline_css
from app.services.report.generate import render_context
from app.services.timing import stage
from app.web import templates

router = APIRouter()
PDF_SALT = "report-pdf"
PDF_TTL_S = 300


@router.get("/", response_class=HTMLResponse)
def home(
    request: Request,
    user: Annotated[User | None, Depends(optional_user)],
    report: str | None = None,
    mode: str | None = None,
) -> Response:
    if user is None:
        return templates.TemplateResponse(request, "home.html", {})
    if user.role == Role.DOCTOR:
        return RedirectResponse("/doctor", status_code=303)
    if get_settings().demo_mode and not report and mode != "wizard":
        return templates.TemplateResponse(
            request,
            "quick.html",
            {
                "demo_patient": DEMO_PATIENT,
                "ai_on": get_settings().ai_enabled,
                "ai_model": get_settings().ai_model,
                "problems": PROBLEMS,
            },
        )
    # The wizard always starts empty: pre-filling it with the demo patient (DEMO_MODE) saved the demo's
    # name, age, gender, height and weight onto real uploads whenever a field was left unchanged.
    # The demo data is used only by the "See a sample report" button (create_sample_report).
    return templates.TemplateResponse(
        request,
        "wizard/wizard.html",
        {"problems": PROBLEMS, "resume_id": report or "", "demo_patient": None},
    )


@router.post("/demo/sample-report", dependencies=[CSRF])
def demo_sample_report(user: CurrentUser, db: DB) -> Response:
    """One click: build a full Smart Report from the bundled sample lab PDF."""
    if not get_settings().demo_mode:
        return RedirectResponse("/", status_code=303)
    report = create_sample_report(db, user)
    db.commit()
    return RedirectResponse(f"/report/{report.id}", status_code=303)


@router.get("/reports", response_class=HTMLResponse)
def reports_page(request: Request, user: CurrentUser, db: DB, deleted: int = 0) -> Response:
    q = select(Report).order_by(Report.created_at.desc()).limit(200)
    if user.role == Role.PATIENT:
        q = q.join(Patient).where(Patient.owner_user_id == user.id)
    rows = list(db.scalars(q))
    return templates.TemplateResponse(
        request, "reports/list.html", {"reports": rows, "deleted": bool(deleted)}
    )


def _lang(request: Request, report: Report) -> str:
    lang = request.query_params.get("lang") or report.language
    return lang if lang in LANGS else "en"


@router.get("/report/{report_id}", response_class=HTMLResponse)
def report_web(request: Request, report_id: str, user: CurrentUser, db: DB) -> Response:
    report = get_report_for(db, report_id, user)
    if report.rules_snapshot is None:
        return RedirectResponse(f"/?report={report.id}", status_code=303)
    ctx: dict[str, Any] = render_context(db, report, lang=_lang(request, report), mode="web")
    ctx.update(
        can_regenerate=user.role in (Role.STAFF, Role.DOCTOR, Role.ADMIN),
        can_edit=can_edit_report(user, report),
        can_delete=user.role in (Role.ADMIN, Role.STAFF)
        or (user.role == Role.PATIENT and report.patient.owner_user_id == user.id),
        flash=request.query_params.get("msg"),
    )
    return templates.TemplateResponse(request, "report/web.html", ctx)


@router.get("/report/{report_id}/print", response_class=HTMLResponse)
def report_print_preview(request: Request, report_id: str, user: CurrentUser, db: DB) -> Response:
    """The exact HTML Playwright prints (body pages), for checking layout in a browser."""
    report = get_report_for(db, report_id, user)
    if report.rules_snapshot is None:
        return RedirectResponse(f"/?report={report.id}", status_code=303)
    ctx = render_context(db, report, lang=_lang(request, report), mode="print")
    return templates.TemplateResponse(request, "report/print_body.html", {**ctx, "inline_css": inline_css()})


@router.get("/report/{report_id}/download")
def report_download(request: Request, report_id: str, user: CurrentUser, db: DB) -> Response:
    report = get_report_for(db, report_id, user)
    token = sign_token({"r": report.id, "u": user.id, "l": _lang(request, report)}, PDF_SALT)
    return RedirectResponse(f"/files/report/{token}", status_code=303)


@router.get("/files/report/{token}")
@limiter.limit("6/minute")  # each export launches a headless browser
async def report_pdf(request: Request, token: str, user: CurrentUser, db: DB) -> Response:
    data = read_token(token, PDF_SALT, PDF_TTL_S)
    if data.get("u") != user.id:
        return Response("Invalid link.", status_code=404)
    report = get_report_for(db, data["r"], user)
    if report.rules_snapshot is None:
        return Response("Report not generated yet.", status_code=409)
    lang = data.get("l", "en")

    def build(page_map: dict[str, int] | None) -> dict[str, Any]:
        return render_context(db, report, lang=lang, mode="print", page_map=page_map)

    with collect("pdf_export") as trace, stage("pdf.export"):
        trace.set_report(report)
        pdf = await export_pdf(build)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="Augastam-{report.public_ref}.pdf"',
            "Cache-Control": "no-store",
        },
    )
