"""Append-only audit trail (docs/specs/doctor-review.md). Diffs hold field values, never free-text PHI
beyond the changed fields themselves."""

from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditLog, User


def audit(
    db: Session,
    actor: User | None,
    action: str,
    entity_type: str,
    entity_id: str,
    diff: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditLog(
            actor_id=actor.id if actor else None,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            diff=diff,
        )
    )
