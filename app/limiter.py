"""Rate limiting (slowapi). Disabled in tests."""

from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import get_settings

limiter = Limiter(key_func=get_remote_address, enabled=not get_settings().is_test)
