"""On-screen reminders for the Procurement Officer.

The pop-up appears once per login. The first page the officer opens after signing in asks /reminders/due; every
event that is currently being reminded (see services.procurement_officer.event_reminders.active_reminders: from its first reminder
until its last reminder's window closes, or until the proposal is submitted) comes back and pops up in the centre
of the screen, one after another. The answer is given once: a flag in the Flask session makes every later call
in the same login return nothing, so the pop-up does not come back while the officer stays signed in. The session
is cleared at every login and logout, so the next login shows it again for as long as the event is still being
reminded. "Got it" marks the reminder read in the shared notifications table (trigger EVENT_REMINDER) so the bell
count goes down; that does not decide whether the pop-up shows."""
from datetime import datetime

from flask import current_app, g, jsonify, session, url_for
from flask_login import current_user

from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import Notification, utcnow
from services.property_manager import delivery_reminders
from services.procurement_officer import event_reminders, proposal_reminders
from services.procurement_officer import event_schedule as rules

from . import procurement_bp

TRIGGER = "EVENT_REMINDER"
MAX_SHOWN = 10
CHECKED_KEY = "event_reminders_checked"  # set once the pop-up has been offered in this login


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _popup_content(event, deadline, today):
    """What the pop-up says, worked out from today's date so the count is always current."""
    remaining = (deadline - today).days

    if remaining == 1:
        urgency = "upcoming"
        heading = "Proposal due tomorrow"
        status = "Due tomorrow"
        body = rules.COORDINATE
    elif remaining > 0:
        urgency = "upcoming"
        heading = f"Proposal due in {_plural(remaining, 'day')}"
        status = f"{_plural(remaining, 'day')} left"
        body = rules.COORDINATE
    elif remaining == 0:
        urgency = "today"
        heading = "Proposal due today"
        status = "Due today"
        body = f"The submission deadline is today. {rules.COORDINATE}"
    else:
        urgency = "overdue"
        heading = f"Proposal {_plural(-remaining, 'day')} overdue"
        status = f"{_plural(-remaining, 'day')} overdue"
        body = f"The submission deadline has passed. {rules.COORDINATE_OVERDUE}"

    return {
        "urgency": urgency,
        "heading": heading,
        "body": body,
        "status": status,
        "event_title": " ".join((event.event_title or "").split()),
        "event_code": event.event_code or "—",
        "period": rules.period_label(event.start_date, event.end_date),
        "deadline": f"{deadline.strftime('%A, %B')} {deadline.day}, {deadline.year}",
    }


def _no_store(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


@procurement_bp.route("/reminders/due")
@procurement_officer_required
def due_reminders():
    if session.get(CHECKED_KEY):
        return _no_store(jsonify({"reminders": []}))

    user = current_user._get_current_object()

    try:
        proposal_reminders.create_stalled_notifications()
    except Exception:  # noqa: BLE001 - a failed check must not break the page
        db.session.rollback()
        current_app.logger.exception("Could not check for proposals that are not moving")

    try:
        delivery_reminders.create_notifications()
    except Exception:  # noqa: BLE001 - a failed check must not break the page
        db.session.rollback()
        current_app.logger.exception("Could not check for deliveries that need attention")

    try:
        active = event_reminders.active_reminders()
        event_reminders.create_in_app_reminders(users=[user])
    except Exception:  # noqa: BLE001 - a failed check must not break the page
        db.session.rollback()
        current_app.logger.exception("Could not work out the on-screen reminders")
        return _no_store(jsonify({"reminders": []}))

    session[CHECKED_KEY] = True  # from here on, nothing more pops up until the next login

    if not active:
        return _no_store(jsonify({"reminders": []}))

    keys = {
        event_reminders.in_app_dedup_key(event.event_id, event_reminders.in_app_key_offset(event, offset), deadline, user.id): (event, deadline)
        for event, offset, deadline, _message in active
    }
    items = (
        Notification.query
        .filter(
            Notification.recipient_user_id == user.id,
            Notification.event_trigger == TRIGGER,
            Notification.channel == "IN_SYSTEM",
            Notification.deduplication_key.in_(list(keys)),
        )
        .order_by(Notification.created_at.asc())
        .all()
    )

    today = datetime.now(event_reminders.MANILA).date()
    found = []
    for item in items:
        event, deadline = keys[item.deduplication_key]
        found.append((deadline, item.notification_id, {
            "id": item.notification_id,
            "event_id": event.event_id,
            "url": url_for("procurement.event_details", event_id=event.event_id),
            **_popup_content(event, deadline, today),
        }))

    # Most pressing first: the earliest deadline (so overdue ones lead).
    shown = [entry for _deadline, _id, entry in sorted(found, key=lambda f: (f[0], f[1]))]

    return _no_store(jsonify({"reminders": shown[:MAX_SHOWN]}))


@procurement_bp.route("/reminders/<int:notification_id>/acknowledge", methods=["POST"])
@procurement_officer_required
def acknowledge_reminder(notification_id):
    g.audit_logged = True  # housekeeping, not an activity worth a log entry
    item = Notification.query.filter_by(
        notification_id=notification_id, recipient_user_id=current_user.id, event_trigger=TRIGGER
    ).first()

    if item is not None and not item.is_read:
        item.is_read, item.read_at = True, utcnow()
        db.session.commit()

    return _no_store(jsonify({"ok": True}))
