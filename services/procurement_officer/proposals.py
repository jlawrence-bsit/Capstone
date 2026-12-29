"""Proposal Management rules: one proposal per uploaded document of a submitted event, offices and the tracking history.

Every office change is one transaction that writes exactly one tracking entry and moves the proposal's
office and tracking date together, so the list, the details page and the history can never disagree.

Once a proposal has been at every active office, the Procurement Officer confirms that its process is complete
(complete_proposal). A completed proposal can no longer be moved, and needs no follow-up, until the completion is
undone (reopen_proposal).

Routing follows the office sequence (route_plan): the active offices in the order set in System Configuration, the
starting office first. The last office of that order is the final one. A proposal goes forward only to the next office
of the sequence, or back to an office it has already been at (its tracking history); at the final office it goes no
further.
"""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func

from database.connection import db
from database.models import (
    ProcurementOffice,
    ProcurementProposal,
    ProcurementProposalTracking,
    utcnow,
)

MANILA_TZ = ZoneInfo("Asia/Manila")
MAX_OFFICE_LENGTH = 150
OFFICE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,&'()/-]{1,149}$")
SYSTEM_ACTOR = "System"
# Stored as ACCEPTED, a value the database already allows and that reminders and alerts already treat as finished;
# shown to people as Completed.
COMPLETED_STATUS = "ACCEPTED"
OPEN_STATUS = "SUBMITTED"  # every proposal starts so (create_proposals_for_event); an undone completion returns to it


def normalize_office_name(value):
    """Collapse runs of whitespace and trim; the unique index compares names this way (case-insensitively)."""
    return " ".join((value or "").split())


def office_name_error(name):
    if not name:
        return "Enter an office name."
    if len(name) > MAX_OFFICE_LENGTH:
        return f"Office names can be up to {MAX_OFFICE_LENGTH} characters."
    if not OFFICE_NAME_PATTERN.match(name):
        return "Use letters, numbers, spaces and . , & ' ( ) / - only, starting with a letter or number."
    return None


def find_office_by_name(name, exclude_id=None):
    key = normalize_office_name(name).lower()
    query = ProcurementOffice.query
    if exclude_id is not None:
        query = query.filter(ProcurementOffice.office_id != exclude_id)
    for office in query.all():
        if normalize_office_name(office.office_name).lower() == key:
            return office
    return None


def default_office():
    return ProcurementOffice.query.filter_by(is_default=True).first()


def _office_order():
    """The starting office always comes first; the others follow in the order set in System Configuration."""
    return ProcurementOffice.is_default.desc(), ProcurementOffice.sort_order, ProcurementOffice.office_name


def office_choices():
    """Offices that can be chosen now (active ones), in configured order: the routing sequence."""
    return (
        ProcurementOffice.query.filter_by(is_active=True)
        .order_by(*_office_order())
        .all()
    )


def all_offices():
    return ProcurementOffice.query.order_by(*_office_order()).all()


def office_usage():
    """{office_id: {"current": proposals there now, "received": proposals that ever went there, "last": latest arrival}}."""
    T = ProcurementProposalTracking
    usage = {}
    for office_id, received, last in (
        db.session.query(T.new_office_id, func.count(func.distinct(T.proposal_id)), func.max(T.created_at))
        .join(ProcurementProposal, ProcurementProposal.proposal_id == T.proposal_id)
        .filter(ProcurementProposal.event_id.isnot(None))
        .group_by(T.new_office_id)
    ):
        usage[office_id] = {"current": 0, "received": received, "last": last}
    for office_id, current in (
        db.session.query(ProcurementProposal.office_id, func.count(ProcurementProposal.proposal_id))
        .filter(ProcurementProposal.event_id.isnot(None), ProcurementProposal.is_deleted.is_(False))
        .group_by(ProcurementProposal.office_id)
    ):
        usage.setdefault(office_id, {"received": current, "last": None})["current"] = current
    return usage


