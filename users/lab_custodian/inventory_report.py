"""Laboratory Custodian: Inventory Report.

The equipment in the columns of the imported files (live search, filters, pages and Excel file), with the Condition and the Remarks of each item
typed in the list. Each is saved on its own as soon as it is filled in; the condition of several ticked items is saved at once.
The rules live in services/lab_custodian/inventory_report.py.
"""
from flask import current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from database.connection import db
from services.lab_custodian import condition_reminders, it_assets
from services.lab_custodian import inventory_report as rules
from services.shared import audit, listing, sheets, transfer_history
from services.shared.neat_text import neat
from services.shared.sheets import Column

from users.shared.records_blueprint import records_bp
from .it_assets import _no_store, lab_custodian_required

NAV = "inventory_report"


@records_bp.route("/inventory-report")
@lab_custodian_required
def inventory_report():
    filters = rules.list_filters(request.args)
    partial = request.headers.get("X-Requested-With") == "fetch"
    pagination = listing.page_of(rules.assets_query(filters))
    names, rows = rules.table(pagination.items) if pagination.items else ([], [])
    response = _no_store(render_template(
        "lab_custodian/_inventory_report_results.html" if partial else "lab_custodian/inventory_report.html", nav=NAV, rules=rules,
        columns=[(key, name) for key, name in names if key not in rules.NOTED], rows=rows, detail_label=it_assets.detail_label,
        number_key="property_number" if "property_number" in dict(names) else "new_property_code", pagination=pagination, filters=filters, has_filters=rules.has_filters(filters), options=it_assets.filter_options(filters)))
    response.headers["Vary"] = "X-Requested-With"
    return response


@records_bp.route("/inventory-report", methods=["POST"])
@lab_custodian_required
def save_inventory_report():
    """Save the condition and/or remarks of one item, or the condition of the ticked ones. Answers what each item has now."""
    ids = list(dict.fromkeys(int(i) for i in request.form.getlist("asset") if i.isascii() and i.isdigit() and len(i) < 18))[:rules.MOST]
    values = it_assets.edit_values({key: request.form[key] for key in rules.NOTED if key in request.form})
    shown = {key: request.form[f"shown_{key}"] for key in values if f"shown_{key}" in request.form}
    if not ids or not values:
        return jsonify(error="Nothing to save."), 400
    wrong = rules.problems(values)
    if wrong:
        return jsonify(error=" ".join(wrong)), 400
    try:
        assets, changed, moved = rules.save(ids, values, current_user, shown)
        now = {asset.asset_id: {key: neat(getattr(asset, key) or "", key) for key in rules.NOTED} for asset in assets}
        if moved or not assets:
            db.session.rollback()
            return jsonify(error="This item was changed by someone else. The list now shows its latest values." if moved else "This item is no longer in the list.",
                           items=now), 409
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to save the inventory report.")
        return jsonify(error="Unable to save. Nothing was changed. Please try again."), 500
    if changed:
        condition_reminders.refresh(current_user)
    return jsonify(items=now, changed=changed)


@records_bp.route("/inventory-report/export")
@lab_custodian_required
def export_inventory_report():
    """The list as an Excel file, in the columns of the imported files with the present values."""
    filters = rules.list_filters(request.args)
    assets = rules.assets_query(filters).limit(sheets.EXPORT_ROWS + 1).all()
    if len(assets) > sheets.EXPORT_ROWS:
        flash(f"There are more than {sheets.EXPORT_ROWS:,} equipment items. Use the search or filters to export fewer.", "warning")
        return redirect(url_for("records.inventory_report"))
    names, found = rules.table(assets)
    rows = [row for _, row in found]
    kinds = {"acquisition_cost": "money", "description": "long", "remarks": "long"}
    columns = [Column(key, name, kinds.get(key, "long" if any(len(str(row.get(key) or "")) > 60 for row in rows) else "text"),
                      width=44 if key == "description" else 32 if kinds.get(key) == "long" else 22) for key, name in names]
    body = sheets.workbook(rules.PANEL, columns, rows)
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"inventory report (XLSX), {len(rows)} record(s)")
    db.session.commit()
    return transfer_history.exported(sheets.download(body, "inventory-report"), rules.PANEL, len(rows),
                                     lambda: transfer_history.used(filters, it_assets.filter_options(filters)))
