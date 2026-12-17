"""HTML pages: home/wizard, report list, smart report (web/print), PDF download."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app.config import BASE_DIR, get_settings
from app.i18n import LANGS
from app.limiter import limiter
from app.models import Report, Role, User
from app.routers.reports_api import regenerate
from app.schemas import PROBLEMS
from app.security import (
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
from app.services.ai import inspector
from app.services.bodymap import styles as body_styles
from app.services.bodymap.categories import category_states
from app.services.demo import DEMO_PATIENT, create_sample_report
from app.services.latency_trace import collect
from app.services.pdf.export import export_pdf, inline_css
from app.services.report.generate import delete_report, render_context
from app.services.rules.models import RulesResult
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


# Built by `make ui` from frontend/. When it is missing, quick.html shows the plain HTML form instead.
REACT_HOME = BASE_DIR / "app" / "static" / "react" / "home.js"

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
                "problems": PROBLEMS,
                "max_upload_mb": get_settings().max_upload_mb,
                "react_ui": REACT_HOME.is_file(),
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
    )
    return templates.TemplateResponse(request, "report/web.html", ctx)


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
        from app.services.ai.inspector_rebuild import rebuilt_calls

        calls = rebuilt_calls(db, report)
    return JSONResponse(
        {"calls": calls, "rebuilt": rebuilt and bool(calls)},
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/report/{report_id}/body-map", response_class=HTMLResponse)
@limiter.limit("30/minute")  # 3D styles render on the server (cached after the first view)
def report_body_map(
    request: Request, report_id: str, user: CurrentUser, db: DB, style: str = "hologram"
) -> Response:
    """The report's body map in another style (web switch). Same data, only the figure differs."""
    report = get_report_for(db, report_id, user)
    if report.rules_snapshot is None or style not in body_styles.KEYS:
        raise HTTPException(404, "Not found.")
    states = category_states(RulesResult.model_validate(report.rules_snapshot).results)
    with stage(f"report.body_map.{style}"):
        svg = body_styles.render(style, states, report.patient.gender)
    return HTMLResponse(svg, headers={"Cache-Control": "private, no-store"})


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
    if report.downloaded_at is None:  # the PDF being downloaded now shows "Downloaded: yes"
        report.downloaded_at = datetime.now(UTC)

    def build(page_map: dict[str, int] | None) -> dict[str, Any]:
        return render_context(db, report, lang=lang, mode="print", page_map=page_map)

    with collect("pdf_export") as trace, stage("pdf.export"):
        trace.set_report(report)
        pdf = await export_pdf(build)
    db.commit()
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="Augastam-{report.public_ref}.pdf"',
            "Cache-Control": "no-store",
        },
    )
