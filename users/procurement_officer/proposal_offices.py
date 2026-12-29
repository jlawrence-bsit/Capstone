"""Proposal Offices: the offices a proposal goes through, kept by the Procurement Officer. The page opens from the Offices
button of Proposal Management. Their order is the routing order (services/procurement_officer/proposals.py route_plan)."""
from flask import abort, flash, redirect, render_template, request, url_for
from sqlalchemy import func

from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import ProcurementOffice, utcnow
from services.procurement_officer import proposals as proposal_service
from services.shared import audit

from . import procurement_bp


# Offices a proposal can be routed to. Added, renamed, ordered and deleted here; nothing is hard-coded.
# A deleted office can no longer be chosen; proposals already there and the history keep it (proposals.py delete_office).
def _get_office(office_id):
    office = db.session.get(ProcurementOffice, office_id)
    if office is None or not office.is_active:  # deleted
        abort(404)
    return office


@procurement_bp.route("/proposal-offices")
@procurement_officer_required
def offices():
    return render_template(
        "procurement_officer/proposal_offices.html",
        nav="proposal_management",
        offices=proposal_service.office_choices(),
        max_length=proposal_service.MAX_OFFICE_LENGTH,
    )


@procurement_bp.route("/proposal-offices", methods=["POST"])
@procurement_officer_required
def create_office():
    name = proposal_service.normalize_office_name(request.form.get("office_name"))
    problem = proposal_service.office_name_error(name)
    same = None if problem else proposal_service.find_office_by_name(name)
    if same is not None and same.is_active:
        problem = f"An office named \"{name}\" already exists."
    if problem:
        flash(problem, "error")
        return redirect(url_for("procurement.offices"))

    next_order = (db.session.query(func.coalesce(func.max(ProcurementOffice.sort_order), 0)).scalar() or 0) + 1
    try:
        if same is not None:  # deleted before, but still named by older proposals: the same office comes back
            same.office_name, same.is_active, same.sort_order, same.updated_at = name, True, next_order, utcnow()
        else:
            db.session.add(ProcurementOffice(office_name=name, sort_order=next_order))
        audit.log_event("OFFICE_CREATED", category="USER", remarks=f"Office added: {name}")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        flash("Unable to add the office. Please try again.", "error")
        return redirect(url_for("procurement.offices"))

    flash(f"Office \"{name}\" added.", "success")
    return redirect(url_for("procurement.offices"))


@procurement_bp.route("/proposal-offices/<int:office_id>", methods=["POST"])
@procurement_officer_required
def update_office(office_id):
    """Rename an office, or make it the one where new proposals start."""
    office = _get_office(office_id)
    name = proposal_service.normalize_office_name(request.form.get("office_name"))
    make_default = request.form.get("is_default") == "1" and not office.is_default
    if name == office.office_name and not make_default:
        flash("No changes to save.", "info")
        return redirect(url_for("procurement.offices"))
    problem = None
    if name != office.office_name:
        problem = proposal_service.office_name_error(name)
        same = None if problem else proposal_service.find_office_by_name(name, exclude_id=office.office_id)
        if same is not None:
            problem = (f"An office named \"{name}\" already exists." if same.is_active else
                       f"\"{name}\" is a deleted office that older proposals still name. Use Add Office to bring it back.")
    if problem:
        flash(problem, "error")
        return redirect(url_for("procurement.offices"))

    previous = office.office_name
    try:
        if name != previous:
            office.office_name = name
            audit.log_event("OFFICE_RENAMED", category="USER", remarks=f"Office renamed: {previous} -> {name}")
        if make_default:
            before = proposal_service.set_default_office(office)
            audit.log_event("OFFICE_DEFAULT_CHANGED", category="USER", remarks=f"Starting office: {before.office_name if before else 'none'} -> {name}")
        office.updated_at = utcnow()
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        flash("Unable to save the office. Please try again.", "error")
        return redirect(url_for("procurement.offices"))

    flash(f"New proposals now start in \"{name}\"." if make_default else f"Office renamed to \"{name}\".", "success")
    return redirect(url_for("procurement.offices"))


@procurement_bp.route("/proposal-offices/<int:office_id>/move", methods=["POST"])
@procurement_officer_required
def move_office(office_id):
    """Change the place of an office in the list people choose from (called by proposal_offices.js when a row is dropped)."""
    office = _get_office(office_id)
    place = request.form.get("place", type=int)
    if place is None:
        abort(400)
    old = proposal_service.move_office(office, place)
    if old:
        audit.log_event("OFFICE_MOVED", category="USER", remarks=f"Office moved: {office.office_name} from {old} to {office.sort_order}")
        db.session.commit()
    return "", 204


@procurement_bp.route("/proposal-offices/<int:office_id>/delete", methods=["POST"])
@procurement_officer_required
def delete_office(office_id):
    office = _get_office(office_id)
    name = office.office_name
    if office.is_default:
        flash(f"\"{name}\" is where new proposals start, so it cannot be deleted.", "error")
        return redirect(url_for("procurement.offices"))
    try:
        proposal_service.delete_office(office)
        audit.log_event("OFFICE_DELETED", category="USER", remarks=f"Office: {name}")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        flash("Unable to delete the office. Please try again.", "error")
        return redirect(url_for("procurement.offices"))

    flash(f"Office \"{name}\" deleted.", "success")
    return redirect(url_for("procurement.offices"))
