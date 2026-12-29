"""Delivery and Acquisition in Excel (Supply and Property Officer): export the list, import an edited file (preview,
then confirm), and the items file of one record's form. The rules and the import itself are in users/procurement_officer/excel_files.py,
which the Procurement Officer's exports also use."""

from flask import abort, g, jsonify, request

from auth.authentication import property_officer_required
from users.procurement_officer.excel_files import (DELIVERY_COLUMNS, ITEM_COLUMNS, ITEM_HELP, IMPORT_ENABLED, KINDS, Column, _confirm,
                                                   _delivery_rows, _export, _import, import_required)
from services.property_manager import delivery as delivery_rules
from services.shared import sheets, transfer_history

from . import property_bp
from .delivery_acquisition import get_record


@property_bp.route("/delivery-acquisition/export")
@property_officer_required
def export_deliveries():
    filters = delivery_rules.list_filters(request.args)
    records = delivery_rules.records_query(filters).limit(sheets.MAX_ROWS + 1).all()
    info = {**KINDS["deliveries"],
            "filters": lambda: transfer_history.used(filters, delivery_rules.filter_options(filters), "Expected Delivery")}
    if not IMPORT_ENABLED:  # a plain list
        info = {**info, "help": None, "columns": [Column(c.key, c.label, c.kind, c.width) for c in DELIVERY_COLUMNS
                                                  if c.key != "item_id"]}
    return _export(info, _delivery_rows(records), len(records))


@property_bp.route("/delivery-acquisition/import", methods=["GET", "POST"])
@property_officer_required
@import_required
def import_deliveries():
    return _import("deliveries")


@property_bp.route("/delivery-acquisition/import/confirm", methods=["POST"])
@property_officer_required
@import_required
def confirm_deliveries():
    return _confirm("deliveries")


# ------------------------------------------------------------------ the items of one record, inside its form
@property_bp.route("/delivery-acquisition/items/template")
@property_officer_required
@import_required
def items_template():
    """An empty items file, or the saved items of ?record=<id>."""
    record_id = request.args.get("record", type=int)
    items = get_record(record_id).items if record_id else []
    rows = [{"item_name": i.item_name, "item_quantity": i.quantity, "item_unit": i.unit, "item_unit_cost": i.unit_cost,
             "item_aip_reference_number": i.aip_reference_number} for i in items]
    return sheets.download(sheets.workbook("Items", ITEM_COLUMNS, rows, ITEM_HELP), "delivery-items")


@property_bp.route("/delivery-acquisition/items/read", methods=["POST"])
@property_officer_required
@import_required
def read_items():
    """The rows of an items file, for delivery.js to put in the form. Nothing is saved here."""
    g.audit_logged = True
    storage = request.files.get("file")
    if storage is None or not storage.filename:
        abort(400)
    try:
        rows, problems = sheets.read(storage, "Items", ITEM_COLUMNS)
    except sheets.SheetError as error:
        return jsonify(error=str(error)), 400
    items = []
    for row in rows:
        quantity = delivery_rules._int(row["item_quantity"])
        if quantity is None and row["item_quantity"]:
            problems.append(f"Row {row['row']}: “{row['item_quantity'][:30]}” is not a whole number.")
        unit_cost = delivery_rules._cost(row.get("item_unit_cost")) if row.get("item_unit_cost") else None
        if unit_cost is None and row.get("item_unit_cost"):
            problems.append(f"Row {row['row']}: “{row['item_unit_cost'][:30]}” is not a Unit Cost.")
        items.append({"name": delivery_rules._squash(row["item_name"])[:200], "unit": delivery_rules._squash(row["item_unit"])[:30],
                      "quantity": "" if quantity is None else quantity,
                      "unit_cost": delivery_rules.cost_text(unit_cost),
                      "aip_reference_number": delivery_rules._squash(row.get("item_aip_reference_number"))[:50]})
    return jsonify(items=items, problems=problems[:5])
