"""Proposal Management rules: one proposal per uploaded document of a submitted event, offices and the tracking history.

Every office change is one transaction that writes exactly one tracking entry and moves the proposal's
office and tracking date together, so the list, the details page and the history can never disagree.
"""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from database.connection import db
from database.models import (
    ProcurementOffice,
    ProcurementProposal,
    ProcurementProposalTracking,
)

MANILA_TZ = ZoneInfo("Asia/Manila")
MAX_OFFICE_LENGTH = 150
OFFICE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,&'()/-]{1,149}$")
SYSTEM_ACTOR = "System"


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


def office_choices():
    """Offices that can be chosen now (active ones), in configured order."""
    return (
        ProcurementOffice.query.filter_by(is_active=True)
        .order_by(ProcurementOffice.sort_order, ProcurementOffice.office_name)
        .all()
    )


def all_offices():
    return ProcurementOffice.query.order_by(
        ProcurementOffice.sort_order, ProcurementOffice.office_name
    ).all()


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
        .order_by(ProcurementProposal.po_code).all()
    )


class OfficeUpdateError(Exception):
    """Raised with a message that is safe to show the user; nothing has been written."""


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
