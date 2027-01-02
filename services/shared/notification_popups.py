"""Pop-up notifications on every page: the dialog of the event reminder, one notification after another
(static/js/notification_popup.js, #notice-dialog in layouts/app_shell.html).

popups() gives the unread notifications the viewer has not been shown in this sign-in; a concern that is already done
does not pop up. At sign-in, proposals and deliveries that still need a follow-up, and IT assets near the end of their serviceable life, due for maintenance, or for repair or with missing components, pop up again even when their notification was read. Each has the parts of the event reminder: type, heading, what to do, details (with a status) and the
page to open. The details come from the record as it is now, not from the text of the notification.
"""
from datetime import datetime, timezone

from flask import session, url_for
from flask_login import current_user

from database.connection import db
from database.models import Notification, ProcurementProposal, ProgramEvent, User
from services.shared import activity_text, notification_urgency, notification_view
from services.procurement_officer import proposal_reminders
from services.shared.notification_service import as_utc

MAX_SHOWN = 10


def _long_date(value):
    return f"{value:%A, %B} {value.day}, {value.year}"


def _not_moving(item):
    proposal = db.session.get(ProcurementProposal, item.reference_id)
    if proposal is None:
        return None
    event = db.session.get(ProgramEvent, proposal.event_id) if proposal.event_id else None
    document = proposal_reminders._document_name(proposal.event_document_id) if proposal.event_document_id else ""
    since = as_utc(proposal.tracked_at).astimezone(proposal_reminders.MANILA).date()
    waiting = proposal_reminders.working_days_since(since, datetime.now(proposal_reminders.MANILA).date())
    return {
        "urgency": "today", "heading": "Proposal needs follow-up", "view": "View proposal",
        "body": proposal_reminders.FOLLOW_UP,
        "rows": [["Proposal No.", proposal.proposal_code], ["Proposal", document], ["Event", event.event_title if event else ""],
                 ["Current office", proposal.office.office_name if proposal.office else ""],
                 ["No update since", _long_date(since), f"{waiting} working day{'' if waiting == 1 else 's'}"]],
    }


def _registration(item):
    user = db.session.get(User, item.reference_id)
    if user is None:
        return None
    return {
        "urgency": "today", "heading": "New registration awaiting review", "view": "View registration",
        "body": "The appointment certificate and registration are awaiting review.",
        "rows": [["Applicant", user.full_name], ["Position", user.position], ["Email", user.email],
                 ["Received", activity_text.friendly_datetime(item.created_at), "Review pending"]],
    }


def _event_reminder(item):
    """A reminder that becomes due while the officer is working; those due at sign-in have their own dialog."""
    from users.procurement_officer.reminder_popups import _popup_content
    from services.procurement_officer import event_schedule

    event = db.session.get(ProgramEvent, item.reference_id)
    deadline = event_schedule.submission_deadline(event.start_date, event.proposal_lead_days) if event else None
    if deadline is None:
        return None
    content = _popup_content(event, deadline, datetime.now(proposal_reminders.MANILA).date())
    return {
        "urgency": content["urgency"], "heading": content["heading"], "body": content["body"], "view": "View event",
        "rows": [["Event", content["event_title"]], ["Event ID", content["event_code"]], ["Event period", content["period"]],
                 ["Deadline", content["deadline"], content["status"]]],
    }


def _delivery_due(item):
    from database.models import DeliveryRecord
    from services.property_manager import delivery, delivery_reminders

    record = db.session.get(DeliveryRecord, item.reference_id)
    if record is None or record.is_deleted or record.expected_date is None:
        return None
    days = delivery_reminders.days_overdue(record, delivery.today())
    return {
        "urgency": "overdue" if days else "today", "heading": "Delivery overdue" if days else "Delivery expected today",
        "view": "View delivery", "body": delivery_reminders.follow_up(getattr(current_user, "position", None)),
        "rows": [["Delivery ID", record.delivery_code], ["Reference", record.reference], ["Category", record.category],
                 ["Status", delivery.status_label(record.status), f"{record.progress_percent}% delivered"],
                 ["Expected delivery", _long_date(record.expected_date),
                  f"{days} day{'' if days == 1 else 's'} overdue" if days else "Today"]],
    }


def _serviceable_life(item):
    from services.lab_custodian import it_assets
    from services.lab_custodian import serviceable_life_reminders as serviceable

    year, count = item.reference_id, serviceable.count_of(item.reference_id)
    if not count or not serviceable.is_due(year, it_assets.today()):  # gone, or no longer due after a settings change
        return None
    return {"urgency": "upcoming", "view": "View PCs" if serviceable.serviceable_life_items.is_pcs(year) else "View items", **serviceable.popup(year, count, it_assets.today())}


def _maintenance(item):
    from database.models import MaintenanceSchedule
    from services.lab_custodian import it_assets, maintenance_reminders

    schedule, due = db.session.get(MaintenanceSchedule, item.reference_id), maintenance_reminders.due_of(item)
    if schedule is None or due is None:
        return None
    return {"urgency": "upcoming", "view": "View maintenance", **maintenance_reminders.popup(schedule, due, it_assets.today())}


