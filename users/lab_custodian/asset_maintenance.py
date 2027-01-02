"""Laboratory Custodian: IT Maintenance.

The list of every item on a schedule, Scheduling (which equipment is maintained, and how often), recording a maintenance as
done, and the history of what was done. The rules are in
services/lab_custodian/asset_maintenance.py.
"""
from urllib.parse import urlencode

from flask import abort, current_app, flash, get_flashed_messages, get_template_attribute, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from werkzeug.datastructures import MultiDict

from database.connection import db
from database.models import ItAsset, MaintenanceRecord, MaintenanceSchedule
from services.lab_custodian import asset_maintenance as rules
from services.shared import audit, deleted_records, listing, notification_view, sheets, transfer_history
from services.lab_custodian import cleaning_schedules, condition_reminders, equipment_disposal, it_assets, maintenance_components, maintenance_reminders
from services.lab_custodian import maintenance_scheduling as scheduling
from services.shared.sheets import Column

from users.shared.records_blueprint import records_bp
from .it_assets import _get_asset, _no_store, lab_custodian_required, maintenance_list, render_asset

NAV = "maintenance"
HISTORY = "maintenance_history"


@records_bp.app_context_processor
def _maintenance_badge():
    # Functions: only the pages that need them ask (the sidebar's number, and whether what is deleted goes to the Archive).
    return {"maintenance_attention": rules.attention, "keeps_deleted": deleted_records.ready}


def _render(page, status=200, **values):
    return _no_store((render_template(f"lab_custodian/{page}.html", rules=rules, **{"nav": NAV, **values}), status))


def _saved(what):
    try:
        db.session.commit()
        maintenance_reminders.refresh(current_user)
        condition_reminders.refresh(current_user)
        return True
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to save %s.", what)
        flash("Unable to save. Nothing was changed. Please try again.", "error")
        return False


def _chosen():
    """The ids of the ticked items (?asset= or the form's), each once."""
    ids = list(dict.fromkeys(request.values.getlist("asset", type=int)))
    if len(ids) > rules.MAX_ITEMS:
        abort(400)
    return ids


def _back(ids=()):
    """Where the form was opened from: the item's page (that of IT Maintenance or of IT Equipment Management, or the page of a PC
    in its laboratory), or the list with its search and filters."""
    origin, back = request.values.get("origin"), request.values.get("back", "")
    if origin == "asset" and len(ids) == 1:
        return url_for("records.it_asset_details", asset_id=ids[0])
    if origin == "maintenance" and len(ids) == 1:
        return url_for("records.maintenance_item", asset_id=ids[0], back=back or None)
    if origin == "station" and len(ids) == 1:
        station = _get_asset(ids[0]).station
        return url_for("records.view_lab_station", station_id=station.station_id) if station else url_for("records.it_asset_details", asset_id=ids[0])
    return maintenance_list() if back else url_for("records.maintenance", schedule=request.values.get("plan", type=int) or None)


def _from_item():
    """Whether a page was opened from an item in IT Maintenance: it stays in that panel."""
    return request.values.get("origin") == "maintenance"


def _item_page(asset):
    """The Back of a page about one item: {back_url, back_label}."""
    if _from_item():
        return {"back_url": _back([asset.asset_id]), "back_label": "IT Maintenance"}
    return {"back_url": url_for("records.it_asset_details", asset_id=asset.asset_id), "back_label": "Equipment Details"}


def _history_link():
    """What the links of an item's own Maintenance History keep: where it was opened from."""
    back = request.values.get("back")
    return {"origin": "maintenance" if _from_item() else "asset", **({"back": back} if back else {})}


def _history_page(asset):
    """An item's own history stays in the panel it was opened from: {nav, panel}."""
    if _from_item():
        return {"nav": NAV, "panel": "IT Maintenance"}
    if equipment_disposal.of(asset):
        return {"nav": "equipment_disposal", "panel": equipment_disposal.PANEL}
    return {"nav": "it_assets", "panel": "IT Equipment Management"}


def _solved(ids):
    """After saving: the page of what was maintained. Opened from a notification, its Back returns to that notification."""
    url, notice = _back(ids), notification_view.notice_back()
    return url + (("&" if "?" in url else "?") + urlencode({"notice": notice}) if notice else "")


