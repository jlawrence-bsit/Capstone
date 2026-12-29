"""System Configuration: general settings, position colors and shelf life (appearance is in routes.py).

The Administrator and the Super Administrator share these pages (users/super_admin/__init__.py _SHARED): links and redirects
stay in the panel that serves the page (_ep, and `ns` in the templates)."""
import re

from flask import flash, make_response, redirect, render_template, request, url_for
from sqlalchemy import func

from auth.authentication import staff_required
from database.connection import db
from database.models import RegistrationPosition, User, utcnow
from services.shared import positions as position_service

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
