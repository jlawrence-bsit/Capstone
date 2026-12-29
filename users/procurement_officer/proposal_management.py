"""Proposal Management: one proposal per uploaded document of a submitted event, with office tracking."""

from datetime import datetime, time, timedelta

from flask import abort, current_app, flash, g, make_response, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_
from werkzeug.exceptions import NotFound

from auth.authentication import procurement_officer_required
from services.shared.filtering import count, listed
from services.shared.search import like_pattern, matches
from database.connection import db
from extensions import limiter
from database.models import (
    AdminActivityLog,
    ProgramEvent,
    ProcurementEventDocument,
    ProcurementOffice,
    ProcurementProposal,
    ProcurementProposalTracking,
    SharedDocument,
    User,
)
from services.shared import audit, listing, record_print
from services.procurement_officer import budget_tables, proposal_reminders
from services.procurement_officer import proposals as proposal_rules
from services.shared.date_filters import MANILA

from . import procurement_bp
from .event_schedule import _stored_file

# The Status filter: a value besides "All Proposals" (empty).
STATUS_FILTERS = {"in_progress": "In Progress", "follow_up": "Needs Follow-Up", "completed": "Completed"}


def proposal_follow_up_count():
    """Proposals that stayed in one office too long (services/procurement_officer/proposal_reminders.py): the red count beside "Proposal
    Management" in the sidebar and beside the panel title."""
    try:
        return proposal_reminders.follow_up_count()
    except Exception:  # noqa: BLE001 - a sidebar count must never stop a page from loading
        db.session.rollback()
        current_app.logger.exception("Proposals to follow up could not be counted")
        return 0


@procurement_bp.app_context_processor
def _sidebar_counts():
    # A function, not a number: the query runs only where the Procurement Officer sidebar asks for it.
    return {"proposal_follow_up_count": proposal_follow_up_count}


def _filters():
    office = request.args.get("office", type=int)
    start, end = listing.date_span(request.args)
    return {
        "q": request.args.get("q", "").strip()[:100],
        "status": request.args.get("status") if request.args.get("status") in STATUS_FILTERS else "",
        "date_from": start,
        "date_to": end,
        "office": office if office and office > 0 else None,
        "per_page": listing.page_size(request.args),
    }


def _status_conditions():
    P = ProcurementProposal
    return {"in_progress": P.proposal_status != proposal_rules.COMPLETED_STATUS, "follow_up": proposal_reminders.needs_follow_up(),
            "completed": P.proposal_status == proposal_rules.COMPLETED_STATUS}


def _conditions(filters):
    """The filters in use: {name: query condition}."""
    P, E, D, used = ProcurementProposal, ProgramEvent, SharedDocument, {}
    if filters["q"]:
        # Proposal No. looks like 2026-0007 and Event ID like EVT-2026-0007; "0007" or "2026" also match. The proposal name,
        # the event title and the current office are searched too.
        used["q"] = matches(filters["q"], P.proposal_code, E.event_code, D.file_name, E.event_title, ProcurementOffice.office_name)
    if filters["office"]:
        used["office"] = P.office_id == filters["office"]
    if filters["status"]:
        used["status"] = _status_conditions()[filters["status"]]
    if filters["date_from"]:
        used["from"] = P.tracked_at >= datetime.combine(filters["date_from"], time.min, MANILA)
    if filters["date_to"]:
        used["to"] = P.tracked_at < datetime.combine(filters["date_to"] + timedelta(days=1), time.min, MANILA)
    return used


def _filter_options(filters):
    """The choices of the list's dropdowns, with the proposals each one has."""
    n = count(_every(), _conditions(filters), {"office": ProcurementProposal.office_id, "status": _status_conditions()})
    offices = {o.office_id: o.office_name + ("" if o.is_active else " (inactive)") for o in proposal_rules.all_offices()}
    return {"office": listed("All Offices", offices, n["office"]), "status": listed("All Proposals", STATUS_FILTERS, n["status"])}


def _name():
    """Named after its document; a proposal without one, after its event."""
    return func.coalesce(SharedDocument.file_name, ProgramEvent.event_title)


def _every():
    P, E, D = ProcurementProposal, ProgramEvent, SharedDocument
    return (
        db.session.query(P, E, ProcurementOffice, _name()).select_from(P)
        .join(E, E.event_id == P.event_id)
        .join(ProcurementOffice, ProcurementOffice.office_id == P.office_id)
        .outerjoin(ProcurementEventDocument, ProcurementEventDocument.event_document_id == P.event_document_id)
        .outerjoin(D, D.document_id == ProcurementEventDocument.document_id)
        .filter(P.is_deleted.is_(False))  # kept even when the event was deleted
    )


