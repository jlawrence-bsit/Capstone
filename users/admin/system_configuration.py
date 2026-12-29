"""System Configuration: general settings, position colors, proposal offices and shelf life (appearance is in routes.py).

The Administrator and the Super Administrator share these pages (users/super_admin/__init__.py _SHARED): links and redirects
stay in the panel that serves the page (_ep, and `ns` in the templates)."""
import re

from flask import abort, flash, make_response, redirect, render_template, request, url_for
from sqlalchemy import func

from auth.authentication import staff_required
from database.connection import db
from database.models import ProcurementOffice, RegistrationPosition, User, utcnow
from services.shared import positions as position_service
from services.procurement_officer import proposals as proposal_service
from services.shared.filtering import listed

from .routes import _ep, _log, _registrations, _system_color, admin_bp

SYSTEM_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,&'()/-]{1,99}$")


# ------------------------------------------------------------------ sign-in page preview
@admin_bp.route("/settings/appearance/sign-in-preview")
@staff_required
def sign_in_preview():
    """The real sign-in page, shown small inside Appearance & Branding. Only this system may frame it."""
    response = make_response(render_template("auth/login.html", preview=True, email=""))
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    return response


# ------------------------------------------------------------------ system configuration
@admin_bp.route("/settings")
@staff_required
def settings():
    """System Configuration opens at its first sub-page."""
    return redirect(url_for(_ep("positions")))


@admin_bp.route("/settings/general", methods=["POST"])
@staff_required
def update_general_settings():
    name = " ".join(request.form.get("system_name", "").split())

    if name and not SYSTEM_NAME_PATTERN.match(name):
        flash("The system name must be 2-100 characters and use letters, numbers and basic punctuation only.", "error")
        return redirect(url_for(_ep("appearance_settings")))

    settings_row = _system_color()
    if (name or None) == (settings_row.system_name or None):
        flash("No changes to save.", "info")
        return redirect(url_for(_ep("appearance_settings")))

    previous = settings_row.system_name or "default"
    settings_row.system_name = name or None
    settings_row.updated_by = _current_admin_id()
    _log("SYSTEM_NAME_UPDATED", None, f"{previous} -> {name or 'default'}")
    db.session.commit()

    flash("System name saved." if name else "System name reset to the default.", "success")
    return redirect(url_for(_ep("appearance_settings")))


def _current_admin_id():
    from flask_login import current_user
    return current_user.id


# ------------------------------------------------------------------ registration positions
# Administrators can only choose the color of each position. Positions are never renamed,
# hidden, reordered or deleted from the interface; new ones are added by the system developers.
def _all_positions():
    return (
        RegistrationPosition.query
        .order_by(RegistrationPosition.sort_order, func.lower(RegistrationPosition.name))
        .all()
    )


def _counted_accounts():
    """The accounts counted per position: those of the viewer's own User Management."""
    if request.blueprint == "superadmin":
        return User.query.filter(User.account_role.in_(("ADMINISTRATOR", "OPERATIONAL")))
    return _registrations()


def _render_positions(rows, values=None):
    """`values` is {position_id: color} as typed, so that a rejected color can be corrected in place."""
    from users.procurement_officer.excel_files import EXPORTS_SHOWN
    return render_template(
        "admin/positions.html",
        nav="settings",
        positions=rows,
        values=values or {},
        usage=position_service.usage_by_status(_counted_accounts()),
        navigation={row.name: position_service.navigation(row.name, EXPORTS_SHOWN) for row in rows},
        not_open=position_service.NOT_OPEN,
        suggested=position_service.SUGGESTED_COLORS,
        min_contrast=position_service.MIN_CONTRAST,
        min_distance=position_service.MIN_DISTANCE,
    )


@admin_bp.route("/settings/positions")
@staff_required
def positions():
    return _render_positions(_all_positions())


@admin_bp.route("/settings/positions", methods=["POST"])
@staff_required
def update_positions():
    """Save the color of every position at once. Only the ones that changed are checked and logged."""
    rows = _all_positions()
    values = {
        row.position_id: request.form.get(f"color_{row.position_id}", row.color).strip().upper()[:7]
        for row in rows
    }
    changed = [row for row in rows if values[row.position_id] != row.color.upper()]
    if not changed:
        flash("No changes to save.", "info")
        return redirect(url_for(_ep("positions")))

    for row in changed:
        others = [(other.name, values[other.position_id]) for other in rows
                  if other is not row and position_service.valid_color(values[other.position_id])]
        problem = position_service.color_problem(values[row.position_id], others)
        if problem:
            flash(f"{row.name}: {problem}", "error")
            return _render_positions(rows, values)

    for row in changed:
        _log("POSITION_UPDATED", None, f"{row.name}: color {row.color} -> {values[row.position_id]}")
        row.color = values[row.position_id]
        row.updated_at = utcnow()
    db.session.commit()

    flash("Position color saved." if len(changed) == 1 else "Position colors saved.", "success")
    return redirect(url_for(_ep("positions")))


# ------------------------------------------------------------------ proposal offices
# Offices a proposal can be routed to. Added, renamed, ordered and switched on or off here; nothing is hard-coded.
# Deactivating an office only stops it being chosen: proposals already there and the history keep it.
def _get_office(office_id):
    office = db.session.get(ProcurementOffice, office_id)
    if office is None:
        abort(404)
    return office


