"""Urgency of an in-system notification, worked out from the live state of what it is about.

A notification is marked only while the action it asks for is still open AND a real time rule applies:

  red    ("urgent")   - needs action now
  orange ("soon")     - needs attention (a registration to review)
  amber  ("upcoming") - coming up soon (an event deadline 1 to 7 days away)

  Proposal submission reminder (EVENT_REMINDER, about an event)
      the event's proposal is not submitted and the event is not deleted, and its submission deadline
      (first day of the event minus the lead time, Asia/Manila) is
        today             -> red    until midnight
        not yet, but a reminder before the deadline has been triggered or sent
                          -> amber  ("Due Soon", the event status of the same name) until the deadline day (then red)
        past              -> red    ("Overdue") until the proposal is submitted or the event deleted
      "Due Soon" follows the event's own reminders, not the days left (services.procurement_officer.event_reminders.is_due_soon).

  Proposal not moving (PROPOSAL_NOT_MOVING, about a proposal)
      the proposal is still in the office it was reported in (same stay: tracked_at unchanged) and is not
      accepted, rejected or archived -> red until it moves or is finished, as in Proposal Management.

  Registration review (REGISTRATION_READY, about an account)
      the account is still Pending review -> orange until it is approved or rejected.

  Repeated failed sign-ins (SECURITY_FAILED_LOGINS)
      one alert is raised per clock hour (services.shared.security), so an alert stands for its hour
      -> red until that hour ends.

  Delivery needs attention (DELIVERY_DUE, about a delivery record)
      the record is not fully delivered and still has the expected date the notification was raised for
        expected today    -> red    until midnight
        past that date    -> red    ("Overdue") until it is delivered or given another date.

  IT assets near the end of their serviceable life (SERVICEABLE_LIFE_ENDING, about an item and its acquisition year)
      the inventory still has assets acquired in that year (services/lab_custodian/serviceable_life_reminders.py); what is left
      of their serviceable life (5 years from their acquisition date), of the next one to end, is
        2 years or more   -> amber  ("2 years left")
        1 year or more    -> orange ("1 year, 4 months left")
        less, or ended    -> red    ("8 months left", "Ended 3 months ago": Beyond Serviceable Life)
      It is open until none of those assets is in a laboratory any more; then it is resolved.

  Maintenance (MAINTENANCE_DUE_SOON and MAINTENANCE_OVERDUE, about a maintenance schedule and one due date)
      items of that schedule are still due on that date, which is
        1 to 30 days away -> amber
        today             -> red    until midnight
        past              -> red    until their maintenance is recorded (the "due soon" one is then replaced by its own)

  Equipment requiring attention (EQUIPMENT_CONDITION, about all of it)
      an item is for repair or unserviceable, or a PC has a component that is missing or defective (services/lab_custodian/condition_reminders.py)
      -> orange until every condition and status is updated.

Anything else (e.g. "Database restored") asks for no action and is never marked.

Three statuses are kept apart: read/unread (stored on the notification, changed only by the user), urgency
(worked out here) and action/resolution (also worked out here: open, resolved, no longer applicable, or no
action required). Reading a notification never removes its urgency or resolves its action; only the record's
state or the passing of the urgent period does. Nothing here changes a notification. Deleting the record does not
undo a resolved action: the notification stays "Completed". Nor does it take away an urgency mark: a notification
about a deleted event, proposal or delivery keeps the mark it would have had (its action is then "No longer
applicable", so it is not raised again at sign-in); one that had no mark gets none.

evaluate() returns {"level", "label", "until"} or None; "until" (UTC, or None) is when the mark changes on
time alone, so the page knows when to ask again.
"""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from config import STATUS_PENDING
from database.connection import db
from database.models import DeliveryRecord, Notification, ProcurementProposal, ProgramEvent, User
from services.procurement_officer import event_schedule

MANILA = ZoneInfo("Asia/Manila")
FINISHED_PROPOSAL_STATUSES = ("ACCEPTED", "REJECTED")
LEVELS = {"urgent": "red", "soon": "orange", "upcoming": "amber"}


def _utc(value):
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _manila_midnight(day):
    return datetime.combine(day, time.min, tzinfo=MANILA).astimezone(timezone.utc)


def _mark(level, label, until=None):
    return {"level": level, "label": label, "until": until}


# Action / resolution status: whether the action the notification asks for is still open. Tracked apart from
# read/unread (reading never resolves anything) and from urgency (an open action may be past its urgent period).
OPEN, RESOLVED, GONE, NONE = "open", "resolved", "gone", "none"
ACTION_LABELS = {OPEN: "Action required", RESOLVED: "Resolved", GONE: "No longer applicable", NONE: "No action required"}


def _state(action, urgency=None, note=""):
    return {"action": action, "action_label": ACTION_LABELS[action], "action_note": note, "urgency": urgency}


