"""Laboratory Custodian: Laboratories.

The list of computer laboratories (live search, sort and pages), one laboratory with its stations, adding, editing and
deleting a laboratory, adding and removing stations, and one station: its name and the IT assets at it
(System Unit, Monitor, Keyboard, Mouse, UPS). A station's condition follows its items (services.laboratories).
The list can be exported to Excel (one row per station) and the same kind of file imported again: a preview first,
then Confirm Import; it adds and updates, keeps saved values for blank cells and never deletes.
The rules live in services/laboratories.py.
"""
from pathlib import Path
from types import SimpleNamespace

from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.connection import db
from database.models import ItAsset, Laboratory, LabStation
from services import activity_text, audit, sheets
from services import it_assets as asset_rules
from services import laboratories as rules
from services.sheets import Column

from . import records_bp
from .assets import _cell_text, _no_store, lab_custodian_required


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
        return True
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to save %s.", what)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return False


# ------------------------------------------------------------------ the list
@records_bp.route("/laboratories")
@lab_custodian_required
def laboratories():
    filters = rules.list_filters(request.args)
    pagination = rules.labs_query(filters).paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False)
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = _no_store(render_template(
        "lab_custodian/_laboratory_results.html" if partial else "lab_custodian/laboratories.html",
        nav="laboratories", pagination=pagination, filters=filters, has_filters=bool(filters["q"]), sorts=rules.SORTS,
        waiting={lab.lab_id: len(rules.lab_equipment(lab)[0]) for lab, *_ in pagination.items}))
    response.headers["Vary"] = "X-Requested-With"
    return response


def _lab_form(lab=None, values=None, problems=(), status=200):
    return _no_store((render_template(
        "lab_custodian/laboratory_form.html", nav="laboratories", lab=lab, problems=problems,
        values=values or ({"name": lab.name, "room": lab.room or ""} if lab else {"name": "", "room": "", "stations": ""}),
        version=rules.version(lab) if lab else "", most=rules.MOST_STATIONS,
    ), status))


@records_bp.route("/laboratories/new", methods=["GET", "POST"])
@lab_custodian_required
def add_laboratory():
    if request.method == "GET":
        return _lab_form()
    values = rules.lab_values(request.form)
    values["stations"] = request.form.get("stations", "").strip()[:5]
    number, problem = rules.station_count(values["stations"])
    problems = rules.lab_problems(values) + ([problem] if problem else [])
    if problems:
        return _lab_form(None, values, problems, 400)
    lab = Laboratory(name=values["name"], room=values["room"] or None, updated_by=current_user.id)
    db.session.add(lab)
    db.session.flush()
    added = rules.add_stations(lab, number, current_user)
    where = f" ({lab.room})" if lab.room else ""
    audit.log_event(rules.LAB_CREATED, category="USER",
                    remarks=f"Laboratory {lab.name}{where} added with {len(added)} station{'s' if len(added) != 1 else ''}")
    if not _saved("a new laboratory"):
        return _lab_form(None, values, (), 500)
    flash(f"{lab.name} added.", "success")
    return redirect(url_for("records.laboratory", lab_id=lab.lab_id))


