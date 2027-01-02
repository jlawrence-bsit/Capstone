"""Reminders for Program and Activity Schedule events, in the system: Notifications and the pop-up in the centre of the screen.

How it works (and why it is safe to run often, restart, or run twice at once):
  * Nothing is pre-generated. Each run works out, from the event's CURRENT period, lead time and reminder
    offsets, which reminders are due now. Changing the period or lead time therefore changes every reminder
    date immediately.
  * A reminder is due from REMIND_HOUR (Asia/Manila) on its date; the last one stays for GRACE_HOURS.
  * One notifications row is created per event + reminder + deadline + officer, keyed by notifications.deduplication_key,
    which has a UNIQUE index, so a second process or a restart can never create the same reminder twice.
  * Reminders stop once the event is Submitted.
  * Every approved Procurement Officer gets the reminder. It shows at every login for as long as the event is being
    reminded (see active_reminders). It is also created when the officer's browser asks for pending reminders.

The web process runs this by itself every few minutes (start_background_reminders, REMINDER_SCHEDULER_* settings).
It can also be run from cron:   flask create-event-reminders
"""
import threading
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import String, and_, cast, exists, func, literal, or_

from database.connection import db
from database.models import ProcurementEventNotificationSchedule, ProgramEvent, Notification, User
from services.procurement_officer import event_schedule as rules
from services.shared import notification_service, system_controls
from services.procurement_officer import proposal_reminders

MANILA = ZoneInfo("Asia/Manila")
REMIND_HOUR = 8
GRACE_HOURS = 23
REFERENCE_TYPE = "EVENT"
_START_LOCK = threading.Lock()


def due_at(deadline, offset):
    """When the reminder becomes due: REMIND_HOUR Manila time on deadline + offset."""
    return datetime.combine(rules.reminder_date(deadline, offset), time(REMIND_HOUR), tzinfo=MANILA)


# ------------------------------------------------------------------ "Due Soon"
# An event not submitted yet is "Due Soon" from the moment one of ITS OWN reminders set before the deadline is due
# (REMIND_HOUR Manila time on that reminder's date), or once such a reminder has been created for its current deadline,
# until the deadline day (then it is "Due"). How many days are left plays no part: an event without a reminder before
# its deadline stays "Pending" until the deadline. users/procurement_officer/event_schedule.py (status, filter) and
# services/shared/notification_urgency.py (the amber mark) use these.

def last_reminder_day(now=None):
    """The latest date whose reminders are due by now: today from REMIND_HOUR (Manila), otherwise yesterday."""
    local = (now or datetime.now(timezone.utc)).astimezone(MANILA)
    return local.date() if local.time() >= time(REMIND_HOUR) else local.date() - timedelta(days=1)


def _sent_pattern(event_id, deadline):
    # Keys of the reminders before this deadline (in_app_dedup_key).
    return f"EVENTSMS:{event_id}:-%:{deadline.isoformat()}:%"


def sent_before(deadlines):
    """Of {event_id: deadline}, the ids of the events a reminder was already created for (one query for a whole list)."""
    patterns = [_sent_pattern(event_id, deadline) for event_id, deadline in deadlines.items() if deadline is not None]
    if not patterns:
        return set()
    keys = db.session.query(Notification.deduplication_key).filter(
        or_(*(Notification.deduplication_key.like(pattern) for pattern in patterns)))
    return {int(key.split(":")[1]) for (key,) in keys}


def is_due_soon(event, deadline, now=None, sent=None):
    """True while a reminder before the deadline is due or was created and the deadline day has not come.
    sent: sent_before() of the whole list, when there is one."""
    now = now or datetime.now(timezone.utc)
    if deadline is None or event.submission_status == "SUBMITTED" or deadline <= now.astimezone(MANILA).date():
        return False
    last = last_reminder_day(now)
    if any(s.days_offset < 0 and rules.reminder_date(deadline, s.days_offset) <= last for s in event.notification_schedules):
        return True
    if sent is not None:
        return event.event_id in sent
    return db.session.query(exists().where(
        Notification.deduplication_key.like(_sent_pattern(event.event_id, deadline)))).scalar()