# ------------------------------------------------------------------ the list: every item on a schedule
def _live(page, results, **values):
    """A page with live filters, or only its results when they change (static/js/live_filters.js)."""
    response = _render(results if request.headers.get("X-Requested-With") == "fetch" else page, **values)
    response.headers["Vary"] = "X-Requested-With"
    return response


@records_bp.route("/maintenance")
@lab_custodian_required
def maintenance():
    filters = rules.list_filters(request.args)
    pagination = listing.page_of(rules.items_query(filters))
    chosen = db.session.get(MaintenanceSchedule, filters["schedule"]) if filters["schedule"] else None  # from a link to one schedule
    return _live("maintenance", "_maintenance_items", pagination=pagination, filters=filters, has_filters=any(filters.values()),
                 kind=filters["kind"] or (rules.kind_of(chosen.name) if chosen else ""),
                 without=cleaning_schedules.waiting(), located=rules.any_location(), pc_numbers=rules.pc_numbers(), options=rules.item_options(filters),
                 pc_statuses=maintenance_components.pc_statuses([asset for asset, *_ in pagination.items]))


@records_bp.route("/maintenance/<int:schedule_id>")
@lab_custodian_required
def maintenance_details(schedule_id):
    """An old address: the items of one schedule are the list with that filter."""
    return redirect(url_for("records.maintenance", **{**request.args.to_dict(), "schedule": schedule_id}))


@records_bp.route("/maintenance/set-up", methods=["POST"])
@lab_custodian_required
def set_up_cleaning():
    """The items that were there before the first schedules: these are saved now, with their items."""
    try:
        added = cleaning_schedules.set_up(current_user)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to set up the maintenance schedules.")
        flash("Unable to save. Nothing was changed. Please try again.", "error")
        return redirect(url_for("records.maintenance"))
    if _saved("the maintenance schedules"):
        count = sum(added.values())
        flash(f"Maintenance scheduled for {count:,} item{'s' if count != 1 else ''}." if count else "No items without a schedule.",
              "success" if count else "info")
    return redirect(url_for("records.maintenance"))


@records_bp.route("/maintenance/items/<int:asset_id>")
@lab_custodian_required
def maintenance_item(asset_id):
    """An item opened from the list: the same page as in IT Equipment Management, inside this panel."""
    return render_asset(_get_asset(asset_id))


@records_bp.route("/maintenance/items/<int:asset_id>/history")
@lab_custodian_required
def maintenance_item_history(asset_id):
    """The maintenance history of one item, on a page of its own. Maintenance History (maintenance_records) has that of every item."""
    asset = db.session.get(ItAsset, asset_id) or abort(404)
    back = {**_item_page(asset), "back_label": "Equipment Details"}
    return _render("maintenance_item_history", asset=asset, kept=_history_link(),
                   pagination=listing.page_of(rules.records_query(rules.record_filters(MultiDict({"asset": asset_id})))), **_history_page(asset), **back)


@records_bp.route("/maintenance/items/<int:asset_id>/dates")
@lab_custodian_required
def maintenance_dates(asset_id):
    asset = db.session.get(ItAsset, asset_id) or abort(404)
    return _render("maintenance_dates", asset=asset, upkeep=rules.of(asset), counted=cleaning_schedules.dates_of(asset),
                   pagination=listing.page_of(cleaning_schedules.timeline(asset)), **_item_page(asset))


def _export(name, title, columns, query, row, back, used, page="IT Maintenance"):
    found = query.limit(sheets.MAX_ROWS + 1).all()
    if len(found) > sheets.MAX_ROWS:
        flash(f"There are more than {sheets.MAX_ROWS:,} rows. Use the search or filters to export fewer.", "warning")
        return redirect(back + (f"?{request.query_string.decode('latin-1')}" if request.query_string else ""))
    body = sheets.workbook(sheets.sheet_title(title, set()), columns, [row(item) for item in found])
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"{title.lower()} (XLSX), {len(found)} record(s)")
    db.session.commit()
    return transfer_history.exported(sheets.download(body, name), page, len(found), used)