@records_bp.route("/laboratories/<int:lab_id>/edit", methods=["GET", "POST"])
@lab_custodian_required
def edit_laboratory(lab_id):
    lab = _get_lab(lab_id)
    if request.method == "GET":
        return _lab_form(lab)
    values = rules.lab_values(request.form)
    problems = rules.lab_problems(values, lab)
    if problems:
        return _lab_form(lab, values, problems, 400)
    lab = _get_lab(lab_id, lock=True)
    if request.form.get("version") != rules.version(lab):
        db.session.rollback()
        flash("This laboratory was changed by someone else while you were editing. Check the values and save again.", "warning")
        return _lab_form(_get_lab(lab_id), values, (), 409)
    changed, old_name = [], lab.name
    for key, label in (("name", "Name"), ("room", "Room / Building")):
        old, new = getattr(lab, key) or "", values[key]
        if old != new:
            audit.log_event(rules.LAB_UPDATED, category="USER",
                            remarks=rules.lab_remark(lab, f"{label} changed from “{old}” to “{new}”"))
            setattr(lab, key, new or None)
            changed.append(key)
    if "name" in changed:  # its equipment (at its stations, or in the room) keeps the laboratory's name as Location
        location = asset_rules.FIELD_BY_KEY["location"]
        unplaced = ItAsset.query.filter(func.lower(func.btrim(ItAsset.location)) == old_name.strip().lower(),
                                        ItAsset.station_id.is_(None)).all()
        for asset in [a for station in lab.stations for a in station.assets] + unplaced:
            if (asset.location or "") != lab.name:
                audit.log_event(asset_rules.EDIT_ACTIONS["location"], category="USER",
                                remarks=asset_rules.edit_remark(asset, location, asset.location or "", lab.name))
                asset.location = lab.name
                asset.updated_at, asset.updated_by = rules.now(), current_user.id
    if changed:
        rules.touch(lab, current_user)
        if not _saved(f"laboratory {lab_id}"):
            return _lab_form(_get_lab(lab_id), values, (), 500)
        flash(f"{lab.name} updated.", "success")
    else:
        flash("No changes to save.", "info")
    return redirect(url_for("records.laboratory", lab_id=lab_id))


