"""HTML pages: home/wizard, report list, smart report (web/print), PDF download."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app.core.config import APP_DIR, get_settings
from app.core.limiter import limiter
from app.core.security import (
    CSRF,
    DB,
    CurrentUser,
    can_edit_report,
    get_report_for,
    optional_user,
    read_token,
    require_role,
    sign_token,
    visible_reports,
)
from app.i18n import LANGS
from app.models import Report, Role, User
from app.routers.api.v1.reports import regenerate
from app.schemas import PROBLEMS
from app.services.ai.monitoring import inspector
from app.services.demo import DEMO_PATIENT, create_sample_report
from app.services.hospitals import printing
from app.services.hospitals.print_template import PrintTemplate
from app.services.hospitals.service import (
    HospitalNotFound,
    hospital_for_new_report,
    hospitals_for,
    preferred_template,
)
from app.services.hospitals.service import (
    get_for as get_hospital_for,
)
from app.services.latency_trace import collect
from app.services.pdf.export import inline_css
from app.services.report.generate import delete_report, render_context
from app.services.timing import stage
from app.web import templates

router = APIRouter()
# Who may open the dev-only AI inspector: an AI response can hold doctor-only notes, so never patients.
INSPECTOR_ROLES = (Role.STAFF, Role.DOCTOR, Role.ADMIN)


def _may_inspect(user: User) -> bool:
    """Development only. With AUTH_DISABLED every "View as" role is the developer at the keyboard, so the
    panel shows for all of them; with real sign-in, staff/doctor/admin only."""
    if not inspector.inspector_enabled():
        return False
    return get_settings().auth_disabled or user.role in INSPECTOR_ROLES


# Built by `make ui` from frontend/ (and by the Dockerfile). `/` shows this React screen whenever it is built;
# without it, DEMO_MODE shows quick.html's plain HTML form and otherwise the wizard.
REACT_HOME = APP_DIR / "static" / "react" / "home.js"

PDF_SALT = "report-pdf"
PDF_TTL_S = 300


@router.get("/", response_class=HTMLResponse)
def home(
    request: Request,
    user: Annotated[User | None, Depends(optional_user)],
    db: DB,
    report: str | None = None,
    mode: str | None = None,
) -> Response:
    if user is None:  # no landing page: sign in, then back here (the React screen)
        return RedirectResponse("/login", status_code=303)
    if user.role == Role.DOCTOR:
        return RedirectResponse("/doctor", status_code=303)
    demo = get_settings().demo_mode
    if (demo or REACT_HOME.is_file()) and not report and mode != "wizard":
        return templates.TemplateResponse(
            request,
            "quick.html",
            {
                "demo_patient": DEMO_PATIENT,
                "ai_on": get_settings().ai_enabled,
                "problems": PROBLEMS,
                "max_upload_mb": get_settings().max_upload_mb,
                "react_ui": REACT_HOME.is_file(),
                "demo": demo,  # the "See a sample report" button works only in DEMO_MODE
                # Staff and admins choose the hospital the report is printed for.
                "pick_hospital": user.role in (Role.STAFF, Role.ADMIN),
                "hospitals": hospitals_for(db, user) if user.role in (Role.STAFF, Role.ADMIN) else [],
            },
        )
    # The wizard always starts empty: pre-filling it with the demo patient (DEMO_MODE) saved the demo's
    # name, age, gender, height and weight onto real uploads whenever a field was left unchanged.
    # The demo data is used only by the "See a sample report" button (create_sample_report).
    return templates.TemplateResponse(
        request,
        "wizard/wizard.html",
        {
            "problems": PROBLEMS,
            "resume_id": report or "",
            "demo_patient": None,
            "hospitals": hospitals_for(db, user) if user.role in (Role.STAFF, Role.ADMIN) else [],
        },
    )


@router.post("/demo/sample-report", dependencies=[CSRF])
def demo_sample_report(
    user: CurrentUser, db: DB, hospital_id: Annotated[str, Form(alias="hospitalId", max_length=32)] = ""
) -> Response:
    """One click: build a full Smart Report from the bundled sample lab PDF."""
    if not get_settings().demo_mode:
        return RedirectResponse("/", status_code=303)
    try:
        hospital = hospital_for_new_report(db, user, hospital_id or None)
    except HospitalNotFound:
        raise HTTPException(404, "This hospital was not found.") from None
    report = create_sample_report(db, user, hospital)
    db.commit()
    return RedirectResponse(f"/report/{report.id}", status_code=303)


@router.get("/reports", response_class=HTMLResponse)
def reports_page(request: Request, user: CurrentUser, db: DB, deleted: int = 0) -> Response:
    rows = visible_reports(db, user)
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
        activity_url=(
            f"/api/v1/reports/{report.id}/activity" if user.role in (Role.STAFF, Role.ADMIN) else None
        ),
        ai_inspector_url=(f"/report/{report.id}/ai-calls" if _may_inspect(user) else None),
        print_prefs=preferred_template(db, report.hospital_id),
        can_save_print=_can_save_print(db, user, report),
    )
    return templates.TemplateResponse(request, "report/web.html", ctx)


def _can_save_print(db: DB, user: User, report: Report) -> bool:
    """Staff of the report's hospital (and admins) may save its default printing format."""
    if report.hospital_id is None:
        return False
    try:
        get_hospital_for(db, user, report.hospital_id, edit=True)
    except HospitalNotFound:
        return False
    return True


