"""Laboratory Custodian: IT Asset Management.

The inventory list (live search, filters, sorting and pages), the details of one asset with its shelf life and
change history, editing of the operational fields, the import of Excel, PDF or CSV property records (a preview
in the file's own columns, then Confirm) and every import made, each with its own display and file.
The rules live in services/lab_custodian/it_assets.py (the assets) and services/lab_custodian/asset_imports.py (the imports). There is no Add or Delete: assets come only from imports and are kept.
"""
import json
import uuid
from datetime import date
from functools import wraps
from pathlib import Path

from flask import abort, current_app, flash, g, jsonify, make_response, redirect, render_template, request, send_from_directory, session, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename

from database.connection import db
from database.models import ItAsset, ItAssetImport, LabStation, Laboratory
from services.lab_custodian import asset_maintenance, pc_distribution, shelf_life_reminders
from services.shared import audit, import_reply, listing, sheets, transfer_history
from services.lab_custodian import asset_imports as imports
from services.lab_custodian import it_assets as rules
from services.lab_custodian import laboratories as lab_rules
from services.shared.sheets import Column

from users.shared.records_blueprint import records_bp

PLACED = "placed_pcs"  # in the session: where the PCs just assigned were put
ASK_ASSIGN = "ask_assign_pcs"  # in the session: the import just confirmed has PCs in no laboratory

POSITION = "Laboratory Custodian"
PREVIEW_SHOWN = 300


def _change_columns(entries):
    """The fields (labels, in inventory order) that an import adds or changes for at least one asset, plus Description."""
    used = {line["label"] for entry in entries for line in entry.get("lines", [])}
    return [f.label for f in rules.FIELDS[1:] if f.label in used or f.key == "description"]


def _file_rows(table, mapping, entries, skipped):
    """The rows of an imported file as they are in it (its own columns and order), each with what the import does to
    it: New, Updated (with the changed cells and their old values), Unchanged or Skipped (with the reason)."""
    width = len(table["headers"])
    positions = {f.label: mapping[f.key] for f in rules.FIELDS if f.key in mapping}
    by_row = {entry["row"]: entry for entry in entries}
    reasons = {item["row"]: item["reason"] for item in skipped}
    # No acquisition date column: the year the property code gives, shown in an extra column at the end.
    code_positions = None if "acquisition_year" in mapping else \
        [mapping[k] for k in ("new_property_code", "old_property_code", "property_number") if k in mapping]
    rows = []
    for raw in table["rows"][:PREVIEW_SHOWN]:
        number, cells = raw[0], [_cell_text(cell) for cell in raw[1:width + 1]]
        cells += [""] * (width - len(cells))
        entry, changed = by_row.get(number), {}
        if entry is not None and entry["kind"] == "update":
            for line in entry["lines"]:
                if line["label"] in positions:
                    changed[positions[line["label"]]] = line["old"] or "empty"
        kind = entry["kind"] if entry else ("skip" if number in reasons else "same")
        note = reasons.get(number) or " ".join((entry or {}).get("notes", []))
        row = {"row": number, "kind": kind, "cells": cells, "changed": changed, "note": note}
        if code_positions is not None:
            found = next((y for y in (rules.year_from_code(cells[p]) for p in code_positions) if y), None)
            row["derived_date"] = str(found) if found else ""
            row["derived_after"] = code_positions[0] if code_positions else len(cells) - 1
            row["date_changed"] = kind == "update" and any(line["label"] == "Acquisition Date" for line in entry["lines"])
        rows.append(row)
    return rows


def _cell_text(value):
    value = rules.shown_cell(value)
    if isinstance(value, date):
        return value.strftime("%m/%d/%Y")
    return "" if value is None else str(value).strip()


@records_bp.app_template_filter("condition_tone")
def _condition_tone(condition):
    """The colour of a condition chip (services.lab_custodian.it_assets.condition_tone)."""
    return rules.condition_tone(condition)


def lab_custodian_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        if not current_user.is_approved or (current_user.position or "").strip() != POSITION:
            abort(403)
        # Imports and field changes write their own log entries; the generic request entry would only repeat them.
        g.audit_logged = True
        return view(*args, **kwargs)
    return wrapped