@records_bp.route("/laboratories/<int:lab_id>/delete", methods=["POST"])
@lab_custodian_required
def delete_laboratory(lab_id):
    lab = _get_lab(lab_id, lock=True)
    # Its equipment is taken off the stations first (each one logged); the items stay in IT Asset Management.
    freed = _free_equipment([s.station_id for s in lab.stations], "laboratory")
    name, count = lab.name, len(lab.stations)
    audit.log_event(rules.LAB_DELETED, category="USER",
                    remarks=f"Laboratory {name} deleted with {count} station{'s' if count != 1 else ''}")
    db.session.delete(lab)
    if not _saved(f"the deletion of laboratory {lab_id}"):
        return redirect(url_for("records.laboratory", lab_id=lab_id))
    flash(f"{name} deleted." + (f" {freed} item{'s were' if freed != 1 else ' was'} taken off its stations." if freed else ""),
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
    waiting, _other = rules.lab_equipment(lab)  # room equipment (air conditioner, printer, ...) is not shown
    # Which stations still have each slot free, for the Assign editor: {slot: [station id, ...]}.
    free = {key: [s.station_id for s in lab.stations if key not in rules.slots_of(s)] for key, _ in rules.SLOTS}
    # Stations with an item of the wrong kind in a slot (put there before only computer equipment was allowed).
    wrong = [s.name for s in lab.stations if any(not rules.fits(a, k) for k, a in rules.slots_of(s).items())]
    # Which marks the stations table uses, for its key: 2 For Repair, 3 Unserviceable.
    marks = {rules.item_state(a.condition) for s in lab.stations for a in s.assets}
    return _no_store(render_template(
        "lab_custodian/laboratory.html", nav="laboratories", lab=lab, slots=rules.SLOTS, slots_of=rules.slots_of,
        item_state=rules.item_state, most=rules.MOST_STATIONS,
        waiting=waiting, free=free,
        is_set=rules.is_set, slot_label=rules.SLOT_LABEL, fits=rules.fits, wrong=wrong, marks=marks,
    ))


@records_bp.route("/laboratories/<int:lab_id>/assign/<int:asset_id>", methods=["POST"])
@lab_custodian_required
def assign_lab_asset(lab_id, asset_id):
    """Put one of the laboratory's unassigned assets at one of its stations."""
    back = redirect(url_for("records.laboratory", lab_id=lab_id) + "#sec-waiting")
    station = db.session.query(LabStation).filter_by(
        station_id=request.form.get("station", type=int) or 0, lab_id=lab_id).with_for_update().first()
    asset = db.session.query(ItAsset).filter_by(asset_id=asset_id).with_for_update().populate_existing().first()
    if station is None or asset is None:
        db.session.rollback()
        flash("Choose one of this laboratory's stations." if asset else "That asset is no longer in the inventory.", "error")
        return back
    slot = request.form.get("slot", "")
    problem = rules.assign_problem(asset, station, slot)
    if problem:
        db.session.rollback()
        flash(problem, "error")
        return back
    chosen = dict(rules.slots_of(station))
    chosen[slot] = asset
    try:
        rules.apply_station(station, {"name": station.name}, chosen, current_user)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to assign asset %s to station %s.", asset_id, station.station_id)
        flash("Unable to save the change. Nothing was changed. Please try again.", "error")
        return back
    flash(f"Property {asset.property_number} put at {station.name} as its {rules.SLOT_LABEL[slot]}.", "success")
    return back


@records_bp.route("/laboratories/stations/<int:station_id>/delete", methods=["POST"])
@lab_custodian_required
def delete_lab_station(station_id):
    station = _get_station(station_id, lock=True)
    lab_id, lab, name = station.lab_id, station.lab, station.name
    freed = _free_equipment([station.station_id], "station")  # its items go back to Waiting for a Station
    audit.log_event(rules.STATION_REMOVED, category="USER", remarks=rules.lab_remark(lab, f"station {name} removed"))
    db.session.delete(station)
    rules.touch(lab, current_user)
    if _saved(f"the removal of station {station_id}"):
        flash(f"{name} deleted from {lab.name}."
              + (f" {freed} item{'s are' if freed != 1 else ' is'} now in Waiting for a Station." if freed else ""), "success")
    return redirect(url_for("records.laboratory", lab_id=lab_id))


# ------------------------------------------------------------------ one station
def _new_station(lab):
    """A stand-in for the station being added (not in the database), for the form and its checks."""
    return SimpleNamespace(station_id=None, lab=lab, lab_id=lab.lab_id, name="", condition=None, assets=[], updated_at=None)


def _station_page(station, values=None, problems=(), status=200):
    creating = station.station_id is None
    current = rules.slots_of(station)
    timeline = [] if creating else [
        {"when": entry.created_at, "text": activity_text.describe_entry(entry),
         "who": actor.full_name if actor else "a former user"} for entry, actor in rules.station_history(station)]
    return _no_store((render_template(
        "lab_custodian/lab_station.html", nav="laboratories", station=station, lab=station.lab, slots=rules.SLOTS,
        creating=creating, origin={"lab": station.lab_id} if creating else {"station": station.station_id},
        values=values or {"name": station.name,
                          **{key: current[key].property_number if key in current else "" for key, _ in rules.SLOTS}},
        current=current, problems=problems, unsaved=values is not None, version=rules.version(station),
        condition=None if creating else rules.station_condition(station), choices=rules.free_assets(station), timeline=timeline,
        fits=rules.fits, wrong=[label for key, label in rules.SLOTS if key in current and not rules.fits(current[key], key)],
    ), status))


@records_bp.route("/laboratories/<int:lab_id>/stations/new", methods=["GET", "POST"])
@lab_custodian_required
def new_lab_station(lab_id):
    lab = _get_lab(lab_id, full=True)
    if request.method == "GET":
        values = {"name": rules.next_station_name(lab), **{key: "" for key, _ in rules.SLOTS}}
        return _station_page(_new_station(lab), values)
    values = rules.station_values(request.form)
    problems, chosen = rules.station_problems(values, _new_station(lab))
    if problems:
        return _station_page(_new_station(lab), values, problems, 400)
    lab = _get_lab(lab_id, lock=True)
    problems, chosen = rules.station_problems(values, _new_station(lab))  # again, now that the laboratory is locked
    if problems:
        db.session.rollback()
        return _station_page(_new_station(_get_lab(lab_id, full=True)), values, problems, 400)
    ids = [asset.asset_id for asset in chosen.values() if asset is not None]
    if ids:
        db.session.query(ItAsset).filter(ItAsset.asset_id.in_(ids)).with_for_update().populate_existing().all()
    try:
        station = LabStation(lab=lab, name=values["name"], position=max([s.position for s in lab.stations] or [0]) + 1,
                             updated_by=current_user.id)
        db.session.add(station)
        db.session.flush()
        audit.log_event(rules.STATIONS_ADDED, category="USER",
                        remarks=rules.lab_remark(lab, f"1 station added ({station.name})"))
        rules.apply_station(station, values, chosen, current_user)
        rules.touch(lab, current_user)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to add a station to laboratory %s.", lab_id)
        flash("Unable to add the station. Nothing was changed. Please try again.", "error")
        return _station_page(_new_station(_get_lab(lab_id, full=True)), values, (), 500)
    flash(f"{station.name} added to {lab.name}.", "success")
    return redirect(url_for("records.laboratory", lab_id=lab_id))


@records_bp.route("/laboratories/stations/<int:station_id>", methods=["GET", "POST"])
@lab_custodian_required
def lab_station(station_id):
    station = _get_station(station_id)
    if request.method == "GET":
        return _station_page(station)
    values = rules.station_values(request.form)
    problems, chosen = rules.station_problems(values, station)
    if problems:
        return _station_page(station, values, problems, 400)
    station = _get_station(station_id, lock=True)
    if request.form.get("version") != rules.version(station):
        db.session.rollback()
        flash("This station was changed by someone else while you were editing. Check the values and save again.", "warning")
        return _station_page(_get_station(station_id), values, (), 409)
    # Lock the chosen assets too, so two people cannot put one asset at two stations at once.
    ids = [asset.asset_id for asset in chosen.values() if asset is not None]
    if ids:
        db.session.query(ItAsset).filter(ItAsset.asset_id.in_(ids)).with_for_update().populate_existing().all()
    try:
        changes = rules.apply_station(station, values, chosen, current_user)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to update station %s.", station_id)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return _station_page(_get_station(station_id), values, (), 500)
    flash(f"{station.name} updated." if changes else "No changes to save.", "success" if changes else "info")
    return redirect(url_for("records.laboratory", lab_id=station.lab_id))


# ------------------------------------------------------------------ export and import
LAB_SHEET_COLUMNS = [
    Column("lab", "Laboratory", width=24), Column("room", "Room / Building", width=24), Column("station", "Station", width=12),
    *[Column(key, label, width=20) for key, label in rules.SLOTS], Column("condition", "Condition", width=16, info=True),
]
PREVIEW_SHOWN = 300


@records_bp.route("/laboratories/export")
@lab_custodian_required
def export_laboratories():
    rows = rules.export_rows(rules.list_filters(request.args))
    if len(rows) > sheets.MAX_ROWS:
        flash(f"There are more than {sheets.MAX_ROWS:,} rows. Use the search to export fewer laboratories.", "warning")
        return redirect(url_for("records.laboratories"))
    body = sheets.workbook("Laboratories", LAB_SHEET_COLUMNS, rows)
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"laboratory stations (XLSX), {len(rows)} record(s)")
    db.session.commit()
    return sheets.download(body, "laboratories")


