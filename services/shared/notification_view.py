"""One in-system notification shown in full (the notification details page of every panel).

details(item, panel) gives the template everything it shows besides the stored notification itself:
a readable type, the record the notification is about, and the link to that exact record. The link is
offered only when the record still exists and the viewer's panel may open it; otherwise it is left out.

panel is the panel showing the notification: "procurement", "admin" or "superadmin".
"""
import re

from urllib.parse import urlencode, urlsplit

from flask import current_app, request, url_for
from flask_login import current_user
from sqlalchemy import and_, func, or_, true

from database.connection import db
from database.models import Notification, ProcurementProposal, ProgramEvent, User
from services.shared import event_ids, listing
from services.shared.filtering import listed, picked, picks

# event_trigger -> what kind of notification it is (shown as "Type").
TYPE_LABELS = {
    "REGISTRATION_READY": "Registration review",
    "EVENT_REMINDER": "Proposal submission reminder",
    "PROPOSAL_NOT_MOVING": "Proposal follow-up",
    "DELIVERY_DUE": "Delivery follow-up",
    "SERVICEABLE_LIFE_ENDING": "Serviceable life reminder",
    "MAINTENANCE_DUE_SOON": "Maintenance reminder",
    "MAINTENANCE_OVERDUE": "Maintenance reminder",
    "EQUIPMENT_CONDITION": "Equipment condition reminder",
    "SECURITY_FAILED_LOGINS": "Security alert",
    "BACKUP_RESTORED": "System maintenance",
}

# A record that cannot be named any more, or is out of the viewer's scope.
MISSING = "The related record is no longer available."


def type_label(item):
    return TYPE_LABELS.get(item.event_trigger) or (item.event_trigger or "Notification").replace("_", " ").capitalize()


def _concern(id_label, id_value, title_label, title):
    """The record, shown in two rows of the notification: its ID (e.g. "Proposal No." 2026-0002) and its title
    (e.g. "Title" Foundation Day). concern is both in one line."""
    return {"concern": " · ".join(p for p in (f"{id_label} {id_value}" if id_value else None, title) if p),
            "id_label": id_label, "id_value": id_value, "title_label": title_label, "title": title, "deleted": False}


def _deleted(concern):
    """A deleted record is still named, but there is no page to open."""
    return {**concern, "concern": f"{concern['concern']} (deleted)", "deleted": True,
            "url": None, "action": None, "icon": None}


def _event(record_id):
    event = db.session.get(ProgramEvent, record_id)
    if event is None:
        return None
    concern = _concern("Event ID", event.event_code, "Title", event.event_title)
    if event.is_deleted:
        return _deleted(concern)
    return {
        **concern,
        "url": url_for("procurement.event_details", event_id=event.event_id),
        "action": "Open event",
        "icon": "calendar-days",
    }


def _proposal(record_id):
    proposal = db.session.get(ProcurementProposal, record_id)
    if proposal is None:
        return None
    event = db.session.get(ProgramEvent, proposal.event_id) if getattr(proposal, "event_id", None) else None
    concern = _concern("Proposal No.", proposal.proposal_code, "Title", event.event_title if event is not None else None)
    if proposal.is_deleted:
        return _deleted(concern)
    return {
        **concern,
        "url": url_for("procurement.proposal_details", proposal_id=proposal.proposal_id),
        "action": "Open proposal",
        "icon": "file-text",
    }


def _delivery(record_id, endpoint="property.delivery_details"):
    from database.models import DeliveryRecord

    record = db.session.get(DeliveryRecord, record_id)
    if record is None:
        return None
    concern = _concern("Delivery ID", record.delivery_code, "Reference", record.reference or "—")
    if record.is_deleted:
        return _deleted(concern)
    return {
        **concern,
        "url": url_for(endpoint, record_id=record.record_id),
        "action": "Open delivery",
        "icon": "package-check",
    }


def _without_link(found):
    """The record a notification is about, named but not linked (this panel cannot open it)."""
    return {**found, "url": None} if found else None


def _registration(endpoint, in_scope):
    def resolve(record_id):
        user = db.session.get(User, record_id)
        if user is None or not in_scope(user):
            return None
        return {
            **_concern(None, None, "Registration", user.full_name + (f" ({user.position})" if user.position else "")),
            "url": url_for(endpoint, user_id=user.id),
            "action": "Review registration",
            "icon": "user",
        }
    return resolve


def _acquisition_year(ref):
    """The items of one kind acquired in one year (a serviceable life reminder): opened as a list of just those items, a PC with
    its laboratory and station. Laboratory Custodian only."""
    from services.lab_custodian import serviceable_life_items
    if (getattr(current_user, "position", None) or "").strip() != "Laboratory Custodian":
        return None
    rule, year = serviceable_life_items.split(ref)
    if rule is None:  # the item was removed from Serviceable Life
        return None
    what, name = ("PCs", f"Laboratory {rule.name}s") if serviceable_life_items.is_pcs(ref) else ("Items", rule.name)
    return {**_concern("Acquired", str(year), what, f"{name} acquired in {year}"),
            "url": url_for("records.serviceable_life_items", year=ref), "action": f"View {what if what == 'PCs' else 'items'}", "icon": "monitor"}


