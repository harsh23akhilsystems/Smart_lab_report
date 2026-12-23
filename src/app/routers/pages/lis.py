"""LIS data page: browse LIS_RESULT (organization database, read-only), search by registration id, sync new
LIS data now and generate a Smart Report from an LIS order."""

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.core.config import get_settings
from app.core.limiter import limiter
from app.core.security import CSRF, DB, require_role
from app.integrations import lis_browser
from app.integrations.etl.config import get_etl_config
from app.integrations.etl.scheduler import sync_once
from app.models import Role, User
from app.services.hospitals.service import hospitals_for
from app.services.latency_trace import collect
from app.web import templates

router = APIRouter()
Viewer = Annotated[User, Depends(require_role(Role.STAFF, Role.DOCTOR, Role.ADMIN))]
Creator = Annotated[User, Depends(require_role(Role.STAFF, Role.ADMIN))]
FLASH = "lis_flash"


def _back(q: str = "", page: int = 1) -> str:
    params = {k: v for k, v in (("q", q), ("page", page if page > 1 else "")) if v}
    return "/lis" + (f"?{urlencode(params)}" if params else "")


@router.get("/lis", response_class=HTMLResponse)
@limiter.limit("60/minute")  # every view reads the organization database
def lis_page(request: Request, user: Viewer, db: DB, q: str = "", page: int = 1) -> Response:
    data = lis_browser.browse(q, page)
    states = lis_browser.order_states([r.order_id for r in data.rows]) if data.rows else {}
    ctx = {
        "data": data,
        "states": states,
        "can_generate": user.role in (Role.STAFF, Role.ADMIN),
        "hospitals": hospitals_for(db, user),
        "last_sync": lis_browser.last_sync(),
        "sync_minutes": get_etl_config().sync_minutes,
        "flash": request.session.pop(FLASH, None),
    }
    return templates.TemplateResponse(request, "lis/list.html", ctx)


@router.post("/lis/orders/{order_id}/generate", dependencies=[CSRF])
@limiter.limit(lambda: get_settings().rate_limit_generate)
def generate_from_lis(
    request: Request,
    order_id: str,
    user: Creator,
    db: DB,
    q: Annotated[str, Form(max_length=64)] = "",
    page: Annotated[int, Form(ge=1, le=10_000)] = 1,
    hospital_id: Annotated[str, Form(alias="hospitalId", max_length=32)] = "",
) -> Response:
    try:
        with collect("generate"):
            report_id = lis_browser.generate_for_order(db, user, order_id, hospital_id=hospital_id or None)
    except lis_browser.LisGenerateError as e:
        request.session[FLASH] = {"kind": "alert", "text": str(e)}
        return RedirectResponse(_back(q, page), status_code=303)
    return RedirectResponse(f"/report/{report_id}", status_code=303)


@router.post("/lis/sync", dependencies=[CSRF])
@limiter.limit("6/minute")
def sync_now(request: Request, user: Creator) -> Response:
    try:
        text = sync_once()
    except Exception as e:  # never show more than the error type
        text = f"error: {type(e).__name__}"
    kind = "alert" if text.startswith(("error", "refused", "busy", "alert")) else "info"
    request.session[FLASH] = {"kind": kind, "text": text}
    return RedirectResponse("/lis", status_code=303)