def _event_reminder(item, now):
    event = db.session.get(ProgramEvent, item.reference_id) if item.reference_id else None
    # A done concern stays done when its event is deleted afterwards. A row that is missing altogether was
    # permanently deleted before such rows were kept, so there is nothing left to do about it either.
    if event is None or event.submission_status == "SUBMITTED":
        return _state(RESOLVED)
    deadline = event_schedule.submission_deadline(event.start_date, event.proposal_lead_days)
    state = _event_due(event, deadline, now)
    if event.is_deleted:  # the mark stays as it was; there is just nothing left to do
        return _state(GONE, state["urgency"], "The event was deleted.")
    return state


def _event_due(event, deadline, now):
    from services.procurement_officer import event_reminders

    if deadline is None:
        return _state(OPEN, note="Submit the proposal.")
    today = now.astimezone(MANILA).date()
    days = (deadline - today).days
    note = f"Submit the proposal by {deadline:%B} {deadline.day}, {deadline.year}."
    if days == 0:
        return _state(OPEN, _mark("urgent", "Due today", _manila_midnight(today + timedelta(days=1))), note)
    if days > 0 and event_reminders.is_due_soon(event, deadline, now):
        return _state(OPEN, _mark("upcoming", "Due Soon", _manila_midnight(deadline)), note)
    if days < 0:
        # Past the deadline and still not submitted: red, as on the Event Schedule, until submitted.
        return _state(OPEN, _mark("urgent", "Overdue"), f"The deadline was {deadline:%B} {deadline.day}, {deadline.year}; the proposal has not been submitted.")
    return _state(OPEN, None, note)  # no reminder before the deadline has gone out yet


def _same_stay(item, proposal):
    """True while the proposal is still in the office stay the notification reported."""
    key = item.deduplication_key or ""
    parts = key.split(":")
    tracked = _utc(proposal.tracked_at)
    if len(parts) >= 3 and parts[0] == "STALLED" and parts[2].isdigit():
        return tracked is not None and int(tracked.timestamp()) == int(parts[2])
    return tracked is not None and tracked <= _utc(item.created_at)


def _proposal_not_moving(item, now):
    proposal = db.session.get(ProcurementProposal, item.reference_id) if item.reference_id else None
    if proposal is None:  # permanently deleted
        return _state(GONE, note="The proposal was deleted.")
    # As above: what was done stays done when the proposal is moved to the Archive later.
    if proposal.proposal_status in FINISHED_PROPOSAL_STATUSES or not _same_stay(item, proposal):
        return _state(RESOLVED)
    if proposal.is_deleted:  # the mark stays as it was; there is just nothing left to do
        return _state(GONE, _mark("urgent", "Needs follow-up"), "The proposal was deleted.")
    return _state(OPEN, _mark("urgent", "Needs follow-up"), "Follow-up with the office is required.")


def _registration(item, now):
    user = db.session.get(User, item.reference_id) if item.reference_id else None
    if user is None or user.account_status != STATUS_PENDING:
        return _state(RESOLVED)
    return _state(OPEN, _mark("soon", "Review pending"), "Awaiting approval or rejection.")


def _failed_logins(item, now):
    # The system keeps no "handled" record for a security alert, so there is no resolution to track;
    # the alert is urgent for the hour it stands for.
    raised = _utc(item.created_at)
    hour_ends = raised.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    urgency = _mark("urgent", "Act now", hour_ends) if now < hour_ends else None
    return _state(NONE, urgency, "Details are available in Security Monitoring.")


def _delivery_due(item, now):
    from services.property_manager import delivery, delivery_reminders

    record = db.session.get(DeliveryRecord, item.reference_id) if item.reference_id else None
    expected = delivery_reminders.expected_of(item)
    if record is None or record.is_deleted:
        # Deleted (in the Archive, or permanently): the mark stays as it was, from the date the notification was
        # raised for; there is just nothing left to do.
        if expected is None:
            return _state(GONE, note="The delivery record was deleted.")
        return _state(GONE, _delivery_mark(expected, now), "The delivery record was deleted.")
    # Received in full, or given another expected date (that date gets its own notification): done here.
    if record.status == "DELIVERED" or record.expected_date != expected:
        return _state(RESOLVED)
    return _state(OPEN, _delivery_mark(record.expected_date, now),
                  "Follow-up with the supplier is required.")


def _delivery_mark(expected, now):
    today = now.astimezone(MANILA).date()
    days = (today - expected).days
    if days == 0:
        return _mark("urgent", "Expected today", _manila_midnight(today + timedelta(days=1)))
    if days > 0:
        return _mark("urgent", "Overdue")
    return None


def _serviceable_life_ending(item, now):
    from services.lab_custodian import serviceable_life_reminders as serviceable

    year = item.reference_id
    if not year or not serviceable.count_of(year):
        return _state(RESOLVED, note="" if not year else "No PC of this acquisition year is in a laboratory." if serviceable.serviceable_life_items.is_pcs(year)
                      else "No item of this acquisition year is left.")
    today = now.astimezone(MANILA).date()
    if not serviceable.is_due(year, today):  # the serviceable life setting was lengthened: not due yet
        return _state(GONE, note="Not due yet under the current serviceable life setting.")
    return serviceable_life_state(year, now)


