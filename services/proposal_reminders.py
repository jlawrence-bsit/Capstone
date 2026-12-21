"""In-system notification for a proposal that has not moved to another office.

A proposal is "not moving" when STALL_WORKING_DAYS working days (Monday to Friday, Asia/Manila) have been
reached since its last office update (proposals.tracked_at, which is set on creation and on every office
change). Example: last moved on a Monday, the notification is raised on Wednesday; last moved on a Friday,
it is raised on Tuesday. The system has no holiday calendar, so holidays count as working days.

Each Procurement Officer gets one notification per proposal per stay in an office (unique deduplication key),
so it is safe to run this often. Once the proposal is moved, the count starts again from that update.
Accepted, rejected and archived proposals are never reported.
"""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_

from database.connection import db
from database.models import Notification, ProcurementProposal, ProgramEvent
from services import notification_service

MANILA = ZoneInfo("Asia/Manila")
STALL_WORKING_DAYS = 2
FINISHED_STATUSES = ("ACCEPTED", "REJECTED")
TRIGGER = "PROPOSAL_NOT_MOVING"
REFERENCE_TYPE = "PROPOSAL"
FOLLOW_UP = "Please follow up with the office and update the proposal's current office once it has been forwarded."


def working_days_since(start, today):
    """Monday-to-Friday dates after `start`, up to and including `today`."""
    days = (today - start).days
    return sum(1 for n in range(1, days + 1) if (start + timedelta(days=n)).weekday() < 5)


def waiting_days(proposal, now=None):
    """Working days an open proposal has waited since its last office update, once it needs a follow-up; otherwise 0.
    The red marks in Proposal Management use this, so they follow the same rule as the notification."""
    if proposal.is_deleted or proposal.proposal_status in FINISHED_STATUSES:
        return 0
    tracked = proposal.tracked_at
    if tracked.tzinfo is None:
        tracked = tracked.replace(tzinfo=timezone.utc)
    today = (now or datetime.now(timezone.utc)).astimezone(MANILA).date()
    waiting = working_days_since(tracked.astimezone(MANILA).date(), today)
    return waiting if waiting >= STALL_WORKING_DAYS else 0


def needs_follow_up(now=None):
    """The same rule as waiting_days, as a query condition."""
    today = (now or datetime.now(timezone.utc)).astimezone(MANILA).date()
    last = today  # the latest day of an office update that has waited long enough
    while working_days_since(last, today) < STALL_WORKING_DAYS:
        last -= timedelta(days=1)
    P = ProcurementProposal
    return and_(P.is_deleted.is_(False), P.proposal_status.notin_(FINISHED_STATUSES),
                P.tracked_at < datetime.combine(last + timedelta(days=1), time.min, MANILA))


def follow_up_count(now=None):
    """How many proposals need a follow-up, in one query (the red count in the Procurement Officer sidebar)."""
    P, E = ProcurementProposal, ProgramEvent
    return db.session.query(P.proposal_id).join(E, E.event_id == P.event_id).filter(needs_follow_up(now)).count()


def stalled_proposals(now=None):
    """(proposal, event, working days waiting) for every proposal that has not moved for long enough."""
    now = now or datetime.now(timezone.utc)
    P, E = ProcurementProposal, ProgramEvent

    rows = (
        db.session.query(P, E)
        .join(E, E.event_id == P.event_id)
        .filter(P.is_deleted.is_(False), P.proposal_status.notin_(FINISHED_STATUSES))
        .all()
    )

    stalled = []
    for proposal, event in rows:
        waiting = waiting_days(proposal, now)
        if waiting:
            stalled.append((proposal, event, waiting))
    return stalled


def create_stalled_notifications(now=None):
    """Notify every approved Procurement Officer about each proposal that is not moving. Returns the number
    of notifications created. Notifications already sent for the same stay get the current number of days."""
    created = updated = 0

    for proposal, event, waiting in stalled_proposals(now):
        office = proposal.office.office_name if proposal.office else "its current office"
        since = proposal.tracked_at.astimezone(MANILA)
        link = proposal.event_document_id
        document = _document_name(link) if link else ""
        name = f" ({document})" if document else ""

        title = f"Proposal needs follow-up: PROP NO. {proposal.proposal_code}"
        message = (
            f"The proposal with PROP NO. {proposal.proposal_code}{name} for {event.event_title} has remained at {office} "
            f"since {since.strftime('%A, %B')} {since.day}, {since.year} ({waiting} working days). "
            f"{FOLLOW_UP}"
        )
        key = f"STALLED:{proposal.proposal_id}:{int(since.timestamp())}"

        N = Notification
        updated += N.query.filter(
            N.event_trigger == TRIGGER, N.reference_type == REFERENCE_TYPE, N.reference_id == proposal.proposal_id,
            N.deduplication_key.startswith(key, autoescape=True), N.message != message,
            N.is_deleted.is_(False),  # a deleted one keeps the words it had when it was deleted
        ).update({N.title: title, N.message: message}, synchronize_session=False)

        items = notification_service.notify_procurement_officers(
            TRIGGER,
            title,
            message,
            reference_type=REFERENCE_TYPE,
            reference_id=proposal.proposal_id,
            dedup_key=key,
        )
        created += len(items)

    if created or updated:
        db.session.commit()

    return created


def _document_name(event_document_id):
    from database.models import ProcurementEventDocument

    link = db.session.get(ProcurementEventDocument, event_document_id)
    return link.document.file_name if link is not None and link.document is not None else ""
