"""Laboratory Custodian: Asset Maintenance.

The list (one row a maintenance), one maintenance (its schedule, every how many months, and all its items), recording it as
done one item at a time, and the history of what was done. The rules are in
services/lab_custodian/asset_maintenance.py.
"""
from urllib.parse import urlencode

from flask import abort, current_app, flash, get_flashed_messages, get_template_attribute, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from database.connection import db
from database.models import ItAsset, MaintenanceRecord, MaintenanceSchedule
from services.lab_custodian import asset_maintenance as rules
from services.shared import audit, deleted_records, listing, notification_view, sheets, transfer_history
from services.lab_custodian import cleaning_schedules, it_assets, maintenance_reminders
from services.shared.sheets import Column

from users.shared.records_blueprint import records_bp
from .it_assets import _no_store, lab_custodian_required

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
    """Where the form was opened from: the asset's page, the maintenance they belong to (with its search and filters),
    or the list."""
    if request.values.get("origin") == "asset" and len(ids) == 1:
        return url_for("records.it_asset_details", asset_id=ids[0])
    back = request.values.get("back", "")
    plan = db.session.get(MaintenanceSchedule, request.values.get("plan", type=int) or 0)
    if plan is None:
        return url_for("records.maintenance")
    return url_for("records.maintenance_details", schedule_id=plan.schedule_id) + (f"?{back}" if back and not back.startswith(("/", "http")) else "")


def _solved(ids):
    """After saving: the page of what was maintained. Opened from a notification, its Back returns to that notification."""
    url, notice = _back(ids), notification_view.notice_back()
    return url + (("&" if "?" in url else "?") + urlencode({"notice": notice}) if notice else "")


# ------------------------------------------------------------------ the list: one row a maintenance
def _live(page, results, **values):
    """A page with live filters, or only its results when they change (static/js/live_filters.js)."""
    response = _render(results if request.headers.get("X-Requested-With") == "fetch" else page, **values)
    response.headers["Vary"] = "X-Requested-With"
    return response


@records_bp.route("/maintenance")
@lab_custodian_required
def maintenance():
    filters = rules.plan_filters(request.args)
    pagination = listing.page_of(rules.plans_query(filters))
    return _live("maintenance", "_maintenance_results", pagination=pagination, filters=filters,
                 without=cleaning_schedules.waiting(),
                 has_filters=any(filters[k] for k in ("q", "status", "unit", "every")), options=rules.plan_options(filters))


@records_bp.route("/maintenance/set-up", methods=["POST"])
@lab_custodian_required
def set_up_cleaning():
    """The PCs and air conditioners that were imported before their cleaning schedules were set by themselves."""
    try:
        added = cleaning_schedules.set_up(current_user)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to set up the cleaning schedules.")
        flash("Unable to save. Nothing was changed. Please try again.", "error")
        return redirect(url_for("records.maintenance"))
    if _saved("the cleaning schedules"):
        count = sum(added.values())
        flash(f"Cleaning schedules set for {count:,} item{'s' if count != 1 else ''}." if count else "Every PC and air conditioner has a schedule.",
              "success" if count else "info")
    return redirect(url_for("records.maintenance"))


@records_bp.route("/maintenance/items/<int:asset_id>/dates")
@lab_custodian_required
def maintenance_dates(asset_id):
    asset = db.session.get(ItAsset, asset_id) or abort(404)
    return _render("maintenance_dates", asset=asset, upkeep=rules.of(asset), counted=cleaning_schedules.dates_of(asset),
                   pagination=listing.page_of(cleaning_schedules.timeline(asset)))


def _export(name, title, columns, query, row, back, used, page="Asset Maintenance"):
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
    columns = [Column("name", "Maintenance", width=30), Column("every", "Interval", width=18),
               Column("tasks", "Work to Do", "long", width=44), Column("items", "Items", "number", width=10),
               Column("late", "Overdue", "number", width=10), Column("last", "Last Maintenance", "date", width=18),
               Column("due", "Next Due", "date", width=16), Column("status", "Status", width=14)]

    def row(found):
        plan, items, late, due, last = found
        return {"name": plan.name, "every": rules.every(plan.interval_months), "tasks": plan.tasks, "items": items,
                "late": int(late), "last": last, "due": due, "status": rules.STATUSES[rules.status_of(due, interval=plan.interval_months)] if items else "No Items"}
    filters = rules.plan_filters(request.args)
    return _export("asset-maintenance", "Asset Maintenance", columns, rules.plans_query(filters), row, url_for("records.maintenance"),
                   lambda: transfer_history.used(filters, rules.plan_options(filters)))


