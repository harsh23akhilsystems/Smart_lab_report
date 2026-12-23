"""Local users for sign-in-free mode (AUTH_DISABLED=true, development only) and for `make seed`.

With AUTH_DISABLED the app signs every visitor in automatically as one of these users, and the
top bar lets you switch role (patient / doctor / staff / admin) without a password.
"""

import secrets

from app.core.db import Session
from app.core.security import hash_password
from app.models import Role, User

LOCAL_USERS: dict[Role, tuple[str, str]] = {
    Role.PATIENT: ("patient@augastam.local", "Demo Patient"),
    Role.DOCTOR: ("doctor@augastam.local", "Dr. Demo Sharma"),
    Role.STAFF: ("staff@augastam.local", "Clinic Staff"),
    Role.ADMIN: ("admin@augastam.local", "Admin User"),
}
DEMO_REGISTRATION_NO = "DEMO-REG-12345"


def ensure_local_users(db: Session, password: str | None = None) -> dict[Role, User]:
    """Create the four local users if missing. Without a password they get a random unusable one."""
    out: dict[Role, User] = {}
    for role, (email, name) in LOCAL_USERS.items():
        u = db.first(User, email=email)
        if u is None:
            u = User(
                email=email,
                name=name,
                role=role,
                password_hash=hash_password(password or secrets.token_urlsafe(32)),
            )
            db.add(u)
        elif password:
            u.password_hash = hash_password(password)
        if role == Role.DOCTOR and not u.registration_no:
            u.registration_no = DEMO_REGISTRATION_NO
        out[role] = u
    db.commit()
    return out


def local_user(db: Session, role: Role) -> User | None:
    email = LOCAL_USERS[role][0]
    return db.first(User, email=email)


def local_users(db: Session) -> list[User]:
    """The local users that exist (staff and doctor get the demo hospitals)."""
    return [u for role in LOCAL_USERS if (u := local_user(db, role)) is not None]
