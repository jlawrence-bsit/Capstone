"""Central audit trail: administrative actions, security events and system operations."""
from flask import g, has_request_context, request
from flask_login import current_user

from database.connection import db
from database.models import AdminActivityLog

CATEGORY_LABELS = {
    "ADMIN": "Administrative",
    "SECURITY": "Security",
    "USER": "User activity",
    "SYSTEM": "System",
}

# Events that should surface as security alerts on the Dashboard.
SECURITY_ALERT_ACTIONS = ("LOGIN_FAILED", "LOGIN_BLOCKED", "ACCESS_DENIED")

# Sign-in and access events. They are monitored centrally on the Administrator and Super Administrator Activity
# Logs, and kept out of an officer's own Activity Logs, which list only the work the officer did.
SIGN_IN_ACTIONS = ("LOGIN_SUCCESS", "LOGIN_FAILED", "LOGIN_BLOCKED", "LOGOUT", "ACCESS_DENIED")

ADMIN_ROLES = ("ADMINISTRATOR", "SUPER_ADMINISTRATOR")

# Activity names: the record, then what was done to it, in the past tense ("Event created", "Proposal archived").
ACTION_LABELS = {
    # Sign-in and access
    "LOGIN_SUCCESS": "Signed in",
    "LOGIN_FAILED": "Sign-in failed",
    "LOGIN_BLOCKED": "Sign-in blocked",
    "LOGOUT": "Signed out",
    "ACCESS_DENIED": "Access denied",
    # Accounts and registration
    "ACCOUNT_APPROVED": "Account approved",
    "ACCOUNT_REJECTED": "Registration rejected",
    "ACCOUNT_SUSPENDED": "Account suspended",
    "ACCOUNT_DEACTIVATED": "Account deactivated",
    "ACCOUNT_REACTIVATED": "Account reactivated",
    "CERTIFICATE_VERIFIED": "Certificate verified",
    "CERTIFICATE_REJECTED": "Certificate rejected",
    "REGISTRATION_SUBMITTED": "Registration submitted",
    "EMAIL_VERIFIED": "Email address verified",
    "MOBILE_VERIFIED": "Mobile number verified",
    "REGISTRATION_CONTACT_CHANGED": "Registration contact updated",
    # Profile and password
    "PASSWORD_CHANGED": "Password changed",
    "PASSWORD_RESET_COMPLETED": "Password reset",
    "PROFILE_UPDATED": "Profile updated",
    "PROFILE_EMAIL_CODE_SENT": "Email verification code sent",
    "PROFILE_EMAIL_CHANGED": "Email address updated",
    "PROFILE_PHONE_CODE_SENT": "Mobile verification code sent",
    "PROFILE_PHONE_CHANGED": "Mobile number updated",
    "PROFILE_CHANGE_FAILED": "Profile update failed",
    "ACCOUNT_CANCEL_CHANGE": "Contact change cancelled",
    # System settings
    "SYSTEM_NAME_UPDATED": "System name updated",
    "SYSTEM_THEME_UPDATED": "Theme updated",
    "SYSTEM_THEME_RESET": "Theme reset",
    "SYSTEM_LOGO_UPDATED": "Logo updated",
    "SYSTEM_LOGO_RESET": "Logo reset",
    "LOGIN_BACKGROUND_UPDATED": "Sign-in background updated",
    "LOGIN_BACKGROUND_RESET": "Sign-in background reset",
    "POSITION_CREATED": "Position created",
    "POSITION_UPDATED": "Position updated",
    "POSITION_DEACTIVATED": "Position deactivated",
    "POSITION_ACTIVATED": "Position activated",
    "POSITION_DELETED": "Position deleted",
    "OFFICE_CREATED": "Office created",
    "OFFICE_RENAMED": "Office renamed",
    "OFFICE_ACTIVATED": "Office activated",
    "OFFICE_DEACTIVATED": "Office deactivated",
    "TERMS_DRAFT_SAVED": "Terms and Conditions draft saved",
    "TERMS_VERSION_PUBLISHED": "Terms and Conditions published",
    "TERMS_VERSION_RESTORED": "Terms and Conditions version restored",
    # Maintenance and reports
    "BACKUP_CREATED": "Backup created",
    "BACKUP_DOWNLOADED": "Backup downloaded",
    "BACKUP_DELETED": "Backup deleted",
    "BACKUP_RESTORED": "Database restored",
    "BACKUP_FAILED": "Backup operation failed",
    "REPORT_EXPORTED": "Report exported",
    "SUPERADMIN_MARK_ALERTS_READ": "Security alerts marked as read",
    # Procurement: events
    "PROCUREMENT_EVENT_CREATED": "Event created",
    "PROCUREMENT_EVENT_UPDATED": "Event updated",
    "PROCUREMENT_EVENT_SUBMITTED": "Event proposal submitted",
    "PROCUREMENT_EVENT_PO_IDS_UPDATED": "Event PROP IDs updated",
    "PROCUREMENT_EVENT_DOCUMENTS_ADDED": "Event documents uploaded",
    "PROCUREMENT_EVENT_DOCUMENT_REMOVED": "Event document deleted",
    "PROCUREMENT_EVENT_ARCHIVED": "Event archived",
    "PROCUREMENT_EVENT_RESTORED": "Event restored",
    "PROCUREMENT_EVENT_PURGED": "Event permanently deleted",
    "PROCUREMENT_EVENT_MANAGEMENT": "Event updated",
    # Procurement: proposals
    "PROCUREMENT_PROPOSAL_CREATED": "Proposal created",
    "PROCUREMENT_PROPOSAL_REVIEWED": "Proposal reviewed",
    "PROCUREMENT_PROPOSAL_OFFICE_UPDATED": "Proposal office updated",
    "PROCUREMENT_PROPOSAL_ARCHIVED": "Proposal archived",
    "PROCUREMENT_PROPOSAL_RESTORED": "Proposal restored",
    "PROCUREMENT_PROPOSAL_PURGED": "Proposal permanently deleted",
    # Procurement: delivery and notifications
    "PROCUREMENT_DELIVERY_RECORD_CREATED": "Delivery record created",
    "PROCUREMENT_DELIVERY_RECORD_UPDATED": "Delivery record updated",
    "PROCUREMENT_DELIVERY_RECORD_DELETED": "Delivery record deleted",
    "PROCUREMENT_DELIVERY_REVERSED": "Delivery reversed",
    "PROCUREMENT_DELIVERY_ITEM_CREATED": "Delivery item created",
    "PROCUREMENT_DELIVERY_ITEM_UPDATED": "Delivery item updated",
    "PROCUREMENT_DELIVERY_ITEM_REMOVED": "Delivery item deleted",
    "PROCUREMENT_DELIVERY_RECEIVED": "Delivery received",
    "PROCUREMENT_DELIVERY_CONFIRMED": "Delivery confirmed",
    "PROCUREMENT_DELIVERY_CORRECTED": "Delivery corrected",
    "PROCUREMENT_DELIVERY_CORRECTION_REFUSED": "Delivery correction refused",
    "PROCUREMENT_NOTIFICATION_ARCHIVED": "Notification archived",
    "PROCUREMENT_NOTIFICATION_RESTORED": "Notification restored",
    "PROCUREMENT_NOTIFICATION_PURGED": "Notification permanently deleted",
    "PROCUREMENT_MARK_NOTIFICATION": "Notification marked as read",
    "PROCUREMENT_OPEN_NOTIFICATION": "Notification opened",
    "ADMIN_MARK_NOTIFICATION": "Notification marked as read",
    "ADMIN_OPEN_NOTIFICATION": "Notification opened",
    "ADMIN_DELETE_NOTIFICATION": "Notification deleted",
    "ADMIN_BULK_NOTIFICATIONS": "Notifications updated",
}

