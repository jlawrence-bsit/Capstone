"""Laboratory Custodian: Laboratories.

The list of computer laboratories (live search, sort and pages), one laboratory with its stations, adding, editing and
deleting a laboratory, adding and removing stations, and one station: its name and the IT assets at it
(System Unit, Monitor, Keyboard, Mouse, UPS). A station's condition follows its items (services.lab_custodian.laboratories).
The list can be exported to Excel (one sheet per laboratory, one row per station) and the same kind of file imported again: a preview first,
then Confirm Import; it adds and updates, keeps saved values for blank cells and never deletes.
The rules live in services/lab_custodian/laboratories.py.
"""
import re
from pathlib import Path

from flask import abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.connection import db
from database.models import ItAsset, Laboratory, LabStation
from services.shared import audit, deleted_records, listing, sheets, transfer_history
from services.lab_custodian import asset_imports, serviceable_life_reminders
from services.lab_custodian import serviceable_life_items as life_items
from services.lab_custodian import serviceable_life_settings as life_rules
from services.lab_custodian import it_assets as asset_rules
from services.lab_custodian import laboratories as rules
from services.shared.sheets import Column

from users.shared.records_blueprint import records_bp
from .it_assets import _cell_text, _no_store, lab_custodian_required


def _get_lab(lab_id, lock=False, full=False):
    """The laboratory, or 404. `full` loads its stations and their equipment at once (two queries, not one a station)."""
    query = db.session.query(Laboratory).filter_by(lab_id=lab_id)
    if full:
        query = query.options(selectinload(Laboratory.stations).selectinload(LabStation.assets))
    lab = (query.with_for_update().populate_existing() if lock else query).first()
    if lab is None:
        abort(404)
    return lab


def _get_station(station_id, lock=False):
    query = db.session.query(LabStation).filter_by(station_id=station_id)
    station = (query.with_for_update().populate_existing() if lock else query).first()
    if station is None:
        abort(404)
    return station


def _saved(what):
    """Commit, or roll back and say so. Returns True when saved."""
    try:
        db.session.commit()
        serviceable_life_reminders.refresh(current_user)
        return True
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to save %s.", what)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return False




@records_bp.app_context_processor
def _sidebar_counts():
    # A function, not a number: only the Laboratory Custodian's sidebar asks for it.
    return {"serviceable_life_attention": serviceable_life_reminders.attention}


# ------------------------------------------------------------------ the list

@records_bp.route("/laboratories")
@lab_custodian_required
def laboratories():
    filters = rules.list_filters(request.args)
    pagination = listing.page_of(rules.labs_query(filters))
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = _no_store(render_template(
        "lab_custodian/_laboratory_results.html" if partial else "lab_custodian/laboratories.html",
        nav="laboratories", pagination=pagination, filters=filters,
        has_filters=any(filters[k] for k in ("q", "building", "state")), options=rules.filter_options(filters)))
    response.headers["Vary"] = "X-Requested-With"
    return response


@records_bp.route("/laboratories/serviceable-life", methods=["GET", "POST"])
@lab_custodian_required
def serviceable_life_settings():
    """The items that have a serviceable life, each with its years: typed over in the table, the last row adds one."""
    page = "lab_custodian/serviceable_life.html"
    if request.method == "POST":
        rows, new, errors = life_rules.read_form(request.form)
        if errors:
            flash("Please correct the highlighted fields.", "error")
            return _no_store(render_template(page, nav="laboratories", **life_rules.page_context(request.form, errors))), 400
        try:
            changed = life_rules.save(rows, new, current_user.id)
        except IntegrityError:  # the same item was added at the same moment
            db.session.rollback()
            flash("That item is already in the list.", "error")
            return redirect(url_for("records.serviceable_life_settings"))
        if changed:
            serviceable_life_reminders.refresh(current_user)
        flash(f"{new[0]} added." if new else "Serviceable life saved." if changed else "No changes to save.", "success" if changed else "info")
        return redirect(url_for("records.serviceable_life_settings"))
    return _no_store(render_template(page, nav="laboratories", **life_rules.page_context()))


