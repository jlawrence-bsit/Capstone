"""Laboratory Custodian: Transfer Report.

Transferring equipment of a laboratory (from its page, a PC's page or an item's page) with the form of who released and received it, the list of the
transfers (live search, filters, pages and Excel file), one report, and its printable accountability form. The rules live in
services/lab_custodian/equipment_transfers.py.
"""
from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user

from database.connection import db
from database.models import EquipmentTransfer
from services.lab_custodian import asset_imports, cleaning_schedules, it_assets, serviceable_life_reminders
from services.lab_custodian import equipment_transfers as rules
from services.shared import audit, listing, record_print, sheets, transfer_history
from services.shared.sheets import Column

from users.shared.records_blueprint import records_bp
from .it_assets import _no_store, _origin, lab_custodian_required

NAV = "equipment_transfers"


def _get_transfer(transfer_id):
    found = db.session.get(EquipmentTransfer, transfer_id) if rules.ready() else None
    if found is None:
        abort(404)
    return found


def _ids(name):
    return list(dict.fromkeys(int(i) for i in request.values.getlist(name) if i.isascii() and i.isdigit() and len(i) < 18))


# ------------------------------------------------------------------ the list
@records_bp.route("/transfer-report")
@lab_custodian_required
def equipment_transfers():
    ready, filters = rules.ready(), rules.list_filters(request.args)
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = _no_store(render_template(
        "lab_custodian/_equipment_transfer_results.html" if partial else "lab_custodian/equipment_transfers.html", nav=NAV,
        pagination=listing.page_of(rules.transfers_query(filters)) if ready else None, filters=filters,
        has_filters=any(filters.values()), options=rules.filter_options(filters) if ready else {"location": []}))
    response.headers["Vary"] = "X-Requested-With"
    return response


@records_bp.route("/transfer-report/export")
@lab_custodian_required
def export_equipment_transfers():
    """The list as an Excel file, one row for each item."""
    filters = rules.list_filters(request.args)
    found = rules.transfers_query(filters).limit(sheets.EXPORT_ROWS + 1).all() if rules.ready() else []
    rows = [{"report": t.report_number, "day": t.transferred_on, "number": i.property_number, "description": i.description, "acquired": i.acquired,
             "cost": i.acquisition_cost, "accountable": i.accountable_person, "condition": i.condition, "from": t.from_place, "from_pc": i.from_pc,
             "to": t.to_place, "to_pc": i.to_pc, "reason": t.reason, "released": t.released_by, "received": t.received_by,
             "approved": t.approved_by, "by": t.created_by_name} for t in found for i in t.items]
    if len(rows) > sheets.EXPORT_ROWS:
        flash(f"There are more than {sheets.EXPORT_ROWS:,} equipment items. Use the search or filters to export fewer.", "warning")
        return redirect(url_for("records.equipment_transfers"))
    columns = [Column("report", "Report Number", width=18), Column("day", "Date Transferred", "date", width=16), Column("number", "Property Number", width=22),
               Column("description", "Description", "long", width=44), Column("acquired", "Acquisition Date", width=16), Column("cost", "Acquisition Cost", "money", width=18),
               Column("accountable", "Accountable Person", width=28), Column("condition", "Condition", width=18), Column("from", "Transferred From", width=22),
               Column("from_pc", "Previous PC Number", width=14), Column("to", "Transferred To", width=22), Column("to_pc", "New PC Number", width=14),
               Column("reason", "Reason for Transfer", "long", width=36), Column("released", "Released By", width=26), Column("received", "Received By", width=26),
               Column("approved", "Approved By", width=26), Column("by", "Recorded By", width=26)]
    body = sheets.workbook("Transfer Report", columns, rows)
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"transfer report (XLSX), {len(rows)} record(s)")
    db.session.commit()
    return transfer_history.exported(sheets.download(body, "transfer-report"), rules.PANEL, len(rows),
                                     lambda: transfer_history.used(filters, rules.filter_options(filters), "Date Transferred"))


# ------------------------------------------------------------------ one report
@records_bp.route("/transfer-report/<int:transfer_id>")
@lab_custodian_required
def equipment_transfer(transfer_id):
    back = request.args.get("back", "")
    return _no_store(render_template(
        "lab_custodian/equipment_transfer.html", nav=NAV, transfer=_get_transfer(transfer_id),
        back_url=url_for("records.equipment_transfers") + (f"?{back}" if back and not back.startswith(("/", "http")) else "")))