@records_bp.route("/maintenance/export")
@lab_custodian_required
def export_maintenance():
    columns = [Column("number", "Property Number", width=22), Column("description", "Description", "long", width=44),
               Column("condition", "Condition", width=18), Column("name", "Maintenance", width=36), Column("every", "Interval", width=18),
               Column("last", "Last Maintenance", "date", width=18), Column("due", "Next Due", "date", width=16), Column("status", "Status", width=14)]
    if rules.any_location():
        columns.insert(2, Column("place", "Location", width=22))
    pcs, filters = rules.pc_numbers(), rules.list_filters(request.args)
    listed = [asset for asset, *_ in rules.items_query(filters).limit(sheets.MAX_ROWS)]
    conditions, overall = next(at for at, column in enumerate(columns) if column.key == "condition"), maintenance_components.pc_statuses(listed)
    if overall:
        columns.insert(conditions + 1, Column("pc_status", "PC Status", width=16))
    if any(asset.property_number in pcs for asset in listed):
        columns.insert(conditions, Column("pc", "PC Number", width=14))

    def row(found):
        asset, item, plan, last = found
        return {"number": asset.property_number, "description": asset.description, "place": asset.location, "pc": pcs.get(asset.property_number),
                "condition": asset.condition, "pc_status": overall.get(asset.asset_id, ("",))[0], "name": rules.name_for(asset, plan), "every": rules.every(plan.interval_months), "last": last, "due": item.next_due,
                "status": rules.STATUSES[rules.status_of(item.next_due, interval=plan.interval_months)]}
    return _export("it-maintenance", "IT Maintenance", columns, rules.items_query(filters), row, url_for("records.maintenance"),
                   lambda: transfer_history.used(filters, rules.item_options(filters)))


# ------------------------------------------------------------------ recording, and setting the schedule
def _items(ids):
    found = rules.items_query(ids=ids).all() if ids else []
    if not found:
        flash("Select at least one item first.", "warning")
    return found


@records_bp.route("/maintenance/record", methods=["GET", "POST"])
@lab_custodian_required
def record_maintenance():
    """For the chosen items (?asset=): one, or several that were ticked and share the date, condition, work done and remarks. Or for a
    maintenance (?plan= with whole=1, or due= from a notification): its items are listed then, laboratory by laboratory, and
    saved one at a time, each with its own condition and remarks. The components of PCs are assessed in the same form (maintenance_components)."""
    ids, listed, each = _chosen(), _chosen(), False
    background = request.headers.get("X-Requested-With") == "fetch"  # static/lab_custodian/maintenance_record.js
    plan_id = request.values.get("plan", type=int)
    if request.method == "GET" and not ids and plan_id:
        each = True
        listed = rules.ids_on(plan_id)
        ids = rules.ids_due(plan_id, listing.iso_date(request.args.get("due", "")))
        if not ids and request.args.get("due"):  # an old address: they were maintained since
            flash("These items are no longer due for maintenance.", "info")
            return redirect(_solved(()))
    elif request.method == "POST" and not request.form.get("listed"):
        only, saving = None, ids
    elif request.method == "POST":
        each = True
        listed = list(dict.fromkeys([int(i) for i in request.form.get("listed", "").split(",") if i.isascii() and i.isdigit()] + ids))[:rules.MAX_ITEMS]
        only = request.form.get("only", type=int)  # the button of one item
        saving = [only] if only in listed else listed if len(listed) == 1 else []
    back_url = notification_view.notice_back() or _back(listed)
    items = _items(listed)
    if not items:
        return redirect(back_url)
    problems, status, assessment = [], 200, None
    if request.method == "POST":
        values = rules.record_values(request.form, saving[0] if only and saving else None)
        problems = rules.record_problems(values) + ([] if saving else ["Record one item at a time: use its Mark as Done button."])
        if saving:
            maintenance_components.lock(saving)
            assets = [item[0] for item in items if item[0].asset_id in saving]
            assessment, wrong = maintenance_components.read(request.form, maintenance_components.stations_of(assets), values["condition"], f"_{only}" if only else "")
            problems += wrong
        if problems:
            db.session.rollback()
        if background and problems:
            return jsonify(error=" ".join(problems)), 422
        if not problems:
            saved = rules.save_records(saving, values, current_user, assessment)
            if _saved("a maintenance record"):
                if background:
                    due = get_template_attribute("lab_custodian/_maintenance.html", "due")
                    return jsonify(next_due=due(rules, rules.of(saved[0])["next_due"])) if saved else (jsonify(error="This item no longer exists."), 404)
                flash(f"Maintenance recorded for {len(saved)} item{'s' if len(saved) != 1 else ''}.", "success")
                return redirect(_solved(saving))
            if background:
                return jsonify(error=" ".join(get_flashed_messages())), 500
        items = _items(listed)
        if not items:
            return redirect(back_url)
        status = 400 if problems else 500
    else:
        values = {"done_on": it_assets.today().isoformat(), "condition": "", "remarks": "", "work_done": ""}
    each = each and len(items) > 1
    parts = None if each else maintenance_components.context(maintenance_components.stations_of([item[0] for item in items]), assessment)
    return _render("maintenance_record_form", status, items=items, each=each, parts=parts, notice=notification_view.notice_back(),
                   values=values, problems=problems, back_url=back_url,
                   back_query=request.values.get("back", ""), origin=request.values.get("origin", ""), plan_id=request.values.get("plan", type=int),
                   today=it_assets.today().isoformat())