# Actions recorded by the Procurement Officer module (also listed in the Procurement Officer's own Activity Logs).
PROCUREMENT_ACTION_PREFIX = "PROCUREMENT_"


_AREA_PREFIXES = (
    ("SUPERADMIN_", "Super Administrator"),
    ("ADMIN_", "Administrator"),
    ("PROCUREMENT_", "Procurement"),
)


def action_label(action):
    action = action or ""

    if action in ACTION_LABELS:
        return ACTION_LABELS[action]

    # Activity recorded automatically from a page request: name it after the page, without the module prefix.
    for prefix, _area in _AREA_PREFIXES:
        if action.startswith(prefix):
            action = action[len(prefix):]
            break

    return action.replace("_", " ").strip().capitalize() or "Activity recorded"


def client_ip():
    if not has_request_context():
        return None
    return (request.remote_addr or "")[:45] or None


def log_event(action, *, category="ADMIN", actor_id=None, target_id=None, remarks=None):
    """Add an audit row to the current session. The caller commits with its own transaction."""
    if actor_id is None and has_request_context() and current_user.is_authenticated:
        actor_id = current_user.id

    entry = AdminActivityLog(
        administrator_id=actor_id,
        target_user_id=target_id,
        action=action[:50],
        remarks=remarks,
        category=category,
        ip_address=client_ip(),
    )
    db.session.add(entry)

    if has_request_context():
        g.audit_logged = True  # the request already has a specific audit entry: no generic one is added

    return entry


def record_event(action, **kwargs):
    """Log and commit immediately; auditing must never break the request that triggered it."""
    try:
        log_event(action, **kwargs)
        db.session.commit()
    except Exception:  # noqa: BLE001 - auditing failures are logged, not raised
        db.session.rollback()
        from flask import current_app
        current_app.logger.exception("Could not record audit event %s", action)


# ---------------------------------------------------------------- automatic activity trail
# Every state-changing request by a signed-in user (any role) is recorded once, so activity in
# every module (including ones that never call log_event) appears in the Activity Logs. Requests
# that already wrote a specific entry are skipped. Only the endpoint, method, path and a short
# "action" selector are stored; submitted form values (passwords, codes, personal data) never are.

_MUTATING_METHODS = ("POST", "PUT", "PATCH", "DELETE")
_SKIP_PREFIXES = ("static", "auth.")  # authentication events are recorded explicitly in auth/routes.py


def _request_activity_remarks():
    remarks = f"{request.method} {request.path}"
    selector = (request.form.get("action") or "").strip()

    if selector and selector.replace("_", "").replace("-", "").isalnum() and len(selector) <= 40:
        remarks += f" ({selector})"

    return remarks[:300]


def register_request_audit(app):
    @app.after_request
    def _record_user_activity(response):
        try:
            if (
                request.method in _MUTATING_METHODS
                and request.endpoint
                and not request.endpoint.startswith(_SKIP_PREFIXES)
                and response.status_code < 400
                and not g.get("audit_logged")
                and current_user.is_authenticated
            ):
                record_event(
                    request.endpoint.replace(".", "_").upper()[:50],
                    category="USER",
                    actor_id=current_user.id,
                    remarks=_request_activity_remarks(),
                )
        except Exception:  # noqa: BLE001 - auditing must never break a response
            from flask import current_app
            current_app.logger.exception("Could not record request activity")

        return response