def move_office(office, place):
    """Put an office at a place (1 is the top) in the list of offices. Returns its old place, or None when it is
    already there. The starting office keeps the first place, so nothing goes above it. The caller commits."""
    if office.is_default:
        return None
    order = all_offices()
    place = max(place, 2 if order[0].is_default else 1)
    old = next(i for i, row in enumerate(order) if row.office_id == office.office_id)
    new = min(max(place - 1, 0), len(order) - 1)
    if new == old:
        return None
    order.insert(new, order.pop(old))
    for number, row in enumerate(order, start=1):
        row.sort_order = number
    return old + 1


def set_default_office(office):
    """New proposals start in this office from now on. Returns the one before it. The caller commits."""
    previous = default_office()
    if previous is not None:
        previous.is_default = False
        db.session.flush()  # only one office may be the default at any moment
    office.is_default = True
    return previous


def valid_event_documents(event):
    """Uploaded documents that still point at a stored file; only these become proposals."""
    return [
        d for d in event.event_documents
        if d.document is not None and (d.document.file_name or "").strip() and (d.document.file_path or "").strip()
    ]


def create_proposals_for_event(event, user):
    """One proposal per valid uploaded document, each starting in the default office.

    Safe to call again for the same event: a document that already has a proposal is skipped, so repeated or
    concurrent submissions cannot create duplicates (the unique index on event_document_id is the backstop).
    Returns the proposals created by this call. The caller commits.
    """
    office = default_office()
    if office is None:
        raise RuntimeError("No default office is configured.")
    existing = {
        row[0] for row in db.session.query(ProcurementProposal.event_document_id)
        .filter(ProcurementProposal.event_id == event.event_id,
                ProcurementProposal.event_document_id.isnot(None)).all()
    }
    created = []
    for document in valid_event_documents(event):
        if document.event_document_id in existing:
            continue
        proposal = ProcurementProposal(
            # The verified Proposal No. of the document is the number of the proposal; without one the trigger numbers it.
            proposal_code=document.proposal_number or None,
            event_id=event.event_id,
            event_document_id=document.event_document_id,
            office_id=office.office_id,
            proposal_status="SUBMITTED",
            submitted_by=getattr(user, "id", None),
            submitted_at=event.submitted_at,
        )
        db.session.add(proposal)
        db.session.flush()
        entry = ProcurementProposalTracking(
            proposal_id=proposal.proposal_id,
            previous_office_id=None,
            previous_office_name=None,
            new_office_id=office.office_id,
            new_office_name=office.office_name,
            updated_by=None,
            updated_by_name=SYSTEM_ACTOR,
        )
        db.session.add(entry)
        db.session.flush()
        proposal.tracked_at = entry.created_at
        created.append(proposal)
    return created


def event_proposals(event_id):
    """The proposals of one event, each with its office; also those deleted since."""
    return (
        db.session.query(ProcurementProposal, ProcurementOffice)
        .join(ProcurementOffice, ProcurementOffice.office_id == ProcurementProposal.office_id)
        .filter(ProcurementProposal.event_id == event_id)
        .order_by(ProcurementProposal.proposal_code).all()
    )


class OfficeUpdateError(Exception):
    """Raised with a message that is safe to show the user; nothing has been written."""


def is_completed(proposal):
    return proposal.proposal_status == COMPLETED_STATUS


def offices_left(proposal):
    """Active offices the proposal has not been at yet, in the configured order."""
    visited = {t.new_office_id for t in proposal.tracking} | {proposal.office_id}
    return [o for o in office_choices() if o.office_id not in visited]


def can_complete(proposal):
    """Its process can be confirmed as complete: it has been at every active office."""
    return not proposal.is_deleted and not is_completed(proposal) and not offices_left(proposal)