def _no_store(response):
    response = make_response(response)
    response.headers["Cache-Control"] = "no-store"
    return response


def _get_asset(asset_id):
    asset = db.session.get(ItAsset, asset_id)
    if asset is None:
        abort(404)
    return asset


# ------------------------------------------------------------------ the inventory
@records_bp.route("/it-assets")
@lab_custodian_required
def it_assets():
    """The main page: the newest import, in its own columns. Without one (or with filters, as in older links): all the
    assets."""
    latest = None if request.args else imports.latest()
    if latest is None:
        return redirect(url_for("records.all_it_assets", **request.args.to_dict()))
    record, shown = latest
    return _no_store(render_template(
        "lab_custodian/it_assets_latest.html", nav="it_assets", record=record,
        hidden=imports.hidden_columns(shown["headers"], [shown.get(key) for key in imports.KEPT]),
        shown=imports.add_facts(imports.with_edits(record, shown)), **_assignment()))


def _assignment():
    """For the inventory pages: the PCs that wait for a laboratory (highlighted), whether to ask about them now (once, after
    an import), and where the PCs just assigned were put (once)."""
    return {"waiting": pc_distribution.waiting(), "ask_assign": session.pop(ASK_ASSIGN, False), "placed": session.pop(PLACED, None)}


@records_bp.route("/it-assets/assign-laboratories", methods=["POST"])
@lab_custodian_required
def assign_laboratories():
    """Yes, Assign Now: every PC that waits gets a place in a laboratory."""
    try:
        places = pc_distribution.assign(current_user)
        in_labs = pc_distribution.for_popup(places)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to assign the PCs to the laboratories.")
        flash("Unable to assign the PCs. Nothing was changed. Please try again.", "error")
        return redirect(url_for("records.it_assets"))
    if places:
        session[PLACED] = in_labs  # shown once, in a pop-up of the page that opens next
        shelf_life_reminders.refresh(current_user)  # those of the assets in a laboratory
    else:
        flash("All PCs are already in a laboratory.", "info")
    return redirect(url_for("records.it_assets"))


@records_bp.route("/it-assets/all")
@lab_custodian_required
def all_it_assets():
    """Every asset of the inventory, from all the imports, with search, filters and sorting."""
    filters = rules.list_filters(request.args)
    on = rules.today()
    pagination = listing.page_of(rules.assets_query(filters, on))
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = _no_store(render_template(
        "lab_custodian/_it_asset_results.html" if partial else "lab_custodian/it_assets.html",
        nav="it_assets", pagination=pagination, filters=filters, has_filters=rules.has_filters(filters),
        sorts=rules.SORTS, options=rules.filter_options(filters, on),
        shelf_life=lambda asset: rules.shelf_life(asset, on),
        **({"waiting": pc_distribution.waiting()} if partial else _assignment()),
    ))
    response.headers["Vary"] = "X-Requested-With"
    return response


# The inventory as an Excel file, with the columns of the property records file, so it can be imported again.
ASSET_SHEET_COLUMNS = [
    Column("property_number", "Property Number", width=22), Column("acquisition_year", "Acquisition Date", width=16),
    Column("description", "Description", "long", width=44), Column("old_property_code", "Old Property Code", width=20),
    Column("new_property_code", "New Property Code", width=22), Column("acquisition_cost", "Acquisition Cost", "money", width=16),
    Column("accountable_person", "Accountable Person", width=24), Column("assigned_to", "Assigned To", width=22),
    Column("office", "Office", width=18), Column("location", "Location", width=20), Column("condition", "Condition", width=16),
    Column("remarks", "Remarks", "long", width=32),
]


@records_bp.route("/it-assets/export-latest")
@lab_custodian_required
def export_latest_it_assets():
    """The main page (the newest import) as an Excel file, in its own columns."""
    latest = imports.latest()
    if latest is None:
        return redirect(url_for("records.export_it_assets"))
    record, shown = latest[0], imports.with_edits(*latest)
    if len(shown["rows"]) > sheets.MAX_ROWS:
        flash(f"The import has more than {sheets.MAX_ROWS:,} rows. Download its file from Import & Export History instead.", "warning")
        return redirect(url_for("records.it_assets"))
    columns = [Column(str(n), header, "long" if any(len(r["cells"][n]) > 60 for r in shown["rows"]) else "text",
                      width=44 if any(len(r["cells"][n]) > 60 for r in shown["rows"]) else 22)
               for n, header in enumerate(shown["headers"])]
    rows = [{str(n): cell for n, cell in enumerate(row["cells"])} for row in shown["rows"]]
    body = sheets.workbook("IT Assets", columns, rows)
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"laboratory IT assets (XLSX), {len(rows)} record(s)")
    db.session.commit()
    return transfer_history.exported(sheets.download(body, "it-assets"), "IT Asset Management", len(rows))