# The report page's two buttons are plain browser forms (no JavaScript), so they answer with a redirect. The
# JSON versions are POST /api/v1/reports/{id}/regenerate-advice and DELETE /api/v1/reports/{id}. The paths
# stay as they are because report/web.html is design-locked.
@router.post("/api/reports/{report_id}/regenerate-advice", dependencies=[CSRF], include_in_schema=False)
@limiter.limit(lambda: get_settings().rate_limit_generate)
def regenerate_form(
    request: Request,
    report_id: str,
    user: Annotated[User, Depends(require_role(Role.STAFF, Role.DOCTOR, Role.ADMIN))],
    db: DB,
) -> Response:
    report = get_report_for(db, report_id, user)
    regenerate(db, report)
    from_doctor = "/doctor/" in (request.headers.get("referer") or "")
    target = f"/doctor/reports/{report.id}" if from_doctor else f"/report/{report.id}"
    return RedirectResponse(f"{target}?msg=New+advice+generated", status_code=303)


@router.post("/api/reports/{report_id}/delete", dependencies=[CSRF], include_in_schema=False)
def delete_form(report_id: str, user: CurrentUser, db: DB) -> Response:
    delete_report(db, get_report_for(db, report_id, user, edit=True))
    db.commit()
    return RedirectResponse("/reports?deleted=1", status_code=303)


@router.get("/report/{report_id}/ai-calls")
def report_ai_calls(report_id: str, user: CurrentUser, db: DB) -> Response:
    """Dev-only AI inspector: each AI call's exact request body and raw response for this report.

    Development only (production refuses AI_INSPECTOR); staff/doctor/admin, or any "View as" role when
    AUTH_DISABLED is on; from memory only.
    """
    if not _may_inspect(user):
        raise HTTPException(404, "Not found.")
    report = get_report_for(db, report_id, user)
    calls = inspector.as_json(inspector.calls_for(report.id))
    rebuilt = not calls
    if rebuilt:  # server restarted/reloaded since: rebuild the requests from the saved report
        from app.services.ai.monitoring.inspector_rebuild import rebuilt_calls

        calls = rebuilt_calls(db, report)
    return JSONResponse(
        {"calls": calls, "rebuilt": rebuilt and bool(calls)},
        headers={"Cache-Control": "private, no-store"},
    )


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
    """Without the format dialog (no JS, old links): the hospital's preferred format, else plain paper."""
    report = get_report_for(db, report_id, user)
    return RedirectResponse(pdf_link(report, user, _lang(request, report), None), status_code=303)


def pdf_link(report: Report, user: User, lang: str, template: PrintTemplate | None) -> str:
    """Signed, 5-minute download link for this user; carries the printing format when one was chosen."""
    payload = {"r": report.id, "u": user.id, "l": lang}
    if template is not None:
        payload["t"] = printing.template_json(template)
    return f"/files/report/{sign_token(payload, PDF_SALT)}"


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
    template = printing.template_from_json(data.get("t")) or preferred_template(db, report.hospital_id)
    with collect("pdf_export") as trace, stage("pdf.export"):
        trace.set_report(report)
        pdf = await printing.build_pdf(db, report, user.id, lang, template)
    if report.downloaded_at is None:  # the PDF shows "Downloaded: yes"
        report.downloaded_at = datetime.now(UTC)
    report.print_template = template.model_dump(mode="json")  # the format this report was last printed in
    report.print_template_at = datetime.now(UTC)
    db.commit()
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="Augastam-{report.public_ref}.pdf"',
            "Cache-Control": "no-store",
        },
    )
