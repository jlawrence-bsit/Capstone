"""System Health: the services the system depends on, undelivered messages and technical information."""
from datetime import datetime

from flask import abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from auth.authentication import normalize_email, normalize_phone, super_admin_required
from database.connection import db
from database.models import Notification, User, utcnow
from extensions import limiter
from services.shared import audit, email_service, sms_service, system_controls
from services.super_admin import backup_service, error_log, system_health
from services.procurement_officer import event_reminders
from services.shared.date_filters import MANILA

from . import superadmin_bp


@superadmin_bp.route("/health")
@super_admin_required
def health():
    results = system_health.checks()
    errors, error_total = error_log.latest()
    paused, closed = system_controls.get("reminders_paused"), system_controls.get("maintenance")
    return render_template(
        "super_admin/health.html",
        nav="health",
        checks=results,
        overall=system_health.overall(results),
        info=backup_service.system_information(),
        deliveries=system_health.delivery_totals(),
        failures=system_health.recent_failures(),
        delivery_days=system_health.DELIVERY_DAYS,
        errors=errors, error_total=error_total,
        maintenance=closed, maintenance_at=system_controls.moment(closed["at"]) if closed else None,
        paused=paused, paused_at=system_controls.moment(paused["at"]) if paused else None,
        reminders_on=current_app.config.get("REMINDER_SCHEDULER_ENABLED", True),
        sms_on=sms_service.is_available(),
        now_text=datetime.now(MANILA).strftime("today at %I:%M %p").replace(" 0", " "),
    )


@superadmin_bp.route("/health/test/<any(email, sms):service>", methods=["POST"])
@limiter.limit("10 per hour", deduct_when=lambda response: response.status_code < 400)  # a mistyped address is free
@super_admin_required
def test_service(service):
    """Send one test message to the address or number typed, the way the system sends its own. The answer says whether
    the email service or SMS gateway accepted it: only the person who receives it can confirm that it arrived."""
    normalize = normalize_email if service == "email" else normalize_phone
    to, error = normalize(request.form.get("to"))
    if error:
        return jsonify(ok=False, field=True, message=error.replace("your mobile", "a mobile")), 400

    if service == "email":
        result = email_service.send_test_email(to)
        ok, reason = result.ok, result.detail or result.message
        message = f"Sent to {to}. Delivery may be verified in the inbox or spam folder."
    else:
        result = sms_service.send_test(to)
        ok, reason = result.accepted, result.message
        message = (result.message if result.is_mock else
                   f"Sent to the SMS gateway for {to}. Delivery may take up to one minute.")

    audit.record_event("SERVICE_TEST_SENT" if ok else "SERVICE_TEST_FAILED", category="SYSTEM",
                       remarks="Email" if service == "email" else "SMS")
    return jsonify(ok=ok, message=message if ok else reason)


def _done(message, action=None, remarks=None, level="success", anchor=""):
    """Record what was done, say it, and go back to System Health."""
    if action:
        audit.record_event(action, category="SYSTEM", remarks=remarks)
    flash(message, level)
    return redirect(url_for("superadmin.health") + anchor)


@superadmin_bp.route("/health/maintenance", methods=["POST"])
@super_admin_required
def set_maintenance():
    """Close the system to everyone except the Super Administrator, or open it again."""
    if request.form.get("on") == "1":
        message = " ".join(request.form.get("message", "").split())[:300]
        system_controls.put("maintenance", {"message": message, "by": current_user.full_name,
                                            "at": system_controls.now().isoformat()})
        return _done("Maintenance mode is on. Access is limited to the Super Administrator.", "MAINTENANCE_STARTED",
                     "Maintenance mode was turned on" + (f": {message}" if message else ""), anchor="#access")
    if system_controls.get("maintenance"):
        system_controls.put("maintenance", None)
        return _done("The system is open again.", "MAINTENANCE_ENDED", "Maintenance mode was turned off", anchor="#access")
    return redirect(url_for("superadmin.health"))


