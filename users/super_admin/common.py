"""What the Super Administrator's control pages share."""
from datetime import datetime, timezone

from flask import flash, redirect, url_for

from services.shared import audit


def moment(stamp):
    """A timestamp of services/super_admin/monitor_store.py as a date and time."""
    return datetime.fromtimestamp(stamp, timezone.utc) if stamp else None


def done(endpoint, message, action=None, remarks=None, level="success", anchor="", category="SYSTEM", target_id=None, **values):
    """Record what was done, say it, and go back to the page."""
    if action:
        audit.record_event(action, category=category, remarks=remarks, target_id=target_id)
    flash(message, level)
    return redirect(url_for(f"superadmin.{endpoint}", **values) + anchor)