@records_bp.route("/laboratories/serviceable-life/items/<int:item_id>/delete", methods=["POST"])
@lab_custodian_required
def delete_serviceable_life_item(item_id):
    name = life_rules.remove(item_id)
    if name:
        serviceable_life_reminders.refresh(current_user)
    flash(f"{name} deleted." if name else "That item is no longer in the list.", "success" if name else "info")
    return redirect(url_for("records.serviceable_life_settings"))


@records_bp.route("/laboratories/serviceable-life/<int:year>")
@lab_custodian_required
def serviceable_life_items(year):
    """What a serviceable life reminder is about (life_items.split): the PCs of one acquisition year that are in a laboratory, and
    where, or the assets of an added item and acquisition year."""
    ref, (rule, year) = year, life_items.split(year)
    if rule is None or not 1900 <= year <= 2100:
        abort(404)
    items = ItAsset.query.filter(life_items.condition(ref)).order_by(func.lower(ItAsset.property_number)).all()
    on = asset_rules.today()
    left = serviceable_life_reminders.years_left(ref, on)
    return _no_store(render_template(
        "lab_custodian/serviceable_life_items.html", nav="laboratories", year=year, items=items, left=left, item=rule.name if rule.item_id else None,
        left_text=serviceable_life_reminders.left_text(left), life=rule.life, due=serviceable_life_reminders.is_due(ref, on),
        places=rules.places([a.property_number for a in items]) if items and not rule.item_id else {}))


def _file_view(table):
    """What the system reads in a stations file, to show as it is: {stations, headers, rows, total}. A column with
    nothing in it is left out; at most PREVIEW_SHOWN rows."""
    width = len(table["headers"])
    every = []
    for raw in table["rows"]:
        cells = [_cell_text(cell) for cell in raw[1:width + 1]]
        every.append(cells + [""] * (width - len(cells)))
    kept = [i for i in range(width) if any(row[i] for row in every)]
    station = rules.file_mapping(table["headers"]).get("station")
    return {"stations": rules.station_rows(table), "headers": [str(table["headers"][i] or "") for i in kept],
            "station_index": kept.index(station) if station in kept else None,
            "rows": [[row[i] for i in kept] for row in every[:PREVIEW_SHOWN]], "total": len(every)}


def _imported_file(lab):
    """The file a laboratory was last imported from: {name, size}, or None. (Its pages show the saved records, which can
    be edited after the import; the kept file says which columns they have, services/lab_custodian/laboratories.py shown_columns.)"""
    if lab is None:
        return None
    path, name = rules.lab_file(lab.lab_id), rules.imported_file(lab)
    if path is None:
        return {"name": name, "size": 0} if name else None
    return {"name": name or f"{lab.name}{path.suffix}", "size": path.stat().st_size}


def _stations_context(lab):
    """What the stations table of a laboratory needs (templates/lab_custodian/_lab_stations.html)."""
    columns = rules.shown_columns(lab)
    items = rules.item_columns(lab)
    # Serial numbers (its file's "Property Number") matched with the IT Asset records: their Property Numbers.
    serials = rules.serial_columns(lab)
    matched = rules.match_serials(rules.detail_of(s, key) for s in lab.stations for key in serials) if serials else {}
    # The IT asset of each matched Property Number: its View button and its serviceable life.
    found = rules.assets_by_number(set(matched.values()))
    asset_ids = {number: asset.asset_id for number, asset in found.items()}
    lives = {number: asset_rules.serviceable_life(asset) for number, asset in found.items()}
    # Stations with an item of the wrong kind in a slot (put there before only computer equipment was allowed).
    wrong = [s.name for s in lab.stations if any(not rules.fits(a, k) for k, a in rules.slots_of(s).items())]
    # Which marks the stations table uses, for its key: 2 For Repair, 3 Unserviceable.
    marks = {rules.item_state(a.condition) for s in lab.stations for a in s.assets}
    return dict(
        # The file's Remarks and Condition columns are on a PC's View and Edit pages only.
        slots=[(key, label) for key, label in columns if not asset_imports.off_table(label)], slots_of=rules.slots_of,
        item_slots=items, detail_of=rules.detail_of, station_label=rules.station_label(lab),
        serial_keys=serials, matched=matched, record_assets=rules.record_assets(lab, matched, asset_ids), lives=lives, shown_heading=rules.shown_heading, plain_serial=rules.plain_serial,
        item_state=rules.item_state,
        is_set=rules.is_set, slot_label=dict(columns), fits=rules.fits, wrong=wrong, marks=marks,
    )


