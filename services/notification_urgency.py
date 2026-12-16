"""Urgency of an in-system notification, worked out from the live state of what it is about.

A notification is marked only while the action it asks for is still open AND a real time rule applies:

  red    ("urgent") - needs action now
  orange ("soon")   - needs attention soon

  Proposal submission reminder (EVENT_REMINDER, about an event)
      the event's proposal is not submitted and the event is not deleted, and its submission deadline
      (first day of the event minus the lead time, Asia/Manila) is
        today             -> red    until midnight
        1 to 7 days away  -> orange until the deadline day starts (then red)
      A past deadline is no longer marked: the reminder keeps its content, without an expired indicator.
      7 days is the "soon" window the schedule already uses (services.event_schedule.deadline_state).

  Proposal not moving (PROPOSAL_NOT_MOVING, about a proposal)
      the proposal is still in the office it was reported in (same stay: tracked_at unchanged) and is not
      accepted, rejected or archived -> orange until it moves or is finished.

  Registration review (REGISTRATION_READY, about an account)
      the account is still Pending review -> orange until it is approved or rejected.

  Repeated failed sign-ins (SECURITY_FAILED_LOGINS)
      one alert is raised per clock hour (services.security), so an alert stands for its hour
      -> red until that hour ends.

Anything else (e.g. "Database restored") asks for no action and is never marked.

Three statuses are kept apart: read/unread (stored on the notification, changed only by the user), urgency
(worked out here) and action/resolution (also worked out here: open, resolved, no longer applicable, or no
action required). Reading a notification never removes its urgency or resolves its action; only the record's
state or the passing of the urgent period does. Nothing here changes a notification. Deleting the record does not
undo a resolved action: the notification stays "Completed".

evaluate() returns {"level", "label", "until"} or None; "until" (UTC, or None) is when the mark changes on
time alone, so the page knows when to ask again.
"""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from config import STATUS_PENDING
from database.connection import db
from database.models import Notification, ProcurementProposal, ProgramEvent, User
from services import event_schedule

MANILA = ZoneInfo("Asia/Manila")
SOON_DAYS = 7
FINISHED_PROPOSAL_STATUSES = ("ACCEPTED", "REJECTED")
LEVELS = {"urgent": "red", "soon": "orange"}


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
    if event.is_deleted:
        return _state(GONE, note="The event was deleted.")
    deadline = event_schedule.submission_deadline(event.start_date, event.proposal_lead_days)
    if deadline is None:
        return _state(OPEN, note="Submit the proposal.")
    today = now.astimezone(MANILA).date()
    days = (deadline - today).days
    note = f"Submit the proposal by {deadline:%B} {deadline.day}, {deadline.year}."
    if days == 0:
        return _state(OPEN, _mark("urgent", "Due today", _manila_midnight(today + timedelta(days=1))), note)
    if 0 < days <= SOON_DAYS:
        return _state(OPEN, _mark("soon", "Due tomorrow" if days == 1 else f"Due in {days} days", _manila_midnight(deadline)), note)
    if days < 0:
        # Past the deadline: the urgency period is over, the action is still open.
        return _state(OPEN, None, f"The deadline was {deadline:%B} {deadline.day}, {deadline.year}; the proposal is still not submitted.")
    return _state(OPEN, None, note)  # not near yet; marked once the deadline is 7 days away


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
    # As above: what was done stays done, whatever is deleted later.
    if proposal is None or proposal.proposal_status in FINISHED_PROPOSAL_STATUSES or not _same_stay(item, proposal):
        return _state(RESOLVED)
    if proposal.is_deleted:
        return _state(GONE, note="The proposal was deleted.")
    return _state(OPEN, _mark("soon", "Follow up"), "Follow up with the office and update the proposal once it moves.")


def _registration(item, now):
    user = db.session.get(User, item.reference_id) if item.reference_id else None
    if user is None or user.account_status != STATUS_PENDING:
        return _state(RESOLVED)
    return _state(OPEN, _mark("soon", "Review pending"), "Approve or reject the registration.")


def _failed_logins(item, now):
    # The system keeps no "handled" record for a security alert, so there is no resolution to track;
    # the alert is urgent for the hour it stands for.
    raised = _utc(item.created_at)
    hour_ends = raised.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    urgency = _mark("urgent", "Act now", hour_ends) if now < hour_ends else None
    return _state(NONE, urgency, "Check Security Monitoring for the sign-in attempts.")


RULES = {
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
