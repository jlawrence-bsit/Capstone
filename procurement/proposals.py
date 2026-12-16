"""Proposal Management: one proposal per uploaded document of a submitted event, with office tracking."""

from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_

from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import (
    ProgramEvent,
    ProcurementEventDocument,
    ProcurementOffice,
    ProcurementProposal,
    ProcurementProposalTracking,
    SharedDocument,
)
from services import audit
from services import proposals as proposal_rules

from . import procurement_bp

PER_PAGE_CHOICES = (10, 25, 50)
SORTS = {
    "latest": "Newest update",
    "oldest": "Oldest update",
    "po": "PROP ID",
    "name": "Name A–Z",
}


def _filters():
    per_page = request.args.get("per_page", 10, type=int)
    office = request.args.get("office", type=int)
    sort = request.args.get("sort", "latest")
    year = request.args.get("year", "").strip()
    return {
        "q": request.args.get("q", "").strip()[:100],
        "year": year if year.isdigit() and len(year) == 4 else "",
        "office": office if office and office > 0 else None,
        "sort": sort if sort in SORTS else "latest",
        "per_page": per_page if per_page in PER_PAGE_CHOICES else 10,
    }


def _query(filters):
    P, E, D = ProcurementProposal, ProgramEvent, SharedDocument
    # Named after its document; a proposal without one, after its event.
    name = func.coalesce(D.file_name, E.event_title)
    query = (
        db.session.query(P, E, ProcurementOffice, name)
        .join(E, E.event_id == P.event_id)
        .join(ProcurementOffice, ProcurementOffice.office_id == P.office_id)
        .outerjoin(ProcurementEventDocument, ProcurementEventDocument.event_document_id == P.event_document_id)
        .outerjoin(D, D.document_id == ProcurementEventDocument.document_id)
        .filter(P.is_deleted.is_(False))  # kept even when the event was deleted
    )
    if filters["q"]:
        # PROP ID looks like 2026-0007 and Event ID like EVT-2026-0007; "0007" or "2026" also match. The proposal name and the event title
        # are searched too.
        like = f"%{filters['q']}%"
        query = query.filter(or_(
            P.po_code.ilike(like), E.event_code.ilike(like), D.file_name.ilike(like), E.event_title.ilike(like)
        ))
    if filters["office"]:
        query = query.filter(P.office_id == filters["office"])
    if filters["year"]:
        query = query.filter(P.po_code.like(f"{filters['year']}-%"))
    order = {
        "latest": (P.tracked_at.desc(), P.proposal_id.desc()),
        "oldest": (P.tracked_at.asc(), P.proposal_id.asc()),
        "po": (P.po_code.desc(),),
        "name": (name.asc(), P.po_code.asc()),
    }[filters["sort"]]
    return query.order_by(*order)


def _years():
    rows = db.session.query(func.substr(ProcurementProposal.po_code, 1, 4)).filter(
        ProcurementProposal.event_id.isnot(None), ProcurementProposal.is_deleted.is_(False)).distinct().order_by(func.substr(ProcurementProposal.po_code, 1, 4).desc()).all()
    return [r[0] for r in rows]


@procurement_bp.route("/proposals")
@procurement_officer_required
def proposal_management():
    filters = _filters()
    pagination = _query(filters).paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False
    )
    return render_template(
        "procurement_officer/proposal_management.html",
        nav="proposal_management",
        rows=[{"proposal": p, "event": e, "office": o, "name": n} for p, e, o, n in pagination.items],
        pagination=pagination,
        filters=filters,
        has_filters=bool(filters["q"] or filters["office"] or filters["year"] or filters["sort"] != "latest"),
        years=_years(),
        per_page_choices=PER_PAGE_CHOICES,
        sorts=SORTS,
        offices=proposal_rules.all_offices(),
        stamp=proposal_rules.format_short,
    )


def _get_proposal(proposal_id):
    proposal = db.session.get(ProcurementProposal, proposal_id)
    if proposal is None or proposal.event_id is None or proposal.is_deleted:
        abort(404)
    event = db.session.get(ProgramEvent, proposal.event_id)
    if event is None:
        abort(404)
    return proposal, event


@procurement_bp.route("/proposals/<int:proposal_id>")
@procurement_officer_required
def proposal_details(proposal_id):
    proposal, event = _get_proposal(proposal_id)
    link = db.session.get(ProcurementEventDocument, proposal.event_document_id) if proposal.event_document_id else None
    history = (
        ProcurementProposalTracking.query.filter_by(proposal_id=proposal.proposal_id)
        .order_by(ProcurementProposalTracking.tracking_id).all()
    )
    current_office = db.session.get(ProcurementOffice, proposal.office_id)
    return render_template(
        "procurement_officer/proposal_details.html",
        nav="proposal_management",
        proposal=proposal,
        event=event,
        link=link,
        document_name=link.document.file_name if link is not None and link.document is not None else None,
        current_office=current_office,
        choices=[o for o in proposal_rules.office_choices() if o.office_id != proposal.office_id],
        history=history,
        stamp=proposal_rules.format_stamp,
        latest_stamp=proposal_rules.format_stamp(history[-1].created_at if history else proposal.tracked_at),
    )


@procurement_bp.route("/proposals/<int:proposal_id>/office", methods=["POST"])
@procurement_officer_required
def update_proposal_office(proposal_id):
    _get_proposal(proposal_id)
    back = redirect(url_for("procurement.proposal_details", proposal_id=proposal_id))
    new_office_id = request.form.get("office_id", type=int)
    expected = request.form.get("current_office_id", type=int)
    try:
        proposal, entry = proposal_rules.assign_office(proposal_id, new_office_id, expected, current_user)
        if entry is None:
            db.session.rollback()
            flash("The proposal is already in that office. No update was made.", "info")
            return back
        audit.log_event(
            "PROCUREMENT_PROPOSAL_OFFICE_UPDATED", category="USER",
            remarks=f"PROP ID {proposal.po_code} office: {entry.previous_office_name} -> {entry.new_office_name}",
        )
        db.session.commit()
    except proposal_rules.OfficeUpdateError as error:
        db.session.rollback()
        flash(str(error), "error")
        return back
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to update office for proposal %s.", proposal_id)
        flash("Unable to update the office. Nothing was changed. Please try again.", "error")
        return back
    flash(f"Office updated to {entry.new_office_name}.", "success")
    return back