def _lab_form(lab=None, values=None, problems=(), status=200):
    return _no_store((render_template(
        "lab_custodian/laboratory_form.html", nav="laboratories", lab=lab, problems=problems,
        imported=_imported_file(lab), **(_stations_context(lab) if lab else {}),
        values=values or ({"name": lab.name, "room": lab.room or "", "building": lab.building or "",
                           "columns": rules.columns_text(rules.columns_of(lab))}
                          if lab else {"name": "", "room": "", "building": "", "columns": rules.columns_text(rules.SLOTS)}),
        version=rules.version(lab) if lab else "", most_columns=rules.MOST_COLUMNS,
        max_mb=asset_rules.MAX_FILE_BYTES // (1024 * 1024),
    ), status))


def _chosen_file():
    """The stations file chosen on the laboratory form: (name, table), (None, None) without one, or (None, problem)."""
    storage = request.files.get("file")
    if storage is None or not storage.filename:
        return None, None
    name = Path(storage.filename).name[-200:]
    try:
        body = storage.stream.read(asset_rules.MAX_FILE_BYTES + 1)
        table = asset_rules.read_file(name, body)
        table["body"] = body  # kept on the laboratory once it is imported
        return name, table
    except asset_rules.ImportError_ as error:
        return None, str(error)
    except Exception:  # noqa: BLE001
        current_app.logger.exception("A laboratory's stations file could not be read.")
        return None, "The file could not be read. It may be damaged."


def _plan_problems(plan):
    shown = plan.errors[:5] + ([f"and {len(plan.errors) - 5} more."] if len(plan.errors) > 5 else [])
    return ["Nothing was saved."] + shown


@records_bp.route("/laboratories/new", methods=["GET", "POST"])
@lab_custodian_required
def add_laboratory():
    if request.method == "GET":
        return _lab_form()
    values = rules.lab_values(request.form)
    problems = rules.lab_problems(values)
    if problems:
        return _lab_form(None, values, problems, 400)
    name, table = _chosen_file()
    if name is None and table is not None:
        return _lab_form(None, values, [table], 400)
    if name is not None:
        # With its stations file: its contents were shown on the form when it was chosen, so Confirm Import saves the
        # laboratory with its stations (one a PC row) at once. A file that cannot be imported changes nothing.
        new = {"name": values["name"], "room": values["room"], "building": values["building"]}
        plan = rules.plan_import(table, rules.file_mapping(table["headers"]), None, new)
        if plan.errors:
            db.session.rollback()
            return _lab_form(None, values, _plan_problems(plan), 400)
        try:
            notes = rules.apply_import(plan, current_user)  # one import, one log entry
            audit.log_event(rules.IMPORT_ACTION, category="USER", remarks=f"Imported “{name}” as the new laboratory "
                            f"{values['name']}: {rules.import_summary(plan)}{notes}")
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return _lab_form(None, values, [f"There is already a laboratory named “{values['name']}”."], 409)
        except Exception:  # noqa: BLE001
            db.session.rollback()
            current_app.logger.exception("Unable to add a laboratory from its stations file.")
            return _lab_form(None, values, ["Unable to import the file. Nothing was saved. Please try again."], 500)
        lab = Laboratory.query.filter(func.lower(Laboratory.name) == values["name"].lower()).first()
        rules.keep_lab_file(lab.lab_id, name, table["body"])
        transfer_history.imported("Laboratory Management", name, table["body"], plan.total, plan.count("add"), plan.count("update"),
                                  plan.unchanged, len(plan.skipped))
        count = len(lab.stations)
        flash(f"{lab.name} added with {count} PC{'s' if count != 1 else ''}.", "success")
        return redirect(url_for("records.laboratory", lab_id=lab.lab_id))
    lab = Laboratory(name=values["name"], room=values["room"] or None, building=values["building"] or None,
                     updated_by=current_user.id, station_columns=[])
    db.session.add(lab)
    db.session.flush()
    added = []
    where = f" ({rules.place_text(lab)})" if rules.place_text(lab) else ""
    audit.log_event(rules.LAB_CREATED, category="USER",
                    remarks=f"Laboratory {lab.name}{where} added with {len(added)} station{'s' if len(added) != 1 else ''}")
    if not _saved("a new laboratory"):
        return _lab_form(None, values, (), 500)
    flash(f"{lab.name} added.", "success")
    return redirect(url_for("records.laboratory", lab_id=lab.lab_id))