@records_bp.route("/it-assets/export")
@lab_custodian_required
def export_it_assets():
    filters = rules.list_filters(request.args)
    assets = rules.assets_query(filters).limit(sheets.MAX_ROWS + 1).all()
    if len(assets) > sheets.MAX_ROWS:
        flash(f"There are more than {sheets.MAX_ROWS:,} assets. Use the search or filters to export fewer.", "warning")
        return redirect(_back_to_list())
    rows = []
    for asset in assets:
        row = {c.key: getattr(asset, c.key) for c in ASSET_SHEET_COLUMNS}
        row["acquisition_year"] = str(asset.acquisition_year or "") or asset.acquisition_date_text or ""
        row["acquisition_cost"] = float(asset.acquisition_cost) if asset.acquisition_cost is not None else None
        rows.append(row)
    body = sheets.workbook("IT Assets", ASSET_SHEET_COLUMNS, rows)
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"laboratory IT assets (XLSX), {len(rows)} record(s)")
    db.session.commit()
    return transfer_history.exported(sheets.download(body, "it-assets"), "IT Asset Management", len(rows),
                                     lambda: transfer_history.used(filters, rules.filter_options(filters)))


def _back_to_list():
    """The list the user came from (kept in ?back=): all the assets, with their search and filters ("all": none), or
    the main page."""
    back = request.values.get("back", "")
    if not back or back.startswith(("/", "http")):
        return url_for("records.it_assets")
    return url_for("records.all_it_assets") + ("" if back == "all" else "?" + back)


def _origin():
    """The laboratory or station page the asset was opened from (kept in ?lab= or ?station=), so Back returns there:
    ({"lab": id} or {"station": id} or both, back url, back label), or None when it was opened from the inventory. Both:
    opened from the laboratory's page at that station, so Back returns to the laboratory."""
    station_id = request.values.get("station", type=int)
    station = db.session.get(LabStation, station_id) if station_id else None
    if station is not None and request.values.get("lab", type=int) == station.lab_id:
        return ({"lab": station.lab_id, "station": station.station_id},
                url_for("records.laboratory", lab_id=station.lab_id), station.lab.name)
    if station is not None:
        return ({"station": station.station_id}, url_for("records.view_lab_station", station_id=station.station_id),
                station.name)
    lab_id = request.values.get("lab", type=int)
    lab = db.session.get(Laboratory, lab_id) if lab_id else None
    if lab is not None:
        return {"lab": lab.lab_id}, url_for("records.laboratory", lab_id=lab.lab_id), lab.name
    return None


def _render_asset(asset, editing=False, values=None, problems=(), status=200, lab_values=None):
    origin = _origin()
    lab_record = lab_rules.station_record(asset, request.form.get("station_id", type=int) or request.values.get("station", type=int),
                                          request.values.get("lab", type=int))
    columns, blank, others = imports.listing(asset)  # Edit has the columns of the asset's newest import; blank there: blank here
    return _no_store((render_template(
        "lab_custodian/it_asset_details.html", nav="laboratories" if origin else "it_assets", asset=asset, editing=editing,
        origin=origin[0] if origin else {}, from_lab=bool(origin),
        back_label=origin[2] if origin else "IT Asset Management",
        blank=blank, others=others,
        values={f.key: "" if f.key in blank else getattr(asset, f.key) or "" for f in rules.EDITABLE} | (values or {}), problems=problems, columns=columns,
        fields=rules.FIELD_BY_KEY, show=rules.show, life=rules.shelf_life(asset),
        warranty=imports.warranty(asset, imports.appearances(asset)), acquired_on=imports.acquired_on(asset),
        lab_record=lab_record, lab_values=lab_values or {},
        station_version=lab_rules.version(lab_record["station"]) if lab_record else "", value_longest=lab_rules.VALUE_LONGEST,
        this_year=rules.today().year,
        version=rules.version(asset), upkeep=asset_maintenance.of(asset), maint=asset_maintenance,
        back_url=origin[1] if origin else _back_to_list(), back_query=request.values.get("back", ""),
        from_list=request.values.get("opened") == "list", unsaved=values is not None or lab_values is not None,
    ), status))