def complete_proposal(proposal_id, expected_office_id):
    """Confirm that the proposal has completed its process. Locked like assign_office; the caller commits."""
    proposal = (
        db.session.query(ProcurementProposal)
        .filter(ProcurementProposal.proposal_id == proposal_id)
        .with_for_update().first()
    )
    if proposal is None or proposal.event_id is None or proposal.is_deleted:
        raise OfficeUpdateError("This proposal no longer exists.")
    if is_completed(proposal):
        raise OfficeUpdateError("This proposal is already completed.")
    if expected_office_id is not None and expected_office_id != proposal.office_id:
        raise OfficeUpdateError(
            "This proposal was moved by someone else while you were viewing it. Review the latest office and try again."
        )
    left = offices_left(proposal)
    if left:
        raise OfficeUpdateError(
            "This proposal has not yet been at every office: " + ", ".join(o.office_name for o in left) + "."
        )
    proposal.proposal_status = COMPLETED_STATUS
    proposal.updated_at = utcnow()
    db.session.flush()
    return proposal


def reopen_proposal(proposal_id):
    """Undo the completion: the proposal is In Progress again and can be moved. The caller commits."""
    proposal = (
        db.session.query(ProcurementProposal)
        .filter(ProcurementProposal.proposal_id == proposal_id)
        .with_for_update().first()
    )
    if proposal is None or proposal.event_id is None or proposal.is_deleted:
        raise OfficeUpdateError("This proposal no longer exists.")
    if not is_completed(proposal):
        raise OfficeUpdateError("This proposal is not completed.")
    proposal.proposal_status = OPEN_STATUS
    proposal.updated_at = utcnow()
    db.session.flush()
    return proposal


def visited_office_ids(proposal):
    """Every office the proposal has been at, from its tracking history (and the one it is at now)."""
    visited = {proposal.office_id}
    for entry in proposal.tracking:
        visited.update(i for i in (entry.previous_office_id, entry.new_office_id) if i)
    return visited


STEP_LABELS = {"done": "Completed", "current": "Current office", "next": "Next", "upcoming": "Upcoming"}


def route_plan(proposal, sequence=None, current=None):
    """Where the proposal stands in the routing sequence and where it can go:
    {steps: [{office, state (done | current | next | upcoming), label, final, arrived}], current, next, back,
     previous, at_final, missed, off_sequence, completed, done_count}. previous: the office of `back` it came from
     (the one Return to Previous Office offers first), else the last of `back`.

    next: the office after the current one in the sequence, or, when the proposal skipped an earlier office (moved
    freely before routing followed the sequence), the first one it skipped; None at the final office (the last of the
    sequence). back: the active offices it
    has already been at, other than the current and the next one. sequence: the active offices in order (by default
    office_choices()); current: the office it is at (by default read from the database)."""
    sequence = office_choices() if sequence is None else sequence
    visited = visited_office_ids(proposal)
    current = current or next((o for o in sequence if o.office_id == proposal.office_id), None) \
        or db.session.get(ProcurementOffice, proposal.office_id)
    ids = [o.office_id for o in sequence]
    position = ids.index(proposal.office_id) if proposal.office_id in ids else None
    before = sequence if position is None else sequence[:position]
    missed = [o for o in before if o.office_id not in visited]
    at_final = position is not None and position == len(sequence) - 1  # the last office of the configured order
    done = getattr(proposal, "proposal_status", None) == COMPLETED_STATUS
    if at_final or done or getattr(proposal, "is_deleted", False):  # at the final office, complete, or archived
        following = None
    elif missed:
        following = missed[0]
    elif position is not None and position + 1 < len(sequence):
        following = sequence[position + 1]
    else:
        following = None
    back = [o for o in sequence if o.office_id in visited and o.office_id != proposal.office_id
            and (following is None or o.office_id != following.office_id)]
    came_from = proposal.tracking[-1].previous_office_id if proposal.tracking else None
    previous = next((o for o in back if o.office_id == came_from), back[-1] if back else None)
    arrived = {}
    for entry in proposal.tracking:
        if entry.new_office_id and entry.created_at:
            arrived[entry.new_office_id] = max(entry.created_at, arrived.get(entry.new_office_id, entry.created_at))
    steps = []
    for office in sequence:
        if office.office_id == proposal.office_id:
            state = "current"
        elif following is not None and office.office_id == following.office_id:
            state = "next"
        elif office.office_id in visited:
            state = "done"
        else:
            state = "upcoming"
        steps.append({"office": office, "state": state, "label": STEP_LABELS[state], "final": office is sequence[-1],
                      "arrived": arrived.get(office.office_id)})
    return {
        "steps": steps, "current": current, "next": following, "back": back, "previous": previous, "at_final": at_final,
        "missed": missed if at_final else [], "off_sequence": position is None, "completed": done,
        "done_count": sum(1 for o in sequence if o.office_id in visited),
    }


