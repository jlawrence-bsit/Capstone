"""Security monitoring helpers built on the audit trail and in-system notifications."""
from datetime import timedelta
from hashlib import sha256

from database.models import AdminActivityLog, utcnow
from services.super_admin import incidents
from services.shared import system_controls
from services.shared.audit import client_ip, record_event
from services.shared.notification_service import safe_notify_super_admins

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
    lock_end = system_controls.lock_end(email)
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
        incidents.report(f"failed-login:{email}", f"Repeated failed sign-ins: {email}",
                         f"{attempts} failed sign-ins for {email} in 15 minutes, the latest from {client_ip() or 'an unknown address'}.",
                         "high" if user else "medium", subject=client_ip())

    # Account lockout (Security Policy). The Super Administrator is never locked out by someone else's attempts.
    policy = system_controls.get("policy")
    if policy["lock_attempts"] and user is not None and not user.is_super_admin and not system_controls.is_locked(email):
        if lock_end and lock_end > since:  # failures before the last lock were dealt with
            attempts = AdminActivityLog.query.filter(
                AdminActivityLog.action == "LOGIN_FAILED", AdminActivityLog.remarks == remarks,
                AdminActivityLog.created_at >= lock_end).count()
        if attempts >= policy["lock_attempts"]:
            system_controls.lock(email, policy["lock_minutes"])
            record_event("ACCOUNT_LOCKED", category="SECURITY", target_id=user.id,
                         remarks=f"The account was locked for {policy['lock_minutes']} minutes after {attempts} failed sign-ins")

    _block_repeated(client_ip())


def _block_repeated(address):
    """Automatic blocking (Security Monitoring): an address with too many failed sign-ins in 15 minutes is blocked for
    a while. An address someone signed in from during the last day is left alone: a whole campus can share one."""
    rule = system_controls.get("auto_block")
    if not rule["attempts"] or system_controls.clean_address(address)[1] or system_controls.is_blocked(address):
        return
    entries = AdminActivityLog.query.filter(AdminActivityLog.ip_address == address)
    failed = entries.filter(AdminActivityLog.action == "LOGIN_FAILED",
                            AdminActivityLog.created_at >= utcnow() - FAILED_LOGIN_WINDOW).count()
    if failed < rule["attempts"] or entries.filter(
            AdminActivityLog.action == "LOGIN_SUCCESS", AdminActivityLog.created_at >= utcnow() - timedelta(days=1)).first():
        return
    system_controls.block(address, rule["minutes"], f"{failed} failed sign-ins in 15 minutes", "Automatic")
    record_event("ADDRESS_BLOCKED", category="SECURITY",
                 remarks=f"The address {address} was blocked automatically after {failed} failed sign-ins")
    incidents.report(f"blocked:{address}", f"Address blocked automatically: {address}",
                     f"{failed} failed sign-ins from {address} in 15 minutes.", "medium", subject=address)
    safe_notify_super_admins(
        "SECURITY_ADDRESS_BLOCKED", "Address blocked automatically",
        f"{address} was blocked after {failed} failed sign-ins in 15 minutes. Open Security Monitoring to review it.",
        reference_type="security", dedup_key=f"auto-block:{address}:{utcnow():%Y%m%d%H}")