@records_bp.route("/it-assets/<int:asset_id>")
@lab_custodian_required
def it_asset_details(asset_id):
    return _render_asset(_get_asset(asset_id))


@records_bp.route("/it-assets/<int:asset_id>/edit", methods=["GET", "POST"])
@lab_custodian_required
def edit_it_asset(asset_id):
    """Edit an asset and, with the same Save, the values of its laboratory record: both are saved, or neither."""
    asset = _get_asset(asset_id)
    if request.method == "GET":
        return _render_asset(asset, editing=True)

    values = rules.edit_values(request.form)
    record = lab_rules.station_record(asset, request.form.get("station_id", type=int)) if request.form.get("station_id") else None
    fields = [(key, heading, old) for key, heading, old, editable in record["fields"] if editable] if record else []
    lab_values = {key: rules.clean_text(request.form[f"detail:{key}"]) for key, _, _ in fields
                  if f"detail:{key}" in request.form}
    problems = rules.edit_problems(values)
    if record:
        problems += [f"{heading} can have at most {lab_rules.VALUE_LONGEST} characters." for key, heading, _ in fields
                             if len(lab_values.get(key, "")) > lab_rules.VALUE_LONGEST]
    if problems:
        return _render_asset(asset, True, values, problems, 400, lab_values)

    asset = db.session.query(ItAsset).filter_by(asset_id=asset_id).with_for_update().one()
    station = None
    if request.form.get("station_id"):
        station = db.session.query(LabStation).filter_by(
            station_id=request.form.get("station_id", type=int)).with_for_update().populate_existing().first()
    # Also refused: its laboratory record is gone, or is now another station.
    moved = request.form.get("station_id") and (
        station is None or record is None or record["station"].station_id != station.station_id
        or request.form.get("station_version") != lab_rules.version(station))
    if request.form.get("version") != rules.version(asset) or moved:
        db.session.rollback()
        flash("This asset was changed by someone else while you were editing. Check the values below and save again.", "warning")
        return _render_asset(_get_asset(asset_id), True, values, (), 409, lab_values)
    try:
        changed = rules.apply_edit(asset, values, current_user, imports.as_listed(asset)[1])
        for f, old, new in changed:
            audit.log_event(rules.EDIT_ACTIONS[f.key], category="USER", remarks=rules.edit_remark(asset, f, old, new))
        if station is not None:
            # A value left as it was is not a change, even when it is written in a way cleaning would alter.
            new_values = {key: lab_values[key] for key, _, old in fields
                          if key in lab_values and rules.clean_text(lab_values[key]) != rules.clean_text(old)}
            changed += [None] * lab_rules.apply_details(station, new_values, current_user, keys=new_values)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to update IT asset %s.", asset_id)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return _render_asset(_get_asset(asset_id), True, values, (), 500, lab_values)
    if not changed:
        flash("No changes to save.", "info")
    else:
        flash(f"Property {asset.property_number} updated.", "success")
    return redirect(url_for("records.it_asset_details", asset_id=asset_id, back=request.form.get("back") or None,
                            lab=request.form.get("lab", type=int) or None,
                            station=request.form.get("station", type=int) or None))


