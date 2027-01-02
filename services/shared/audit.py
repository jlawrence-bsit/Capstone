"""Central audit trail: administrative actions, security events and system operations."""
from flask import g, has_request_context, request
from flask_login import current_user
from sqlalchemy import and_, or_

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

# An account's own history: how it was entered and what its owner changed about its security.
SIGN_IN_HISTORY = (
    "LOGIN_SUCCESS", "LOGIN_FAILED", "LOGIN_BLOCKED", "LOGOUT", "SESSIONS_ENDED", "PASSWORD_CHANGED",
    "PASSWORD_RESET_COMPLETED", "PROFILE_EMAIL_CHANGED", "PROFILE_PHONE_CHANGED",
)

ADMIN_ROLES = ("ADMINISTRATOR", "SUPER_ADMINISTRATOR")

# Activity names: the record, then what was done to it, in the past tense ("Event created", "Proposal archived").
ACTION_LABELS = {
    # Sign-in & Access
    "LOGIN_SUCCESS": "Signed in",
    "LOGIN_FAILED": "Sign-in failed",
    "LOGIN_BLOCKED": "Sign-in blocked",
    "LOGOUT": "Signed out",
    "ACCESS_DENIED": "Access denied",
    # Accounts & Registration
    "ACCOUNT_APPROVED": "Account approved",
    "ACCOUNT_REJECTED": "Registration rejected",
    "ACCOUNT_SUSPENDED": "Account suspended",
    "ACCOUNT_DEACTIVATED": "Account deactivated",
    "ACCOUNT_REACTIVATED": "Account reactivated",
    "ACCOUNT_CREATED": "Account created",
    "ACCOUNT_SIGNED_OUT": "Account signed out",
    "PASSWORD_RESET_BY_ADMIN": "Password reset by administrator",
    "CERTIFICATE_VERIFIED": "Certificate verified",
    "CERTIFICATE_REJECTED": "Certificate rejected",
    "REGISTRATION_SUBMITTED": "Registration submitted",
    "EMAIL_VERIFIED": "Email address verified",
    "MOBILE_VERIFIED": "Mobile number verified",
    "REGISTRATION_CONTACT_CHANGED": "Registration contact updated",
    # Profile & Password
    "PASSWORD_CHANGED": "Password changed",
    "PASSWORD_RESET_COMPLETED": "Password reset",
    "SESSIONS_ENDED": "Other devices signed out",
    "PROFILE_UPDATED": "Profile updated",
    "PROFILE_EMAIL_CODE_SENT": "Email verification code sent",
    "PROFILE_EMAIL_CHANGED": "Email address updated",
    "PROFILE_PHONE_CODE_SENT": "Mobile verification code sent",
    "PROFILE_PHONE_CHANGED": "Mobile number updated",
    "PROFILE_CHANGE_FAILED": "Profile update failed",
    "ACCOUNT_CANCEL_CHANGE": "Contact change cancelled",
    # System Configuration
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
    "OFFICE_DELETED": "Office deleted",
    "OFFICE_MOVED": "Office order changed",
    "OFFICE_DEFAULT_CHANGED": "Starting office changed",
    "TERMS_DRAFT_SAVED": "Terms and Conditions draft saved",
    "TERMS_VERSION_PUBLISHED": "Terms and Conditions published",
    "TERMS_VERSION_RESTORED": "Terms and Conditions version restored",
    "TERMS_ACKNOWLEDGED": "Terms and Conditions update acknowledged",
    # Backup & Reports
    "BACKUP_CREATED": "Backup created",
    "BACKUP_DOWNLOADED": "Backup downloaded",
    "BACKUP_VERIFIED": "Backup checked",
    "BACKUP_DELETED": "Backup deleted",
    "BACKUP_RESTORED": "Database restored",
    "BACKUP_FAILED": "Backup operation failed",
    "BACKUP_UPLOADED": "Backup uploaded",
    "BACKUP_SCHEDULE_UPDATED": "Backup schedule updated",
    "MAINTENANCE_STARTED": "Maintenance mode turned on",
    "MAINTENANCE_ENDED": "Maintenance mode turned off",
    "REMINDERS_PAUSED": "Reminders paused",
    "REMINDERS_RESUMED": "Reminders resumed",
    "REMINDERS_RUN": "Reminders run",
    "DATABASE_CHECKED": "Database checked",
    "DATABASE_OPTIMIZED": "Database optimized",
    "MESSAGE_RETRIED": "Failed message sent again",
    "MESSAGE_DISMISSED": "Failed message dismissed",
    "ERROR_LOG_CLEARED": "Error list cleared",
    "ADDRESS_BLOCKED": "Address blocked",
    "ADDRESS_UNBLOCKED": "Address unblocked",
    "AUTO_BLOCK_UPDATED": "Automatic blocking updated",
    "ALL_SIGNED_OUT": "Everyone signed out",
    "SESSION_ENDED": "Session ended",
    "ACCOUNT_LOCKED": "Account locked",
    "ACCOUNT_UNLOCKED": "Account unlocked",
    "SECURITY_POLICY_UPDATED": "Security policy updated",
    "INCIDENT_CREATED": "Incident created",
    "INCIDENT_UPDATED": "Incident updated",
    "MODULE_ACCESS_UPDATED": "Module access updated",
    "PERFORMANCE_UPDATED": "Performance settings updated",
    "CONNECTION_ENDED": "Database connection ended",
    "SECURITY_REVIEWED": "Security alerts reviewed",
    "SERVICE_TEST_SENT": "Service test sent",
    "SERVICE_TEST_FAILED": "Service test failed",
    "REPORT_EXPORTED": "Report exported",
    # Events
    "PROCUREMENT_EVENT_CREATED": "Event created",
    "PROCUREMENT_EVENT_UPDATED": "Event updated",
    "PROCUREMENT_EVENT_SUBMITTED": "Event proposal submitted",
    "PROCUREMENT_EVENT_PO_IDS_UPDATED": "Event Proposal Nos. updated",
    "PROCUREMENT_EVENT_DOCUMENTS_ADDED": "Event documents uploaded",
    "PROCUREMENT_EVENT_DOCUMENT_REMOVED": "Event document deleted",
    "PROCUREMENT_EVENT_DOCUMENT_NUMBER_SET": "Event document Proposal No. set",
    "PROCUREMENT_EVENT_ARCHIVED": "Event archived",
    "PROCUREMENT_EVENT_EXPORTED": "Event record exported",
    "PROCUREMENT_EVENT_RESTORED": "Event restored",
    "PROCUREMENT_EVENT_PURGED": "Event permanently deleted",
    "PROCUREMENT_EVENT_MANAGEMENT": "Event updated",
    # Proposals
    "PROCUREMENT_PROPOSAL_CREATED": "Proposal created",
    "PROCUREMENT_PROPOSAL_REVIEWED": "Proposal reviewed",
    "PROCUREMENT_PROPOSAL_OFFICE_UPDATED": "Proposal office updated",
    "PROCUREMENT_PROPOSAL_ARCHIVED": "Proposal archived",
    "PROCUREMENT_PROPOSAL_EXPORTED": "Proposal record exported",
    "PROCUREMENT_PROPOSAL_COMPLETED": "Proposal completed",
    "PROCUREMENT_PROPOSAL_REOPENED": "Proposal completion undone",
    "PROCUREMENT_PROPOSAL_RESTORED": "Proposal restored",
    "PROCUREMENT_PROPOSAL_PURGED": "Proposal permanently deleted",
    # Deliveries
    "PROCUREMENT_DELIVERY_RECORD_CREATED": "Delivery record created",
    "PROCUREMENT_DELIVERY_RECORD_UPDATED": "Delivery record updated",
    "PROCUREMENT_DELIVERY_RECORD_DELETED": "Delivery record deleted",
    "PROCUREMENT_DELIVERY_ARCHIVED": "Delivery record archived",
    "PROCUREMENT_DELIVERY_RESTORED": "Delivery record restored",
    "PROCUREMENT_DELIVERY_PURGED": "Delivery record permanently deleted",
    "PROCUREMENT_DELIVERY_EXPORTED": "Delivery record exported",
    "PROCUREMENT_DELIVERIES_IMPORTED": "Delivery records imported",
    "PROCUREMENT_PROPOSAL_ITEMS_READ": "Delivery documents read",
    "PROPERTY_CANCEL_DELIVERY": "Delivery draft cancelled",
    # IT Equipment Management (Laboratory Custodian)
    "IT_ASSETS_IMPORTED": "Inventory file imported",
    "IT_ASSET_CONDITION_UPDATED": "Equipment condition updated",
    "IT_ASSET_LOCATION_UPDATED": "Equipment location changed",
    "IT_ASSET_ACCOUNTABLE_UPDATED": "Accountable person changed",
    "IT_ASSET_ASSIGNEE_UPDATED": "Assigned user changed",
    "IT_ASSET_REMARKS_UPDATED": "Equipment remarks updated",
    "IT_ASSET_DATE_FILLED": "Acquisition date filled in",
    "PROPERTY_RECORDS_IMPORTED": "Property or supplies file imported",
    "PROPERTY_RECORDS_DELETED": "Property or supplies records deleted",
    "PROPERTY_RECORD_UPDATED": "Property or supplies record updated",
    "SUPPLY_DISTRIBUTION_CREATED": "Supply distribution added",
    "SUPPLY_DISTRIBUTION_UPDATED": "Supply distribution updated",
    "SUPPLY_DISTRIBUTION_DELETED": "Supply distribution deleted",
    "SUPPLY_DISTRIBUTION_RESTORED": "Supply distribution restored",
    "SUPPLY_DISTRIBUTION_PURGED": "Supply distribution permanently deleted",
    "ASSET_MAINTENANCE_RECORDED": "Maintenance recorded",
    "ASSET_MAINTENANCE_DELETED": "Maintenance record deleted",
    "ASSET_MAINTENANCE_ASSIGNED": "Maintenance schedule of items set",
    "MAINTENANCE_SCHEDULE_CREATED": "Maintenance schedule added",
    "MAINTENANCE_SCHEDULE_UPDATED": "Maintenance schedule updated",
    "MAINTENANCE_SCHEDULE_DELETED": "Maintenance schedule deleted",
    "MAINTENANCE_SCHEDULE_RESTORED": "Maintenance schedule restored",
    "MAINTENANCE_SCHEDULE_PURGED": "Maintenance schedule permanently deleted",
    "ASSET_MAINTENANCE_RESTORED": "Maintenance record restored",
    "ASSET_MAINTENANCE_PURGED": "Maintenance record permanently deleted",
    "SERVICEABLE_LIFE_SETTINGS_UPDATED": "Serviceable life settings updated",
    "EQUIPMENT_TRANSFERRED": "Equipment transferred",
    "TRANSFER_PROOF_ADDED": "Proof of transfer added",
    "INVENTORY_REPORT_SAVED": "Inventory report saved",
    "EQUIPMENT_CONDEMNED": "Equipment condemned",
    "EQUIPMENT_CONDEMNATION_REVERSED": "Condemned equipment restored",
    # Laboratories (Laboratory Custodian)
    "LAB_IMPORTED": "Laboratories file imported",
    "LAB_CREATED": "Laboratory added",
    "LAB_UPDATED": "Laboratory updated",
    "LAB_DELETED": "Laboratory deleted",
    "LAB_RESTORED": "Laboratory restored",
    "LAB_PURGED": "Laboratory permanently deleted",
    "LAB_STATIONS_ADDED": "PCs added",
    "LAB_STATION_REMOVED": "PC removed",
    "LAB_STATION_RENAMED": "PC renamed",
    "LAB_STATION_CONDITION_UPDATED": "PC condition updated",
    "LAB_STATION_VALUE_UPDATED": "PC value updated",
    "LAB_COMPONENTS_UPDATED": "PC components updated",
    "LAB_COMPONENT_LIST_UPDATED": "List of components updated",
    "LAB_STATION_ASSET_ASSIGNED": "Equipment put at a PC",
    "LAB_STATION_ASSET_REMOVED": "Equipment taken from a PC",
    "LAB_ITEM_ASSIGNED": "Equipment assigned to a laboratory",
    "PROCUREMENT_DELIVERY_REVERSED": "Delivery reversed",
    "PROCUREMENT_DELIVERY_ITEM_CREATED": "Delivery item created",
    "PROCUREMENT_DELIVERY_ITEM_UPDATED": "Delivery item updated",
    "PROCUREMENT_DELIVERY_ITEM_REMOVED": "Delivery item deleted",
    "PROCUREMENT_DELIVERY_RECEIVED": "Delivery received",
    "PROCUREMENT_DELIVERY_CONFIRMED": "Delivery confirmed",
    "PROCUREMENT_DELIVERY_CORRECTED": "Delivery corrected",
    "PROCUREMENT_DELIVERY_CORRECTION_REFUSED": "Delivery correction refused",
    # Notifications
    "SUPERADMIN_MARK_ALERTS_READ": "Security alerts marked as read",
    "PROCUREMENT_NOTIFICATION_ARCHIVED": "Notification archived",
    "PROCUREMENT_NOTIFICATION_RESTORED": "Notification restored",
    "PROCUREMENT_NOTIFICATION_PURGED": "Notification permanently deleted",
    "PROCUREMENT_MARK_NOTIFICATION": "Notification marked as read",
    "PROCUREMENT_OPEN_NOTIFICATION": "Notification opened",
    "ADMIN_MARK_NOTIFICATION": "Notification marked as read",
    "ADMIN_OPEN_NOTIFICATION": "Notification opened",
    "ADMIN_DELETE_NOTIFICATION": "Notification deleted",
    "ADMIN_BULK_NOTIFICATIONS": "Notifications updated",
    # Older entries, recorded under the name of the page
    "ACCOUNT_UPDATE_NAME": "Profile updated",
    "PROCUREMENT_CREATE_EVENT": "Event created",
    "PROCUREMENT_DELETE_DELIVERY_ITEM": "Delivery item deleted",
}

