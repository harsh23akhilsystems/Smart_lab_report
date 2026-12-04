"""Create demo users for local development.  uv run python -m app.cli.seed

Refuses to run outside APP_ENV=development. With AUTH_DISABLED=true you don't need this:
the app creates the same users automatically and signs you in without a password.
"""

import sys

from app.config import get_settings
from app.db import SessionLocal
from app.services.local_users import LOCAL_USERS, ensure_local_users

DEMO_PASSWORD = "Augastam@123"


def main() -> None:
    if not get_settings().is_dev:
        sys.exit("Refusing to seed demo users outside APP_ENV=development.")
    with SessionLocal() as db:
        ensure_local_users(db, password=DEMO_PASSWORD)
    print(f"Demo users (password: {DEMO_PASSWORD}):")
    for role, (email, _) in LOCAL_USERS.items():
        print(f"  {role.value:8} {email}")


if __name__ == "__main__":
    main()