def serviceable_life_state(year, now):
    """The open reminder of the assets of an item and year (serviceable_life_items.split): its mark follows the years left."""
    from services.lab_custodian import serviceable_life_reminders as serviceable

    today = now.astimezone(MANILA).date()
    left = serviceable.years_left(year, today)
    turn = _manila_midnight(today + timedelta(days=1))  # what is left changes with the day
    level = "upcoming" if left >= 2 else ("soon" if left == 1 else "urgent")
    return _state(OPEN, _mark(level, serviceable.left_text(year, today), turn if left >= 0 else None),
                  "Assessment for replacement or removal is required.")


def _maintenance(item, now):
    from database.models import MaintenanceSchedule
    from services.lab_custodian import maintenance_reminders as maintenance

    due = maintenance.due_of(item)
    schedule = db.session.get(MaintenanceSchedule, item.reference_id) if item.reference_id else None
    if due is None or schedule is None:
        return _state(GONE, note="The maintenance schedule was deleted.")
    if not maintenance.count_of(item.reference_id, due):  # maintained, or given another due date
        return _state(RESOLVED, note=maintenance.how_done(item.reference_id, due))
    today = now.astimezone(MANILA).date()
    current = maintenance.trigger_of(due, today, schedule.interval_months)
    if item.event_trigger != current:
        return _state(GONE, note="Replaced by an overdue notification." if current == maintenance.OVERDUE else "")
    return maintenance_state(due, now)


def maintenance_state(due, now):
    """The open reminder of the items due on that date: its mark follows the date."""
    today = now.astimezone(MANILA).date()
    note = "Maintenance has not been recorded."
    if due < today:
        return _state(OPEN, _mark("urgent", "Overdue"), note)
    if due == today:
        return _state(OPEN, _mark("urgent", "Due today", _manila_midnight(today + timedelta(days=1))), note)
    return _state(OPEN, _mark("upcoming", "Due Soon", _manila_midnight(due)), note)


def _equipment_condition(item, now):
    from services.lab_custodian import condition_reminders

    if (item.deduplication_key or "").startswith(condition_reminders.REPLACED + ":"):
        return _state(GONE, note="Replaced by a newer notification.")
    if not condition_reminders.is_open(item) or not condition_reminders.entries():
        return _state(RESOLVED, note="The condition and status of the equipment were updated.")
    return _state(OPEN, _mark("soon", "Needs attention"), "The condition and status have not been updated.")


RULES = {
    "EQUIPMENT_CONDITION": _equipment_condition,
    "MAINTENANCE_DUE_SOON": _maintenance,
    "MAINTENANCE_OVERDUE": _maintenance,
    "DELIVERY_DUE": _delivery_due,
    "SERVICEABLE_LIFE_ENDING": _serviceable_life_ending,
    "EVENT_REMINDER": _event_reminder,
    "PROPOSAL_NOT_MOVING": _proposal_not_moving,
    "REGISTRATION_READY": _registration,
    "SECURITY_FAILED_LOGINS": _failed_logins,
}


def status(item, now=None):
    """Action/resolution status and urgency of one notification, from the live state of its record.
    Never reads or changes is_read: read/unread, action status and urgency are three separate things."""
    rule = RULES.get(item.event_trigger)
    if rule is None:
        return _state(NONE)
    return rule(item, now or datetime.now(timezone.utc))


def evaluate(item, now=None):
    """Just the urgency mark (or None)."""
    return status(item, now)["urgency"]


def for_items(items, now=None):
    """{notification_id: status()} for the notifications on a page."""
    now = now or datetime.now(timezone.utc)
    return {item.notification_id: status(item, now) for item in items}


def needs_attention(item, now=None):
    """Still worth showing on a dashboard after it was read: urgent, or its action is still open."""
    state = status(item, now)
    return state["urgency"] is not None or state["action"] == OPEN


def payload(user_id, ids, now=None):
    """JSON for the page's live update: the viewer's own notifications only, never anyone else's."""
    ids = [i for i in ids if isinstance(i, int)][:100]
    if not ids:
        return {"items": {}}
    items = Notification.query.filter(
        Notification.notification_id.in_(ids),
        Notification.recipient_user_id == user_id,
        Notification.channel == "IN_SYSTEM",
    ).all()
    now = now or datetime.now(timezone.utc)
    out, actions = {}, {}
    for item in items:
        state = status(item, now)
        mark = state["urgency"]
        out[str(item.notification_id)] = None if mark is None else {
            "level": mark["level"],
            "color": LEVELS[mark["level"]],
            "label": mark["label"],
            "until": mark["until"].isoformat() if mark["until"] else None,
        }
        actions[str(item.notification_id)] = {"state": state["action"], "label": state["action_label"], "note": state["action_note"]}
    return {"items": out, "actions": actions, "checked_at": now.isoformat()}


def parse_ids(raw):
    ids = []
    for part in (raw or "").split(","):
        part = part.strip()
        if part.isdigit():
            ids.append(int(part))
    return ids