@records_bp.route("/transfer-report/<int:transfer_id>/print")
@lab_custodian_required
def equipment_transfer_form(transfer_id):
    """The accountability form of a transfer, to print or save as PDF, with the places for the signatures."""
    transfer = _get_transfer(transfer_id)
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"accountability form of transfer {transfer.report_number}")
    db.session.commit()
    return _no_store(render_template("lab_custodian/equipment_transfer_print.html", transfer=transfer, money=it_assets.money, **record_print.page_context()))


# ------------------------------------------------------------------ the form
def _opened_from(lab, items):
    """(hidden fields that keep where the form was opened from, the Back address, its name)."""
    if request.values.get("opened") != "item" or len(items) != 1:
        return {}, url_for("records.laboratory", lab_id=lab.lab_id), lab.name
    origin, back = _origin(), request.values.get("back", "")
    kept, id_ = {"opened": "item", **(origin[0] if origin else {}), **({"back": back} if back else {})}, items[0].asset.asset_id
    query = {key: value for key, value in kept.items() if key not in ("opened", "origin")}
    page = "records.maintenance_item" if kept.get("origin") == "maintenance" else "records.it_asset_details"
    return kept, url_for(page, asset_id=id_, **query), "Equipment Details"


@records_bp.route("/transfer-report/new", methods=["GET", "POST"])
@lab_custodian_required
@cleaning_schedules.follows_laboratories
def transfer_equipment():
    """Transfer the items of the chosen PCs of a laboratory (?pc=), or chosen items (?asset=)."""
    if not rules.ready():
        return redirect(url_for("records.laboratories"))
    from_lab = request.form.get("from_lab", type=int)
    lab, items = rules.items_of(_ids("asset"), from_lab) if request.values.get("asset") else rules.items_at(_ids("pc"))
    if not items:
        flash("There is no equipment to transfer here.", "info")
        return redirect(url_for("records.laboratory", lab_id=from_lab) if from_lab else url_for("records.laboratories"))
    choices, problems, status = rules.destinations(items, lab), [], 200
    values = {"transferred_on": it_assets.today().isoformat(), "to": "", **{key: "" for key, *_ in rules.TEXTS}}
    if request.method == "POST":
        values = rules.form_values(request.form)
        problems = rules.form_problems(values, choices, lab)
        if not problems:
            try:
                report = rules.transfer(_ids("asset"), lab.lab_id, values, current_user, asset_imports.acquired_on)
                transfer_id, count, place = report.transfer_id, len(report.items), report.to_place
                db.session.commit()
            except rules.TransferError as error:
                db.session.rollback()
                problems, status = [str(error)], 409
            except Exception:  # noqa: BLE001
                db.session.rollback()
                current_app.logger.exception("Unable to transfer equipment.")
                problems, status = ["Unable to save the transfer. Nothing was changed. Please try again."], 500
            else:
                serviceable_life_reminders.refresh(current_user)
                flash(f"{count} item{'s' if count != 1 else ''} transferred to {place}.", "success")
                return redirect(url_for("records.equipment_transfer", transfer_id=transfer_id))
            rules.labs.forget_records()
            lab, items = rules.items_of(_ids("asset"), from_lab)
            if not items:
                flash(problems[0], "error")
                return redirect(url_for("records.laboratory", lab_id=from_lab) if from_lab else url_for("records.laboratories"))
            choices = rules.destinations(items, lab)
        else:
            status = 400
    kept, back_url, back_label = _opened_from(lab, items)
    return _no_store((render_template(
        "lab_custodian/equipment_transfer_form.html", nav="maintenance" if kept.get("origin") == "maintenance" else "laboratories",
        panel="IT Maintenance" if kept.get("origin") == "maintenance" else "Laboratory Management", lab=lab, items=items, values=values,
        choices=[[place.name, place.note, not place.fits] for place in choices], statuses=rules.statuses(items, lab),
        problems=problems, kept=kept, back_url=back_url, back_label=back_label, today=it_assets.today().isoformat(),
        name_longest=rules.NAME_LONGEST, reason_longest=rules.REASON_LONGEST, place_longest=rules.PLACE_LONGEST), status))
