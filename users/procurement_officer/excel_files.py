"""Export to Excel, edit, import: delivery records and the items of one record. Proposals and events can be exported only.
The delivery routes are the Supply and Property Officer's (users/property_manager/delivery_excel_files.py); the helpers are here.

An import adds and updates, and never deletes. A row with an ID updates that record; a row without one adds a record.
Nothing is saved until the preview is confirmed, and then everything is saved together or not at all. The values go
through the same rules as the form (services/delivery.parse_form).
"""
import base64
import hashlib
import json
from datetime import date
from functools import wraps

from flask import abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from werkzeug.datastructures import MultiDict

from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import DeliveryRecord
from services.shared import audit, sheets, transfer_history
from services.property_manager import delivery as delivery_rules
from services.procurement_officer import event_schedule as event_rules
from services.procurement_officer import proposals as proposal_rules
from services.shared.sheets import Column

from . import procurement_bp, proposal_management as proposals, event_schedule as schedule

# False: no Import button on Delivery and Acquisition, its import pages answer "not found", and the exported file has no
# Instructions sheet and no Item ID column (an import needs them).
IMPORT_ENABLED = False

MAX_ERRORS_SHOWN = 50

DELIVERY_COLUMNS = (
    Column("code", "Delivery ID", width=15, required=True),
    Column("category", "Category Name", width=24, required=True),
    Column("expected_date", "Expected Delivery Date", "date", 17),
    Column("remarks", "Remarks", "long", 34),
    Column("item_id", "Item ID", width=10),
    Column("item_name", "Particulars", width=32, required=True),
    Column("item_quantity", "Qty", "number", 12, required=True, high=delivery_rules.MAX_QUANTITY),
    Column("item_unit", "Unit", width=13, required=True),
    Column("item_unit_cost", "Unit Cost", "money", 14),
    Column("item_total", "Total", "money", 16, info=True),
    Column("item_aip_reference_number", "AIP Ref. No.", width=16),
    Column("delivered", "Delivered", "number", 12, info=True),
    Column("remaining", "Remaining", "number", 12, info=True),
    Column("status", "Status", width=19, info=True),
)
DELIVERY_HELP = (
    ("How to use this file", (
        "Change the rows on the Deliveries sheet, save the file, then use Import on the Delivery and Acquisition page. "
        "You will see every change before anything is saved.",
        "Each row is one item. The rows of one record have the same Delivery ID.",
        "Grey columns (Total, Delivered, Remaining, Status) are for information only. Changes there are ignored.",
    )),
    ("To update a record", (
        "Keep its Delivery ID and Item ID as they are. The category, date and remarks can be changed.",
        "Category, date and remarks belong to the whole record, so changing them on one of its rows is enough. "
        "To clear the date or the remarks, empty them on every row of the record.",
        "The items of a saved record cannot be changed, and items cannot be added to it.",
    )),
    ("To add a new record", (
        "Add one row per item and leave the Delivery ID and Item ID empty. The Delivery ID is given automatically.",
        "Rows with the same category and expected date become one record.",
    )),
    ("Good to know", (
        "Removing a row does not delete anything. Delete records and items in the system.",
        "Type dates as year-month-day, for example 2027-03-05.",
    )),
)

ITEM_COLUMNS = (
    Column("item_name", "Particulars", width=44, required=True),
    Column("item_quantity", "Qty", "number", 14, required=True, high=delivery_rules.MAX_QUANTITY),
    Column("item_unit", "Unit", width=18, required=True),
    Column("item_unit_cost", "Unit Cost", "money", 16),
    Column("item_aip_reference_number", "AIP Ref. No.", width=18),
)
ITEM_HELP = (
    ("How to use this file", (
        "List one item per row on the Items sheet: its particulars, quantity and unit (for example Piece, Box or Ream), "
        "and if known its unit cost and AIP Ref. No. The Total is worked out in the system.",
        "Save the file, then use Import in the Items List of the delivery record.",
        "An item that is already in the list (same particulars and unit) gets the quantity, unit cost and AIP Ref. No. "
        "from the file. Others are added.",
        f"A record can have at most {delivery_rules.MAX_ROWS} items.",
    )),
)