@records_bp.route("/maintenance/record/components/<int:asset_id>")
@lab_custodian_required
def maintenance_components_of(asset_id):
    """The components of one PC among the items that are recorded one at a time (static/lab_custodian/maintenance_record.js)."""
    parts = maintenance_components.context(maintenance_components.stations_of([_get_asset(asset_id)]), suffix=f"_{asset_id}")
    if parts is None:
        abort(404)
    return _no_store((render_template("lab_custodian/_maintenance_components.html", parts=parts), 200))


@records_bp.route("/maintenance/assign", methods=["GET", "POST"])
@lab_custodian_required
def assign_maintenance():
    ids = _chosen()
    items = _items(ids)
    if not items:
        return redirect(_back())
    choices, problems, status = rules.schedule_choices(), [], 200
    current = {item.schedule_id if item else None for _, item, _, _ in items}
    values = {"schedule": str(current.pop() or "") if len(current) == 1 else "", "next_due": ""}
    if request.method == "POST":
        values = {"schedule": request.form.get("schedule", ""), "next_due": request.form.get("next_due", "").strip()}
        schedule = next((s for s in choices if str(s.schedule_id) == values["schedule"]), None)
        due = listing.iso_date(values["next_due"])
        if schedule is None and values["schedule"] != "none":
            problems.append("Choose a schedule.")
        if values["next_due"] and (due is None or not 2000 <= due.year <= 2100):
            problems.append("Choose a valid due date.")
        if schedule and not problems and rules.unplaced([asset for asset, item, _, _ in items if item is None]):
            problems.append("A PC must be assigned to a laboratory before its maintenance is scheduled.")
        if not problems:
            saved = rules.assign(ids, schedule, due, current_user)
            if _saved("a maintenance schedule of items"):
                n = f"{len(saved)} item{'s' if len(saved) != 1 else ''}"
                flash(f"{n} set to “{rules.kind_of(schedule.name)}”." if schedule else f"{n} set to no schedule.", "success")
                return redirect(_back(ids))
            items = _items(ids)
        status = 400 if problems else 500
    return _render("maintenance_assign", status, items=items, values=values, problems=problems, choices=choices,
                   back_url=_back(ids), back_query=request.values.get("back", ""), origin=request.values.get("origin", ""), plan_id=request.values.get("plan", type=int),
                   scheduled=any(item for _, item, _, _ in items))


# ------------------------------------------------------------------ schedules
@records_bp.route("/maintenance/scheduling", methods=["GET", "POST"])
@lab_custodian_required
def maintenance_scheduling():
    """The equipment that is maintained automatically, each with its interval: typed over in the table, the last row adds one."""
    if request.method == "GET":
        return _render("maintenance_scheduling", **scheduling.page_context())
    intervals, new, errors = scheduling.read_form(request.form)
    if errors:
        flash("Please correct the highlighted fields.", "error")
        return _render("maintenance_scheduling", 400, **scheduling.page_context(request.form, errors))
    try:
        changed = cleaning_schedules.save(intervals, new, current_user)
        added = rules.items_on(cleaning_schedules.schedules()[new[0]].schedule_id) if new else 0
    except IntegrityError:  # the same equipment, added by someone else at the same moment
        db.session.rollback()
        flash("That equipment is already in the list.", "error")
        return redirect(url_for("records.maintenance_scheduling"))
    if _saved("the maintenance schedules"):
        flash(f"{new[0]} added with {added:,} item{'s' if added != 1 else ''}." if new else "Scheduling saved." if changed else "No changes to save.",
              "success" if changed else "info")
    return redirect(url_for("records.maintenance_scheduling"))