# Choices of the Actions filter: a few plain ones per area, each covering the actions that belong together.
ACTION_FILTER = {
    "Sign-in & Access": {
        "Signed in": ("LOGIN_SUCCESS",),
        "Signed out": ("LOGOUT",),
        "Sign-in failed": ("LOGIN_FAILED",),
        "Sign-in blocked": ("LOGIN_BLOCKED",),
        "Access denied": ("ACCESS_DENIED",),
    },
    "Accounts & Registration": {
        "Registration submitted": ("REGISTRATION_SUBMITTED", "REGISTRATION_CONTACT_CHANGED"),
        "Email verified": ("EMAIL_VERIFIED", "MOBILE_VERIFIED"),
        "Certificate reviewed": ("CERTIFICATE_VERIFIED", "CERTIFICATE_REJECTED"),
        "Account approved or rejected": ("ACCOUNT_APPROVED", "ACCOUNT_REJECTED"),
        "Account created": ("ACCOUNT_CREATED",),
        "Account suspended or deactivated": ("ACCOUNT_SUSPENDED", "ACCOUNT_DEACTIVATED"),
        "Account reactivated": ("ACCOUNT_REACTIVATED",),
        "Access reset by administrator": ("PASSWORD_RESET_BY_ADMIN", "ACCOUNT_SIGNED_OUT"),
    },
    "Profile & Password": {
        "Profile and contact changes": (
            "PROFILE_UPDATED", "PROFILE_EMAIL_CODE_SENT", "PROFILE_EMAIL_CHANGED", "PROFILE_PHONE_CODE_SENT",
            "PROFILE_PHONE_CHANGED", "PROFILE_CHANGE_FAILED", "ACCOUNT_CANCEL_CHANGE", "ACCOUNT_UPDATE_NAME",
        ),
        "Password changed": ("PASSWORD_CHANGED", "PASSWORD_RESET_COMPLETED"),
        "Other devices signed out": ("SESSIONS_ENDED",),
        "Terms and Conditions acknowledged": ("TERMS_ACKNOWLEDGED",),
    },
    "System Configuration": {
        "System name": ("SYSTEM_NAME_UPDATED",),
        "Appearance": (
            "SYSTEM_THEME_UPDATED", "SYSTEM_THEME_RESET", "SYSTEM_LOGO_UPDATED", "SYSTEM_LOGO_RESET",
            "LOGIN_BACKGROUND_UPDATED", "LOGIN_BACKGROUND_RESET",
        ),
        "Registration positions": (
            "POSITION_CREATED", "POSITION_UPDATED", "POSITION_DEACTIVATED", "POSITION_ACTIVATED", "POSITION_DELETED",
        ),
        "Terms & Conditions": ("TERMS_DRAFT_SAVED", "TERMS_VERSION_PUBLISHED", "TERMS_VERSION_RESTORED"),
    },
    "Backup & Reports": {
        "Backups": ("BACKUP_CREATED", "BACKUP_DOWNLOADED", "BACKUP_VERIFIED", "BACKUP_DELETED", "BACKUP_FAILED",
                    "BACKUP_UPLOADED", "BACKUP_SCHEDULE_UPDATED"),
        "Database restored": ("BACKUP_RESTORED",),
        "System controls": ("MAINTENANCE_STARTED", "MAINTENANCE_ENDED", "REMINDERS_PAUSED", "REMINDERS_RESUMED",
                            "REMINDERS_RUN", "DATABASE_CHECKED", "DATABASE_OPTIMIZED", "MESSAGE_RETRIED",
                            "MESSAGE_DISMISSED", "ERROR_LOG_CLEARED", "MODULE_ACCESS_UPDATED", "PERFORMANCE_UPDATED",
                            "CONNECTION_ENDED"),
        "Security actions": ("ADDRESS_BLOCKED", "ADDRESS_UNBLOCKED", "AUTO_BLOCK_UPDATED", "ALL_SIGNED_OUT",
                             "SECURITY_REVIEWED", "SESSION_ENDED", "ACCOUNT_LOCKED", "ACCOUNT_UNLOCKED",
                             "SECURITY_POLICY_UPDATED", "INCIDENT_CREATED", "INCIDENT_UPDATED"),
        "Email tests": ("SERVICE_TEST_SENT", "SERVICE_TEST_FAILED"),
        "Reports exported": ("REPORT_EXPORTED",),
    },
    "Events": {
        "Event created": ("PROCUREMENT_EVENT_CREATED", "PROCUREMENT_CREATE_EVENT"),
        "Event updated": (
            "PROCUREMENT_EVENT_UPDATED", "PROCUREMENT_EVENT_MANAGEMENT", "PROCUREMENT_EVENT_PO_IDS_UPDATED",
            "PROCUREMENT_EVENT_DOCUMENTS_ADDED", "PROCUREMENT_EVENT_DOCUMENT_REMOVED",
            "PROCUREMENT_EVENT_DOCUMENT_NUMBER_SET",
        ),
        "Event submitted": ("PROCUREMENT_EVENT_SUBMITTED",),
        "Event archived or deleted": ("PROCUREMENT_EVENT_ARCHIVED", "PROCUREMENT_EVENT_PURGED"),
        "Event restored": ("PROCUREMENT_EVENT_RESTORED",),
        "Event exported": ("PROCUREMENT_EVENT_EXPORTED",),
    },
    "Proposals": {
        "Proposal created": ("PROCUREMENT_PROPOSAL_CREATED",),
        "Proposal office updated": ("PROCUREMENT_PROPOSAL_OFFICE_UPDATED", "PROCUREMENT_PROPOSAL_REVIEWED"),
        "Proposal offices": (
            "OFFICE_CREATED", "OFFICE_RENAMED", "OFFICE_ACTIVATED", "OFFICE_DEACTIVATED", "OFFICE_DELETED", "OFFICE_MOVED",
            "OFFICE_DEFAULT_CHANGED",
        ),
        "Proposal archived or deleted": ("PROCUREMENT_PROPOSAL_ARCHIVED", "PROCUREMENT_PROPOSAL_PURGED"),
        "Proposal restored": ("PROCUREMENT_PROPOSAL_RESTORED",),
        "Proposal exported": ("PROCUREMENT_PROPOSAL_EXPORTED",),
        "Proposal completed or undone": ("PROCUREMENT_PROPOSAL_COMPLETED", "PROCUREMENT_PROPOSAL_REOPENED"),
    },
    "Deliveries": {
        "Delivery created": ("PROCUREMENT_DELIVERY_RECORD_CREATED", "PROCUREMENT_DELIVERIES_IMPORTED"),
        "Delivery documents read": ("PROCUREMENT_PROPOSAL_ITEMS_READ",),
        "Delivery updated": (
            "PROCUREMENT_DELIVERY_RECORD_UPDATED", "PROCUREMENT_DELIVERY_ITEM_CREATED",
            "PROCUREMENT_DELIVERY_ITEM_UPDATED", "PROCUREMENT_DELIVERY_ITEM_REMOVED",
            "PROCUREMENT_DELETE_DELIVERY_ITEM",
        ),
        "Delivery received": ("PROCUREMENT_DELIVERY_RECEIVED", "PROCUREMENT_DELIVERY_CONFIRMED"),
        "Delivery corrected or reversed": (
            "PROCUREMENT_DELIVERY_CORRECTED", "PROCUREMENT_DELIVERY_CORRECTION_REFUSED", "PROCUREMENT_DELIVERY_REVERSED",
        ),
        "Delivery archived or deleted": (
            "PROCUREMENT_DELIVERY_RECORD_DELETED", "PROCUREMENT_DELIVERY_ARCHIVED", "PROCUREMENT_DELIVERY_PURGED",
            "PROPERTY_CANCEL_DELIVERY",
        ),
        "Delivery restored": ("PROCUREMENT_DELIVERY_RESTORED",),
        "Delivery exported": ("PROCUREMENT_DELIVERY_EXPORTED",),
    },
    "Property and Supplies": {
        "Property or supplies file imported": ("PROPERTY_RECORDS_IMPORTED",),
        "Property or supplies record updated": ("PROPERTY_RECORD_UPDATED",),
        "Property or supplies records deleted": ("PROPERTY_RECORDS_DELETED",),
        "Supply distribution added or updated": ("SUPPLY_DISTRIBUTION_CREATED", "SUPPLY_DISTRIBUTION_UPDATED"),
        "Supply distribution deleted": ("SUPPLY_DISTRIBUTION_DELETED", "SUPPLY_DISTRIBUTION_PURGED"),
        "Supply distribution restored": ("SUPPLY_DISTRIBUTION_RESTORED",),
    },
    "IT Equipment Management": {
        "Inventory file imported": ("IT_ASSETS_IMPORTED",),
        "Condition updated": ("IT_ASSET_CONDITION_UPDATED",),
        "Location changed": ("IT_ASSET_LOCATION_UPDATED",),
        "Accountable person changed": ("IT_ASSET_ACCOUNTABLE_UPDATED",),
        "Assigned user changed": ("IT_ASSET_ASSIGNEE_UPDATED",),
        "Remarks updated": ("IT_ASSET_REMARKS_UPDATED",),
        "Acquisition date filled in": ("IT_ASSET_DATE_FILLED",),
    },
    "IT Maintenance": {
        "Maintenance recorded": ("ASSET_MAINTENANCE_RECORDED",),
        "Maintenance record deleted": ("ASSET_MAINTENANCE_DELETED", "ASSET_MAINTENANCE_PURGED"),
        "Schedule of items set": ("ASSET_MAINTENANCE_ASSIGNED",),
        "Schedule added, updated or deleted": (
            "MAINTENANCE_SCHEDULE_CREATED", "MAINTENANCE_SCHEDULE_UPDATED", "MAINTENANCE_SCHEDULE_DELETED",
            "MAINTENANCE_SCHEDULE_PURGED"),
        "Restored from the Archive": ("ASSET_MAINTENANCE_RESTORED", "MAINTENANCE_SCHEDULE_RESTORED"),
    },
    "Equipment Disposal": {
        "Equipment condemned": ("EQUIPMENT_CONDEMNED",),
        "Condemned equipment restored": ("EQUIPMENT_CONDEMNATION_REVERSED",),
    },
    "Transfer Report": {
        "Equipment transferred": ("EQUIPMENT_TRANSFERRED",),
        "Proof of transfer added": ("TRANSFER_PROOF_ADDED",),
    },
    "Inventory Report": {
        "Inventory report saved": ("INVENTORY_REPORT_SAVED",),
    },
    "Laboratory Management": {
        "Laboratories file imported": ("LAB_IMPORTED",),
        "Laboratory added": ("LAB_CREATED",),
        "Laboratory updated": ("LAB_UPDATED",),
        "Laboratory deleted": ("LAB_DELETED", "LAB_PURGED"),
        "Laboratory restored": ("LAB_RESTORED",),
        "PCs added or removed": ("LAB_STATIONS_ADDED", "LAB_STATION_REMOVED"),
        "PC renamed": ("LAB_STATION_RENAMED",),
        "PC condition updated": ("LAB_STATION_CONDITION_UPDATED",),
        "PC value updated": ("LAB_STATION_VALUE_UPDATED",),
        "PC components updated": ("LAB_COMPONENTS_UPDATED", "LAB_COMPONENT_LIST_UPDATED"),
        "Equipment assigned to a laboratory": ("LAB_ITEM_ASSIGNED",),
        "Equipment put at or taken from a PC": ("LAB_STATION_ASSET_ASSIGNED", "LAB_STATION_ASSET_REMOVED"),
        "Serviceable life": ("SERVICEABLE_LIFE_SETTINGS_UPDATED",),
    },
    "Notifications": {
        "Notification opened or read": (
            "PROCUREMENT_OPEN_NOTIFICATION", "PROCUREMENT_MARK_NOTIFICATION", "ADMIN_OPEN_NOTIFICATION",
            "ADMIN_MARK_NOTIFICATION", "ADMIN_BULK_NOTIFICATIONS", "SUPERADMIN_MARK_ALERTS_READ",
        ),
        "Notification archived or deleted": (
            "PROCUREMENT_NOTIFICATION_ARCHIVED", "PROCUREMENT_NOTIFICATION_PURGED", "ADMIN_DELETE_NOTIFICATION",
        ),
        "Notification restored": ("PROCUREMENT_NOTIFICATION_RESTORED",),
    },
}
OTHER_ACTIVITY = "Other activity"  # actions without a choice of their own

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


