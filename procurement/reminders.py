"""On-screen reminders for the Procurement Officer.

The browser asks /reminders/due every minute. Any reminder that is due and not yet acknowledged comes back and
is shown as a pop-up that stays until the officer acknowledges it. Asking also creates the due reminders for
this officer, so the pop-up does not depend on the scheduled job. No schema change: these are rows of the
shared notifications table with trigger EVENT_REMINDER."""
from flask import current_app, g, jsonify, url_for
from flask_login import current_user

from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import ProgramEvent, Notification, utcnow
from services import event_reminders

from . import procurement_bp

TRIGGER = "EVENT_REMINDER"
MAX_SHOWN = 10


def _no_store(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


@procurement_bp.route("/reminders/due")
@procurement_officer_required
def due_reminders():
    try:
        event_reminders.create_in_app_reminders(users=[current_user._get_current_object()])
    except Exception:  # noqa: BLE001 - showing what already exists matters more than creating new ones
        db.session.rollback()
        current_app.logger.exception("Could not create on-screen reminders")

    items = (
        Notification.query
        .filter_by(recipient_user_id=current_user.id, event_trigger=TRIGGER, channel="IN_SYSTEM", is_read=False, is_deleted=False)
        .order_by(Notification.created_at.asc())
        .limit(MAX_SHOWN)
        .all()
    )

    events = {
        e.event_id: e for e in ProgramEvent.query.filter(
            ProgramEvent.event_id.in_([i.reference_id for i in items if i.reference_id])
        )
    } if items else {}

    shown, closed = [], False
    for item in items:
        event = events.get(item.reference_id)
        if event is None or event.submission_status != "PENDING":
            # The proposal was submitted (or the event removed) after the reminder: nothing left to remind.
            item.is_read, item.read_at, closed = True, utcnow(), True
            continue
        shown.append({
            "id": item.notification_id,
            "title": item.title,
            "message": item.message,
            "event_id": event.event_id,
            "url": url_for("procurement.event_details", event_id=event.event_id),
        })

    if closed:
        db.session.commit()

    return _no_store(jsonify({"reminders": shown}))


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
