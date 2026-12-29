"""System Health: one list of checks shared by the Super Administrator's Dashboard and System Health page.

Each check has a level: "ok", "warn" (works, or partly works, but needs attention) or "bad" (not working).
A check never raises: a service that cannot be read is reported as a problem, so the page always opens."""
import shutil
import time
from datetime import timedelta

from flask import current_app
from sqlalchemy import func, text

from database.connection import db
from database.models import AdminActivityLog, Notification, User, utcnow
from services.shared import activity_text, email_service, sms_service, system_controls
from services.super_admin import backup_service
from services.shared.notification_service import as_utc

LEVELS = ("ok", "warn", "bad")
GB = 1024 ** 3
LOW_DISK = 2 * GB            # worth attention
CRITICAL_DISK = GB // 4      # backups and uploads may soon fail
FAILED_DAYS = 7              # period of the "Message Delivery" check
DELIVERY_DAYS = 30           # period of the delivery table


def _check(key, name, level, state, detail):
    return {"key": key, "name": name, "level": level, "state": state, "detail": detail}


def _database():
    started = time.perf_counter()
    db.session.execute(text("SELECT 1"))
    return _check("database", "Database", "ok", "Online", f"Responded in {max(1, round((time.perf_counter() - started) * 1000))} ms")


TEST_ACTIONS = {"SERVICE_TEST_SENT": True, "SERVICE_TEST_FAILED": False}


def _tested(check, service):
    """The check of a service that is set up, with its last test (users/super_admin/system_health.py): {"ok", "text"} or None. Being
    set up does not prove that messages go out, so a failed last test counts as a problem."""
    last = (AdminActivityLog.query.filter(AdminActivityLog.action.in_(TEST_ACTIONS), AdminActivityLog.remarks == service)
            .order_by(AdminActivityLog.id.desc()).first())
    check["testable"], check["test"] = True, None
    if last is not None:
        ok = TEST_ACTIONS[last.action]
        check["test"] = {"ok": ok, "text": f"Last test {'sent' if ok else 'failed'}: {activity_text.short_when(last.created_at)}"}
        if not ok:
            check.update(level="warn", state="Test failed")
    return check


def _email():
    if email_service.is_configured():
        return _tested(_check("email", "Email Service", "ok", "Active", "Sends verification codes and account emails"), "Email")
    return _check("email", "Email Service", "warn", "Not set up", "Verification codes and account emails cannot be sent")


def _sms():
    available, reason = sms_service.availability()
    if available:
        return _tested(_check("sms", "SMS Service", "ok", "Active", "Sends mobile codes, event reminders and notifications"), "SMS")
    return _check("sms", "SMS Service", "warn", "Not available", reason.rstrip("."))


def _messages():
    failed = Notification.query.filter(
        Notification.channel.in_(("EMAIL", "SMS")), Notification.delivery_status == "FAILED", Notification.is_deleted.is_(False),
        Notification.created_at >= utcnow() - timedelta(days=FAILED_DAYS),
    ).count()
    if failed:
        return _check("messages", "Message Delivery", "warn", f"{failed} failed",
                      f"{failed} {'message was' if failed == 1 else 'messages were'} not delivered in the last {FAILED_DAYS} days")
    return _check("messages", "Message Delivery", "ok", "No failures", f"Last {FAILED_DAYS} days")