def _maintenance(schedule_id):
    """A maintenance schedule: opened with its items, the earliest due first. Laboratory Custodian only."""
    from database.models import MaintenanceSchedule

    schedule = db.session.get(MaintenanceSchedule, schedule_id)
    if schedule is None or (getattr(current_user, "position", None) or "").strip() != "Laboratory Custodian":
        return None
    return {**_concern(None, None, "Schedule", schedule.name),
            "url": url_for("records.maintenance", schedule=schedule_id), "action": "View maintenance", "icon": "wrench"}


def _equipment_condition(_):
    """The equipment that needs attention: opened as a list of all of it. Laboratory Custodian only."""
    if (getattr(current_user, "position", None) or "").strip() != "Laboratory Custodian":
        return None
    return {**_concern(None, None, "Equipment", "For repair, unserviceable, or with missing or defective components"),
            "url": url_for("records.equipment_attention"), "action": "View equipment", "icon": "monitor"}


# panel -> reference_type -> resolver(reference_id). The scopes repeat the guards of the target pages
# (users.admin.routes._get_user, procurement_officer_required), so a link never leads to a 403 or 404.
RESOLVERS = {
    # Deliveries are the Supply and Property Officer's: an older delivery notice of a Procurement Officer names the
    # record but has no link.
    "procurement": {"EVENT": _event, "PROPOSAL": _proposal,
                    "DELIVERY": lambda record_id: _without_link(_delivery(record_id))},
    # Supply and Property Officer and Laboratory Custodian (users/shared/officer_records.py): only the Supply and Property Officer
    # can open a delivery, on Delivery and Acquisition.
    "records": {"DELIVERY": lambda record_id: (
        _delivery(record_id, "property.delivery_details")
        if (getattr(current_user, "position", None) or "").strip() == "Supply and Property Officer" else None),
                "IT_ASSET_YEAR": _acquisition_year, "MAINTENANCE_SCHEDULE": _maintenance, "EQUIPMENT_CONDITION": _equipment_condition},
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
    return found or _purged(item) or {**_concern(None, None, None, None), "concern": MISSING, "url": None,
                                      "action": None, "icon": None}


def _named(item, id_label, id_pattern, title_label, title_pattern, source="message"):
    text = event_ids.current(getattr(item, source))
    found_id = re.search(id_pattern, event_ids.current(item.message)) if id_pattern else None
    found_title = re.search(title_pattern, text) if title_pattern else None
    id_value = found_id.group(1).strip() if found_id else None
    title = found_title.group(1).strip() if found_title else None
    return _concern(id_label, id_value, title_label, title) if id_value or title else None


# reference_type -> (model, how its ID and title read in the notification's own text), for a record
# deleted permanently: it is still named from what the notification says about it.
PURGED = {
    "MAINTENANCE_SCHEDULE": ("MaintenanceSchedule", lambda item: _named(
        item, None, None, "Schedule", r"on the schedule \u201c(.+?)\u201d \(")),
    "EVENT": ("ProgramEvent", lambda item: _named(
        item, "Event ID", r"\(Event ID ([^)]+)\)", "Title", r"^[^:]+:\s*(.+)$", source="title")),
    "PROPOSAL": ("ProcurementProposal", lambda item: _named(
        item, "Proposal No.", r"(?:Proposal No\.|PROP (?:ID|NO\.)) (\S+)", "Title", r" for (.+?) has remained at ")),
    "DELIVERY": ("DeliveryRecord", lambda item: _named(
        item, "Delivery ID", r"The delivery (\S+)", "Reference", r"The delivery \S+ \(([^)]+)\)")),
}


def _purged(item):
    """The record named, marked deleted, when it is no longer in the database at all. None when it still
    exists (it is only out of this panel's scope) or the notification does not name it."""
    known = PURGED.get(item.reference_type)
    if not known:
        return None
    import database.models as models

    if db.session.get(getattr(models, known[0]), item.reference_id) is not None:
        return None
    concern = known[1](item)
    return _deleted(concern) if concern else None


def _solve(item, here):
    """The button that completes the concern itself: {"url", "action", "icon"}, or None when there is only its record to
    open. Saving then shows the record."""
    if item.reference_type != "MAINTENANCE_SCHEDULE":
        return None
    from services.lab_custodian import maintenance_reminders

    due = maintenance_reminders.due_of(item)
    return due and {"url": url_for("records.record_maintenance", plan=item.reference_id, due=due.isoformat(), notice=here),
                    "action": "Record Maintenance", "icon": "wrench"}


def details(item, panel):
    found = related(item, panel)
    if found and found.get("url"):
        # The record page's Back returns to this message, with the Inbox tab, search and page it was opened from.
        here = request.full_path.rstrip("?")
        solve = _solve(item, here)
        found = {**found, "solve": solve, "url": found["url"] + ("&" if "?" in found["url"] else "?") + urlencode({"notice": here})}
    return {"type": type_label(item), "related": found}


def notice_back():
    """The notification details page a record was opened from (kept in ?notice=), or None. Only a page of this
    system that shows one notification is accepted, so the parameter cannot send Back anywhere else."""
    notice = request.args.get("notice", "") if request else ""
    parts = urlsplit(notice)
    if not notice.startswith("/") or notice.startswith("//") or parts.scheme or parts.netloc:
        return None
    try:
        endpoint, args = current_app.url_map.bind("").match(parts.path, method="GET")
    except Exception:
        return None
    shows_one = endpoint.endswith(".notification_details") or (
        endpoint.endswith(".archived_record") and args.get("kind") == "notifications")  # a deleted one, in Archive
    return notice if shows_one and parts.path != request.path else None


# ------------------------------------------------------------------ the Inbox (Administrator and Procurement Officer)
STATES = ("unread", "read")


# The Type filter: {value in the address: (text, the event_trigger codes)}; codes with the same name are one choice.
KINDS = {}
for _code, _name in TYPE_LABELS.items():
    KINDS.setdefault(_name.lower().replace(" ", "-"), (_name.title(), set()))[1].add(_code)


def list_args(source):
    """What an Inbox address keeps: the tab, the type, the search and the page (source: request.args or request.form)."""
    state, page = source.get("state", ""), source.get("page", type=int)
    return {"state": state if state in STATES else None, "type": picked(source, "type", KINDS) or None, "q": source.get("q", "").strip()[:100] or None,
            "page": page if page and page > 1 else None}


def _matching(text):
    """The search, as a list of query conditions. Every word must appear in the title, the message, the kind of notification, or the ID or title of the event or
    proposal it is about (that ID is searched even when the text of the notification does not mention it)."""
    N, E, P = Notification, ProgramEvent, ProcurementProposal
    found = []
    for word in text.split():
        def has(column, word=word):
            return column.icontains(word, autoescape=True)
        kinds = [trigger for trigger, label in TYPE_LABELS.items() if word.lower() in label.lower()]
        events = db.session.query(E.event_id).filter(or_(has(E.event_code), has(E.event_title)))
        proposals = db.session.query(P.proposal_id).filter(or_(has(P.proposal_code), P.event_id.in_(events)))
        found.append(or_(
            has(N.title), has(N.message), N.event_trigger.in_(kinds),
            and_(N.reference_type == "EVENT", N.reference_id.in_(events)),
            and_(N.reference_type == "PROPOSAL", N.reference_id.in_(proposals)),
        ))
    return found


def inbox(base, source):
    """What the Inbox page shows of `base`, the user's own notifications: one page that matches the tab, the type and
    the search. The counts of the tabs and types follow the others; `has_unread` and `has_read` are about every notification, because
    "Mark All as Read" and "Delete Read" act on all of them."""
    N = Notification
    args = list_args(source)
    state, text = args["state"] or "", args["q"] or ""
    kind, searched = args["type"] or "", _matching(text)
    codes = set().union(*(KINDS[one][1] for one in picks(kind))) if kind else None
    # One query for every count: (type, read or not, all of them, those that match the search).
    groups = base.with_entities(N.event_trigger, N.is_read, func.count(), func.count().filter(and_(true(), *searched))) \
        .group_by(N.event_trigger, N.is_read).all()
    tabs, types = {True: 0, False: 0}, {}
    for code, read, _, matching in groups:
        if codes is None or code in codes:
            tabs[bool(read)] += matching
        if not state or bool(read) == (state == "read"):
            types[code] = types.get(code, 0) + matching
    present = {code for code, *_ in groups}
    choices = {value: name for value, (name, triggers) in KINDS.items() if triggers & present or value in picks(kind)}
    shown = base.filter(*searched)
    if codes:
        shown = shown.filter(N.event_trigger.in_(codes))
    if state:
        shown = shown.filter(N.is_read.is_(state == "read"))
    shown = shown.order_by(N.created_at.desc(), N.notification_id.desc())
    pagination = listing.page_of(shown)
    return {
        "pagination": pagination, "state": state, "q": text, "kind": kind, "total": sum(tabs.values()), "unread": tabs[False],
        "kinds": listed("All Types", choices, {value: sum(types.get(code, 0) for code in KINDS[value][1]) for value in choices}),
        "has_unread": any(not read for _, read, *_ in groups), "has_read": any(read for _, read, *_ in groups),
    }


def mark_read(item, now):
    """Opening a notification reads it. Returns True when that changed anything."""
    if item.is_read:
        return False
    item.is_read, item.read_at = True, now
    return True