PROPOSAL_COLUMNS = (
    Column("code", "Proposal No.", width=18),
    Column("name", "Proposal Name", width=44),
    Column("event_code", "Event ID", width=16),
    Column("event", "Event Title", width=38),
    Column("office", "Current Office", width=30),
    Column("updated", "Last Update", width=24),
)
EVENT_COLUMNS = (
    Column("code", "Event ID", width=16),
    Column("title", "Event Title", width=36),
    Column("description", "Event Description", "long", 44),
    Column("start", "Start Date", "date", 14),
    Column("end", "End Date", "date", 14),
    Column("lead", "Lead Days", "number", 11),
    Column("reminders", "Reminders", "long", 40),
    Column("deadline", "Submission Deadline", "date", 17),
    Column("status", "Status", width=13),
)


@procurement_bp.app_context_processor
def _import_switch():
    return {"delivery_import_enabled": IMPORT_ENABLED}


# Off for now: no Export buttons on Program & Activity Schedule and Proposal Management (their lists and details
# pages, the Archive's included). The export routes still work. Set to True to bring the buttons back.
# Only the Procurement Officer's pages: the Supply and Property Officer's delivery pages keep theirs.
# Their Import & Export History (users/procurement_officer/activity_and_notifications.py) is shown only while this is on.
EXPORTS_SHOWN = False


@procurement_bp.context_processor
def _export_switch():
    return {"procurement_exports": EXPORTS_SHOWN}


@procurement_bp.app_context_processor  # My Profile has the same sidebar
def _history_switch():
    return {"procurement_transfers": EXPORTS_SHOWN}