def _lab_file_rows(table, mapping, plan):
    """The rows of the file as they are in it, each with what the import does to it (as in the IT asset import)."""
    width = len(table["headers"])
    by_row = {entry["row"]: entry for entry in plan.entries}
    reasons = {item["row"]: item["reason"] for item in plan.skipped}
    rows = []
    for raw in table["rows"][:PREVIEW_SHOWN]:
        number, cells = raw[0], [_cell_text(cell) for cell in raw[1:width + 1]]
        cells += [""] * (width - len(cells))
        entry, changed = by_row.get(number), {}
        if entry is not None and entry["kind"] == "update":
            for line in entry["lines"]:
                if line["key"] in mapping:
                    changed[mapping[line["key"]]] = line["old"] or "empty"
        kind = entry["kind"] if entry else ("skip" if number in reasons else "same")
        note = reasons.get(number) or "; ".join((entry or {}).get("notes", []))
        rows.append({"row": number, "kind": kind, "cells": cells, "changed": changed, "note": note})
    return rows


def _lab_plan(data):
    mapping = rules.file_mapping(data["headers"])
    return mapping, rules.plan_import(data, mapping)


@records_bp.route("/laboratories/import", methods=["POST"])
@lab_custodian_required
def import_laboratories():
    """The file chosen with Import File: read it and open its review. Nothing is saved before Confirm Import."""
    back = redirect(url_for("records.laboratories"))
    storage = request.files.get("file")
    if storage is None or not storage.filename:
        flash("Choose the Excel or CSV file to import.", "error")
        return back
    name = Path(storage.filename).name[-200:]
    body = storage.stream.read(asset_rules.MAX_FILE_BYTES + 1)
    try:
        table = asset_rules.read_file(name, body)
    except asset_rules.ImportError_ as error:
        flash(str(error), "error")
        return back
    except Exception:  # noqa: BLE001
        current_app.logger.exception("A laboratories file could not be read.")
        flash("The file could not be read. It may be damaged.", "error")
        return back
    token = asset_rules.hold(current_user.id, name, body, table)
    _, plan = _lab_plan(table)
    if not plan.errors and not plan.entries:
        asset_rules.discard(current_user.id, token)
        flash(f"{name} has no changes. Everything in it is already saved.", "success")
        return back
    return redirect(url_for("records.review_laboratory_import", token=token))


