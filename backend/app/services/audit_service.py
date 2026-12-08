import json
from typing import Any, Optional
from sqlalchemy.orm import Session

from app.models.audit import AuditLog


def record_audit_log(
    db: Session,
    *,
    action: str,
    entity_type: str,
    description: str,
    entity_id: Optional[Any] = None,
    facility_id: Optional[int] = None,
    user=None,
    metadata: Optional[dict] = None,
) -> AuditLog:
    entry = AuditLog(
        user_id=user.id if user else None,
        username=user.username if user else "system",
        user_role=user.role if user else "System",
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        facility_id=facility_id,
        description=description,
        metadata_json=json.dumps(metadata, default=str) if metadata else None,
    )
    db.add(entry)
    return entry