@records_bp.route("/maintenance/scheduling/delete", methods=["POST"])
@lab_custodian_required
def delete_maintenance_schedule():
    name = request.form.get("name", "").strip()
    kept = cleaning_schedules.remove(name, current_user)
    if _saved("the deletion of a maintenance schedule"):
        flash(f"{name} is no longer in the list." if kept is None else f"{name} {'moved to the Archive' if kept else 'deleted'}.", "info" if kept is None else "success")
    return redirect(url_for("records.maintenance_scheduling"))


@records_bp.route("/maintenance/new")
@records_bp.route("/maintenance/<int:schedule_id>/edit")
@lab_custodian_required
def edit_maintenance_schedule(schedule_id=None):
    """Old addresses: the schedules are set in Scheduling."""
    return redirect(url_for("records.maintenance_scheduling"))


# ------------------------------------------------------------------ records
@records_bp.route("/maintenance/records")
@lab_custodian_required
def maintenance_records():
    """The maintenance history of every item. That of one item is a page of its own (maintenance_item_history)."""
    filters = rules.record_filters(request.args)
    if filters["asset"]:  # an old address
        return redirect(url_for("records.maintenance_item_history", asset_id=filters["asset"], **_history_link()))
    pagination = listing.page_of(rules.records_query(filters))
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = _render("_maintenance_records_results" if partial else "maintenance_records", pagination=pagination, filters=filters,
                       has_filters=any(filters[k] for k in ("q", "schedule", "by", "from", "to")),
                       options=rules.record_options(filters), nav=HISTORY)
    response.headers["Vary"] = "X-Requested-With"
    return response


@records_bp.route("/maintenance/records/export")
@lab_custodian_required
def export_maintenance_records():
    columns = [Column("done", "Date Done", "date", width=14), Column("number", "Property Number", width=22),
               Column("description", "Description", "long", width=40), Column("schedule", "Schedule", width=24),
               Column("due", "Was Due", "date", width=14), Column("work", "Work Done", "long", width=44),
               Column("condition", "Condition After", width=18), Column("by", "Performed By", width=24),
               Column("remarks", "Remarks", "long", width=32), Column("recorded", "Recorded By", width=24)]
    filters = rules.record_filters(request.args)
    return _export("maintenance-records", "Maintenance Records", columns, rules.records_query(filters),
                   lambda r: {"done": r.done_on, "number": r.asset.property_number, "description": r.asset.description,
                              "schedule": r.schedule_name, "due": r.due_on, "work": r.work_done, "condition": r.condition,
                              "by": r.performed_by, "remarks": r.remarks, "recorded": r.recorded_by_name},
                   url_for("records.maintenance_records"),
                   lambda: transfer_history.used(filters, rules.record_options(filters), "Date Done"), "Maintenance History")


def _get_record(record_id):
    return db.session.get(MaintenanceRecord, record_id) or abort(404)


@records_bp.route("/maintenance/records/<int:record_id>")
@lab_custodian_required
def maintenance_record(record_id):
    record, from_item = _get_record(record_id), _from_item()
    if request.args.get("history"):  # opened from the history of its item
        link = _history_link()
        return _render("maintenance_record", from_item=from_item, record=record, kept={**link, "history": 1}, **_history_page(record.asset),
                       back_url=url_for("records.maintenance_item_history", asset_id=record.asset_id, **link), back_label="Maintenance History",
                       item_url=_item_page(record.asset)["back_url"])
    back = _item_page(record.asset) if from_item else {"back_url": url_for("records.maintenance_records"), "back_label": "Maintenance History"}
    return _render("maintenance_record", nav=NAV if from_item else HISTORY, from_item=from_item, record=record, panel="IT Maintenance" if from_item else "Maintenance History",
                   kept={"origin": "maintenance", "back": request.args.get("back", "")} if from_item else {},
                   item_url=back["back_url"] if from_item else url_for("records.it_asset_details", asset_id=record.asset_id), **back)


@records_bp.route("/maintenance/records/<int:record_id>/delete", methods=["POST"])
@lab_custodian_required
def delete_maintenance_record(record_id):
    record = _get_record(record_id)
    back = url_for("records.maintenance_item_history", asset_id=record.asset_id, **_history_link()) if request.form.get("history") else (
        _back([record.asset_id]) if _from_item() else url_for("records.maintenance_records"))
    kept = rules.delete_record(record, current_user)
    if _saved("the deletion of a maintenance record"):
        flash("Maintenance record moved to the Archive." if kept else "Maintenance record deleted.", "success")
    return redirect(back)
