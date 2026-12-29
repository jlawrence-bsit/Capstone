"""Archive Management: soft delete, restore and permanent delete of events, proposals, deliveries and notifications.
The Laboratory Custodian's deleted laboratories and maintenance are listed here too; services/shared/deleted_records.py keeps them.

Archiving only flags a row (is_deleted, deleted_at, deleted_by), so its id, codes and links are untouched and
restoring it brings back exactly the same record. Every function here changes the session only; the caller
writes the Activity Log entry and commits (so the action and its log entry succeed or fail together).
"""

from pathlib import Path

from flask import current_app
from sqlalchemy import case, exists, func, literal, union_all

from services.shared.filtering import listed
from services.shared.search import matches
from database.connection import db
from database.models import (
    DeletedRecord,
    DeliveryRecord,
    ProgramEvent,
    Notification,
    ProcurementEventDocument,
    ProcurementOffice,
    ProcurementProposal,
    ProcurementProposalTracking,
    SharedDocument,
    SupplyDistribution,
    utcnow,
)

EVENT, PROPOSAL, DELIVERY, NOTIFICATION = "EVENT", "PROPOSAL", "DELIVERY", "NOTIFICATION"
DISTRIBUTION = "DISTRIBUTION"
LABORATORY, MAINTENANCE, MAINTENANCE_RECORD = "LABORATORY", "MAINTENANCE", "MAINTENANCE_RECORD"
TYPE_LABELS = {EVENT: "Event", PROPOSAL: "Proposal", DELIVERY: "Delivery", DISTRIBUTION: "Supply Distribution", LABORATORY: "Laboratory", MAINTENANCE: "Maintenance",
               MAINTENANCE_RECORD: "Maintenance Record", NOTIFICATION: "Notification"}
TYPE_FILTERS = {"events": EVENT, "proposals": PROPOSAL, "deliveries": DELIVERY, "notifications": NOTIFICATION}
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
# Deleting, restoring or permanently deleting a record never changes the records related to it.
def archive_event(event, user):
    """Archive an event. Its submitted proposals stay in Proposal Management."""
    if event.is_deleted:
        raise ArchiveError("This event is already in the Archive.")
    _mark(event, user)


def archive_proposal(proposal, user):
    """Archive a proposal. Its event, its deliveries and its notifications keep showing it."""
    if proposal.is_deleted:
        raise ArchiveError("This proposal is already in the Archive.")
    _mark(proposal, user)


def archive_notification(item, user):
    if item.is_deleted:
        raise ArchiveError("This notification is already in the Archive.")
    _mark(item, user)


# ------------------------------------------------------------------ restore
def restore_event(event):
    if not event.is_deleted or event.purged_at:
        raise ArchiveError("This event is not in the Archive.")
    _unmark(event)


def restore_proposal(proposal):
    if not proposal.is_deleted or proposal.purged_at:
        raise ArchiveError("This proposal is not in the Archive.")
    _unmark(proposal)
    proposal.deleted_with_event = False


def restore_notification(item):
    if not item.is_deleted:
        raise ArchiveError("This notification is not in the Archive.")
    _unmark(item)


# ------------------------------------------------------------------ permanent delete
# An event or proposal that other records still refer to cannot simply vanish: the proposal would lose its event,
# the notification its "Completed". Permanent delete therefore hides the row everywhere
# (purged_at) and remove_unreferenced() erases it as soon as nothing refers to it, usually at once.
def purge_event(event):
    """Permanently delete an archived event and the files no proposal uses. Returns (files) to remove after the
    commit, so a failed transaction never loses a file. Call remove_unreferenced() afterwards."""
    if not event.is_deleted or event.purged_at:
        raise ArchiveError("Only archived events can be permanently deleted.")
    event.purged_at = utcnow()
    used = db.session.query(ProcurementProposal.event_document_id).filter(
        ProcurementProposal.event_id == event.event_id, ProcurementProposal.event_document_id.isnot(None))
    return _delete_documents(ProcurementEventDocument.query.filter(
        ProcurementEventDocument.event_id == event.event_id,
        ProcurementEventDocument.event_document_id.notin_(used)).all())