def due_soon_clause(now=None):
    """is_due_soon as an SQL condition on ProgramEvent, for the "Due Soon" and "Pending" filters."""
    now = now or datetime.now(timezone.utc)
    E, S, N = ProgramEvent, ProcurementEventNotificationSchedule, Notification
    deadline = E.start_date - E.proposal_lead_days  # date - integer = date
    triggered = exists().where(S.event_id == E.event_id, S.days_offset < 0,
                               deadline + S.days_offset <= last_reminder_day(now))
    sent = exists().where(N.deduplication_key.like(
        literal("EVENTSMS:") + cast(E.event_id, String) + literal(":-%:")
        + func.to_char(deadline, "YYYY-MM-DD") + literal(":%")))
    return and_(E.submission_status != "SUBMITTED", deadline > now.astimezone(MANILA).date(), or_(triggered, sent))


def in_app_recipients():
    """Every approved Procurement Officer."""
    return [
        u for u in User.query.filter(User.position == "Procurement Officer").order_by(User.id).all()
        if u.is_approved
    ]


def active_reminders(now=None):
    """The reminder each pending event is currently showing, as (event, offset, deadline).

    An event is "being reminded" from its first reminder (REMIND_HOUR on that date) until the window of its last
    reminder closes, or until the proposal is submitted. While that is true, the reminder shown is the most
    recent one that has become due, so the officer always sees the latest wording ("3 days remaining", then
    "due today", ...). An event whose deadline is today or past is always reminded until it is submitted, also without a
    chosen reminder for that day (offset = days past the deadline; see in_app_key_offset)."""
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

    today = now.astimezone(MANILA).date()
    for event in events:
        deadline = rules.submission_deadline(event.start_date, event.proposal_lead_days)
        if deadline is None:
            continue

        offsets = sorted({schedule.days_offset for schedule in event.notification_schedules})
        due_offsets = [offset for offset in offsets if due_at(deadline, offset) <= now]
        in_window = bool(due_offsets) and now <= due_at(deadline, offsets[-1]) + timedelta(hours=GRACE_HOURS)

        late_by = (today - deadline).days
        if deadline <= today and (not due_offsets or due_offsets[-1] < late_by):
            # Due today or overdue (the red mark of the schedule) with no chosen reminder for today: it is still
            # reminded, in words that fit today, until the proposal is submitted, whatever reminders were chosen.
            offset = late_by
        elif in_window:
            offset = due_offsets[-1]
        else:
            continue
        active.append((event, offset, deadline))

    return active


def in_app_key_offset(event, offset):
    """The part of the reminder's key that names it: the chosen reminder, or "late" for an overdue event that has no
    chosen reminder for the current day (its wording follows the days overdue, under one key)."""
    chosen = {schedule.days_offset for schedule in event.notification_schedules}
    return offset if offset in chosen or offset == 0 else "late"


def in_app_dedup_key(event_id, offset, deadline, user_id):
    # The words EVENTSMS and INAPP are those of the reminders already saved: changing them would create those again.
    return f"EVENTSMS:{event_id}:{offset}:{deadline.isoformat()}:{user_id}:INAPP"


# How earlier versions of the reminder ended, and what it says now.
OLD_WORDING = (
    ("Obtain it from the event head and submit it before the deadline.", rules.COORDINATE),
    ("Obtain it from the event head and submit it before the end of the day.", rules.COORDINATE),
    ("Obtain it from the event head and submit it as soon as possible.", rules.COORDINATE_OVERDUE),
)


def update_old_wording():
    """Give reminders created before the wording changed the current one: also read and archived ones, and those of
    events already submitted. The caller commits."""
    N, changed = Notification, 0
    for old, new in OLD_WORDING:
        changed += N.query.filter(
            N.channel == "IN_SYSTEM", N.event_trigger == "EVENT_REMINDER", N.message.endswith(old, autoescape=True),
        ).update({N.message: func.replace(N.message, old, new)}, synchronize_session=False)
    return changed


