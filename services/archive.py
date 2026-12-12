"""Archive Management: soft delete, restore and permanent delete of events, proposals and notifications.

Archiving only flags a row (is_deleted, deleted_at, deleted_by), so its id, codes and links are untouched and
restoring it brings back exactly the same record. Every function here changes the session only; the caller
writes the Activity Log entry and commits (so the action and its log entry succeed or fail together).
"""

from pathlib import Path

from flask import current_app
from sqlalchemy import case, func, literal, or_, union_all

from database.connection import db
from database.models import (
    ProgramEvent,
    Notification,
    ProcurementEventDocument,
    ProcurementOffice,
    ProcurementProposal,
    ProcurementProposalTracking,
    SharedDocument,
    utcnow,
)

EVENT, PROPOSAL, NOTIFICATION = "EVENT", "PROPOSAL", "NOTIFICATION"
TYPE_LABELS = {EVENT: "Event", PROPOSAL: "Proposal", NOTIFICATION: "Notification"}
TYPE_FILTERS = {"events": EVENT, "proposals": PROPOSAL, "notifications": NOTIFICATION}
MANILA = "Asia/Manila"


class ArchiveError(Exception):
    """A message safe to show the user; nothing has been changed."""


def actor_name(user):
    return ((getattr(user, "full_name", None) or "").strip() or "Unknown user")[:255]


def _mark(row, user):
    row.is_deleted = True
    row.deleted_at = utcnow()
    row.deleted_by = getattr(user, "id", None)
    row.deleted_by_name = actor_name(user)


def _unmark(row):
    row.is_deleted = False
    row.deleted_at = None
    row.deleted_by = None
    row.deleted_by_name = None


# ------------------------------------------------------------------ archive
def archive_event(event, user):
    """Archive an event together with its active proposals (marked so a restore brings them back too)."""
    if event.is_deleted:
        raise ArchiveError("This event is already in the Archive.")
    _mark(event, user)
    moved = ProcurementProposal.query.filter_by(event_id=event.event_id, is_deleted=False).all()
    for proposal in moved:
        _mark(proposal, user)
        proposal.deleted_with_event = True
    return moved


def archive_proposal(proposal, user):
    if proposal.is_deleted:
        raise ArchiveError("This proposal is already in the Archive.")
    _mark(proposal, user)
    proposal.deleted_with_event = False


def archive_notification(item, user):
    if item.is_deleted:
        raise ArchiveError("This notification is already in the Archive.")
    _mark(item, user)


# ------------------------------------------------------------------ restore
def restore_event(event):
    if not event.is_deleted:
        raise ArchiveError("This event is not in the Archive.")
    _unmark(event)
    back = ProcurementProposal.query.filter_by(
        event_id=event.event_id, is_deleted=True, deleted_with_event=True
    ).all()
    for proposal in back:
        _unmark(proposal)
        proposal.deleted_with_event = False
    return back


def restore_proposal(proposal):
    if not proposal.is_deleted:
        raise ArchiveError("This proposal is not in the Archive.")
    event = db.session.get(ProgramEvent, proposal.event_id) if proposal.event_id else None
    if event is not None and event.is_deleted:
        raise ArchiveError(
            f"Event {event.event_code} is in the Archive. Restore the event first and its proposals come back with it."
        )
    _unmark(proposal)
    proposal.deleted_with_event = False


def restore_notification(item):
    if not item.is_deleted:
        raise ArchiveError("This notification is not in the Archive.")
    _unmark(item)


# ------------------------------------------------------------------ permanent delete
def purge_event(event):
    """Remove an archived event, its proposals (with their history) and its uploaded documents.

    Returns (proposal_codes, file_paths). The files are removed by `remove_files` after the commit, so a failed
    transaction never loses a file.
    """
    if not event.is_deleted:
        raise ArchiveError("Only archived events can be permanently deleted.")
    proposals = ProcurementProposal.query.filter_by(event_id=event.event_id).all()
    codes = []
    for proposal in proposals:
        if not proposal.is_deleted:  # cannot happen through the app; the trigger would refuse the history anyway
            raise ArchiveError("An active proposal still belongs to this event.")
        codes.append(proposal.po_code)
        _purge_proposal_rows(proposal)
    db.session.flush()

    links = ProcurementEventDocument.query.filter_by(event_id=event.event_id).all()
    paths = []
    documents = []
    for link in links:
        if link.document is not None:
            paths.append(Path(current_app.root_path) / link.document.file_path)
            documents.append(link.document)
        db.session.delete(link)
    db.session.flush()
    for document in documents:
        db.session.delete(document)
    db.session.delete(event)  # reminder schedules go with it (ON DELETE CASCADE)
    return codes, paths