def import_required(view):
    """For the pages that exist only while importing is on."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not IMPORT_ENABLED:
            abort(404)
        return view(*args, **kwargs)
    return wrapped


# ------------------------------------------------------------------ what an import would do
class Plan:
    """entries: what the preview lists. jobs: the same changes, ready to save. errors: reasons it cannot be saved."""

    def __init__(self):
        self.entries, self.jobs, self.errors, self.unchanged = [], [], [], 0

    def add(self, entry, job):
        self.entries.append(entry)
        self.jobs.append(job)

    def count(self, kind):
        return sum(entry["kind"] == kind for entry in self.entries)

    def digest(self):
        """Equal only while the import would still make exactly the changes that were shown."""
        return hashlib.sha256(json.dumps(self.entries, sort_keys=True).encode()).hexdigest()


def _entry(kind, title, name, lines, note=""):
    return {"kind": kind, "title": title, "name": name, "lines": lines, "note": note}


def _line(label, new, old=None):
    """One line of the preview. With `old`, the value changes from old to new."""
    return {"label": label, "old": old, "new": new}


def _same_text(value):
    return (value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _show_date(iso):
    try:
        return date.fromisoformat(iso).strftime("%b %d, %Y")
    except (TypeError, ValueError):
        return iso or "None"


def _short(value, longest=160):
    text = " ".join((value or "").split())
    return "None" if not text else text if len(text) <= longest else text[:longest - 1].rstrip() + "…"


def _row_numbers(rows):
    numbers = [row["row"] for row in rows]
    if len(numbers) == 1:
        return f"Row {numbers[0]}"
    if numbers[-1] - numbers[0] == len(numbers) - 1:
        return f"Rows {numbers[0]}–{numbers[-1]}"
    return f"Rows {', '.join(map(str, numbers[:6]))}{' and others' if len(numbers) > 6 else ''}"


# ------------------------------------------------------------------ delivery records
RECORD_FIELDS = ("category", "expected_date", "remarks")


def _saved_fields(record):
    return {"category": record.category, "remarks": record.remarks or "",
            "expected_date": record.expected_date.isoformat() if record.expected_date else ""}


def _clean_field(key, value):
    return _same_text(value) if key in ("remarks", "expected_date") else delivery_rules._squash(value)


def _delivery_rows(records):
    return [{
        "code": record.delivery_code, "category": record.category,
        "expected_date": record.expected_date, "remarks": record.remarks, "item_id": str(item.item_id),
        "item_name": item.item_name, "item_quantity": item.quantity, "item_unit": item.unit,
        "item_unit_cost": item.unit_cost, "item_total": item.total_cost, "item_aip_reference_number": item.aip_reference_number,
        "delivered": item.delivered_quantity, "remaining": item.remaining_quantity,
        "status": delivery_rules.status_label(record.status),
    } for record in records for item in record.items]


def _delivery_groups(rows):
    """The rows of each record, together: [(Delivery ID or "", [rows])]. New records are told apart by category and
    expected date; a date typed on only some of the rows still counts for all of them."""
    groups, last = {}, None
    for row in rows:
        code = row["code"].replace(" ", "").upper()
        category, on = (delivery_rules._squash(row.get(key, "")).casefold() for key in RECORD_FIELDS[:2])
        if code:
            key = code
        elif category:
            key, undated = (category, on), (category, "")
            if not on:
                key = next((k for k in reversed(groups) if isinstance(k, tuple) and k[:1] == key[:1]), key)
            elif undated in groups and key not in groups:
                groups = {key if k == undated else k: members for k, members in groups.items()}
        else:
            key = last if last is not None else ("", "")  # only an item: it belongs to the record above it
        groups.setdefault(key, []).append(row)
        last = key
    return [(key if isinstance(key, str) else "", members) for key, members in groups.items()]


def _record_fields(members, saved, problems):
    """Category, date and remarks of a record. They repeat on each of its rows, so a value changed on one row
    counts for all of them, and two different new values are a mistake."""
    fields = {}
    for key in RECORD_FIELDS:
        typed = [_clean_field(key, row[key]) for row in members if key in row]
        old = _clean_field(key, saved[key]) if saved else ""
        new = {}  # the same name in other capitals is not a different value
        for value in typed:
            if value and value != old:
                new.setdefault(value.casefold(), value)
        new = list(new.values())
        if len(new) > 1:
            problems.append(f"{delivery_rules.FIELDS[key][0]} differs between the rows of this record "
                            f"({', '.join(f'“{_short(value, 40)}”' for value in new[:3])}). Use the same one on each row.")
        if new:
            fields[key] = new[0]
        else:
            fields[key] = "" if typed and not any(typed) else old  # emptied on every row, or not changed
    return fields


def _record_items(members, record, problems):
    """[(key, name, quantity, unit, unit cost, AIP Ref. No.)]: every saved item, as it is or as the file has it, then the
    new ones."""
    saved = {str(item.item_id): item for item in record.items} if record else {}
    members = [row for row in members if any(row.get(k) for k in ITEM_FIELDS[1:] + ("item_id",))]
    from_file, new = {}, []
    for row in members:
        item_id = row.get("item_id", "")
        if item_id and item_id not in saved:
            problems.append(f"Row {row['row']}: Item ID {item_id[:20]} is not an item of this record.")
        elif item_id in from_file:
            problems.append(f"Row {row['row']}: Item ID {item_id} is used twice.")
        elif item_id:
            from_file[item_id] = row
    for row in members:
        if row.get("item_id"):
            continue
        same = tuple(delivery_rules._squash(row[key]).casefold() for key in ("item_name", "item_unit"))
        match = next((i for i, item in saved.items() if i not in from_file
                      and (item.item_name.casefold(), (item.unit or "").casefold()) == same), None)
        if match:
            from_file[match] = row
        else:
            new.append(row)

    def values(row):
        return tuple(row.get(key, "") for key in ITEM_FIELDS[1:])
    items = [(f"i{i}", *(values(from_file[i]) if i in from_file else _saved_item(item))) for i, item in saved.items()]
    return items + [(f"n{row['row']}", *values(row)) for row in new]


ITEM_FIELDS = ("item_key", "item_name", "item_quantity", "item_unit", "item_unit_cost", "item_aip_reference_number")


def _saved_item(item):
    return (item.item_name, str(item.quantity), item.unit or "", delivery_rules.cost_text(item.unit_cost),
            item.aip_reference_number or "")


def _is_unchanged(record, old, fields, items):
    """Checked before the rules, so that an older record that breaks a newer rule can stay in the file."""
    def cost(value):
        amount = delivery_rules._cost(value) if value else None
        return value if value and amount is None else amount
    return len(items) == len(record.items) and all(fields[k] == _clean_field(k, old[k]) for k in RECORD_FIELDS) and all(
        (name, quantity, unit, cost(unit_cost), _same_text(aip)) == (
            _same_text(item.item_name), str(item.quantity), _same_text(item.unit), item.unit_cost, _same_text(item.aip_reference_number))
        for (_, name, quantity, unit, unit_cost, aip), item in zip(items, record.items))


def _delivery_changes(record, old, cleaned):
    lines = []
    for key in RECORD_FIELDS:
        value = cleaned["fields"][key]
        value = value.isoformat() if isinstance(value, date) else value or ""
        if _clean_field(key, old[key]) != _clean_field(key, value):
            show = _show_date if key == "expected_date" else _short
            lines.append(_line(delivery_rules.FIELDS[key][0], show(value), show(old[key])))
        else:
            # Not changed: keep exactly what is saved (an older record can differ in spaces or line breaks).
            cleaned["fields"][key] = getattr(record, key)
    for row in cleaned["items"]:
        item, amount = row["item"], delivery_rules._amount(row["quantity"], row["unit"])
        if item is None:
            lines.append(_line("New item", f"{row['name']}, {amount}"))
        else:
            if (item.item_name, item.quantity, item.unit) != (row["name"], row["quantity"], row["unit"]):
                before = delivery_rules._amount(item.quantity, item.unit)
                if item.item_name != row["name"]:
                    lines.append(_line("Item", f"{row['name']}, {amount}", f"{item.item_name}, {before}"))
                else:
                    lines.append(_line(item.item_name, amount, before))
            if item.unit_cost != row["unit_cost"]:
                lines.append(_line(f"{row['name']}: Unit Cost", delivery_rules.peso(row["unit_cost"]) or "—",
                                   delivery_rules.peso(item.unit_cost) or "—"))
            if item.aip_reference_number != row["aip_reference_number"]:
                lines.append(_line(f"{row['name']}: AIP Ref. No.", row["aip_reference_number"] or "—", item.aip_reference_number or "—"))
    return lines


def _delivery_twin(cleaned):
    """The Delivery ID of a record that is the same in every way: the file was probably imported before."""
    def listing(items):
        return sorted((name.casefold(), quantity, (unit or "").casefold()) for name, quantity, unit in items)
    wanted = listing((row["name"], row["quantity"], row["unit"]) for row in cleaned["items"])
    same = {key: cleaned["fields"][key] for key in RECORD_FIELDS[:3]}
    for record in DeliveryRecord.query.filter_by(is_deleted=False, **same).limit(50):
        if listing((i.item_name, i.quantity, i.unit) for i in record.items) == wanted:
            return record.delivery_code
    return None


def plan_deliveries(rows, lock=False):
    plan, groups = Plan(), _delivery_groups(rows)
    codes = [code for code, _ in groups if code]
    found = {r.delivery_code: r.record_id for r in DeliveryRecord.query.filter(DeliveryRecord.delivery_code.in_(codes))}
    if lock:  # always in the same order, so that two imports cannot wait for each other
        for record_id in sorted(found.values()):
            delivery_rules.lock_record(record_id)
    for code, members in groups:
        record = db.session.get(DeliveryRecord, found[code]) if code in found else None
        where = _row_numbers(members) + (f" ({code[:30]})" if code else "")
        if code and record is None:
            plan.errors.append(f"{where}: this Delivery ID does not exist. Leave it empty to add a new record.")
            continue
        if record is not None and record.is_deleted:
            plan.errors.append(f"{where}: this delivery record is in the Archive. Restore it first, or leave the "
                               "Delivery ID empty to add a new record.")
            continue
        problems, old = [], _saved_fields(record) if record else None
        fields = _record_fields(members, old, problems)
        items = _record_items(members, record, problems)
        if record and not problems and _is_unchanged(record, old, fields, items):
            plan.unchanged += 1
            continue
        if record and not problems and not _is_unchanged(record, old, {k: _clean_field(k, old[k]) for k in RECORD_FIELDS}, items):
            # services/delivery.parse_form keeps the saved items: say so instead of leaving the change out silently.
            problems.append("The items of a saved record cannot be changed, and items cannot be added to it.")
        if not problems:
            form = MultiDict(fields)
            for item in items:
                for field, value in zip(ITEM_FIELDS, item):
                    form.add(field, value)
            _, cleaned, problems = delivery_rules.parse_form(form, record)
        if problems:
            plan.errors += [p if p.startswith("Row ") else f"{where}: {p}" for p in problems]
        elif record:
            lines = _delivery_changes(record, old, cleaned)
            if lines:
                plan.add(_entry("update", code, record.category, lines), (record, cleaned))
            else:
                plan.unchanged += 1
        else:
            plan.add(_new_delivery_entry(cleaned), (None, cleaned))
    return plan


def _new_delivery_entry(cleaned):
    data, twin = cleaned["fields"], _delivery_twin(cleaned)
    lines = []
    if data["expected_date"]:
        lines.append(_line("Expected Delivery Date", _show_date(data["expected_date"].isoformat())))
    if data["remarks"]:
        lines.append(_line("Remarks", _short(data["remarks"])))
    lines += [_line("Item", f"{i['name']}, {delivery_rules._amount(i['quantity'], i['unit'])}") for i in cleaned["items"]]
    return _entry("add", "New record", data["category"], lines,
                  f"{twin} already has the same details. Importing this adds it again." if twin else "")


def save_deliveries(plan):
    for record, cleaned in plan.jobs:
        if record is None:
            delivery_rules.create_record(cleaned, current_user)
        else:
            delivery_rules.update_record(record, cleaned, current_user)


# ------------------------------------------------------------------ events (export only)
def _event_row(event):
    return {
        "code": event.event_code, "title": event.event_title, "description": event.event_description,
        "start": event.start_date, "end": event.end_date, "lead": event.proposal_lead_days,
        "reminders": ", ".join(event_rules.offset_label(s.days_offset) for s in event.notification_schedules),
        "deadline": event_rules.submission_deadline(event.start_date, event.proposal_lead_days),
        "status": schedule._row(event)["status_label"],
    }


# ------------------------------------------------------------------ the import
KINDS = {
    "deliveries": {
        "sheet": "Deliveries", "columns": DELIVERY_COLUMNS, "help": DELIVERY_HELP, "plan": plan_deliveries,
        "save": save_deliveries, "noun": "delivery record", "id_label": "Delivery ID", "name_label": "Category Name",
        "heading": "Delivery and Acquisition", "nav": "delivery_acquisition", "back": "property.delivery_acquisition",
        "export": "property.export_deliveries", "start": "property.import_deliveries",
        "confirm": "property.confirm_deliveries", "action": "PROCUREMENT_DELIVERIES_IMPORTED", "stem": "delivery-records",
    },
}


def _count(n, noun):
    return f"{n:,} {noun}{'s' if n != 1 else ''}"


def _export(info, rows, records):
    """Download the rows as an Excel file, or explain why not."""
    if len(rows) > sheets.MAX_ROWS:
        flash(f"There are more than {sheets.MAX_ROWS:,} rows. Use the search or filters to export fewer records.", "warning")
        return redirect(url_for(info["back"]))
    body = sheets.workbook(info["sheet"], info["columns"], rows, info.get("help"))
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"{info['noun']}s (XLSX), {records} record(s)")
    db.session.commit()
    return transfer_history.exported(sheets.download(body, info["stem"]), info["heading"], records, info.get("filters", ()))


def _page(kind, plan=None, token=None, file_name=None, status_code=200):
    g.audit_logged = True  # checking a file changes nothing, so it is not audited activity
    info = KINDS[kind]
    return render_template(
        "procurement_officer/sheet_import.html", nav=info["nav"], info=info, plan=plan, token=token, file_name=file_name,
        errors_shown=MAX_ERRORS_SHOWN, max_mb=sheets.MAX_FILE_BYTES // (1024 * 1024),
    ), status_code


def _preview(kind, rows, file_name, problems=(), body=""):
    """body: the uploaded file in base64, kept for Import & Export History."""
    plan = KINDS[kind]["plan"](rows)
    plan.errors[:0] = problems
    token = None
    if plan.entries and not plan.errors:
        token = sheets.hold(current_user.id, kind, {"rows": rows, "name": file_name, "digest": plan.digest(), "body": body})
    return _page(kind, plan, token, file_name, 400 if plan.errors else 200)


def _import(kind):
    """The import page, or the preview of an uploaded file."""
    if request.method == "GET":
        return _page(kind)
    storage = request.files.get("file")
    if storage is None or not storage.filename:
        flash("Choose the Excel file to import.", "error")
        return _page(kind, status_code=400)
    info = KINDS[kind]
    try:
        rows, problems = sheets.read(storage, info["sheet"], info["columns"])
    except sheets.SheetError as error:
        flash(str(error), "error")
        return _page(kind, status_code=400)
    storage.stream.seek(0)
    return _preview(kind, rows, storage.filename[-120:], problems, base64.b64encode(storage.stream.read()).decode("ascii"))


def _confirm(kind):
    info = KINDS[kind]
    held = sheets.claim(current_user.id, kind, request.form.get("token", ""))
    if held is None:
        g.audit_logged = True
        flash("This import was already saved or has expired. Import the file again if it is still needed.", "warning")
        return redirect(url_for(info["start"]))
    try:
        plan = info["plan"](held["rows"], lock=True)
        if plan.errors or plan.digest() != held["digest"]:
            db.session.rollback()
            flash("Some records changed after the preview. Nothing was saved yet. Check the updated preview below.", "warning")
            return _preview(kind, held["rows"], held["name"], body=held.get("body", ""))
        added, updated = plan.count("add"), plan.count("update")
        info["save"](plan)
        done = " and ".join(filter(None, (added and f"added {_count(added, info['noun'])}",
                                          updated and f"updated {_count(updated, info['noun'])}")))
        audit.log_event(info["action"], category="USER", remarks=f"Imported “{held['name']}”: {done}.")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        g.audit_logged = True
        current_app.logger.exception("Unable to import %s.", kind)
        flash("Unable to import the file. Nothing was saved. Please try again.", "error")
        return redirect(url_for(info["start"]))
    transfer_history.imported(info["heading"], held["name"], base64.b64decode(held.get("body", "")), len(held["rows"]), added, updated, plan.count("same"))
    flash(f"Import complete: {done}.", "success")
    return redirect(url_for(info["back"]))


@procurement_bp.route("/proposals/export")
@procurement_officer_required
def export_proposals():
    filters = proposals._filters()
    found = proposals._query(filters).limit(sheets.MAX_ROWS + 1).all()
    rows = [{"code": proposal.proposal_code, "name": name, "event_code": event.event_code, "event": event.event_title,
             "office": office.office_name, "updated": proposal_rules.format_short(proposal.tracked_at)}
            for proposal, event, office, name in found]
    info = {"sheet": "Proposals", "columns": PROPOSAL_COLUMNS, "noun": "proposal", "stem": "proposals",
            "back": "procurement.proposal_management", "heading": "Proposal Management",
            "filters": lambda: transfer_history.used(filters, proposals._filter_options(filters), "Last Update")}
    return _export(info, rows, len(rows))


@procurement_bp.route("/events/export")
@procurement_officer_required
def export_events():
    filters = schedule._list_filters()
    events = schedule._list_query(filters).limit(sheets.MAX_ROWS + 1).all()
    info = {"sheet": "Events", "columns": EVENT_COLUMNS, "noun": "event", "stem": "events",
            "back": "procurement.program_activity_schedule", "heading": "Program & Activity Schedule",
            "filters": lambda: transfer_history.used(filters, schedule._filter_options(filters), "Event Date")}
    return _export(info, [_event_row(event) for event in events], len(events))
