"""Laboratory Custodian: Equipment Disposal.

The condemned equipment (live search, filter, pages and Excel file), and condemning items from the other pages, which is final. An item opens
on the same page as in IT Equipment Management, without Edit. The rules live in services/lab_custodian/equipment_disposal.py.
"""
from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user

from database.connection import db
from services.lab_custodian import equipment_disposal as rules
from services.lab_custodian import it_assets, maintenance_reminders, serviceable_life_reminders
from services.shared import audit, listing, sheets, transfer_history
from services.shared.activity_text import MANILA
from services.shared.neat_text import good_condition
from services.shared.sheets import Column

from users.shared.records_blueprint import records_bp
from .it_assets import _back_to_list, _get_asset, _no_store, _origin, lab_custodian_required, render_asset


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
               Column("condition", "Condition", width=18), Column("reason", "Reason", width=36), Column("day", "Date Condemned", "date", width=16), Column("by", "Condemned By", width=28),
               Column("assessed", "Date of Assessment", "date", width=18), Column("assessor", "Assessed By", width=28), Column("findings", "Findings", "long", width=44),
               Column("method", "Recommended Disposal", width=26), Column("approved", "Approved By", width=28)]
    rows = [{"number": a.property_number, "description": a.description, "acquired": a.acquisition_year or a.acquisition_date_text, "cost": a.acquisition_cost,
             "accountable": a.accountable_person, "place": c.previous_location, "condition": good_condition(a.condition), "reason": c.reason,
             "day": c.condemned_at.astimezone(MANILA).date(), "by": c.condemned_by_name,
             "assessed": listing.iso_date(c.assessment.get("assessed_on", "")), "assessor": c.assessment.get("assessed_by"), "findings": c.assessment.get("findings"),
             "method": c.assessment.get("method"), "approved": c.assessment.get("approved_by")} for c, a in found]
    body = sheets.workbook("Equipment Disposal", columns, rows)
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"condemned equipment (XLSX), {len(rows)} record(s)")
    db.session.commit()
    return transfer_history.exported(sheets.download(body, "equipment-disposal"), rules.PANEL, len(rows),
                                     lambda: transfer_history.used(filters, rules.filter_options(filters)))


@records_bp.route("/equipment-disposal/<int:asset_id>")
@lab_custodian_required
def condemned_item(asset_id):
    return render_asset(_get_asset(asset_id))


def _opened_from(items, year):
    """(hidden fields that keep where the form was opened from, the Back address, its name, the address after saving)."""
    if year:
        page = url_for("records.serviceable_life_items", year=year)
        return {"year": year}, page, "Serviceable Life", page
    origin, back = _origin(), request.values.get("back", "")
    kept, list_url = {**(origin[0] if origin else {}), **({"back": back} if back else {})}, origin[1] if origin else _back_to_list()
    if request.values.get("opened") != "item" or len(items) != 1:
        return kept, list_url, origin[2] if origin else "IT Equipment Management", list_url
    query = {key: value for key, value in kept.items() if key != "origin"}
    page = "records.maintenance_item" if kept.get("origin") == "maintenance" else "records.it_asset_details"
    return {"opened": "item", **kept}, url_for(page, asset_id=items[0][0].asset_id, **query), "Equipment Details", list_url


@records_bp.route("/equipment-disposal/condemn", methods=["GET", "POST"])
@lab_custodian_required
def condemn_equipment():
    """The assessment form of one item (from its list or its page), or of the PCs ticked on a Serviceable Life page (year), which share it."""
    chosen = list(dict.fromkeys(int(i) for i in request.values.getlist("asset") if i.isascii() and i.isdigit() and len(i) < 18))
    items = rules.to_assess(chosen)
    kept, back_url, back_label, after = _opened_from(items, request.values.get("year", type=int))
    if not items:
        flash("No item was condemned. Only equipment for repair and PCs at the end of their serviceable life can be.", "warning")
        return redirect(after)
    values, problems, status = {"assessed_on": it_assets.today().isoformat(), "assessed_by": "", "findings": "", "method": "", "approved_by": ""}, [], 200
    if request.method == "POST":
        values = rules.form_values(request.form)
        problems, status = rules.form_problems(values), 400
        if not problems:
            try:
                done = [asset.property_number for asset in rules.condemn(chosen, current_user, values)]
                db.session.commit()
            except Exception:  # noqa: BLE001
                db.session.rollback()
                rules.forget()
                current_app.logger.exception("Unable to condemn equipment.")
                problems, status = ["Unable to save the changes. Nothing was changed. Please try again."], 500
                items = rules.to_assess(chosen)
            else:
                serviceable_life_reminders.refresh(current_user)
                maintenance_reminders.refresh(current_user)
                flash(f"Property {done[0]} condemned." if len(done) == 1 else f"{len(done)} items condemned.", "success")
                return redirect(after)
    nav, panel = (("maintenance", "IT Maintenance") if kept.get("origin") == "maintenance" else
                  ("laboratories", "Laboratory Management") if kept.keys() & {"year", "lab", "station"} else ("it_assets", "IT Equipment Management"))
    return _no_store((render_template(
        "lab_custodian/condemn_form.html", nav=nav, panel=panel, items=items, values=values, problems=problems, kept=kept, back_url=back_url, back_label=back_label,
        today=it_assets.today().isoformat(), methods=rules.METHODS, name_longest=rules.NAME_LONGEST, findings_longest=rules.FINDINGS_LONGEST), status))
