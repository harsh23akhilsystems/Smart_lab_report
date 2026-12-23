"""Settings now live in app.core.config; import them from there.

This module stays only because two locked design files (services/report/visuals.py and
services/pdf/export.py) import `app.config`, and the design lock forbids editing them without the
owner's approval. Remove it once the owner approves changing those two import lines.
"""

from app.core.config import BASE_DIR, get_settings

__all__ = ["BASE_DIR", "get_settings"]
