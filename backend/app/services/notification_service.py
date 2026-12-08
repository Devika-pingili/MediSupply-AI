from datetime import datetime, timezone
from typing import Optional
from sqlalchemy.orm import Session

from app.models.notification import Notification


def create_notification(
    db: Session,
    *,
    title: str,
    message: str,
    category: str,
    severity: str = "Medium",
    facility_id: Optional[int] = None,
    medicine_id: Optional[int] = None,
    batch_id: Optional[int] = None,
    deduplicate_unresolved: bool = True,
) -> Notification:
    if deduplicate_unresolved:
        existing = (
            db.query(Notification)
            .filter(
                Notification.title == title,
                Notification.category == category,
                Notification.facility_id == facility_id,
                Notification.medicine_id == medicine_id,
                Notification.is_resolved == False,
            )
            .first()
        )
        if existing:
            return existing

    notif = Notification(
        title=title,
        message=message,
        category=category,
        severity=severity,
        facility_id=facility_id,
        medicine_id=medicine_id,
        batch_id=batch_id,
    )
    db.add(notif)
    return notif


def mark_notification_read(db: Session, notification_id: int) -> Optional[Notification]:
    notif = db.query(Notification).filter(Notification.id == notification_id).first()
    if not notif:
        return None
    notif.is_read = True
    db.commit()
    db.refresh(notif)
    return notif


def resolve_notification(db: Session, notification_id: int, user) -> Optional[Notification]:
    notif = db.query(Notification).filter(Notification.id == notification_id).first()
    if not notif:
        return None
    notif.is_read = True
    notif.is_resolved = True
    notif.resolved_by_user_id = user.id if user else None
    notif.resolved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(notif)
    return notif
