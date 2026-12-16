"""One in-system notification shown in full (the notification details page of every panel).

details(item, panel) gives the template everything it shows besides the stored notification itself:
a readable type, the record the notification is about, and the link to that exact record. The link is
offered only when the record still exists and the viewer's panel may open it; otherwise it is left out.

panel is the panel showing the notification: "procurement", "admin" or "superadmin".
"""
from flask import url_for

from database.connection import db
from database.models import ProcurementProposal, ProgramEvent, User

# event_trigger -> what kind of notification it is (shown as "Type").
TYPE_LABELS = {
    "REGISTRATION_READY": "Registration review",
    "EVENT_REMINDER": "Proposal submission reminder",
    "PROPOSAL_NOT_MOVING": "Proposal follow-up",
    "SECURITY_FAILED_LOGINS": "Security alert",
    "BACKUP_RESTORED": "System maintenance",
}

# A record that cannot be named any more, or is out of the viewer's scope.
MISSING = "The related record is no longer available."


def type_label(item):
    return TYPE_LABELS.get(item.event_trigger) or (item.event_trigger or "Notification").replace("_", " ").capitalize()


def _deleted(concern):
    """A deleted record is still named, but there is no page to open."""
    return {"concern": f"{concern} (deleted)", "url": None, "action": None, "icon": None}


def _event(record_id):
    event = db.session.get(ProgramEvent, record_id)
    if event is None:
        return None
    concern = f"Event {event.event_code} · {event.event_title}"
    if event.is_deleted:
        return _deleted(concern)
    return {
        "concern": concern,
        "url": url_for("procurement.event_details", event_id=event.event_id),
        "action": "Open event",
        "icon": "calendar-days",
    }


def _proposal(record_id):
    proposal = db.session.get(ProcurementProposal, record_id)
    if proposal is None:
        return None
    event = db.session.get(ProgramEvent, proposal.event_id) if getattr(proposal, "event_id", None) else None
    concern = f"PROP ID {proposal.po_code}" + (f" · {event.event_title}" if event is not None else "")
    if proposal.is_deleted:
        return _deleted(concern)
    return {
        "concern": concern,
        "url": url_for("procurement.proposal_details", proposal_id=proposal.proposal_id),
        "action": "Open proposal",
        "icon": "file-text",
    }


def _registration(endpoint, in_scope):
    def resolve(record_id):
        user = db.session.get(User, record_id)
        if user is None or not in_scope(user):
            return None
        return {
            "concern": f"Registration of {user.full_name}" + (f" ({user.position})" if user.position else ""),
            "url": url_for(endpoint, user_id=user.id),
            "action": "Review registration",
            "icon": "user",
        }
    return resolve


# panel -> reference_type -> resolver(reference_id). The scopes repeat the guards of the target pages
# (admin.routes._get_user, procurement_officer_required), so a link never leads to a 403 or 404.
RESOLVERS = {
    "procurement": {"EVENT": _event, "PROPOSAL": _proposal},
    "admin": {"user": _registration(
        "admin.registration_details",
        lambda u: not u.is_super_admin and not u.is_admin and u.account_role != "ADMINISTRATOR",
    )},
    "superadmin": {"user": _registration("superadmin.registration_details", lambda u: not u.is_super_admin)},
}


def related(item, panel):
    """{"concern", "url", "action", "icon"} for the record the notification is about, or None when it is
    about no particular record. url is None when the record is gone or this panel cannot open it."""
    if not item.reference_type or not item.reference_id:
        return None
    resolve = RESOLVERS.get(panel, {}).get(item.reference_type)
    found = resolve(item.reference_id) if resolve else None
    return found or {"concern": MISSING, "url": None, "action": None, "icon": None}


def details(item, panel):
    return {"type": type_label(item), "related": related(item, panel)}


def mark_read(item, now):
    """Opening a notification reads it. Returns True when that changed anything."""
    if item.is_read:
        return False
    item.is_read, item.read_at = True, now
    return True
