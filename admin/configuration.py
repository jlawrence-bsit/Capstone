"""System Configuration: general settings and position colours (appearance and terms have their own pages)."""
import re

from flask import abort, flash, redirect, render_template, request, url_for
from sqlalchemy import func

from auth.authentication import admin_required
from config import DEFAULT_SYSTEM_NAME
from database.connection import db
from database.models import ProcurementOffice, ProcurementProposal, RegistrationPosition, utcnow
from services import positions as position_service
from services import proposals as proposal_service

from .routes import _log, _system_color, admin_bp

SYSTEM_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,&'()/-]{1,99}$")


# ------------------------------------------------------------------ hub + general settings
@admin_bp.route("/settings")
@admin_required
def settings():
    settings_row = _system_color()
    usage = position_service.usage_counts()

    return render_template(
        "admin/settings.html",
        nav="settings",
        system_name=settings_row.system_name or "",
        default_system_name=DEFAULT_SYSTEM_NAME,
        position_total=RegistrationPosition.query.count(),
        office_total=ProcurementOffice.query.count(),
        office_active=ProcurementOffice.query.filter_by(is_active=True).count(),
        accounts_with_positions=sum(usage.values()),
        theme=settings_row,
    )


@admin_bp.route("/settings/general", methods=["POST"])
@admin_required
def update_general_settings():
    name = " ".join(request.form.get("system_name", "").split())

    if name and not SYSTEM_NAME_PATTERN.match(name):
        flash("The system name must be 2-100 characters and use letters, numbers and basic punctuation only.", "error")
        return redirect(url_for("admin.settings"))

    settings_row = _system_color()
    previous = settings_row.system_name or "default"
    settings_row.system_name = name or None
    settings_row.updated_by = _current_admin_id()
    _log("SYSTEM_NAME_UPDATED", None, f"{previous} -> {name or 'default'}")
    db.session.commit()

    flash("System name saved." if name else "System name reset to the default.", "success")
    return redirect(url_for("admin.settings"))


def _current_admin_id():
    from flask_login import current_user
    return current_user.id


# ------------------------------------------------------------------ registration positions
# Administrators can only choose the colour of each position. Positions are never renamed,
# hidden, reordered or deleted from the interface; new ones are added by the system developers.
def _get_position(position_id):
    position = db.session.get(RegistrationPosition, position_id)
    if position is None:
        abort(404)
    return position


@admin_bp.route("/settings/positions")
@admin_required
def positions():
    rows = (
        RegistrationPosition.query
        .order_by(RegistrationPosition.sort_order, func.lower(RegistrationPosition.name))
        .all()
    )

    return render_template(
        "admin/positions.html",
        nav="settings",
        positions=rows,
        usage=position_service.usage_counts(),
    )


@admin_bp.route("/settings/positions/<int:position_id>", methods=["POST"])
@admin_required
def update_position(position_id):
    position = _get_position(position_id)
    new_color = request.form.get("color", position.color).strip().upper()

    if new_color == position.color:
        flash("No changes to save.", "info")
        return redirect(url_for("admin.positions"))

    problem = position_service.color_problem(new_color, exclude_id=position.position_id)
    if problem:
        flash(problem, "error")
        return redirect(url_for("admin.positions"))

    previous = position.color
    position.color = new_color
    position.updated_at = utcnow()
    _log("POSITION_UPDATED", None, f"{position.name}: colour {previous} -> {new_color}")
    db.session.commit()

    flash(f"Colour for \"{position.name}\" updated.", "success")
    return redirect(url_for("admin.positions"))


# ------------------------------------------------------------------ proposal offices
# Offices a proposal can be routed to. Added, renamed and switched on or off here; nothing is hard-coded.
# Deactivating an office only stops it being chosen: proposals already there and the history keep it.
def _get_office(office_id):
    office = db.session.get(ProcurementOffice, office_id)
    if office is None:
        abort(404)
    return office


def _office_usage():
    rows = (
        db.session.query(ProcurementProposal.office_id, func.count(ProcurementProposal.proposal_id))
        .filter(ProcurementProposal.event_id.isnot(None), ProcurementProposal.purged_at.is_(None))
        .group_by(ProcurementProposal.office_id).all()
    )
    return {office_id: total for office_id, total in rows}


@admin_bp.route("/settings/offices")
@admin_required
def offices():
    return render_template(
        "admin/offices.html",
        nav="settings",
        offices=proposal_service.all_offices(),
        usage=_office_usage(),
        max_length=proposal_service.MAX_OFFICE_LENGTH,
    )


@admin_bp.route("/settings/offices", methods=["POST"])
@admin_required
def create_office():
    name = proposal_service.normalize_office_name(request.form.get("office_name"))
    problem = proposal_service.office_name_error(name)
    if not problem and proposal_service.find_office_by_name(name):
        problem = f"An office named \"{name}\" already exists."
    if problem:
        flash(problem, "error")
        return redirect(url_for("admin.offices"))

    next_order = (db.session.query(func.coalesce(func.max(ProcurementOffice.sort_order), 0)).scalar() or 0) + 1
    try:
        db.session.add(ProcurementOffice(office_name=name, sort_order=next_order))
        _log("OFFICE_CREATED", None, f"Office added: {name}")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        flash("Unable to add the office. Please try again.", "error")
        return redirect(url_for("admin.offices"))

    flash(f"Office \"{name}\" added.", "success")
    return redirect(url_for("admin.offices"))


@admin_bp.route("/settings/offices/<int:office_id>", methods=["POST"])
@admin_required
def rename_office(office_id):
    office = _get_office(office_id)
    name = proposal_service.normalize_office_name(request.form.get("office_name"))
    if name == office.office_name:
        flash("No changes to save.", "info")
        return redirect(url_for("admin.offices"))
    problem = proposal_service.office_name_error(name)
    if not problem and proposal_service.find_office_by_name(name, exclude_id=office.office_id):
        problem = f"An office named \"{name}\" already exists."
    if problem:
        flash(problem, "error")
        return redirect(url_for("admin.offices"))

    previous = office.office_name
    try:
        office.office_name = name
        office.updated_at = utcnow()
        _log("OFFICE_RENAMED", None, f"Office renamed: {previous} -> {name}")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        flash("Unable to rename the office. Please try again.", "error")
        return redirect(url_for("admin.offices"))

    flash(f"Office renamed to \"{name}\". Past history keeps the name it had at the time.", "success")
    return redirect(url_for("admin.offices"))


@admin_bp.route("/settings/offices/<int:office_id>/status", methods=["POST"])
@admin_required
def toggle_office(office_id):
    office = _get_office(office_id)
    if office.is_active and office.is_default:
        flash(f"\"{office.office_name}\" is where new proposals start, so it cannot be deactivated.", "error")
        return redirect(url_for("admin.offices"))

    office.is_active = not office.is_active
    office.updated_at = utcnow()
    _log("OFFICE_ACTIVATED" if office.is_active else "OFFICE_DEACTIVATED", None, f"Office: {office.office_name}")
    db.session.commit()

    flash(
        f"\"{office.office_name}\" activated." if office.is_active
        else f"\"{office.office_name}\" deactivated. It can no longer be selected; existing assignments are kept.",
        "success",
    )
    return redirect(url_for("admin.offices"))