# ------------------------------------------------------------------ one maintenance: its schedule and all its items
@records_bp.route("/maintenance/<int:schedule_id>")
@lab_custodian_required
def maintenance_details(schedule_id):
    plan, total, late, next_due, last = rules.plans_query(schedule_id=schedule_id).first() or abort(404)
    filters = rules.list_filters(request.args, schedule_id)
    pagination = listing.page_of(rules.items_query(filters))
    return _live("maintenance_details", "_maintenance_items", plan=plan, total=total, late=int(late), next_due=next_due, last=last,
                 pagination=pagination, filters=filters, has_filters=any(filters[k] for k in ("q", "status", "condition", "location", "lab")),
                 located=rules.any_location(schedule_id), options=rules.item_options(filters), here=url_for("records.maintenance_details", schedule_id=schedule_id))


@records_bp.route("/maintenance/<int:schedule_id>/export")
@lab_custodian_required
def export_maintenance_items(schedule_id):
    plan = _get_schedule(schedule_id)
    columns = [Column("number", "Property Number", width=22), Column("description", "Description", "long", width=44),
               Column("condition", "Condition", width=18), Column("last", "Last Maintenance", "date", width=18),
               Column("due", "Next Due", "date", width=16), Column("status", "Status", width=14)]

    filters = rules.list_filters(request.args, schedule_id)
    if rules.any_location(schedule_id):
        columns.insert(2, Column("place", "Location", width=22))

    def row(found):
        asset, item, _, last = found
        return {"number": asset.property_number, "description": asset.description, "place": asset.location,
                "condition": asset.condition, "last": last, "due": item.next_due, "status": rules.STATUSES[rules.status_of(item.next_due, interval=plan.interval_months)]}
    return _export("maintenance-items", f"{plan.name} ({rules.every(plan.interval_months).lower()})", columns,
                   rules.items_query(filters), row, url_for("records.maintenance_details", schedule_id=schedule_id),
                   lambda: [("Maintenance", plan.name), *transfer_history.used(filters, rules.item_options(filters))])


# ------------------------------------------------------------------ recording, and setting the schedule
def _items(ids):
    found = rules.items_query(ids=ids).all() if ids else []
    if not found:
        flash("Select at least one item first.", "warning")
    return found


@records_bp.route("/maintenance/record", methods=["GET", "POST"])
@lab_custodian_required
def record_maintenance():
    """For the chosen items (?asset=), or for a maintenance (?plan= with whole=1, or due= from a notification): all its
    items are listed then, those that are due first. One item is saved at a time, with its own condition and remarks."""
    ids, listed = _chosen(), _chosen()
    background = request.headers.get("X-Requested-With") == "fetch"  # static/lab_custodian/maintenance_record.js
    plan_id = request.values.get("plan", type=int)
    if request.method == "GET" and not ids and plan_id:
        listed = rules.ids_on(plan_id)
        ids = rules.ids_due(plan_id, listing.iso_date(request.args.get("due", "")))
        if not ids and request.args.get("due"):  # an old address: they were maintained since
            flash("These items are no longer due for maintenance.", "info")
            return redirect(_solved(()))
    elif request.method == "POST":
        listed = list(dict.fromkeys([int(i) for i in request.form.get("listed", "").split(",") if i.isascii() and i.isdigit()] + ids))[:rules.MAX_ITEMS]
        only = request.form.get("only", type=int)  # the button of one item
        saving = [only] if only in listed else listed if len(listed) == 1 else []
    back_url = notification_view.notice_back() or _back(listed)
    items = _items(listed)
    if not items:
        return redirect(back_url)
    problems, status = [], 200
    if request.method == "POST":
        values = rules.record_values(request.form, saving[0] if only and saving else None)
        problems = rules.record_problems(values) + ([] if saving else ["Record one item at a time: use its Mark as Done button."])
        if background and problems:
            return jsonify(error=" ".join(problems)), 422
        if not problems:
            saved = rules.save_records(saving, values, current_user)
            if _saved("a maintenance record"):
                if background:
                    due = get_template_attribute("lab_custodian/_maintenance.html", "due")
                    return jsonify(next_due=due(rules, rules.of(saved[0])["next_due"])) if saved else (jsonify(error="This item no longer exists."), 404)
                flash(f"Maintenance recorded for {len(saved)} item{'s' if len(saved) != 1 else ''}.", "success")
                return redirect(_solved(saving))
            if background:
                return jsonify(error=" ".join(get_flashed_messages())), 500
            items = _items(listed)
        status = 400 if problems else 500
    else:
        tasks = {schedule.tasks if schedule else None for _, _, schedule, _ in items}
        values = {"done_on": it_assets.today().isoformat(), "performed_by": current_user.full_name, "condition": "",
                  "remarks": "", "work_done": (tasks.pop() or "") if len(tasks) == 1 else ""}
    items = sorted(items, key=lambda row: (row[1] is None, row[1] and row[1].next_due))  # due first
    return _render("maintenance_record_form", status, items=items, notice=notification_view.notice_back(),
                   values=values, problems=problems, back_url=back_url,
                   back_query=request.values.get("back", ""), origin=request.values.get("origin", ""), plan_id=request.values.get("plan", type=int),
                   today=it_assets.today().isoformat())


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
        if not problems:
            saved = rules.assign(ids, schedule, due, current_user)
            if _saved("a maintenance schedule of items"):
                n = f"{len(saved)} item{'s' if len(saved) != 1 else ''}"
                flash(f"{n} set to “{schedule.name}”." if schedule else f"{n} set to no schedule.", "success")
                return redirect(_back(ids))
            items = _items(ids)
        status = 400 if problems else 500
    return _render("maintenance_assign", status, items=items, values=values, problems=problems, choices=choices,
                   back_url=_back(ids), back_query=request.values.get("back", ""), origin=request.values.get("origin", ""), plan_id=request.values.get("plan", type=int),
                   scheduled=any(item for _, item, _, _ in items))


