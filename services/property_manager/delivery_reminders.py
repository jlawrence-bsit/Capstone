"""In-system notifications for deliveries that need attention: expected today, or past the expected date and still not
fully delivered (the same rule as the red marks of Delivery and Acquisition, services.property_manager.delivery.attention_counts).

Every approved Supply and Property Officer (who records the deliveries) gets one notification per record and expected
date. It is raised on the expected
date ("expected today") and, if the delivery still has not arrived, reworded the next day ("overdue"), so one record
never fills the Inbox. Changing the expected date starts a new one; the old one counts as done. Safe to run often:
the deduplication key is unique. Run with the event reminders (services/procurement_officer/event_reminders.py) and at sign-in.
"""
from datetime import date

from database.connection import db
from database.models import DeliveryRecord, Notification
from services.property_manager import delivery
from services.shared import notification_service

TRIGGER = "DELIVERY_DUE"
REFERENCE_TYPE = "DELIVERY"
FOLLOW_UP = "Follow-up with the supplier is required."
PROPERTY_POSITION = "Supply and Property Officer"


def follow_up(position):
    """The closing request of the notification (the same for every recipient: only Supply and Property Officers get it)."""
    return FOLLOW_UP


def _long_date(value):
    return f"{value:%A, %B} {value.day}, {value.year}"


def key(record_id, expected):
    return f"DELIVERY:{record_id}:{expected.isoformat()}"


def text(record, on, closing=FOLLOW_UP):
    """(title, message) for the record as it is on the day `on`."""
    state = delivery.status_label(record.status)
    about = (f"The delivery {record.delivery_code}"
             + (f" ({record.reference})" if record.reference else "")
             + (f" ({record.category})" if record.category else ""))
    if record.expected_date >= on:
        return (f"Delivery expected today: {record.delivery_code}",
                f"{about} is expected today, {_long_date(record.expected_date)}. Its status is \u201c{state}\u201d. {closing}")
    return (f"Delivery overdue: {record.delivery_code}",
            f"{about} was expected on {_long_date(record.expected_date)} and is still \u201c{state}\u201d. {closing}")


def records_due(on):
    """Records not fully delivered whose expected date is today or past."""
    return (DeliveryRecord.query
            .filter(DeliveryRecord.expected_date <= on, delivery.active(), delivery._not_delivered())
            .order_by(DeliveryRecord.expected_date, DeliveryRecord.record_id).all())


def create_notifications(now=None):
    """Raise or reword the notification of every delivery that needs attention. Returns how many were created."""
    on = delivery.today() if now is None else now.astimezone(delivery.MANILA).date()
    created = updated = 0
    N = Notification
    groups = ((notification_service.property_officer_ids(), FOLLOW_UP),)
    for record in records_due(on):
        base = key(record.record_id, record.expected_date)
        for people, closing in groups:
            if not people:
                continue
            title, message = text(record, on, closing)
            updated += N.query.filter(
                N.event_trigger == TRIGGER, N.reference_id == record.record_id, N.recipient_user_id.in_(people),
                N.deduplication_key.startswith(base + ":", autoescape=True), N.title != title,
                N.is_deleted.is_(False),  # a deleted one keeps the title it had when it was deleted
            ).update({N.title: title, N.message: message}, synchronize_session=False)
            created += len(notification_service._notify(
                people, TRIGGER, title, message, reference_type=REFERENCE_TYPE, reference_id=record.record_id,
                dedup_key=base))
    if created or updated:
        db.session.commit()
    return created


def expected_of(item):
    """The expected date the notification was raised for (from its key), or None."""
    parts = (item.deduplication_key or "").split(":")
    try:
        return date.fromisoformat(parts[2]) if len(parts) >= 3 and parts[0] == "DELIVERY" else None
    except ValueError:
        return None


def days_overdue(record, on):
    return max(0, (on - record.expected_date).days) if record.expected_date else 0