@records_bp.route("/laboratories/new/count", methods=["POST"])
@lab_custodian_required
def count_lab_stations():
    """A chosen stations file read at once for Add Laboratory (nothing kept): its number of stations, for Number of
    Stations, and its columns and rows, shown under it."""
    storage = request.files.get("file")
    if storage is None or not storage.filename:
        return jsonify(error="Choose the Excel or CSV file."), 400
    name = Path(storage.filename).name[-200:]
    try:
        table = asset_rules.read_file(name, storage.stream.read(asset_rules.MAX_FILE_BYTES + 1))
    except asset_rules.ImportError_ as error:
        return jsonify(error=str(error)), 400
    except Exception:  # noqa: BLE001
        return jsonify(error="The file could not be read. It may be damaged."), 400
    view = _file_view(table)
    if view["stations"] is None:
        return jsonify(error="The file needs a PC Number column (PC #, PC No., ...)."), 400
    return jsonify(**view)  # as the file is: the Property Numbers are matched once it is imported


@records_bp.route("/laboratories/<int:lab_id>/edit", methods=["GET", "POST"])
@lab_custodian_required
def edit_laboratory(lab_id):
    lab = _get_lab(lab_id, full=True)
    if request.method == "GET":
        return _lab_form(lab)
    values = rules.lab_values(request.form)
    problems = rules.lab_problems(values, lab)
    if problems:
        return _lab_form(lab, values, problems, 400)
    name, table = _chosen_file()
    if name is None and table is not None:
        return _lab_form(lab, values, [table], 400)
    lab = _get_lab(lab_id, lock=True)
    if request.form.get("version") != rules.version(lab):
        db.session.rollback()
        flash("This laboratory was changed by someone else while you were editing. Check the values and save again.", "warning")
        return _lab_form(_get_lab(lab_id), values, (), 409)
    changed = []
    for key, label in (("name", "Name"), ("room", "Room"), ("building", "Building")):
        old, new = getattr(lab, key) or "", values[key]
        if old != new:
            audit.log_event(rules.LAB_UPDATED, category="USER",
                            remarks=rules.lab_remark(lab, f"{label} changed from “{old}” to “{new}”"))
            setattr(lab, key, new or None)
            changed.append(key)
    # Renaming it changes no item's Location or Assigned To: those stay as imported in IT Equipment Management.
    summary = ""
    if name is not None:
        # The chosen stations file (shown on the form in place of its records): imported into this laboratory, as
        # with Import on its page. A file that cannot be imported changes nothing, not even the fields above.
        db.session.flush()
        plan = rules.plan_import(table, rules.file_mapping(table["headers"]), lab)
        if plan.errors:
            db.session.rollback()
            return _lab_form(_get_lab(lab_id, full=True), values, _plan_problems(plan), 400)
        if plan.entries:
            summary = rules.import_summary(plan)
            notes = rules.apply_import(plan, current_user)  # one import, one log entry
            audit.log_event(rules.IMPORT_ACTION, category="USER",
                            remarks=f"Imported “{name}” into {lab.name}: {summary}{notes}")
            changed.append("stations")
    if changed:
        rules.touch(lab, current_user)
        if not _saved(f"laboratory {lab_id}"):
            return _lab_form(_get_lab(lab_id, full=True), values, (), 500)
        if summary:
            rules.keep_lab_file(lab_id, name, table["body"])
            transfer_history.imported("Laboratory Management", name, table["body"], plan.total, plan.count("add"), plan.count("update"),
                                      plan.unchanged, len(plan.skipped))
        flash(f"{lab.name} updated" + (f": {summary}." if summary else "."), "success")
    else:
        flash("No changes to save.", "info")
    return redirect(url_for("records.laboratory", lab_id=lab_id))