def create_in_app_reminders(now=None, users=None):
    """Create the on-screen reminder for every event that is currently being reminded, for each officer. Safe
    to repeat: one notification per event + reminder + deadline + officer (unique deduplication key); one that is
    already there gets the current title and wording. Returns how many were created."""
    users = in_app_recipients() if users is None else users
    created, updated = 0, update_old_wording()
    if updated:
        db.session.commit()

    if not users:
        return created

    for event, offset, deadline in active_reminders(now):
        title, message = rules.in_app_reminder_text(event.event_title, event.event_code, deadline, offset)
        for user in users:
            key = in_app_dedup_key(event.event_id, in_app_key_offset(event, offset), deadline, user.id)
            updated += Notification.query.filter(  # a deleted one keeps the words it had when it was deleted
                Notification.deduplication_key == key, Notification.message != message, Notification.is_deleted.is_(False),
            ).update({Notification.title: title, Notification.message: message}, synchronize_session=False)
            item = notification_service.notify_user(
                user.id, "EVENT_REMINDER", title, message,
                reference_type=REFERENCE_TYPE, reference_id=event.event_id,
                dedup_key=key,
            )
            if item is not None:
                created += 1

    if created or updated:
        db.session.commit()

    return created


def start_background_reminders(app):
    """Run process_reminders every REMINDER_SCHEDULER_INTERVAL_SECONDS inside the web process, so reminders appear
    without a cron job. Started once per process. Running it in several processes at once (or alongside cron) is
    safe: the unique deduplication key lets only one of them create each reminder."""
    if getattr(app, "_event_reminder_thread", None) is not None:
        return
    if not app.config.get("REMINDER_SCHEDULER_ENABLED", True):
        return

    with _START_LOCK:
        if getattr(app, "_event_reminder_thread", None) is not None:
            return
        _start_thread(app)


def restart_background_reminders(app):
    """Start the reminders again when their thread has stopped (System Health); a running one is left alone."""
    if not app.config.get("REMINDER_SCHEDULER_ENABLED", True):
        return
    with _START_LOCK:
        thread = getattr(app, "_event_reminder_thread", None)
        if thread is None or not thread.is_alive():
            _start_thread(app)


def _start_thread(app):
    interval = max(60, int(app.config.get("REMINDER_SCHEDULER_INTERVAL_SECONDS", 300)))
    stop = threading.Event()

    def run():
        delay = 15  # first run shortly after start-up, then every `interval` seconds
        while not stop.wait(delay):
            delay = interval
            with app.app_context():
                try:
                    if system_controls.get("reminders_paused") or system_controls.get("maintenance"):
                        continue
                    created = process_reminders()
                    if created:
                        app.logger.info("Event reminders created: %s", created)
                except Exception:  # noqa: BLE001 - keep the loop alive
                    db.session.rollback()
                    app.logger.exception("Background event reminder run failed")
                finally:
                    db.session.remove()

    thread = threading.Thread(target=run, name="event-reminders", daemon=True)
    app._event_reminder_thread = thread
    thread.start()


def process_reminders(now=None):
    """Create every notification that is due: event reminders, proposals that are not moving, serviceable life, maintenance
    and deliveries. One that fails never stops the others. Returns how many event reminders were created."""
    from services.lab_custodian import condition_reminders, maintenance_reminders, serviceable_life_reminders
    from services.property_manager import delivery_reminders

    now = now or datetime.now(timezone.utc)
    created = 0
    for what, create in (
        ("on-screen event reminders", lambda: create_in_app_reminders(now)),
        ("notifications for proposals that are not moving", lambda: proposal_reminders.create_stalled_notifications(now)),
        ("serviceable life reminders of the IT assets", serviceable_life_reminders.create_notifications),
        ("maintenance notifications of the IT assets", lambda: maintenance_reminders.create_notifications(now.astimezone(MANILA).date())),
        ("notification of the equipment that needs attention", condition_reminders.create_notifications),
        ("notifications for deliveries that need attention", lambda: delivery_reminders.create_notifications(now)),
    ):
        try:
            result = create()
            if what == "on-screen event reminders":
                created = result
        except Exception:  # noqa: BLE001 - the others must still be created
            db.session.rollback()
            current_app.logger.exception("Could not create the %s", what)
    return created