@records_bp.route("/laboratories/import/<token>")
@lab_custodian_required
def review_laboratory_import(token):
    data = asset_rules.held(current_user.id, token)
    if data is None:
        flash("This import was already saved, cancelled or has expired. Choose the file again if it is still needed.", "warning")
        return redirect(url_for("records.laboratories"))
    mapping, plan = _lab_plan(data)
    if not plan.errors and not plan.entries:
        asset_rules.discard(current_user.id, token)
        flash(f"{data['file_name']} has no changes. Everything in it is already saved.", "success")
        return redirect(url_for("records.laboratories"))
    return _no_store(render_template(
        "lab_custodian/laboratory_import.html", nav="laboratories", data=data, token=token, plan=plan,
        digest=plan.digest(), headers=data["headers"], file_rows=_lab_file_rows(data, mapping, plan), shown=PREVIEW_SHOWN,
    ))


@records_bp.route("/laboratories/import/<token>/cancel", methods=["POST"])
@lab_custodian_required
def cancel_laboratory_import(token):
    asset_rules.discard(current_user.id, token)
    flash("Import cancelled. Nothing was changed.", "info")
    return redirect(url_for("records.laboratories"))


@records_bp.route("/laboratories/import/<token>/confirm", methods=["POST"])
@lab_custodian_required
def confirm_laboratory_import(token):
    data = asset_rules.held(current_user.id, token)
    if data is None:
        flash("This import was already saved, cancelled or has expired. Choose the file again if it is still needed.", "warning")
        return redirect(url_for("records.laboratories"))
    _, plan = _lab_plan(data)
    if plan.errors or plan.digest() != request.form.get("digest"):
        db.session.rollback()
        flash("The laboratories changed after the preview, so nothing was saved yet. Check the updated preview and confirm again.", "warning")
        return redirect(url_for("records.review_laboratory_import", token=token))
    claimed = asset_rules.claim(current_user.id, token)
    if claimed is None:
        db.session.rollback()
        flash("This import was already saved.", "warning")
        return redirect(url_for("records.laboratories"))
    _, upload = claimed
    summary = rules.import_summary(plan)
    try:
        rules.apply_import(plan, current_user)
        audit.log_event(rules.IMPORT_ACTION, category="USER", remarks=f"Imported “{data['file_name']}”: {summary}")
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("Someone changed the same laboratories at the same time. Nothing was saved. Import the file again.", "error")
        return redirect(url_for("records.laboratories"))
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to import a laboratories file.")
        flash("Unable to import the file. Nothing was saved. Please try again.", "error")
        return redirect(url_for("records.laboratories"))
    finally:
        upload.unlink(missing_ok=True)
    flash(f"Import complete: {summary}.", "success")
    return redirect(url_for("records.laboratories"))