# ------------------------------------------------------------------ importing
@records_bp.route("/it-assets/import", methods=["GET", "POST"])
@lab_custodian_required
def import_it_assets():
    """The file chosen with Import: read it and open its preview. A refused file goes back to where it was chosen."""
    if request.method == "GET":
        return redirect(url_for("records.it_assets"))
    back = url_for("records.it_asset_imports" if request.form.get("back") == "imports" else "records.it_assets")
    storage = request.files.get("file")
    if storage is None or not storage.filename:
        return import_reply.refused("Choose the Excel, PDF or CSV file to import.", back)
    name = Path(storage.filename).name[-200:]
    body = storage.stream.read(imports.MAX_FILE_BYTES + 1)
    try:
        table = imports.read_import(name, body)
        mapping = imports.map_columns(table["headers"], table["rows"])
    except rules.ImportError_ as error:
        return import_reply.refused(str(error), back)
    except Exception:  # noqa: BLE001
        current_app.logger.exception("An inventory file could not be read.")
        return import_reply.refused("The file could not be read. It may be damaged.", back)
    token = rules.hold(current_user.id, name, body, table, mapping)
    return import_reply.opened(url_for("records.review_it_asset_import", token=token))


def _held_or_restart(token):
    data = rules.held(current_user.id, token)
    if data is None:
        flash("This import was already saved, cancelled or has expired. Choose the file again if it is still needed.", "warning")
    return data


@records_bp.route("/it-assets/import/<token>")
@lab_custodian_required
def review_it_asset_import(token):
    """The preview of a file in its own columns, before Confirm. Its sheets and columns are recognized
    automatically. The Remarks and the Condition are not in its table: they are viewed and edited on an asset's page."""
    data = _held_or_restart(token)
    if data is None:
        return redirect(url_for("records.it_assets"))
    plan = imports.build_plan(data)
    return _no_store(render_template(
        "lab_custodian/it_asset_import.html", nav="it_assets", data=data, token=token, plan=plan, digest=plan.digest(),
        kinds=imports.KINDS, fields=rules.FIELD_BY_KEY,
        hidden=imports.hidden_columns(plan.headers, plan.kept.values())))


@records_bp.route("/it-assets/import/<token>/cancel", methods=["POST"])
@lab_custodian_required
def cancel_it_asset_import(token):
    rules.discard(current_user.id, token)
    flash("Import cancelled. Nothing was changed.", "info")
    return redirect(url_for("records.it_assets"))


@records_bp.route("/it-assets/import/<token>/confirm", methods=["POST"])
@lab_custodian_required
def confirm_it_asset_import(token):
    review = url_for("records.review_it_asset_import", token=token)
    data = _held_or_restart(token)
    if data is None:
        return import_reply.opened(url_for("records.it_assets"))
    plan = imports.build_plan(data, lock=True)
    if plan.digest() != request.form.get("digest"):
        db.session.rollback()
        flash("The inventory changed after the preview, so nothing was saved yet. Check the updated preview, "
              f"{'type your changes again ' if request.form.get('edits') else ''}and confirm again.", "warning")
        return import_reply.opened(review)
    edits = imports.read_edits(request.form.get("edits"), plan)
    if edits:
        plan = imports.build_plan(data, lock=True, edits=edits)
    claimed = rules.claim(current_user.id, token)
    if claimed is None:
        db.session.rollback()
        flash("This import was already saved.", "warning")
        return import_reply.opened(url_for("records.it_assets"))
    _, upload = claimed

    stored = f"{uuid.uuid4().hex}{Path(data['file_name']).suffix.lower()}"
    target = rules.import_folder() / stored

    def keep_preview():
        if target.exists():
            target.replace(upload)
        rules.restore(token, data)

    try:
        again = imports.same_as_last(upload)
        upload.replace(target)
        record = imports.save(plan, data, current_user, stored)
        reference = imports.reference(record)
        audit.log_event(rules.IMPORT_ACTION, category="USER",
                        remarks=f"Imported “{data['file_name']}”: {rules.import_summary(record)} ({reference})")
        located = pc_distribution.locate(record, current_user)  # Location: the laboratory each asset is in
        # Its PCs in no laboratory are not placed yet: the page that opens next asks first.
        lab_rules.forget_records()
        ask = bool(pc_distribution.assets_of(record) & pc_distribution.waiting())
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        keep_preview()
        return import_reply.refused("Another import added some of these Property Numbers at the same time. Nothing was "
                                    "saved. Confirm again to see the updated preview.", review)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        keep_preview()
        current_app.logger.exception("Unable to import an inventory file.")
        return import_reply.refused("Unable to import the file. Nothing was saved. Please try again.", review)
    transfer_history.imported("IT Asset Management", data["file_name"], target.read_bytes() if target.is_file() else None,
                              len(plan.rows), plan.count("add"), plan.count("update"), plan.count("same"),
                              plan.count("check", "repeat"))
    message = "File imported successfully."
    if again:
        changed = plan.count("add") + len(located | {row["asset"] for row in plan.rows if row["kind"] == "update"})
        message = "File re-imported successfully. " + (
            f"{changed:,} asset{'' if changed == 1 else 's'} updated." if changed else "No changes detected.")
    if ask:
        session[ASK_ASSIGN] = True
    flash(message, "success")
    return import_reply.opened(url_for("records.it_assets"))