@superadmin_bp.route("/health/reminders", methods=["POST"])
@super_admin_required
@limiter.limit("20 per hour")
def control_reminders():
    action = request.form.get("action")
    app = current_app._get_current_object()
    if action == "pause":
        system_controls.put("reminders_paused", {"by": current_user.full_name, "at": system_controls.now().isoformat()})
        return _done("Reminders are paused.", "REMINDERS_PAUSED", "Event reminders and notification texts were paused", anchor="#reminders")
    if action == "resume":
        system_controls.put("reminders_paused", None)
        event_reminders.restart_background_sender(app)
        return _done("Reminders are running again.", "REMINDERS_RESUMED", "Event reminders and notification texts were resumed", anchor="#reminders")
    if action == "run":
        try:
            stats = event_reminders.process_event_sms_reminders()
        except Exception:  # noqa: BLE001 - reported on the page
            db.session.rollback()
            current_app.logger.exception("Reminders could not be run from System Health")
            return _done("The reminders could not be run. See Recent Errors.", level="error", anchor="#errors")
        texts = stats.get("notifications") or {}
        sent, failed = stats["sent"] + texts.get("sent", 0), stats["failed"] + texts.get("failed", 0)
        said = (f"{sent} {'text message was' if sent == 1 else 'text messages were'} sent" if sent else "No text message was due")
        said += f" and {failed} failed" if failed else ""
        event_reminders.restart_background_sender(app)
        return _done(f"Reminders checked. {said}.", "REMINDERS_RUN", f"Reminders were checked now: {said[0].lower()}{said[1:]}",
                     level="warning" if failed else "success", anchor="#reminders")
    abort(400)


@superadmin_bp.route("/health/messages/<int:notification_id>", methods=["POST"])
@super_admin_required
@limiter.limit("60 per hour")
def handle_failed_message(notification_id):
    """Send a failed text message again, or take a failure off the list."""
    item = Notification.query.filter(
        Notification.notification_id == notification_id, Notification.channel.in_(("SMS", "EMAIL")),
        Notification.delivery_status == "FAILED", Notification.is_deleted.is_(False)).first()
    if item is None:
        return _done("That message is no longer in the list.", level="warning", anchor="#messages")

    if request.form.get("action") == "dismiss":
        item.is_deleted, item.deleted_at = True, utcnow()
        item.deleted_by, item.deleted_by_name = current_user.id, current_user.full_name
        db.session.commit()
        return _done("The failed message was taken off the list.", "MESSAGE_DISMISSED", f"Failed message dismissed: {item.title}", anchor="#messages")

    user = db.session.get(User, item.recipient_user_id) if item.recipient_user_id else None
    if item.channel != "SMS" or user is None or not user.is_approved or not user.phone_number:
        return _done("This message cannot be sent again: its recipient has no active account with a mobile number.", level="error", anchor="#messages")
    item.attempt_count, item.last_attempt_at = (item.attempt_count or 0) + 1, utcnow()
    result = sms_service.send_sms(user.phone_number, item.message, purpose="retry")
    if result.accepted:
        item.delivery_status, item.sent_at, item.next_attempt_at = "SENT", utcnow(), None
        item.error_message, item.provider_message_id = (result.message if result.is_mock else None), result.provider_message_id
    else:
        item.error_message = result.message
    db.session.commit()
    if not result.accepted:
        return _done(f"The message failed again: {result.message}", level="error", anchor="#messages")
    return _done(f"The message was sent again to {user.full_name}.", "MESSAGE_RETRIED", f"Failed message sent again: {item.title}", anchor="#messages")


@superadmin_bp.route("/health/errors/clear", methods=["POST"])
@super_admin_required
def clear_errors():
    error_log.clear()
    return _done("The error list was cleared.", "ERROR_LOG_CLEARED", "The error list of System Health was cleared", anchor="#errors")
