"""SMS reminders for Program and Activity Schedule events.

How it works (and why it is safe to run often, restart, or run twice at once):
  * Nothing is pre-generated. Each run works out, from the event's CURRENT period, lead time and reminder
    offsets, which reminders are due now. Changing the period or lead time therefore changes every reminder
    date immediately and outdated ones can never be sent.
  * A reminder is due from SEND_HOUR (Asia/Manila) on its date and stays due for GRACE_HOURS; after that it is
    considered missed and is not sent late (a "3 days before" text arriving after the deadline would mislead).
  * One notifications row (channel SMS) is created per event + reminder + deadline + recipient, keyed by
    notifications.deduplication_key, which has a UNIQUE index. The row is inserted and committed BEFORE sending,
    so a second process, a restart or a retry can never send the same reminder twice.
  * A failed send is retried up to MAX_ATTEMPTS times with a growing delay, inside the reminder's window.
  * Reminders stop once the event is Submitted.
  * Recipients of the SMS are the approved Procurement Officer accounts that have a registered mobile number.
  * Every approved Procurement Officer also gets an in-system reminder (a notification that pops up on screen
    until acknowledged). It does not depend on SMS, and it is also created when the officer's browser asks for
    pending reminders, so the pop-up works even when the scheduled job has not run yet.

Run it from cron, for example every 15 minutes:   flask send-event-sms-reminders
"""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy.exc import IntegrityError

from database.connection import db
from database.models import ProgramEvent, Notification, User, utcnow
from services import event_schedule as rules
from services import notification_service, sms_service

MANILA = ZoneInfo("Asia/Manila")
SEND_HOUR = 8
GRACE_HOURS = 23
MAX_ATTEMPTS = 3
RETRY_DELAYS_MINUTES = (15, 60)
STALE_CLAIM_MINUTES = 10  # a PENDING row older than this was abandoned by a crashed run
REFERENCE_TYPE = "EVENT"
TRIGGER_PREFIX = "EVENT_SMS_"


def _aware(value):
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def due_at(deadline, offset):
    """When the reminder becomes due: SEND_HOUR Manila time on deadline + offset."""
    return datetime.combine(rules.reminder_date(deadline, offset), time(SEND_HOUR), tzinfo=MANILA)


def in_window(due, now):
    return due <= now <= due + timedelta(hours=GRACE_HOURS)


def dedup_key(event_id, offset, deadline, user_id):
    return f"EVENTSMS:{event_id}:{offset}:{deadline.isoformat()}:{user_id}"


def trigger_name(offset):
    return TRIGGER_PREFIX + ("BEFORE" if offset < 0 else "ON" if offset == 0 else "AFTER")


def retry_delay(attempts):
    return timedelta(minutes=RETRY_DELAYS_MINUTES[min(max(attempts - 1, 0), len(RETRY_DELAYS_MINUTES) - 1)])


def should_attempt(existing, now):
    """Decide what to do with an existing notification row for this reminder.
    existing is None (first time), or an object with delivery_status, attempt_count, next_attempt_at,
    last_attempt_at. Returns True when a send should be attempted now."""
    if existing is None:
        return True
    if existing.delivery_status == "SENT":
        return False
    if existing.attempt_count >= MAX_ATTEMPTS:
        return False
    if existing.delivery_status == "FAILED":
        next_at = _aware(existing.next_attempt_at)
        return next_at is None or next_at <= now
    # PENDING: another run claimed it. Only take over when that run evidently died.
    last = _aware(existing.last_attempt_at) or _aware(getattr(existing, "created_at", None))
    return last is not None and last <= now - timedelta(minutes=STALE_CLAIM_MINUTES)


def recipients():
    """Approved Procurement Officers with a mobile number."""
    return [
        u for u in User.query.filter(User.position == "Procurement Officer").order_by(User.id).all()
        if u.is_approved and u.phone_number
    ]


def in_app_recipients():
    """Every approved Procurement Officer, whether or not they have a mobile number."""
    return [
        u for u in User.query.filter(User.position == "Procurement Officer").order_by(User.id).all()
        if u.is_approved
    ]


def create_in_app_reminders(now=None, users=None):
    """Create the on-screen reminder for every reminder that is due, for each officer. Safe to repeat: one
    notification per event + reminder + deadline + officer (unique deduplication key). Returns how many were created."""
    now = now or datetime.now(timezone.utc)
    users = in_app_recipients() if users is None else users
    created = 0

    if not users:
        return created

    events = (
        ProgramEvent.query
        .filter(
            ProgramEvent.is_deleted.is_(False),
            ProgramEvent.submission_status == "PENDING",
            ProgramEvent.proposal_lead_days.isnot(None),
        )
        .all()
    )

    for event in events:
        deadline = rules.submission_deadline(event.start_date, event.proposal_lead_days)

        for schedule in list(event.notification_schedules):
            offset = schedule.days_offset

            if not in_window(due_at(deadline, offset), now):
                continue

            message = rules.reminder_message(event.event_title, event.event_code, deadline, offset)

            for user in users:
                item = notification_service.notify_user(
                    user.id, "EVENT_REMINDER", f"Collect and submit the proposal: {event.event_title}"[:200], message,
                    reference_type=REFERENCE_TYPE, reference_id=event.event_id,
                    dedup_key=dedup_key(event.event_id, offset, deadline, user.id) + ":INAPP",
                )
                if item is not None:
                    created += 1

    if created:
        db.session.commit()

    return created