def purge_proposal(proposal):
    """Permanently delete an archived proposal. Call remove_unreferenced() afterwards."""
    if not proposal.is_deleted or proposal.purged_at:
        raise ArchiveError("Only archived proposals can be permanently deleted.")
    proposal.purged_at = utcnow()


def _delete_documents(links):
    paths, documents = [], []
    for link in links:
        if link.document is not None:
            paths.append(Path(current_app.root_path) / link.document.file_path)
            documents.append(link.document)
        db.session.delete(link)
    db.session.flush()
    for document in documents:
        db.session.delete(document)
    db.session.flush()
    return paths


def remove_unreferenced():
    """Erase permanently deleted events and proposals that no other record refers to any more.

    Returns the files to remove after the commit. Call it after anything that may drop the last reference.
    """
    db.session.flush()
    E, P = ProgramEvent, ProcurementProposal

    def notified(kind, record_id):
        return exists().where(Notification.reference_type == kind, Notification.reference_id == record_id,
                              Notification.channel == "IN_SYSTEM")

    # A proposal is still listed on its event until the event is permanently deleted too.
    proposals = (
        P.query.join(E, E.event_id == P.event_id)
        .filter(P.purged_at.isnot(None), E.purged_at.isnot(None),
                ~notified(PROPOSAL, P.proposal_id)).all()
    )
    for proposal in proposals:
        ProcurementProposalTracking.query.filter_by(proposal_id=proposal.proposal_id).delete(synchronize_session=False)
        db.session.delete(proposal)  # versions and AIP allocations go with it (ON DELETE CASCADE)
    db.session.flush()

    events = E.query.filter(
        E.purged_at.isnot(None), ~exists().where(P.event_id == E.event_id), ~notified(EVENT, E.event_id)).all()
    paths = []
    for event in events:
        paths += _delete_documents(ProcurementEventDocument.query.filter_by(event_id=event.event_id).all())
        db.session.delete(event)  # reminder schedules go with it (ON DELETE CASCADE)
    db.session.flush()
    return paths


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
def type_options(user, filters, kinds, labels):
    """The choices of the Type filter, with the records each one has under the other filters. kinds: {value in the
    address: record type}; labels: {value in the address: text}."""
    rows = unified_query(user, {**filters, "type": None}, kinds.values()).order_by(None).subquery()
    counted = dict(db.session.query(rows.c.record_type, func.count()).group_by(rows.c.record_type).all())
    return listed("All Types", labels, {key: counted.get(kind, 0) for key, kind in kinds.items()})


