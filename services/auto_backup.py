"""Automatic backups: made on the schedule set in Backup & Recovery, by a thread of the web process.

A backup missed while the server was off is made when it is on again. A failed one is tried again after an hour and the
Super Administrator is notified. Only automatic backups are removed when there are more than "keep"."""
import os
import threading
import time
from datetime import datetime, timedelta

from database.connection import db
from services import audit, backup_service, incidents, system_controls
from services.notification_service import safe_notify_super_admins

FREQUENCIES = ("off", "daily", "weekly")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
RETRY_AFTER = timedelta(hours=1)
CHECK_SECONDS = 60
_START = threading.Lock()


def _slot(settings, now):
    """The latest scheduled moment that has passed."""
    local = now.astimezone(backup_service.MANILA)
    slot = local.replace(hour=settings["hour"], minute=0, second=0, microsecond=0)
    if settings["frequency"] == "weekly":
        slot -= timedelta(days=(local.weekday() - settings["weekday"]) % 7)
    if slot > local:
        slot -= timedelta(days=7 if settings["frequency"] == "weekly" else 1)
    return slot


def next_run(settings, now=None):
    """When the next backup is due, or None when automatic backups are off."""
    if settings["frequency"] == "off":
        return None
    now = now or system_controls.now()
    if is_due(settings, now):
        return now.astimezone(backup_service.MANILA)
    return _slot(settings, now) + timedelta(days=7 if settings["frequency"] == "weekly" else 1)


def is_due(settings, now=None):
    if settings["frequency"] == "off":
        return False
    now = now or system_controls.now()
    slot = _slot(settings, now)
    set_at, last_ok, last_try = (system_controls.moment(settings[k]) for k in ("set_at", "last_ok", "last_try"))
    if set_at and slot <= set_at or last_ok and last_ok >= slot:
        return False
    return not last_try or last_try < slot or now - last_try >= RETRY_AFTER


def _claim():
    """Only one process makes the backup: a lock file, taken over when it is older than two hours. None: taken."""
    path = system_controls.state_folder() / "auto_backup.lock"
    try:
        if path.exists() and time.time() - path.stat().st_mtime > 7200:
            path.unlink(missing_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_EXCL))
        return path
    except OSError:
        return None


def prune(keep):
    """Remove the oldest automatic backups above "keep". Manual, uploaded and safety copies are never touched."""
    old = [b for b in backup_service.list_backups() if b["kind"] == "auto"][max(1, keep):]
    for item in old:
        backup_service.delete_backup(item["filename"])
    return len(old)


def run_if_due(app):
    settings = system_controls.get("auto_backup")
    if system_controls.get("maintenance") or not is_due(settings):
        return False
    lock = _claim()
    if lock is None:
        return False
    try:
        if not is_due(system_controls.get("auto_backup")):  # another process has just made it
            return False
        system_controls.change("auto_backup", last_try=system_controls.now().isoformat())
        try:
            item = backup_service.create_backup(kind="auto", created_by="Automatic")
        except Exception as exc:  # noqa: BLE001 - reported; tried again later
            db.session.rollback()
            app.logger.exception("Automatic backup failed")
            audit.record_event("BACKUP_FAILED", category="SYSTEM", remarks=f"Backup creation failed: {exc.__class__.__name__}")
            incidents.report("auto-backup", "Automatic backup failed",
                             f"The scheduled backup could not be created ({exc.__class__.__name__}). It is tried again every hour.", "critical")
            safe_notify_super_admins(
                "BACKUP_AUTOMATIC_FAILED", "Automatic backup failed",
                "The scheduled backup could not be created. It is tried again every hour. Open Backup & Recovery to "
                "create one now.", reference_type="backup",
                dedup_key=f"auto-backup-failed:{datetime.now(backup_service.MANILA):%Y%m%d}")
            return False
        system_controls.change("auto_backup", last_ok=system_controls.now().isoformat())
        audit.record_event("BACKUP_CREATED", category="SYSTEM",
                           remarks=f"{item['filename']} ({item['rows']} rows, {item['files']} files)")
        prune(settings["keep"])
        return True
    finally:
        lock.unlink(missing_ok=True)


def start(app):
    """Started by the first web request, once per process."""
    with _START:
        if getattr(app, "_auto_backup_thread", None) is not None:
            return

        def run():
            while True:
                time.sleep(CHECK_SECONDS)
                with app.app_context():
                    try:
                        run_if_due(app)
                    except Exception:  # noqa: BLE001 - keep the loop alive
                        db.session.rollback()
                        app.logger.exception("Automatic backup check failed")
                    finally:
                        db.session.remove()

        app._auto_backup_thread = threading.Thread(target=run, name="auto-backup", daemon=True)
        app._auto_backup_thread.start()