@records_bp.route("/laboratories/<int:lab_id>/delete", methods=["POST"])
@lab_custodian_required
def delete_laboratory(lab_id):
    lab = _get_lab(lab_id, lock=True)
    kept = deleted_records.keep_laboratory(lab, current_user)  # whole, with the items at its PCs
    # Its equipment is taken off the stations first (each one logged); the items stay in IT Equipment Management.
    freed = _free_equipment([s.station_id for s in lab.stations], "laboratory")
    name, count = lab.name, len(lab.stations)
    audit.log_event(rules.LAB_DELETED, category="USER",
                    remarks=f"Laboratory {name} deleted with {count} station{'s' if count != 1 else ''}")
    db.session.delete(lab)
    if not _saved(f"the deletion of laboratory {lab_id}"):
        return redirect(url_for("records.laboratory", lab_id=lab_id))
    flash(f"{name} {'moved to the Archive' if kept else 'deleted'}." + (f" {freed} item{'s were' if freed != 1 else ' was'} taken off its PCs." if freed else ""),
          "success")
    return redirect(url_for("records.laboratories"))


def _free_equipment(station_ids, what):
    """Take every asset off these stations (locked, each one logged) before they are deleted. Returns how many."""
    if not station_ids:
        return 0
    found = (db.session.query(ItAsset).filter(ItAsset.station_id.in_(station_ids))
             .with_for_update().populate_existing().all())
    for asset in found:
        rules.take_asset(asset, current_user, note=f"; {what} deleted")
    db.session.flush()
    return len(found)


# ------------------------------------------------------------------ one laboratory and its stations
@records_bp.route("/laboratories/<int:lab_id>")
@lab_custodian_required
def laboratory(lab_id):
    lab = _get_lab(lab_id, full=True)
    return _no_store(render_template("lab_custodian/laboratory.html", nav="laboratories", lab=lab,
                                     imported=_imported_file(lab), **_stations_context(lab)))


@records_bp.route("/laboratories/stations/<int:station_id>/delete", methods=["POST"])
@lab_custodian_required
def delete_lab_station(station_id):
    station = _get_station(station_id, lock=True)
    lab_id, lab, name = station.lab_id, station.lab, station.name
    freed = _free_equipment([station.station_id], "station")  # its items are taken off it
    audit.log_event(rules.STATION_REMOVED, category="USER", remarks=rules.lab_remark(lab, f"station {name} removed"))
    db.session.delete(station)
    rules.touch(lab, current_user)
    if _saved(f"the removal of station {station_id}"):
        flash(f"{name} deleted from {lab.name}."
              + (f" {freed} item{'s were' if freed != 1 else ' was'} taken off it." if freed else ""), "success")
    return redirect(url_for("records.laboratory", lab_id=lab_id))


# ------------------------------------------------------------------ one station
def _station_page(station, values=None, problems=(), status=200, editing=True):
    """One station, on its View or Edit page."""
    unsaved = values is not None
    current = rules.slots_of(station)
    columns = rules.shown_columns(station.lab)
    text = rules.text_columns(station.lab)
    matched = rules.match_serials(rules.detail_of(station, key) for key in rules.serial_columns(station.lab))
    found = rules.assets_by_number(matched.values())
    values = values or {"name": station.name,
                        **{key: rules.detail_of(station, key) if key in text
                           else current[key].property_number if key in current else "" for key, _ in columns}}
    return _no_store((render_template(
        "lab_custodian/lab_station.html", nav="laboratories", station=station, lab=station.lab, slots=columns,
        text_keys=text, locked=rules.locked_columns(station.lab), detail_of=rules.detail_of,
        serial_keys=rules.serial_columns(station.lab), shown_heading=rules.shown_heading, tidy_heading=rules.tidy_heading, matched=matched,
        asset_ids={number: asset.asset_id for number, asset in found.items()},
        lives={number: asset_rules.serviceable_life(asset) for number, asset in found.items()},
        plain_serial=rules.plain_serial, unmatched=rules.UNMATCHED, value_longest=rules.VALUE_LONGEST,
        origin={"station": station.station_id},
        values=values,
        current=current, problems=problems, unsaved=unsaved, version=rules.version(station),
        condition=rules.station_condition(station), choices=rules.free_assets(station) if editing else {},
        editing=editing, from_list=request.values.get("opened") == "list",
        fits=rules.fits, wrong=[label for key, label in columns if key in current and not rules.fits(current[key], key)],
    ), status))


@records_bp.route("/laboratories/stations/<int:station_id>/view")
@lab_custodian_required
def view_lab_station(station_id):
    return _station_page(_get_station(station_id), editing=False)


