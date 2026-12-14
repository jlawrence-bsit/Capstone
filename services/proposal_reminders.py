"""In-system notification for a proposal that has not moved to another office.

A proposal is "not moving" when STALL_WORKING_DAYS working days (Monday to Friday, Asia/Manila) have been
reached since its last office update (proposals.tracked_at, which is set on creation and on every office
change). Example: last moved on a Monday, the notification is raised on Wednesday; last moved on a Friday,
it is raised on Tuesday. The system has no holiday calendar, so holidays count as working days.

Each Procurement Officer gets one notification per proposal per stay in an office (unique deduplication key),
so it is safe to run this often. Once the proposal is moved, the count starts again from that update.
Accepted, rejected and archived proposals are never reported.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from database.connection import db
from database.models import ProcurementProposal, ProgramEvent
from services import notification_service

MANILA = ZoneInfo("Asia/Manila")
STALL_WORKING_DAYS = 2
FINISHED_STATUSES = ("ACCEPTED", "REJECTED")
TRIGGER = "PROPOSAL_NOT_MOVING"
REFERENCE_TYPE = "PROPOSAL"


def working_days_since(start, today):
    """Monday-to-Friday dates after `start`, up to and including `today`."""
    days = (today - start).days
    return sum(1 for n in range(1, days + 1) if (start + timedelta(days=n)).weekday() < 5)


def stalled_proposals(now=None):
    """(proposal, event, working days waiting) for every proposal that has not moved for long enough."""
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(MANILA).date()
    P, E = ProcurementProposal, ProgramEvent

    rows = (
        db.session.query(P, E)
        .join(E, E.event_id == P.event_id)
        .filter(P.is_deleted.is_(False), E.is_deleted.is_(False), P.proposal_status.notin_(FINISHED_STATUSES))
        .all()
    )

    stalled = []
    for proposal, event in rows:
        tracked = proposal.tracked_at
        if tracked.tzinfo is None:
            tracked = tracked.replace(tzinfo=timezone.utc)
        waiting = working_days_since(tracked.astimezone(MANILA).date(), today)
        if waiting >= STALL_WORKING_DAYS:
            stalled.append((proposal, event, waiting))
    return stalled


def create_stalled_notifications(now=None):
    """Notify every approved Procurement Officer about each proposal that is not moving. Returns the number
    of notifications created."""
    created = 0

    for proposal, event, waiting in stalled_proposals(now):
        office = proposal.office.office_name if proposal.office else "its current office"
        since = proposal.tracked_at.astimezone(MANILA)
        link = proposal.event_document_id
        document = _document_name(link) if link else ""
        name = f" ({document})" if document else ""

        items = notification_service.notify_procurement_officers(
            TRIGGER,
            f"Proposal not moving: PO {proposal.po_code}",
            f"PO {proposal.po_code}{name} for {event.event_title} has stayed at {office} for "
            f"{waiting} working days, since {since.strftime('%A, %B')} {since.day}, {since.year}. "
            "Follow up with the office, and update the office in Proposal Management once it moves.",
            reference_type=REFERENCE_TYPE,
            reference_id=proposal.proposal_id,
            dedup_key=f"STALLED:{proposal.proposal_id}:{int(since.timestamp())}",
        )
        created += len(items)

    if created:
        db.session.commit()

    return created


def _document_name(event_document_id):
    from database.models import ProcurementEventDocument

    link = db.session.get(ProcurementEventDocument, event_document_id)
    return link.document.file_name if link is not None and link.document is not None else ""
