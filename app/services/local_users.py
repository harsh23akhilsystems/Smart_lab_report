"""Local users for sign-in-free mode (AUTH_DISABLED=true, development only) and for `make seed`.

With AUTH_DISABLED the app signs every visitor in automatically as one of these users, and the
top bar lets you switch role (patient / doctor / staff / admin) without a password.
"""

import io
import secrets

from PIL import Image, ImageDraw
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Role, User
from app.security import hash_password
from app.services.storage import get_storage

LOCAL_USERS: dict[Role, tuple[str, str]] = {
    Role.PATIENT: ("patient@augastam.local", "Demo Patient"),
    Role.DOCTOR: ("doctor@augastam.local", "Dr. Demo Sharma"),
    Role.STAFF: ("staff@augastam.local", "Clinic Staff"),
    Role.ADMIN: ("admin@augastam.local", "Admin User"),
}
DEMO_REGISTRATION_NO = "DEMO-REG-12345"


def _signature_png() -> bytes:
    img = Image.new("RGBA", (360, 120), (255, 255, 255, 0))
    d = ImageDraw.Draw(img)
    pts = [(20, 80), (70, 40), (110, 85), (160, 35), (200, 80), (250, 50), (330, 70)]
    d.line(pts, fill=(11, 31, 77, 255), width=4)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def ensure_local_users(db: Session, password: str | None = None) -> dict[Role, User]:
    """Create the four local users if missing. Without a password they get a random unusable one."""
    out: dict[Role, User] = {}
    for role, (email, name) in LOCAL_USERS.items():
        u = db.scalar(select(User).where(User.email == email))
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
        if role == Role.DOCTOR and not u.signature_path:
            u.registration_no = u.registration_no or DEMO_REGISTRATION_NO
            u.signature_path = get_storage().put(_signature_png())
        out[role] = u
    db.commit()
    return out


def local_user(db: Session, role: Role) -> User | None:
    email = LOCAL_USERS[role][0]
    return db.scalar(select(User).where(User.email == email))