def parse_actions(value):
    """The actions chosen in the Actions filter ("EVENT_A,EVENT_B"), cleaned and without repeats."""
    codes = [code.strip() for code in (value or "").split(",")]
    return list(dict.fromkeys(code for code in codes if code and len(code) <= 50))[:150]


def action_names(value):
    """The same choice in the words of the filter, e.g. "Event created, Event updated"."""
    chosen = parse_actions(value)
    names = []
    for choices in ACTION_FILTER.values():
        for label, codes in choices.items():
            if any(code in chosen for code in codes):
                names.append(label)
                chosen = [code for code in chosen if code not in codes]
    return ", ".join(names + ([OTHER_ACTIVITY] if chosen else []))


def action_choices(every, matching, chosen):
    """Choices of the Actions filter: [{"name": area, "count", "actions": [{"label", "value", "count", "checked"}]}].

    every: the actions found in this log (an area or choice without any is left out); matching: {action: entries under
    the other filters}; chosen: codes in use.
    """
    present = set(every) | set(chosen)
    known = {code for choices in ACTION_FILTER.values() for codes in choices.values() for code in codes}
    areas = []

    for name, choices in {**ACTION_FILTER, OTHER_ACTIVITY: {OTHER_ACTIVITY: sorted(present - known)}}.items():
        actions = [{
            "label": label,
            "value": ",".join(codes),
            "count": sum(matching.get(code, 0) for code in codes),
            "checked": any(code in chosen for code in codes),
        } for label, codes in choices.items() if present.intersection(codes)]
        if actions:
            areas.append({"name": name, "count": sum(a["count"] for a in actions), "actions": actions})

    return areas


def sign_in_history(user_id):
    """SIGN_IN_HISTORY of one account, newest first. A failed sign-in has no actor, only the account that was tried."""
    log = AdminActivityLog
    return log.query.filter(
        log.action.in_(SIGN_IN_HISTORY),
        or_(log.administrator_id == user_id, and_(log.administrator_id.is_(None), log.target_user_id == user_id)),
    ).order_by(log.created_at.desc(), log.id.desc())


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
