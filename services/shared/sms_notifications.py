"""Text messages for the in-system notifications: what reaches the bell also reaches the recipient's phone.

Run by the background sender together with the event reminders (services/procurement_officer/event_reminders.py), every few minutes:
  * TEXTS lists the notifications that are texted. Event reminders are not here: they have their own SMS schedule.
  * Notifications of one kind waiting for the same person go out as one message ("3 proposals need follow-up ..."),
    at most one per MIN_GAP, so a busy day does not use up the sending limit of the SMS gateway.
  * Messages wait for SEND_FROM to SEND_UNTIL (Asia/Manila), except the ANY_TIME ones.
  * Only a notification that is unread, whose action is still open, and that is less than GRACE old is texted.
  * A text holds no names, email addresses or file names; those stay in the system.

One notifications row (channel SMS, reference NOTIFICATION) is kept per message, with the newest notification it covers
as reference_id; the next message starts after that one. The row is committed before sending and its deduplication key
is unique, so nothing is sent twice. Failed messages are tried again like the event reminders and end up in the delivery
problems on System Health.
"""
import re
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone

from flask import current_app
from sqlalchemy.exc import IntegrityError

from database.connection import db
from database.models import Notification, User, utcnow
from services.shared import notification_urgency, sms_service
from services.procurement_officer.event_reminders import MANILA, retry_delay, should_attempt

REFERENCE_TYPE = "NOTIFICATION"
SEND_FROM, SEND_UNTIL = time(8), time(20)
GRACE = timedelta(hours=24)
MIN_GAP = timedelta(hours=1)
ANY_TIME = ("SECURITY_FAILED_LOGINS",)
CODES_SHOWN = 5


def _not_moving(items):
    codes = [re.split(r"(?:Proposal No\.|PROP (?:ID|NO\.)) ", item.title)[-1] for item in items]  # older titles say PROP NO. or PROP ID
    if len(codes) == 1:
        return f"Proposal No. {codes[0]} needs follow-up. Please contact its current office."
    listed = ", ".join(codes[:CODES_SHOWN]) + (f" and {len(codes) - CODES_SHOWN} more" if len(codes) > CODES_SHOWN else "")
    return f"{len(codes)} proposals need follow-up: Proposal No. {listed}. Please contact their current offices."


def _delivery(items):
    codes = [item.title.rpartition(": ")[2] for item in items]
    if len(codes) == 1:
        late = items[0].title.startswith("Delivery overdue")
        return f"Delivery {codes[0]} is {'overdue' if late else 'expected today'}. Please follow up with the supplier."
    listed = ", ".join(codes[:CODES_SHOWN]) + (f" and {len(codes) - CODES_SHOWN} more" if len(codes) > CODES_SHOWN else "")
    return f"{len(codes)} deliveries need follow-up: {listed}. Please follow up with the suppliers."


TEXTS = {
    "DELIVERY_DUE": _delivery,
    "PROPOSAL_NOT_MOVING": _not_moving,
    "REGISTRATION_READY": lambda items: (
        "A new registration is ready for review." if len(items) == 1
        else f"{len(items)} new registrations are ready for review."),
    "SECURITY_FAILED_LOGINS": lambda items: "Repeated failed sign-in attempts were detected. Check Security Monitoring.",
    "BACKUP_RESTORED": lambda items: "The database was restored from a backup. Sign in to see the details.",
}


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def _may_send(trigger, now):
    return trigger in ANY_TIME or SEND_FROM <= now.astimezone(MANILA).time() < SEND_UNTIL


def _messages():
    return Notification.query.filter_by(channel="SMS", reference_type=REFERENCE_TYPE)


def waiting(now):
    """{(user id, trigger): [notifications]} still to be texted, oldest first."""
    found = defaultdict(list)
    for item in Notification.query.filter(
        Notification.channel == "IN_SYSTEM", Notification.event_trigger.in_(TEXTS), Notification.is_read.is_(False),
        Notification.is_deleted.is_(False), Notification.created_at > now - GRACE, Notification.created_at <= now,
    ).order_by(Notification.notification_id):
        if notification_urgency.status(item, now)["action"] in (notification_urgency.OPEN, notification_urgency.NONE):
            found[item.recipient_user_id, item.event_trigger].append(item)

    for key in list(found):
        last = _messages().filter_by(recipient_user_id=key[0], event_trigger=key[1]).order_by(
            Notification.reference_id.desc()).first()
        if last is None:
            continue
        found[key] = [item for item in found[key] if item.notification_id > last.reference_id]
        if not found[key] or _utc(last.created_at) > now - MIN_GAP:
            del found[key]
    return found


def _claim(user_id, trigger, items):
    """The committed row of a new message, or None when another process has just taken it."""
    newest = items[-1].notification_id
    row = Notification(
        recipient_user_id=user_id, channel="SMS", event_trigger=trigger, reference_type=REFERENCE_TYPE, reference_id=newest,
        title=items[-1].title if len(items) == 1 else f"{len(items)} notifications: {items[-1].title}"[:200],
        message=f"CCSFP: {TEXTS[trigger](items)}", delivery_status="PENDING", attempt_count=0,
        deduplication_key=f"NOTIFSMS:{user_id}:{newest}",
    )
    db.session.add(row)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None
    return row


def _send(row, now):
    user = db.session.get(User, row.recipient_user_id)
    if user is None or not user.is_approved or not user.phone_number:
        return None
    row.attempt_count = (row.attempt_count or 0) + 1
    row.last_attempt_at = now
    db.session.commit()  # count the attempt before contacting the gateway

    result = sms_service.send_sms(user.phone_number, row.message, purpose="notification")
    row.delivery_status = "SENT" if result.accepted else "FAILED"
    row.sent_at = utcnow() if result.accepted else None
    row.next_attempt_at = None if result.accepted else now + retry_delay(row.attempt_count)
    row.error_message = result.message if result.is_mock or not result.accepted else None
    row.provider_message_id = result.provider_message_id
    db.session.commit()
    return result.accepted


def send_notification_sms(now=None):
    """Text what is waiting, and try failed messages again. Returns {"sent", "failed"}."""
    now = now or datetime.now(timezone.utc)
    stats = {"sent": 0, "failed": 0}
    if not sms_service.is_available():
        return stats

    rows = [
        row for row in _messages().filter(
            Notification.delivery_status != "SENT", Notification.created_at > now - GRACE)
        if should_attempt(row, now) and _may_send(row.event_trigger, now)
    ]
    for (user_id, trigger), items in waiting(now).items():
        user = db.session.get(User, user_id)
        if _may_send(trigger, now) and user is not None and user.is_approved and user.phone_number:
            row = _claim(user_id, trigger, items)
            if row is not None:
                rows.append(row)

    for row in rows:
        try:
            accepted = _send(row, now)
        except Exception:  # noqa: BLE001 - one bad send must not stop the rest
            db.session.rollback()
            current_app.logger.exception("Notification SMS failed")
            accepted = False
        if accepted is not None:
            stats["sent" if accepted else "failed"] += 1
    return stats