def unified_query(user, filters, kinds):
    """All archived records in one list: (record_type, record_id, title, code, details, created_at, deleted_at, deleted_by,
    trigger); trigger is what kind of notification it is (empty for the others).

    Notifications are the user's own; events and proposals are shared by every Procurement Officer, deliveries and supply distributions by
    every Supply and Property Officer, laboratories and maintenance by every Laboratory Custodian. kinds: the record types this Archive holds.
    """
    E, P, N, R = ProgramEvent, ProcurementProposal, Notification, DeliveryRecord
    D, O = SharedDocument, ProcurementOffice

    events = (
        db.session.query(
            literal(EVENT).label("record_type"), E.event_id.label("record_id"), E.event_title.label("title"),
            E.event_code.label("code"),
            (case((E.submission_status == "SUBMITTED", "Submitted"), else_="Pending") + literal(" · ")
             + func.to_char(E.start_date, "Mon DD, YYYY") + literal(" – ") + func.to_char(E.end_date, "Mon DD, YYYY")
             ).label("details"),
            E.created_at.label("created_at"), E.deleted_at.label("deleted_at"), E.deleted_by_name.label("deleted_by"),
            literal("").label("trigger"),
        ).filter(E.is_deleted.is_(True), E.purged_at.is_(None))
    )
    proposals = (
        db.session.query(
            literal(PROPOSAL).label("record_type"), P.proposal_id.label("record_id"),
            func.coalesce(D.file_name, literal("Proposal ") + P.proposal_code).label("title"), P.proposal_code.label("code"),
            (literal("Event ") + E.event_code + literal(" · ") + E.event_title + literal(" · Office: ") + O.office_name
             ).label("details"),
            P.created_at.label("created_at"), P.deleted_at.label("deleted_at"), P.deleted_by_name.label("deleted_by"),
            literal("").label("trigger"),
        )
        .join(E, E.event_id == P.event_id)
        .join(O, O.office_id == P.office_id)
        .outerjoin(ProcurementEventDocument, ProcurementEventDocument.event_document_id == P.event_document_id)
        .outerjoin(D, D.document_id == ProcurementEventDocument.document_id)
        .filter(P.is_deleted.is_(True), P.purged_at.is_(None), P.event_id.isnot(None))
    )
    deliveries = (
        db.session.query(
            literal(DELIVERY).label("record_type"), R.record_id.label("record_id"), R.delivery_code.label("title"),
            R.delivery_code.label("code"), R.category.label("details"),
            R.created_at.label("created_at"), R.deleted_at.label("deleted_at"), R.deleted_by_name.label("deleted_by"),
            literal("").label("trigger"),
        ).filter(R.is_deleted.is_(True))
    )
    G = SupplyDistribution
    whom = case((G.served == "STUDENTS", "Students"), else_="Employees")
    distributions = (
        db.session.query(
            literal(DISTRIBUTION).label("record_type"), G.distribution_id.label("record_id"),
            (literal("Distribution of ") + func.to_char(G.distributed_on, "Mon FMDD, YYYY")).label("title"),
            case((G.group_name != "", whom + literal(" · ") + G.group_name), else_=whom).label("code"),
            (G.school_year + literal(" ") + G.remarks).label("details"),
            G.created_at.label("created_at"), G.deleted_at.label("deleted_at"), G.deleted_by_name.label("deleted_by"),
            literal("").label("trigger"),
        ).filter(G.is_deleted.is_(True))
    )
    notifications = (
        db.session.query(
            literal(NOTIFICATION).label("record_type"), N.notification_id.label("record_id"), N.title.label("title"),
            literal("").label("code"), N.message.label("details"),
            N.created_at.label("created_at"), N.deleted_at.label("deleted_at"), N.deleted_by_name.label("deleted_by"),
            func.coalesce(N.event_trigger, literal("")).label("trigger"),
        ).filter(N.is_deleted.is_(True), N.recipient_user_id == user.id, N.channel == "IN_SYSTEM")
    )

    X = DeletedRecord

    def kept(kind):
        return db.session.query(
            literal(kind).label("record_type"), X.deleted_id.label("record_id"), X.title.label("title"),
            X.summary.label("code"), X.details.label("details"),
            X.created_at.label("created_at"), X.deleted_at.label("deleted_at"), X.deleted_by_name.label("deleted_by"),
            literal("").label("trigger"),
        ).filter(X.kind == kind)

    kind = filters.get("type")
    selected = {EVENT: events, PROPOSAL: proposals, DELIVERY: deliveries, DISTRIBUTION: distributions,
                NOTIFICATION: notifications,
                **{k: kept(k) for k in (LABORATORY, MAINTENANCE, MAINTENANCE_RECORD)}}
    allowed = [k for k in selected if k in set(kinds)]
    queries = [selected[kind]] if kind in allowed else [selected[k] for k in allowed]
    sub = (queries[0].subquery() if len(queries) == 1
           else union_all(*[q.statement for q in queries]).subquery())
    query = db.session.query(sub)

    if filters.get("q"):
        query = query.filter(matches(filters["q"], sub.c.title, sub.c.details, sub.c.code, sub.c.deleted_by))
    if filters.get("deleted_until"):
        query = query.filter(sub.c.deleted_at <= filters["deleted_until"])
    day = func.date(func.timezone(MANILA, sub.c.deleted_at))
    if filters.get("date_from"):
        query = query.filter(day >= filters["date_from"])
    if filters.get("date_to"):
        query = query.filter(day <= filters["date_to"])
    if filters.get("sort") == "oldest":
        return query.order_by(sub.c.deleted_at.asc(), sub.c.record_type, sub.c.record_id)
    return query.order_by(sub.c.deleted_at.desc(), sub.c.record_type, sub.c.record_id.desc())
