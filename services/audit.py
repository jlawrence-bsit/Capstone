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

ACTION_LABELS = {
    "ACCOUNT_APPROVED": "Account approved",
    "ACCOUNT_REJECTED": "Registration rejected",
    "ACCOUNT_SUSPENDED": "Account suspended",
    "ACCOUNT_DEACTIVATED": "Account deactivated",
    "ACCOUNT_REACTIVATED": "Account reactivated",
    "CERTIFICATE_VERIFIED": "Certificate verified",
    "CERTIFICATE_REJECTED": "Certificate rejected",
    "LOGIN_SUCCESS": "Signed in",
    "LOGIN_FAILED": "Failed sign-in",
    "LOGIN_BLOCKED": "Sign-in blocked",
    "LOGOUT": "Signed out",
    "ACCESS_DENIED": "Access denied",
    "PASSWORD_CHANGED": "Password changed",
    "PASSWORD_RESET_COMPLETED": "Password reset",
    "REGISTRATION_SUBMITTED": "Registration submitted",
    "EMAIL_VERIFIED": "Email verified",
    "MOBILE_VERIFIED": "Mobile number verified",
    "REGISTRATION_CONTACT_CHANGED": "Contact detail changed",
    "PROFILE_UPDATED": "Profile updated",
    "PROFILE_EMAIL_CODE_SENT": "Email change code sent",
    "PROFILE_EMAIL_CHANGED": "Email address changed",
    "PROFILE_PHONE_CODE_SENT": "Mobile number change code sent",
    "PROFILE_PHONE_CHANGED": "Mobile number changed",
    "PROFILE_CHANGE_FAILED": "Profile change failed",
    "SYSTEM_NAME_UPDATED": "System name updated",
    "SYSTEM_THEME_UPDATED": "Theme updated",
    "SYSTEM_THEME_RESET": "Theme reset",
    "SYSTEM_LOGO_UPDATED": "Logo updated",
    "SYSTEM_LOGO_RESET": "Logo reset",
    "LOGIN_BACKGROUND_UPDATED": "Login background updated",
    "LOGIN_BACKGROUND_RESET": "Login background reset",
    "POSITION_CREATED": "Position added",
    "POSITION_UPDATED": "Position updated",
    "POSITION_DEACTIVATED": "Position deactivated",
    "POSITION_ACTIVATED": "Position activated",
    "POSITION_DELETED": "Position deleted",
    "TERMS_DRAFT_SAVED": "Terms draft saved",
    "TERMS_VERSION_PUBLISHED": "Terms version published",
    "TERMS_VERSION_RESTORED": "Terms version restored",
    "BACKUP_CREATED": "Backup created",
    "BACKUP_DOWNLOADED": "Backup downloaded",
    "BACKUP_DELETED": "Backup deleted",
    "BACKUP_RESTORED": "Database restored",
    "BACKUP_FAILED": "Backup or restore failed",
    "REPORT_EXPORTED": "Report exported",
    "PROCUREMENT_EVENT_CREATED": "Event created",
    "PROCUREMENT_EVENT_UPDATED": "Event updated",
    "PROCUREMENT_EVENT_SUBMITTED": "Event proposal submitted",
    "PROCUREMENT_EVENT_DOCUMENTS_ADDED": "Event documents uploaded",
    "PROCUREMENT_EVENT_DOCUMENT_REMOVED": "Event document removed",
    "PROCUREMENT_PROPOSAL_REVIEWED": "Proposal reviewed",
    "PROCUREMENT_PROPOSAL_CREATED": "Proposal created from submitted event",
    "PROCUREMENT_PROPOSAL_OFFICE_UPDATED": "Proposal office updated",
    "PROCUREMENT_DELIVERY_ITEM_CREATED": "Delivery item added",
    "PROCUREMENT_DELIVERY_ITEM_UPDATED": "Delivery item updated",
    "PROCUREMENT_DELIVERY_ITEM_REMOVED": "Delivery item removed",
    "OFFICE_CREATED": "Office added",
    "PROCUREMENT_EVENT_ARCHIVED": "Event moved to Archive",
    "PROCUREMENT_EVENT_RESTORED": "Event restored from Archive",
    "PROCUREMENT_EVENT_PURGED": "Event permanently deleted",
    "PROCUREMENT_PROPOSAL_ARCHIVED": "Proposal moved to Archive",
    "PROCUREMENT_PROPOSAL_RESTORED": "Proposal restored from Archive",
    "PROCUREMENT_PROPOSAL_PURGED": "Proposal permanently deleted",
    "PROCUREMENT_NOTIFICATION_ARCHIVED": "Notification moved to Archive",
    "PROCUREMENT_NOTIFICATION_RESTORED": "Notification restored from Archive",
    "PROCUREMENT_NOTIFICATION_PURGED": "Notification permanently deleted",
    "OFFICE_RENAMED": "Office renamed",
    "OFFICE_ACTIVATED": "Office activated",
    "OFFICE_DEACTIVATED": "Office deactivated",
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

    for prefix, area in _AREA_PREFIXES:
        if action.startswith(prefix):
            return f"{area}: {action[len(prefix):].replace('_', ' ').lower()}"

    return action.replace("_", " ").capitalize()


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
