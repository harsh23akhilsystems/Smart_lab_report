"""Admin page: every setting the app reads, with a short summary (secrets are never shown)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.models import Role, User
from app.security import require_role
from app.services.parameters_help import build_groups
from app.web import templates

router = APIRouter()

Admin = Annotated[User, Depends(require_role(Role.ADMIN))]


@router.get("/admin/parameters", response_class=HTMLResponse)
def parameters_page(request: Request, user: Admin) -> HTMLResponse:
    return templates.TemplateResponse(request, "admin/parameters.html", {"groups": build_groups()})
