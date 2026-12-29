"""In-system notifications stored in the existing notifications table (channel IN_SYSTEM)."""
from datetime import timezone

from flask import current_app
from sqlalchemy.orm import joinedload

from database.connection import db
from database.models import Notification, User, utcnow


def _approved_ids(predicate):
    people = User.query.options(joinedload(User.account_status_record)).all()
    return [u.id for u in people if u.is_approved and predicate(u)]


def admin_user_ids():
    """Approved regular Administrators."""
    return _approved_ids(lambda u: u.is_admin)


def procurement_officer_ids():
    """Approved Procurement Officers."""
    return _approved_ids(lambda u: (u.position or "").strip() == "Procurement Officer")


def property_officer_ids():
    """Approved Supply and Property Officers."""
    return _approved_ids(lambda u: (u.position or "").strip() == "Supply and Property Officer")


def super_admin_user_ids():
    return _approved_ids(lambda u: u.is_super_admin)


def notify_user(user_id, trigger, title, message, *, reference_type=None, reference_id=None, dedup_key=None):
    """Create an in-system notification. Returns None when the dedup key already exists."""
    if dedup_key and Notification.query.filter_by(deduplication_key=dedup_key).first():
        return None

    now = utcnow()
    item = Notification(
        recipient_user_id=user_id,
        channel="IN_SYSTEM",
        event_trigger=trigger[:100],
        reference_type=reference_type,
        reference_id=reference_id,
        title=title[:200],
        message=message,
        delivery_status="SENT",
        sent_at=now,
        deduplication_key=dedup_key,
    )
    db.session.add(item)
    return item


def _notify(recipient_ids, trigger, title, message, *, reference_type=None, reference_id=None, dedup_key=None):
    created = []
    for recipient_id in recipient_ids:
        key = f"{dedup_key}:{recipient_id}" if dedup_key else None
        item = notify_user(recipient_id, trigger, title, message,
                           reference_type=reference_type, reference_id=reference_id, dedup_key=key)
        if item:
            created.append(item)
    return created


def notify_admins(trigger, title, message, **kwargs):
    return _notify(admin_user_ids(), trigger, title, message, **kwargs)


def notify_procurement_officers(trigger, title, message, **kwargs):
    return _notify(procurement_officer_ids(), trigger, title, message, **kwargs)


def notify_property_officers(trigger, title, message, **kwargs):
    return _notify(property_officer_ids(), trigger, title, message, **kwargs)


def notify_super_admins(trigger, title, message, **kwargs):
    return _notify(super_admin_user_ids(), trigger, title, message, **kwargs)


def _safe(callable_, *args, **kwargs):
    """Commit-and-forget wrapper for flows where a notification must never break the request."""
    try:
        callable_(*args, **kwargs)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Could not create notification")


def safe_notify_admins(*args, **kwargs):
    _safe(notify_admins, *args, **kwargs)


def safe_notify_procurement_officers(*args, **kwargs):
    _safe(notify_procurement_officers, *args, **kwargs)


def safe_notify_super_admins(*args, **kwargs):
    _safe(notify_super_admins, *args, **kwargs)


def unread_count(user_id):
    return (
        Notification.query
        .filter_by(recipient_user_id=user_id, channel="IN_SYSTEM", is_read=False, is_deleted=False)
        .count()
    )


def as_utc(value):
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value