def _query(filters):
    P = ProcurementProposal
    return _every().filter(*_conditions(filters).values()).order_by(P.tracked_at.desc(), P.proposal_id.desc())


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
        rows=[{"proposal": p, "event": e, "office": o, "name": n, "waiting": proposal_reminders.waiting_days(p)} for p, e, o, n in pagination.items],
        pagination=pagination,
        filters=filters,
        has_filters=any(filters[k] for k in ("q", "office", "status", "date_from", "date_to")),
        options=_filter_options(filters),
        completed_status=proposal_rules.COMPLETED_STATUS,
        stamp=proposal_rules.format_short,
        offices=proposal_rules.all_offices(),  # the pop-up of the Offices button (proposal_offices.py)
        max_office_length=proposal_rules.MAX_OFFICE_LENGTH,
    )


def _get_proposal(proposal_id):
    proposal = db.session.get(ProcurementProposal, proposal_id)
    if proposal is None or proposal.event_id is None or proposal.is_deleted:
        abort(404)
    event = db.session.get(ProgramEvent, proposal.event_id)
    if event is None:
        abort(404)
    return proposal, event


def _document(proposal):
    """What the page shows of the proposal's document, or None when it has none. It opens in the file viewer."""
    link = db.session.get(ProcurementEventDocument, proposal.event_document_id) if proposal.event_document_id else None
    if link is None or link.document is None:
        return None
    try:
        path = _stored_file(link.document)[2]
        size, available, budget = path.stat().st_size, True, budget_tables.saved(path)
    except (NotFound, OSError):
        size, available, budget = None, False, None
    uploaded = link.document.uploaded_at
    url = url_for("procurement.view_event_document", event_id=proposal.event_id, event_document_id=link.event_document_id)
    return {"name": link.document.file_name, "url": url, "available": available, "size": size,
            "budget": budget,  # its Procurement and Non-Procurement tables; None until they are read (proposal_budget)
            "meta": "Uploaded " + uploaded.astimezone().strftime("%b %d, %Y") if uploaded else None}


def _completion(proposal):
    """When and by whom the proposal was confirmed as completed (from its Activity Log entry), or None."""
    if not proposal_rules.is_completed(proposal):
        return None
    entry = (AdminActivityLog.query
             .filter(AdminActivityLog.action == "PROCUREMENT_PROPOSAL_COMPLETED",
                     or_(*(AdminActivityLog.remarks.like(like_pattern(f"{label} {proposal.proposal_code}:")[1:])
                           for label in ("Proposal No.", "PROP NO.", "PROP ID"))))  # older entries say PROP NO. or PROP ID
             .order_by(AdminActivityLog.created_at.desc()).first())
    user = db.session.get(User, entry.administrator_id) if entry and entry.administrator_id else None
    return {"at": proposal_rules.format_stamp(entry.created_at if entry else proposal.updated_at),
            "by": user.full_name if user else None}


def _contents(proposal, event):
    """What both the View and the Update page show."""
    history = (
        ProcurementProposalTracking.query.filter_by(proposal_id=proposal.proposal_id)
        .order_by(ProcurementProposalTracking.tracking_id).all()
    )
    return {
        "nav": "proposal_management",
        "proposal": proposal,
        "event": event,
        "document": _document(proposal),
        "current_office": db.session.get(ProcurementOffice, proposal.office_id),
        "history": history,
        "waiting": proposal_reminders.waiting_days(proposal),
        "completed": _completion(proposal),
        "can_complete": proposal_rules.can_complete(proposal),
        "stamp": proposal_rules.format_stamp,
        "latest_stamp": proposal_rules.format_stamp(history[-1].created_at if history else proposal.tracked_at),
    }


@procurement_bp.route("/proposals/<int:proposal_id>/budget", methods=["GET", "POST"])
@procurement_officer_required
@limiter.limit("60 per hour", methods=["POST"])  # passwords cannot be guessed quickly
def proposal_budget(proposal_id):
    """The Procurement and Non-Procurement tables of the proposal's document, for its page (budget_sheet.js). Also for a
    proposal in the Archive. POST: with the password of a protected PDF (form: password; never logged or kept)."""
    g.audit_logged = True
    proposal = db.session.get(ProcurementProposal, proposal_id)
    if proposal is None or proposal.purged_at is not None or not proposal.event_document_id:
        abort(404)
    link = db.session.get(ProcurementEventDocument, proposal.event_document_id)
    if link is None or link.document is None:
        abort(404)
    name, path = link.document.file_name, _stored_file(link.document)[2]
    db.session.rollback()  # a scan takes long to read: the database connection is not kept meanwhile
    budget = budget_tables.read(path, name, request.form.get("password") or None)
    response = make_response(render_template("procurement_officer/_proposal_budget.html", budget=budget, name=name))
    response.headers["Cache-Control"] = "no-store"
    return response