def route_error(plan, target):
    """Why the proposal cannot go to `target` (an office) from where route_plan says it stands, or None: it goes only
    to the next office of the sequence, or back to an office it has already been at."""
    if plan["next"] is not None and target.office_id == plan["next"].office_id:
        return None
    if target.office_id in {o.office_id for o in plan["back"]}:
        return None
    if plan["at_final"]:
        return (f"{plan['current'].office_name} is the final office, so the proposal cannot go forward. It can only be "
                "routed back to an office it has already been at.")
    return (f"{target.office_name} is not the next office in the routing sequence, and the proposal has not been "
            "there before. Proceed to the next office or route it back to a previous one.")


def assign_office(proposal_id, new_office_id, expected_office_id, user):
    """Move a proposal to another office. Returns (proposal, entry) or (proposal, None) if nothing changed.

    The proposal row is locked for the duration, so two people moving it at once are applied one after the
    other; `expected_office_id` is the office the person saw, and a stale form is refused rather than
    overwriting someone else's move. The caller commits (and rolls back on any error).
    """
    proposal = (
        db.session.query(ProcurementProposal)
        .filter(ProcurementProposal.proposal_id == proposal_id)
        .with_for_update().first()
    )
    if proposal is None or proposal.event_id is None or proposal.is_deleted:
        raise OfficeUpdateError("This proposal no longer exists.")
    if is_completed(proposal):
        raise OfficeUpdateError("This proposal is already completed, so its office can no longer be changed.")
    if expected_office_id is not None and expected_office_id != proposal.office_id:
        raise OfficeUpdateError(
            "This proposal was moved by someone else while you were viewing it. Review the latest office and try again."
        )
    target = db.session.get(ProcurementOffice, new_office_id) if new_office_id else None
    if target is None:
        raise OfficeUpdateError("Select an office.")
    if target.office_id == proposal.office_id:
        return proposal, None
    if not target.is_active:
        raise OfficeUpdateError("That office is no longer available. Select another office.")
    db.session.expire(proposal, ["tracking"])  # the latest history, read under the lock
    problem = route_error(route_plan(proposal), target)
    if problem:
        raise OfficeUpdateError(problem)

    previous = db.session.get(ProcurementOffice, proposal.office_id)
    entry = ProcurementProposalTracking(
        proposal_id=proposal.proposal_id,
        previous_office_id=previous.office_id,
        previous_office_name=previous.office_name,
        new_office_id=target.office_id,
        new_office_name=target.office_name,
        updated_by=getattr(user, "id", None),
        updated_by_name=(getattr(user, "full_name", None) or SYSTEM_ACTOR)[:255],
    )
    db.session.add(entry)
    db.session.flush()
    proposal.office_id = target.office_id
    proposal.tracked_at = entry.created_at
    db.session.flush()
    return proposal, entry


def format_stamp(value):
    """Date and time in Philippine time, e.g. 'December 09, 2026 10:05 PM'."""
    if value is None:
        return "—"
    if isinstance(value, datetime) and value.tzinfo is not None:
        value = value.astimezone(MANILA_TZ)
    return value.strftime("%B %d, %Y %I:%M %p")


def format_day(value):
    if value is None:
        return "—"
    if isinstance(value, datetime) and value.tzinfo is not None:
        value = value.astimezone(MANILA_TZ)
    return value.strftime("%b %d, %Y")


def format_short(value):
    """Compact date and time in Philippine time, e.g. 'Dec 09, 2026 10:05 PM'."""
    if value is None:
        return "—"
    if isinstance(value, datetime) and value.tzinfo is not None:
        value = value.astimezone(MANILA_TZ)
    return value.strftime("%b %d, %Y %I:%M %p")
