"""Rate limiting (slowapi). Disabled in tests."""

from fastapi import HTTPException, Request
from limits import parse
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import get_settings


def client_key(request: Request) -> str:
    """One bucket per client: API key or signed-in user, else the IP address."""
    from app.core.security import client_id

    return client_id(request) or f"ip:{get_remote_address(request)}"


limiter = Limiter(key_func=client_key, enabled=not get_settings().is_test)


def api_rate_limit(request: Request) -> None:
    """Dependency on every /api/v1 route: the overall limit, on top of the stricter per-route ones."""
    if limiter.enabled and not limiter.limiter.hit(
        parse(get_settings().rate_limit_api), "api", client_key(request)
    ):
        raise HTTPException(429, "Too many requests. Please wait a minute and try again.")