def _attempt(row, user, message, now):
    row.attempt_count = (row.attempt_count or 0) + 1
    row.last_attempt_at = now
    db.session.commit()  # count the attempt before contacting the gateway

    result = sms_service.send_sms(user.phone_number, message, purpose="event-reminder")

    if result.accepted:
        row.delivery_status = "SENT"
        row.sent_at = utcnow()
        row.next_attempt_at = None
        row.provider_message_id = result.provider_message_id
        row.error_message = result.message if result.is_mock else None
    else:
        row.delivery_status = "FAILED"
        row.error_message = result.message
        row.next_attempt_at = now + retry_delay(row.attempt_count)

    db.session.commit()
    _tell_officer(row, user, result.accepted)
    return result.accepted


def _tell_officer(row, user, accepted):
    """Mirror the outcome into the officer's in-system Notifications. Never allowed to break the send."""
    try:
        if accepted:
            return  # the on-screen reminder is created separately and does not wait for the SMS
        elif row.attempt_count >= MAX_ATTEMPTS:
            notification_service.notify_user(
                user.id, "EVENT_REMINDER_FAILED", f"Reminder not delivered: {row.title}"[:200],
                f"The SMS reminder could not be sent after {row.attempt_count} attempts. {row.message}",
                reference_type=row.reference_type, reference_id=row.reference_id,
                dedup_key=f"{row.deduplication_key}:INAPP-FAILED",
            )
        else:
            return
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Could not record the in-system copy of an event reminder")


def process_event_sms_reminders(now=None):
    """Send every reminder that is due. Returns {'sent', 'failed', 'skipped', 'unavailable'}."""
    now = now or datetime.now(timezone.utc)
    stats = {"sent": 0, "failed": 0, "skipped": 0, "unavailable": False, "popups": 0}

    try:
        stats["popups"] = create_in_app_reminders(now)
    except Exception:  # noqa: BLE001 - the SMS run below must still happen
        db.session.rollback()
        current_app.logger.exception("Could not create the on-screen event reminders")

    available, reason = sms_service.availability()
    if not available:
        current_app.logger.warning("Event SMS reminders not processed: %s", reason)
        stats["unavailable"] = True
        return stats

    people = recipients()
    if not people:
        current_app.logger.warning("Event SMS reminders: no approved Procurement Officer has a mobile number.")
        return stats

    events = (
        ProgramEvent.query
        .filter(
            ProgramEvent.is_deleted.is_(False),
            ProgramEvent.submission_status == "PENDING",
            ProgramEvent.proposal_lead_days.isnot(None),
        )
        .all()
    )

    for event in events:
        deadline = rules.submission_deadline(event.start_date, event.proposal_lead_days)

        for schedule in list(event.notification_schedules):
            offset = schedule.days_offset
            due = due_at(deadline, offset)

            if not in_window(due, now):
                continue

            message = rules.reminder_message(event.event_title, event.event_code, deadline, offset)

            for user in people:
                key = dedup_key(event.event_id, offset, deadline, user.id)
                existing = Notification.query.filter_by(deduplication_key=key).first()

                if not should_attempt(existing, now):
                    stats["skipped"] += 1
                    continue

                row = existing
                if row is None:
                    row = Notification(
                        recipient_user_id=user.id,
                        channel="SMS",
                        event_trigger=trigger_name(offset),
                        reference_type=REFERENCE_TYPE,
                        reference_id=event.event_id,
                        title=f"{rules.offset_kind(offset)}: {event.event_title}"[:200],
                        message=message,
                        delivery_status="PENDING",
                        scheduled_for=due,
                        attempt_count=0,
                        deduplication_key=key,
                    )
                    db.session.add(row)
                    try:
                        db.session.commit()  # claim; the UNIQUE dedup index rejects a concurrent duplicate
                    except IntegrityError:
                        db.session.rollback()
                        stats["skipped"] += 1
                        continue

                try:
                    ok = _attempt(row, user, message, now)
                except Exception:  # noqa: BLE001 - one bad send must not stop the rest
                    db.session.rollback()
                    current_app.logger.exception("Event SMS reminder failed for event %s", event.event_id)
                    stats["failed"] += 1
                    continue

                stats["sent" if ok else "failed"] += 1

    return stats