@admin_bp.route("/settings/offices")
@staff_required
def offices():
    filters = {"q": request.args.get("q", "").strip()[:100], "status": request.args.get("status", "")}
    if filters["status"] not in ("active", "inactive"):
        filters["status"] = ""
    every = proposal_service.all_offices()
    words = filters["q"].lower().split()
    named = [office for office in every if all(word in office.office_name.lower() for word in words)]
    shown = [office for office in named if not filters["status"] or office.is_active == (filters["status"] == "active")]
    active = sum(office.is_active for office in named)
    return render_template(
        "admin/offices.html",
        nav="settings",
        offices=shown,
        positions={office.office_id: place for place, office in enumerate(every, start=1)},
        usage=proposal_service.office_usage(),
        filters=filters,
        has_filters=bool(filters["q"] or filters["status"]),
        options={"status": listed("All Statuses", {"active": "Active", "inactive": "Inactive"},
                                  {"active": active, "inactive": len(named) - active})},
        max_length=proposal_service.MAX_OFFICE_LENGTH,
    )


@admin_bp.route("/settings/offices", methods=["POST"])
@staff_required
def create_office():
    name = proposal_service.normalize_office_name(request.form.get("office_name"))
    problem = proposal_service.office_name_error(name)
    if not problem and proposal_service.find_office_by_name(name):
        problem = f"An office named \"{name}\" already exists."
    if problem:
        flash(problem, "error")
        return redirect(url_for(_ep("offices")))

    next_order = (db.session.query(func.coalesce(func.max(ProcurementOffice.sort_order), 0)).scalar() or 0) + 1
    try:
        db.session.add(ProcurementOffice(office_name=name, sort_order=next_order))
        _log("OFFICE_CREATED", None, f"Office added: {name}")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        flash("Unable to add the office. Please try again.", "error")
        return redirect(url_for(_ep("offices")))

    flash(f"Office \"{name}\" added.", "success")
    return redirect(url_for(_ep("offices")))


@admin_bp.route("/settings/offices/<int:office_id>", methods=["POST"])
@staff_required
def update_office(office_id):
    """Rename an office, or make it the one where new proposals start."""
    office = _get_office(office_id)
    name = proposal_service.normalize_office_name(request.form.get("office_name"))
    make_default = request.form.get("is_default") == "1" and not office.is_default
    if name == office.office_name and not make_default:
        flash("No changes to save.", "info")
        return redirect(url_for(_ep("offices")))
    problem = None
    if name != office.office_name:
        problem = proposal_service.office_name_error(name)
        if not problem and proposal_service.find_office_by_name(name, exclude_id=office.office_id):
            problem = f"An office named \"{name}\" already exists."
    if not problem and make_default and not office.is_active:
        problem = "Activate the office before new proposals can start there."
    if problem:
        flash(problem, "error")
        return redirect(url_for(_ep("offices")))

    previous = office.office_name
    try:
        if name != previous:
            office.office_name = name
            _log("OFFICE_RENAMED", None, f"Office renamed: {previous} -> {name}")
        if make_default:
            before = proposal_service.set_default_office(office)
            _log("OFFICE_DEFAULT_CHANGED", None, f"Starting office: {before.office_name if before else 'none'} -> {name}")
        office.updated_at = utcnow()
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        flash("Unable to save the office. Please try again.", "error")
        return redirect(url_for(_ep("offices")))

    flash(f"New proposals now start in \"{name}\"." if make_default else f"Office renamed to \"{name}\".", "success")
    return redirect(url_for(_ep("offices")))


@admin_bp.route("/settings/offices/<int:office_id>/move", methods=["POST"])
@staff_required
def move_office(office_id):
    """Change the place of an office in the list people choose from (called by offices.js when a row is dropped)."""
    office = _get_office(office_id)
    place = request.form.get("place", type=int)
    if place is None:
        abort(400)
    old = proposal_service.move_office(office, place)
    if old:
        _log("OFFICE_MOVED", None, f"Office moved: {office.office_name} from {old} to {office.sort_order}")
        db.session.commit()
    return "", 204


@admin_bp.route("/settings/offices/<int:office_id>/status", methods=["POST"])
@staff_required
def toggle_office(office_id):
    office = _get_office(office_id)
    if office.is_active and office.is_default:
        flash(f"\"{office.office_name}\" is where new proposals start, so it cannot be deactivated.", "error")
        return redirect(url_for(_ep("offices")))

    office.is_active = not office.is_active
    office.updated_at = utcnow()
    _log("OFFICE_ACTIVATED" if office.is_active else "OFFICE_DEACTIVATED", None, f"Office: {office.office_name}")
    db.session.commit()

    flash(
        f"\"{office.office_name}\" activated." if office.is_active
        else f"\"{office.office_name}\" deactivated.",
        "success",
    )
    return redirect(url_for(_ep("offices")))


# ------------------------------------------------------------------ IT asset shelf life
@admin_bp.route("/settings/shelf-life", methods=["GET", "POST"])
@staff_required
def shelf_life_settings():
    from flask_login import current_user
    from services.admin import shelf_life_settings

    here = url_for(_ep("shelf_life_settings"))
    if request.method == "POST":
        life, remind, errors = shelf_life_settings.read_form(request.form)
        if errors:
            values = {"shelf_life_years": request.form.get("shelf_life_years", ""),
                      "shelf_life_reminder_years": request.form.get("shelf_life_reminder_years", "")}
            flash("Please correct the highlighted fields.", "error")
            return render_template("admin/shelf_life.html", save_url=here,
                                   **shelf_life_settings.page_context(values, errors)), 400
        if shelf_life_settings.save(life, remind, current_user.id):
            flash("Shelf life settings saved.", "success")
        else:
            flash("No changes to save.", "info")
        return redirect(here)

    return render_template("admin/shelf_life.html", save_url=here, **shelf_life_settings.page_context())
