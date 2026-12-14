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
  * Every approved Procurement Officer also gets an in-system reminder that pops up in the centre of the screen.
    It shows at every login for as long as the event is being reminded (see active_reminders) and does not
    depend on SMS. It is also created when the officer's browser asks for pending reminders.

The web process runs this by itself every few minutes (start_background_sender, REMINDER_SCHEDULER_* settings).
It can also be run from cron:   flask send-event-sms-reminders
"""
import threading
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy.exc import IntegrityError

from database.connection import db
from database.models import ProgramEvent, Notification, User, utcnow
from services import event_schedule as rules
from services import notification_service, proposal_reminders, sms_service

MANILA = ZoneInfo("Asia/Manila")
SEND_HOUR = 8
GRACE_HOURS = 23
MAX_ATTEMPTS = 3
RETRY_DELAYS_MINUTES = (15, 60)
STALE_CLAIM_MINUTES = 10  # a PENDING row older than this was abandoned by a crashed run
REFERENCE_TYPE = "EVENT"
TRIGGER_PREFIX = "EVENT_SMS_"
_SENDER_LOCK = threading.Lock()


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


def active_reminders(now=None):
    """The reminder each pending event is currently showing, as (event, offset, deadline, message).

    An event is "being reminded" from its first reminder (SEND_HOUR on that date) until the window of its last
    reminder closes, or until the proposal is submitted. While that is true, the reminder shown is the most
    recent one that has become due, so the officer always sees the latest wording ("3 days remaining", then
    "due today", ...)."""
    now = now or datetime.now(timezone.utc)
    active = []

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
        if deadline is None:
            continue

        offsets = sorted({schedule.days_offset for schedule in event.notification_schedules})
        if not offsets:
            continue

        last_window_end = due_at(deadline, offsets[-1]) + timedelta(hours=GRACE_HOURS)
        due_offsets = [offset for offset in offsets if due_at(deadline, offset) <= now]

        if not due_offsets or now > last_window_end:
            continue

        offset = due_offsets[-1]
        message = rules.reminder_message(event.event_title, event.event_code, deadline, offset)
        active.append((event, offset, deadline, message))

    return active


def in_app_dedup_key(event_id, offset, deadline, user_id):
    return dedup_key(event_id, offset, deadline, user_id) + ":INAPP"


def create_in_app_reminders(now=None, users=None):
    """Create the on-screen reminder for every event that is currently being reminded, for each officer. Safe
    to repeat: one notification per event + reminder + deadline + officer (unique deduplication key). Returns
    how many were created."""
    users = in_app_recipients() if users is None else users
    created = 0

    if not users:
        return created

    for event, offset, deadline, _sms_text in active_reminders(now):
        title, message = rules.in_app_reminder_text(event.event_title, event.event_code, deadline, offset)
        for user in users:
            item = notification_service.notify_user(
                user.id, "EVENT_REMINDER", title, message,
                reference_type=REFERENCE_TYPE, reference_id=event.event_id,
                dedup_key=in_app_dedup_key(event.event_id, offset, deadline, user.id),
            )
            if item is not None:
                created += 1

    if created:
        db.session.commit()

    return created


def start_background_sender(app):
    """Run process_event_sms_reminders every REMINDER_SCHEDULER_INTERVAL_SECONDS inside the web process, so
    SMS reminders go out without a cron job. Started once per process. Running it in several processes at once
    (or alongside cron) is safe: the unique deduplication key lets only one of them send each SMS."""
    if getattr(app, "_event_reminder_thread", None) is not None:
        return
    if not app.config.get("REMINDER_SCHEDULER_ENABLED", True):
        return

    with _SENDER_LOCK:
        if getattr(app, "_event_reminder_thread", None) is not None:
            return
        _start_sender_thread(app)


def _start_sender_thread(app):
    interval = max(60, int(app.config.get("REMINDER_SCHEDULER_INTERVAL_SECONDS", 300)))
    stop = threading.Event()

    def run():
        delay = 15  # first run shortly after start-up, then every `interval` seconds
        while not stop.wait(delay):
            delay = interval
            with app.app_context():
                try:
                    stats = process_event_sms_reminders()
                    if stats.get("sent") or stats.get("failed"):
                        app.logger.info("Event reminders: %s", stats)
                except Exception:  # noqa: BLE001 - keep the loop alive
                    db.session.rollback()
                    app.logger.exception("Background event reminder run failed")
                finally:
                    db.session.remove()

    thread = threading.Thread(target=run, name="event-reminder-sender", daemon=True)
    app._event_reminder_thread = thread
    thread.start()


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
            event = db.session.get(ProgramEvent, row.reference_id) if row.reference_id else None
            name = " ".join((event.event_title or "").split()) if event else "an event"
            about = f"{name} (Event ID {event.event_code})" if event and event.event_code else name
            masked = sms_service.mask_phone(user.phone_number)
            number = f" ({masked})" if masked.startswith("+") else ""
            notification_service.notify_user(
                user.id, "EVENT_REMINDER_FAILED", f"SMS reminder not delivered: {name}"[:200],
                f"The text message reminder for {about} could not be sent to your registered mobile number"
                f"{number} after {row.attempt_count} attempts. "
                "Check that the mobile number in My Profile is correct. The proposal still needs to be submitted.",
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

    try:
        proposal_reminders.create_stalled_notifications(now)
    except Exception:  # noqa: BLE001 - the SMS run below must still happen
        db.session.rollback()
        current_app.logger.exception("Could not create the notifications for proposals that are not moving")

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
