"""Security monitoring helpers built on the audit trail and in-system notifications."""
from datetime import timedelta
from hashlib import sha256

from database.models import AdminActivityLog, utcnow
from services.audit import record_event
from services.notification_service import safe_notify_super_admins

FAILED_LOGIN_THRESHOLD = 5
FAILED_LOGIN_WINDOW = timedelta(minutes=15)


def record_failed_login(email, user=None):
    """Audit a failed sign-in and alert administrators on repeated failures for one address."""
    email = (email or "").strip().lower()[:120]
    remarks = f"Failed sign-in for {email}"
    record_event(
        "LOGIN_FAILED",
        category="SECURITY",
        actor_id=user.id if user else None,
        target_id=user.id if user else None,
        remarks=remarks,
    )

    since = utcnow() - FAILED_LOGIN_WINDOW
    attempts = AdminActivityLog.query.filter(
        AdminActivityLog.action == "LOGIN_FAILED",
        AdminActivityLog.remarks == remarks,
        AdminActivityLog.created_at >= since,
    ).count()

    if attempts >= FAILED_LOGIN_THRESHOLD:
        bucket = utcnow().strftime("%Y%m%d%H")
        digest = sha256(email.encode()).hexdigest()[:16]
        safe_notify_super_admins(
            "SECURITY_FAILED_LOGINS",
            "Repeated failed sign-in attempts",
            f"{attempts} failed sign-in attempts for {email} in the last 15 minutes.",
            reference_type="security",
            dedup_key=f"failed-login:{digest}:{bucket}",
        )