# ------------------------------------------------------------------ import history
@records_bp.route("/it-assets/imports")
@lab_custodian_required
def it_asset_imports():
    filters = imports.history_filters(request.args)
    pagination = listing.page_of(imports.history_query(filters).order_by(ItAssetImport.imported_at.desc(), ItAssetImport.import_id.desc()))
    return _no_store(render_template("lab_custodian/it_asset_imports.html", nav="it_assets", pagination=pagination,
                                     filters=filters, has_filters=any(filters.values()), options=imports.history_options(filters),
                                     reference=imports.reference, removed_count=lambda r: len(rules.removed_entries(r))))


def _get_import(import_id):
    record = db.session.get(ItAssetImport, import_id)
    if record is None:
        abort(404)
    return record


def _import_display(record, shown):
    """An import's own display, as it was saved, with today's shelf life of the assets its rows are connected to."""
    ids, on = {r["asset"] for r in shown["rows"] if r["asset"]}, rules.today()
    lives = {a.asset_id: rules.shelf_life(a, on) for a in ItAsset.query.filter(ItAsset.asset_id.in_(ids))} if ids else {}
    return _no_store(render_template(
        "lab_custodian/it_asset_import_display.html", nav="it_assets", record=record, shown=imports.add_facts(shown), kinds=imports.KINDS,
        reference=imports.reference(record), lives=lives,
        hidden=imports.hidden_columns(shown["headers"], [shown.get(key) for key in imports.KEPT]),
        file_kept=(rules.import_folder() / Path(record.stored_name).name).is_file()))


@records_bp.route("/it-assets/imports/<int:import_id>")
@lab_custodian_required
def it_asset_import_details(import_id):
    record = _get_import(import_id)
    shown = imports.display(record)
    if shown is not None:
        return _import_display(record, shown)
    # An import made before each kept its own display: its file is read again.
    try:
        report = json.loads(record.report or "{}")
        columns = {rules.renamed_key(k): v for k, v in json.loads(record.column_map or "{}").items()}
    except ValueError:
        report, columns = {}, {}
    entries, skipped, removed = report.get("entries", []), report.get("skipped", []), report.get("removed", [])
    path = rules.import_folder() / Path(record.stored_name).name
    headers = file_rows = None
    if path.is_file():  # the kept file, shown as it is
        try:
            table = rules.read_file(record.file_name, path.read_bytes())
            mapping = {key: table["headers"].index(name) for key, name in columns.items() if name in table["headers"]}
            headers, file_rows = table["headers"], _file_rows(table, mapping, entries, skipped)
        except Exception:  # noqa: BLE001
            current_app.logger.exception("The kept file of import %s could not be read.", import_id)
    return _no_store(render_template(
        "lab_custodian/it_asset_import_details.html", nav="it_assets", record=record, reference=imports.reference(record),
        entries=entries, skipped=skipped, columns=columns, change_columns=[label for label in _change_columns(entries) if not imports.off_table(label)],
        headers=headers, file_rows=file_rows, file_kept=path.is_file(), shown=PREVIEW_SHOWN, removed=removed,
        hidden=imports.hidden_columns(headers or (), [headers.index(columns[key]) for key in imports.KEPT if columns.get(key) in headers] if headers else ()),
    ))


@records_bp.route("/it-assets/imports/<int:import_id>/file")
@lab_custodian_required
def it_asset_import_file(import_id):
    record = _get_import(import_id)
    stored = Path(record.stored_name).name  # never trust a stored path
    if not (rules.import_folder() / stored).is_file():
        abort(404)
    response = send_from_directory(str(rules.import_folder()), stored, as_attachment=True,
                                   download_name=secure_filename(record.file_name) or stored, max_age=0)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response