def _purge_proposal_rows(proposal):
    ProcurementProposalTracking.query.filter_by(proposal_id=proposal.proposal_id).delete(synchronize_session=False)
    db.session.flush()
    db.session.delete(proposal)  # versions and AIP allocations go with it (ON DELETE CASCADE)


def purge_proposal(proposal):
    if not proposal.is_deleted:
        raise ArchiveError("Only archived proposals can be permanently deleted.")
    _purge_proposal_rows(proposal)


def purge_notification(item):
    if not item.is_deleted:
        raise ArchiveError("Only archived notifications can be permanently deleted.")
    db.session.delete(item)


def remove_files(paths):
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning("Could not remove file %s after permanent delete.", path)


# ------------------------------------------------------------------ the unified list
def unified_query(user, filters):
    """All archived records in one list: (record_type, record_id, title, code, details, created_at, deleted_at, deleted_by).

    Notifications are the user's own; events and proposals are shared by every Procurement Officer.
    """
    E, P, N = ProgramEvent, ProcurementProposal, Notification
    D, O = SharedDocument, ProcurementOffice

    events = (
        db.session.query(
            literal(EVENT).label("record_type"), E.event_id.label("record_id"), E.event_title.label("title"),
            E.event_code.label("code"),
            (case((E.submission_status == "SUBMITTED", "Submitted"), else_="Pending") + literal(" · ")
             + func.to_char(E.start_date, "Mon DD, YYYY") + literal(" – ") + func.to_char(E.end_date, "Mon DD, YYYY")
             ).label("details"),
            E.created_at.label("created_at"), E.deleted_at.label("deleted_at"), E.deleted_by_name.label("deleted_by"),
        ).filter(E.is_deleted.is_(True))
    )
    proposals = (
        db.session.query(
            literal(PROPOSAL).label("record_type"), P.proposal_id.label("record_id"),
            func.coalesce(D.file_name, literal("Proposal ") + P.po_code).label("title"), P.po_code.label("code"),
            (literal("Event ") + E.event_code + literal(" · ") + E.event_title + literal(" · Office: ") + O.office_name
             ).label("details"),
            P.created_at.label("created_at"), P.deleted_at.label("deleted_at"), P.deleted_by_name.label("deleted_by"),
        )
        .join(E, E.event_id == P.event_id)
        .join(O, O.office_id == P.office_id)
        .outerjoin(ProcurementEventDocument, ProcurementEventDocument.event_document_id == P.event_document_id)
        .outerjoin(D, D.document_id == ProcurementEventDocument.document_id)
        .filter(P.is_deleted.is_(True), P.event_id.isnot(None))
    )
    notifications = (
        db.session.query(
            literal(NOTIFICATION).label("record_type"), N.notification_id.label("record_id"), N.title.label("title"),
            literal("").label("code"), N.message.label("details"),
            N.created_at.label("created_at"), N.deleted_at.label("deleted_at"), N.deleted_by_name.label("deleted_by"),
        ).filter(N.is_deleted.is_(True), N.recipient_user_id == user.id, N.channel == "IN_SYSTEM")
    )

    kind = filters.get("type")
    selected = {EVENT: events, PROPOSAL: proposals, NOTIFICATION: notifications}
    queries = [selected[kind]] if kind in selected else [events, proposals, notifications]
    sub = (queries[0].subquery() if len(queries) == 1
           else union_all(*[q.statement for q in queries]).subquery())
    query = db.session.query(sub)

    if filters.get("q"):
        like = f"%{filters['q']}%"
        query = query.filter(or_(sub.c.title.ilike(like), sub.c.details.ilike(like), sub.c.code.ilike(like),
                                 sub.c.deleted_by.ilike(like)))
    day = func.date(func.timezone(MANILA, sub.c.deleted_at))
    if filters.get("date_from"):
        query = query.filter(day >= filters["date_from"])
    if filters.get("date_to"):
        query = query.filter(day <= filters["date_to"])
    if filters.get("sort") == "oldest":
        return query.order_by(sub.c.deleted_at.asc(), sub.c.record_type, sub.c.record_id)
    return query.order_by(sub.c.deleted_at.desc(), sub.c.record_type, sub.c.record_id.desc())