def _reminders():
    thread = getattr(current_app, "_event_reminder_thread", None)
    if system_controls.get("reminders_paused"):
        return _check("reminders", "Event Reminders", "warn", "Paused", "No reminder is sent until it is resumed")
    if not current_app.config.get("REMINDER_SCHEDULER_ENABLED", True):
        return _check("reminders", "Event Reminders", "warn", "Off", "Turned off in the server configuration")
    if thread is not None and thread.is_alive():
        minutes = max(1, int(current_app.config.get("REMINDER_SCHEDULER_INTERVAL_SECONDS", 300)) // 60)
        return _check("reminders", "Event Reminders", "ok", "Running", f"Checked every {minutes} {'minute' if minutes == 1 else 'minutes'}")
    return _check("reminders", "Event Reminders", "bad", "Stopped", "Reminders are not being sent")


def backup_check(backups=None):
    backups = backup_service.list_backups() if backups is None else backups
    latest = next((b for b in backups if b["kind"] != "pre-restore" and b["readable"]), None)
    if latest is None:
        return _check("backups", "Backups", "bad", "No backup", "The system cannot be recovered without a backup")
    days = (utcnow() - as_utc(latest["created_at"] or latest["modified_at"])).days
    age = "Last backup today" if days < 1 else f"Last backup {days} {'day' if days == 1 else 'days'} ago"
    if days >= current_app.config["BACKUP_RETENTION_WARNING_DAYS"]:
        return _check("backups", "Backups", "warn", "Outdated", age)
    return _check("backups", "Backups", "ok", "Up to date", age)


def _storage():
    usage = shutil.disk_usage(backup_service.backup_folder())
    detail = f"{usage.free / GB:.1f} GB free of {usage.total / GB:.0f} GB"
    if usage.free < CRITICAL_DISK:
        return _check("storage", "Disk Space", "bad", "Almost full", detail)
    if usage.free < LOW_DISK:
        return _check("storage", "Disk Space", "warn", "Low", detail)
    return _check("storage", "Disk Space", "ok", "Enough", detail)


_CHECKS = (
    ("database", "Database", _database), ("backups", "Backups", backup_check), ("storage", "Disk Space", _storage),
    ("email", "Email Service", _email), ("sms", "SMS Service", _sms),
    ("messages", "Message Delivery", _messages), ("reminders", "Event Reminders", _reminders),
)


def checks():
    results = []
    for key, name, run in _CHECKS:
        try:
            results.append(run())
        except Exception:  # noqa: BLE001 - reported as a problem; the other checks still run
            db.session.rollback()
            current_app.logger.exception("System health check failed: %s", key)
            results.append(_check(key, name, "bad", "Unavailable", "This check could not be completed"))
    return results


def overall(results):
    """{"level", "label", "issues"} for the whole system."""
    issues = [r for r in results if r["level"] != "ok"]
    level = max((r["level"] for r in results), key=LEVELS.index, default="ok")
    label = {"ok": "All systems working", "warn": "Needs attention", "bad": "Action required"}[level]
    return {"level": level, "label": label, "issues": len(issues)}


# ------------------------------------------------------------------ email and SMS deliveries
def delivery_totals():
    """[(channel name, sent, waiting, failed)] for the last DELIVERY_DAYS days."""
    counts = {
        (channel, status): total for channel, status, total in
        db.session.query(Notification.channel, Notification.delivery_status, func.count())
        .filter(Notification.channel.in_(("EMAIL", "SMS")), Notification.is_deleted.is_(False),
                Notification.created_at >= utcnow() - timedelta(days=DELIVERY_DAYS))
        .group_by(Notification.channel, Notification.delivery_status)
    }
    return [(name, *(counts.get((channel, status), 0) for status in ("SENT", "PENDING", "FAILED")))
            for channel, name in (("EMAIL", "Email"), ("SMS", "SMS"))]


def recent_failures(limit=5):
    """The latest undelivered messages: (notification, recipient or None)."""
    return (
        db.session.query(Notification, User)
        .outerjoin(User, User.id == Notification.recipient_user_id)
        .filter(Notification.channel.in_(("EMAIL", "SMS")), Notification.delivery_status == "FAILED", Notification.is_deleted.is_(False),
                Notification.created_at >= utcnow() - timedelta(days=DELIVERY_DAYS))
        .order_by(Notification.created_at.desc(), Notification.notification_id.desc())
        .limit(limit).all()
    )