def _equipment_condition(item):
    from services.lab_custodian import condition_reminders

    found = condition_reminders.entries()
    return {"urgency": "soon", "view": "View equipment", **condition_reminders.popup(found)} if found else None


CONTENT = {"EQUIPMENT_CONDITION": _equipment_condition, "MAINTENANCE_DUE_SOON": _maintenance, "MAINTENANCE_OVERDUE": _maintenance, "SERVICEABLE_LIFE_ENDING": _serviceable_life, "DELIVERY_DUE": _delivery_due, "PROPOSAL_NOT_MOVING": _not_moving, "REGISTRATION_READY": _registration, "EVENT_REMINDER": _event_reminder}


def _entry(item, panel):
    build = CONTENT.get(item.event_trigger)
    content = (build(item) if build and item.reference_id else None) or {
        "urgency": "overdue" if item.event_trigger == "SECURITY_FAILED_LOGINS" else "upcoming",
        "heading": activity_text.proposal_label(item.title), "body": activity_text.proposal_label(item.message), "view": "View details",
        "rows": [["Received", activity_text.friendly_datetime(item.created_at)]],
    }
    related = notification_view.related(item, panel) or {}
    # The pop-up takes the colour of the notification's own urgency mark ("none": no mark, the theme colour).
    mark = notification_urgency.status(item)["urgency"]
    content = {**content, "urgency": mark["level"] if mark else "none"}
    return {**content, "id": item.notification_id, "read": bool(item.is_read), "type": notification_view.type_label(item),
            "rows": [row for row in content["rows"] if row[1]],
            "url": related.get("url") or url_for(f"{panel}.notification_details", notification_id=item.notification_id)}


def _panel(user):
    if user.is_super_admin or user.is_admin:
        return "superadmin" if user.is_super_admin else "admin"
    return "procurement" if (user.position or "").strip() == "Procurement Officer" else "records"


def settings(user):
    """What the page needs: where to ask, the sign-in the pop-ups belong to, and the notifications page (for its number
    in the menu; the Super Administrator has none)."""
    panel = _panel(user)
    return {"url": url_for("account.new_notifications"), "seen_url": url_for("account.notification_seen", notification_id=0),
            "key": f"{user.id}-{int(session.get('signed_in_at') or 0)}",
            "list": "" if panel == "superadmin" else url_for(f"{panel}.notifications")}


STANDING = ("PROPOSAL_NOT_MOVING", "DELIVERY_DUE", "SERVICEABLE_LIFE_ENDING", "MAINTENANCE_DUE_SOON", "MAINTENANCE_OVERDUE", "EQUIPMENT_CONDITION")  # shown at every sign-in while open


def _follow_ups(mine):
    """The newest notification of each proposal or delivery that still needs a follow-up, read or not. A maintenance
    schedule can have several open at once: one for each due date."""
    now, newest = datetime.now(timezone.utc), {}
    for item in mine.filter(Notification.event_trigger.in_(STANDING)).order_by(Notification.notification_id):
        each_date = item.deduplication_key if item.reference_type == "MAINTENANCE_SCHEDULE" else None
        newest[item.event_trigger, item.reference_id, each_date] = item
    return [item for item in newest.values()
            if notification_urgency.status(item, now)["action"] == notification_urgency.OPEN]


def popups(user, after):
    """The unread notifications newer than `after` (None: the first check after signing in), oldest first. "last" is the
    newest one looked at. The first check leaves out event reminders: they open their own dialog at sign-in."""
    mine = Notification.query.filter_by(recipient_user_id=user.id, channel="IN_SYSTEM", is_deleted=False)
    unread = mine.filter(Notification.is_read.is_(False))
    fresh = unread.filter(Notification.notification_id > after) if after is not None else unread.filter(
        Notification.event_trigger != "EVENT_REMINDER")
    now, open_items = datetime.now(timezone.utc), []
    found = fresh.order_by(Notification.notification_id).all()
    if after is None:
        # Like the event reminders, a proposal or delivery that still needs a follow-up pops up at every sign-in,
        # read or not, until it is done (the office is updated, the delivery is received or given another date).
        known = {item.notification_id for item in found}
        found = sorted(found + [item for item in _follow_ups(mine) if item.notification_id not in known],
                       key=lambda item: item.notification_id)
    for item in found:
        if notification_urgency.status(item, now)["action"] in (notification_urgency.OPEN, notification_urgency.NONE):
            open_items.append(item)
    shown = open_items[:MAX_SHOWN]
    newest = mine.order_by(Notification.notification_id.desc()).first()
    last = shown[-1].notification_id if len(open_items) > len(shown) else max(after or 0, newest.notification_id if newest else 0)
    panel = _panel(user)
    return {"unread": unread.count(), "last": last, "items": [_entry(item, panel) for item in shown]}
