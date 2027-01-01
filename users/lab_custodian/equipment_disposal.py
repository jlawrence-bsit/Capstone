"""Laboratory Custodian: Equipment Disposal.

The condemned equipment (live search, filter, pages and Excel file), condemning items from the other pages, and restoring one. An item opens
on the same page as in IT Equipment Management, without Edit. The rules live in services/lab_custodian/equipment_disposal.py.
"""
from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user

from database.connection import db
from services.lab_custodian import equipment_disposal as rules
from services.lab_custodian import maintenance_reminders, serviceable_life_reminders
from services.shared import audit, listing, sheets, transfer_history
from services.shared.activity_text import MANILA
from services.shared.sheets import Column

from users.shared.records_blueprint import records_bp
from .it_assets import _back_to_list, _get_asset, _no_store, _origin, lab_custodian_required, render_asset


def _saved(what):
    """Commit, or roll back and say so. Returns True when saved."""
    try:
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        rules.forget()
        current_app.logger.exception("Unable to save %s.", what)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return False
    serviceable_life_reminders.refresh(current_user)
    maintenance_reminders.refresh(current_user)
    return True


@records_bp.route("/equipment-disposal")
@lab_custodian_required
def equipment_disposal():
    ready, filters = rules.ready(), rules.list_filters(request.args)
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = _no_store(render_template(
        "lab_custodian/_equipment_disposal_results.html" if partial else "lab_custodian/equipment_disposal.html", nav="equipment_disposal",
        pagination=listing.page_of(rules.condemned_query(filters)) if ready else None, filters=filters,
        has_filters=any(filters.values()), options=rules.filter_options(filters) if ready else {"reason": []}))
    response.headers["Vary"] = "X-Requested-With"
    return response


@records_bp.route("/equipment-disposal/export")
@lab_custodian_required
def export_equipment_disposal():
    filters = rules.list_filters(request.args)
    found = rules.condemned_query(filters).limit(sheets.EXPORT_ROWS + 1).all() if rules.ready() else []
    if len(found) > sheets.EXPORT_ROWS:
        flash(f"There are more than {sheets.EXPORT_ROWS:,} equipment items. Use the search or filters to export fewer.", "warning")
        return redirect(url_for("records.equipment_disposal"))
    columns = [Column("number", "Property Number", width=22), Column("description", "Description", "long", width=44), Column("acquired", "Acquisition Date", width=16),
               Column("cost", "Acquisition Cost", "money", width=18), Column("accountable", "Accountable Person", width=28), Column("place", "Previous Location", width=28),
               Column("condition", "Condition", width=18), Column("reason", "Reason", width=36), Column("day", "Date Condemned", "date", width=16), Column("by", "Condemned By", width=28)]
    rows = [{"number": a.property_number, "description": a.description, "acquired": a.acquisition_year or a.acquisition_date_text, "cost": a.acquisition_cost,
             "accountable": a.accountable_person, "place": c.previous_location, "condition": a.condition, "reason": c.reason,
             "day": c.condemned_at.astimezone(MANILA).date(), "by": c.condemned_by_name} for c, a in found]
    body = sheets.workbook("Equipment Disposal", columns, rows)
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"condemned equipment (XLSX), {len(rows)} record(s)")
    db.session.commit()
    return transfer_history.exported(sheets.download(body, "equipment-disposal"), rules.PANEL, len(rows),
                                     lambda: transfer_history.used(filters, rules.filter_options(filters)))


@records_bp.route("/equipment-disposal/<int:asset_id>")
@lab_custodian_required
def condemned_item(asset_id):
    return render_asset(_get_asset(asset_id))


@records_bp.route("/equipment-disposal/condemn", methods=["POST"])
@lab_custodian_required
def condemn_equipment():
    """Condemn one item (its list or its page), or the PCs ticked on a Serviceable Life page (year), and return there."""
    chosen = {int(i) for i in request.form.getlist("asset") if i.isascii() and i.isdigit() and len(i) < 18}
    year, origin = request.form.get("year", type=int), _origin()
    back = url_for("records.serviceable_life_items", year=year) if year else origin[1] if origin else _back_to_list()
    try:
        done = [asset.property_number for asset in rules.condemn(chosen, current_user)]
    except Exception:  # noqa: BLE001
        db.session.rollback()
        rules.forget()
        current_app.logger.exception("Unable to condemn equipment.")
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return redirect(back)
    if not done:
        db.session.rollback()
        flash("No item was condemned. Only equipment for repair and PCs at the end of their serviceable life can be.", "warning")
    elif _saved("a condemnation"):
        flash(f"Property {done[0]} condemned." if len(done) == 1 else f"{len(done)} items condemned.", "success")
    return redirect(back)


@records_bp.route("/equipment-disposal/<int:asset_id>/restore", methods=["POST"])
@lab_custodian_required
def restore_equipment(asset_id):
    try:
        restored = rules.restore(asset_id, current_user)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        rules.forget()
        current_app.logger.exception("Unable to restore condemned equipment %s.", asset_id)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return redirect(url_for("records.condemned_item", asset_id=asset_id))
    if restored is None:
        db.session.rollback()
        flash("This item is not condemned.", "info")
        return redirect(url_for("records.equipment_disposal"))
    number, home = restored[0].property_number, restored[1]
    if _saved("a restored item"):
        flash(f"Property {number} restored." + ("" if home else " Its previous PC is no longer free."), "success")
    return redirect(url_for("records.equipment_disposal"))