@records_bp.route("/laboratories/stations/<int:station_id>", methods=["GET", "POST"])
@lab_custodian_required
def lab_station(station_id):
    station = _get_station(station_id)
    if request.method == "GET":
        return _station_page(station)
    values = rules.station_values(request.form, rules.shown_columns(station.lab))
    # The PC Number and the Property Number are those of its file: they stay as they are.
    current = rules.slots_of(station)
    values["name"] = station.name
    for key in rules.locked_columns(station.lab):
        values[key] = current[key].property_number if key in current else rules.detail_of(station, key)
    problems, chosen = rules.station_problems(values, station)
    if problems:
        return _station_page(station, values, problems, 400)
    station = _get_station(station_id, lock=True)
    if request.form.get("version") != rules.version(station):
        db.session.rollback()
        flash("This PC was changed by someone else while you were editing. Check the values and save again.", "warning")
        return _station_page(_get_station(station_id), values, (), 409)
    # Lock the chosen assets too, so two people cannot put one asset at two stations at once.
    ids = [asset.asset_id for asset in chosen.values() if asset is not None]
    if ids:
        db.session.query(ItAsset).filter(ItAsset.asset_id.in_(ids)).with_for_update().populate_existing().all()
    try:
        changes = rules.apply_station(station, values, chosen, current_user)
        db.session.commit()
        serviceable_life_reminders.refresh(current_user)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to update station %s.", station_id)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return _station_page(_get_station(station_id), values, (), 500)
    flash(f"{station.name} updated." if changes else "No changes to save.", "success" if changes else "info")
    return redirect(url_for("records.view_lab_station", station_id=station.station_id))


# ------------------------------------------------------------------ export and import
PREVIEW_SHOWN = 300


def _sheet_columns(headings):
    """A laboratory's sheet: its stations table's columns (services/lab_custodian/laboratories.py export_labs)."""
    wide = lambda key: 26 if key.startswith(("pn:", "life:")) else (12 if key == "station" else 20)
    return [Column(key, label, width=wide(key)) for key, label in headings]


def _lab_sheet(lab, headings, rows):
    """A laboratory's sheet: its name and room on top ("Room 202" as it is; "202" as "Room: 202"), then its table."""
    room = lab.room if (lab.room or "").lower().startswith("room") else f"Room: {lab.room or '—'}"
    return lab.name, _sheet_columns(headings), rows, [lab.name, room]


@records_bp.route("/laboratories/export")
@lab_custodian_required
def export_laboratories():
    # One Excel file, one sheet per laboratory (named after it), each with its stations table's columns and rows.
    filters = rules.list_filters(request.args)
    labs = rules.export_labs(filters)
    count = sum(len(rows) for _lab, _headings, rows in labs)
    if count > sheets.MAX_ROWS:
        flash(f"There are more than {sheets.MAX_ROWS:,} rows. Use the search or filters to export fewer laboratories.", "warning")
        return redirect(url_for("records.laboratories"))
    body = sheets.workbook_of([_lab_sheet(lab, headings, rows) for lab, headings, rows in labs]
                              or [("Laboratories", [], [])])
    audit.log_event("REPORT_EXPORTED", category="USER",
                    remarks=f"laboratory PCs (XLSX), {len(labs)} laborator{'ies' if len(labs) != 1 else 'y'}, "
                            f"{count} record(s)")
    db.session.commit()
    return transfer_history.exported(sheets.download(body, "laboratories"), "Laboratory Management", count,
                                     lambda: transfer_history.used(filters, rules.filter_options(filters)))


@records_bp.route("/laboratories/<int:lab_id>/export")
@lab_custodian_required
def export_laboratory(lab_id):
    """One laboratory as an Excel file: its sheet, as in the export of the list."""
    lab = _get_lab(lab_id, full=True)
    headings, rows = rules.export_lab(lab)
    body = sheets.workbook_of([_lab_sheet(lab, headings, rows)])
    audit.log_event("REPORT_EXPORTED", category="USER",
                    remarks=f"laboratory PCs (XLSX), {lab.name}, {len(rows)} record(s)")
    db.session.commit()
    return transfer_history.exported(
        sheets.download(body, re.sub(r"[^a-z0-9]+", "-", lab.name.lower()).strip("-") or "laboratory"),
        "Laboratory Management", len(rows), [("Laboratory", lab.name)])