@procurement_bp.route("/proposals/<int:proposal_id>")
@procurement_officer_required
def proposal_details(proposal_id):
    """The proposal, its document, its current office and tracking history. Nothing is changed here (see edit_proposal)."""
    proposal, event = _get_proposal(proposal_id)
    return render_template("procurement_officer/proposal_details.html", **_contents(proposal, event))


# ------------------------------------------------------------------ export of one proposal (documentation and proof)
def send_proposal_record(proposal, event, archived=False):
    """The printable Proposal Record, opened in its own tab (the proposal's page and the Archive)."""
    audit.record_event("PROCUREMENT_PROPOSAL_EXPORTED", category="USER",
                       remarks=f"Proposal No. {proposal.proposal_code}: printable record")
    response = make_response(render_template(
        "procurement_officer/proposal_record_print.html", **_contents(proposal, event), archived=archived, **record_print.page_context()))
    response.headers["Cache-Control"] = "no-store"
    return response


@procurement_bp.route("/proposals/<int:proposal_id>/record")
@procurement_officer_required
def proposal_record(proposal_id):
    return send_proposal_record(*_get_proposal(proposal_id))


@procurement_bp.route("/proposals/<int:proposal_id>/edit")
@procurement_officer_required
def edit_proposal(proposal_id):
    """The same contents, with the office routing: the sequence of offices, Proceed to Next Office, and Route Back."""
    proposal, event = _get_proposal(proposal_id)
    if proposal_rules.is_completed(proposal):
        flash(f"Proposal No. {proposal.proposal_code} is completed, so its office can no longer be changed.", "info")
        return redirect(url_for("procurement.proposal_details", proposal_id=proposal_id))
    return render_template(
        "procurement_officer/proposal_edit.html",
        plan=proposal_rules.route_plan(proposal), short=proposal_rules.format_short,
        **_contents(proposal, event),
    )


@procurement_bp.route("/proposals/<int:proposal_id>/complete", methods=["POST"])
@procurement_officer_required
def complete_proposal(proposal_id):
    """Confirm that the proposal has gone through every office and its process is complete."""
    _get_proposal(proposal_id)
    back = redirect(url_for("procurement.proposal_details", proposal_id=proposal_id))
    try:
        proposal = proposal_rules.complete_proposal(proposal_id, request.form.get("current_office_id", type=int))
        office = db.session.get(ProcurementOffice, proposal.office_id)
        audit.log_event("PROCUREMENT_PROPOSAL_COMPLETED", category="USER",
                        remarks=f"Proposal No. {proposal.proposal_code}: completed at {office.office_name}")
        db.session.commit()
    except proposal_rules.OfficeUpdateError as error:
        db.session.rollback()
        flash(str(error), "error")
        return back
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to complete proposal %s.", proposal_id)
        flash("Unable to confirm the completion. Nothing was changed. Please try again.", "error")
        return back
    flash(f"Proposal No. {proposal.proposal_code} is marked as completed.", "success")
    return back


@procurement_bp.route("/proposals/<int:proposal_id>/reopen", methods=["POST"])
@procurement_officer_required
def reopen_proposal(proposal_id):
    """Undo a completion confirmed by mistake: the proposal is In Progress again."""
    _get_proposal(proposal_id)
    back = redirect(url_for("procurement.proposal_details", proposal_id=proposal_id))
    try:
        proposal = proposal_rules.reopen_proposal(proposal_id)
        audit.log_event("PROCUREMENT_PROPOSAL_REOPENED", category="USER",
                        remarks=f"Proposal No. {proposal.proposal_code}: completion undone")
        db.session.commit()
    except proposal_rules.OfficeUpdateError as error:
        db.session.rollback()
        flash(str(error), "error")
        return back
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to reopen proposal %s.", proposal_id)
        flash("Unable to undo the completion. Nothing was changed. Please try again.", "error")
        return back
    flash(f"Proposal No. {proposal.proposal_code} is back in progress.", "success")
    return back


@procurement_bp.route("/proposals/<int:proposal_id>/office", methods=["POST"])
@procurement_officer_required
def update_proposal_office(proposal_id):
    _get_proposal(proposal_id)
    back = redirect(url_for("procurement.edit_proposal", proposal_id=proposal_id))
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
            remarks=f"Proposal No. {proposal.proposal_code} office: {entry.previous_office_name} -> {entry.new_office_name}",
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
    flash(f"Proposal No. {proposal.proposal_code} moved to {entry.new_office_name}.", "success")
    return redirect(url_for("procurement.proposal_details", proposal_id=proposal_id))