# ------------------------------------------------------------------ schedules
def _get_schedule(schedule_id):
    return db.session.get(MaintenanceSchedule, schedule_id) or abort(404)


@records_bp.route("/maintenance/new", methods=["GET", "POST"])
@records_bp.route("/maintenance/<int:schedule_id>/edit", methods=["GET", "POST"])
@lab_custodian_required
def edit_maintenance_schedule(schedule_id=None):
    """The schedule and its items, on one page with one Save."""
    schedule = _get_schedule(schedule_id) if schedule_id else None
    problems, status = [], 200
    if request.method == "POST":
        values = rules.schedule_values(request.form)
        values["next_due"] = request.form.get("next_due", "").strip()
        due, chosen = listing.iso_date(values["next_due"]), set(request.form.getlist("asset", type=int))
        had = {int(i) for i in request.form.get("had", "").split(",") if i.isascii() and i.isdigit()}
        problems = rules.schedule_problems(values, schedule)
        if values["next_due"] and (due is None or not 2000 <= due.year <= 2100):
            problems.append("Choose a valid due date.")
        if not problems:
            try:
                saved, changed = rules.save_schedule(schedule, values, current_user)
                changed = rules.set_items(saved, sorted(chosen), had, due, current_user) or changed
                saved_id, name, count = saved.schedule_id, saved.name, rules.items_on(saved.schedule_id)
                db.session.commit()
                flash(f"Maintenance “{name}” {'updated' if schedule_id else 'added'} with {count} item{'s' if count != 1 else ''}." if changed else "No changes to save.",
                      "success" if changed else "info")
                return redirect(url_for("records.maintenance_details", schedule_id=saved_id))
            except IntegrityError:  # the same name, added by someone else at the same moment
                db.session.rollback()
                problems = [f"There is already a maintenance named “{values['name']}”."]
        status = 400
    else:
        values = {"name": schedule.name, "length": abs(schedule.interval_months), "unit": "weeks" if schedule.interval_months < 0 else "months", "tasks": schedule.tasks or ""} if schedule else \
            {"name": "", "length": "", "unit": "months", "tasks": ""}
        values["next_due"], chosen = "", None
    items = rules.pick_list(schedule)
    own = {asset.asset_id for asset, item, _, _ in items if item and item.schedule_id == schedule_id}
    return _render("maintenance_schedule_form", status, schedule_id=schedule_id, values=values, problems=problems, items=items,
                   any_assets=bool(items) or db.session.query(ItAsset.asset_id).first() is not None,
                   had=sorted(own if request.method == "GET" else had & own), chosen=own if chosen is None else chosen)


@records_bp.route("/maintenance/<int:schedule_id>/delete", methods=["POST"])
@lab_custodian_required
def delete_maintenance_schedule(schedule_id):
    schedule = _get_schedule(schedule_id)
    name = schedule.name
    kept = rules.delete_schedule(schedule, current_user)
    if _saved("the deletion of a maintenance schedule"):
        flash(f"Maintenance “{name}” {'moved to the Archive' if kept else 'deleted'}. Its history is retained.", "success")
    return redirect(url_for("records.maintenance"))


# ------------------------------------------------------------------ records
@records_bp.route("/maintenance/records")
@lab_custodian_required
def maintenance_records():
    filters = rules.record_filters(request.args)
    pagination = listing.page_of(rules.records_query(filters))
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = _render("_maintenance_records_results" if partial else "maintenance_records", pagination=pagination, filters=filters,
                       has_filters=any(filters[k] for k in ("q", "schedule", "by", "from", "to", "asset")),
                       options=rules.record_options(filters),
                       nav=HISTORY, asset=db.session.get(ItAsset, filters["asset"]) if filters["asset"] else None)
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
    return _render("maintenance_record", nav=HISTORY, record=_get_record(record_id))


@records_bp.route("/maintenance/records/<int:record_id>/delete", methods=["POST"])
@lab_custodian_required
def delete_maintenance_record(record_id):
    kept = rules.delete_record(_get_record(record_id), current_user)
    if _saved("the deletion of a maintenance record"):
        flash("Maintenance record moved to the Archive." if kept else "Maintenance record deleted.", "success")
    return redirect(url_for("records.maintenance_records"))
