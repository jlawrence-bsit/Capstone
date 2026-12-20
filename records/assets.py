"""Laboratory Custodian: IT Asset Management.

The inventory list (live search, filters, sorting and pages), the details of one asset with its shelf life and
change history, editing of the operational fields, the import of official Excel or CSV property records (columns
matched automatically or by hand, a preview, then Confirm) and the history of every import with its file.
The rules live in services/it_assets.py. There is no Add or Delete: assets come only from imports and are kept.
"""
import json
import uuid
from datetime import date
from functools import wraps
from pathlib import Path

from flask import abort, current_app, flash, g, jsonify, make_response, redirect, render_template, request, send_from_directory, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename

from database.connection import db
from database.models import ItAsset, ItAssetImport, LabStation, Laboratory
from services import activity_text, audit, sheets
from services import it_assets as rules
from services.sheets import Column

from . import records_bp

POSITION = "Laboratory Custodian"
IMPORTS_PER_PAGE = 15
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
    """The colour of a condition chip (services.it_assets.condition_tone)."""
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
    filters = rules.list_filters(request.args)
    on = rules.today()
    pagination = rules.assets_query(filters, on).paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False)
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = _no_store(render_template(
        "lab_custodian/_it_asset_results.html" if partial else "lab_custodian/it_assets.html",
        nav="it_assets", pagination=pagination, filters=filters, has_filters=rules.has_filters(filters),
        sorts=rules.SORTS, shelf_choices=rules.SHELF_LIFE,
        offices=rules.distinct_values(ItAsset.office), locations=rules.distinct_values(ItAsset.location),
        conditions=rules.distinct_values(ItAsset.condition), condition_choices=rules.condition_choices(),
        shelf_life=lambda asset: rules.shelf_life(asset, on),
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
    return sheets.download(body, "it-assets")


def _back_to_list():
    """The inventory with the search and filters the user came from (kept in ?back=)."""
    back = request.values.get("back", "")
    return url_for("records.it_assets") + (("?" + back) if back and not back.startswith(("/", "http")) else "")


def _origin():
    """The laboratory or station page the asset was opened from (kept in ?lab= or ?station=), so Back returns there:
    ({"lab": id} or {"station": id} or {}, back url, back label), or None when it was opened from the inventory."""
    station_id = request.values.get("station", type=int)
    station = db.session.get(LabStation, station_id) if station_id else None
    if station is not None:
        return ({"station": station.station_id}, url_for("records.lab_station", station_id=station.station_id),
                station.name)
    lab_id = request.values.get("lab", type=int)
    lab = db.session.get(Laboratory, lab_id) if lab_id else None
    if lab is not None:
        return {"lab": lab.lab_id}, url_for("records.laboratory", lab_id=lab.lab_id), lab.name
    return None


def _render_asset(asset, editing=False, values=None, problems=(), status=200):
    origin = _origin()
    return _no_store((render_template(
        "lab_custodian/it_asset_details.html", nav="laboratories" if origin else "it_assets", asset=asset, editing=editing,
        origin=origin[0] if origin else {}, from_lab=bool(origin),
        back_label=origin[2] if origin else "IT Asset Management",
        values=values or {f.key: getattr(asset, f.key) or "" for f in rules.EDITABLE}, problems=problems,
        fields=rules.FIELD_BY_KEY, show=rules.show, life=rules.shelf_life(asset), timeline=_timeline(asset),
        conditions=rules.condition_choices(asset.condition),
        suggestions={key: rules.distinct_values(getattr(ItAsset, key)) for key in ("location", "accountable_person", "assigned_to")},
        version=rules.version(asset),
        back_url=origin[1] if origin else _back_to_list(), back_query=request.values.get("back", ""),
        unsaved=values is not None,
    ), status))


def _timeline(asset):
    """Where the record came from and every change to it, newest first."""
    items = [{"when": entry.created_at, "text": activity_text.describe_entry(entry),
              "who": actor.full_name if actor else "a former user"} for entry, actor in rules.history(asset)]
    for record, word in ((asset.first_import, "Added from"), (asset.last_import, "Updated from")):
        if record is not None and not (word == "Updated from" and asset.last_import_id == asset.first_import_id):
            items.append({"when": record.imported_at, "text": word, "file": record.file_name,
                          "link": url_for("records.it_asset_import_details", import_id=record.import_id),
                          "who": record.imported_by_name or "a former user"})
    return sorted(items, key=lambda item: item["when"], reverse=True)


@records_bp.route("/it-assets/<int:asset_id>")
@lab_custodian_required
def it_asset_details(asset_id):
    return _render_asset(_get_asset(asset_id))


@records_bp.route("/it-assets/<int:asset_id>/edit", methods=["GET", "POST"])
@lab_custodian_required
def edit_it_asset(asset_id):
    asset = _get_asset(asset_id)
    if request.method == "GET":
        return _render_asset(asset, editing=True)

    values = rules.edit_values(request.form)
    problems = rules.edit_problems(values)
    if problems:
        return _render_asset(asset, True, values, problems, 400)

    asset = db.session.query(ItAsset).filter_by(asset_id=asset_id).with_for_update().one()
    if request.form.get("version") != rules.version(asset):
        db.session.rollback()
        flash("This asset was changed by someone else while you were editing. Check the values below and save again.", "warning")
        return _render_asset(_get_asset(asset_id), True, values, (), 409)
    try:
        changed = rules.apply_edit(asset, values, current_user)
        for f, old, new in changed:
            audit.log_event(rules.EDIT_ACTIONS[f.key], category="USER", remarks=rules.edit_remark(asset, f, old, new))
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to update IT asset %s.", asset_id)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return _render_asset(_get_asset(asset_id), True, values, (), 500)
    if not changed:
        flash("No changes to save.", "info")
    else:
        flash(f"Property {asset.property_number} updated.", "success")
    return redirect(url_for("records.it_asset_details", asset_id=asset_id, back=request.form.get("back") or None,
                            lab=request.form.get("lab", type=int) or None,
                            station=request.form.get("station", type=int) or None))


@records_bp.route("/it-assets/<int:asset_id>/condition", methods=["POST"])
@lab_custodian_required
def update_it_asset_condition(asset_id):
    """The Condition of one asset, changed from its cell in the inventory. Answers JSON for the page to show."""
    _get_asset(asset_id)
    wanted = rules.clean_text(request.form.get("condition", ""))
    choices = {c.lower(): c for c in rules.condition_choices()}
    if wanted and wanted.lower() not in choices:
        return jsonify(ok=False, message="Choose a condition from the list."), 400
    wanted = choices.get(wanted.lower(), "")

    asset = db.session.query(ItAsset).filter_by(asset_id=asset_id).with_for_update().one()
    if request.form.get("version") != rules.version(asset):
        db.session.rollback()
        asset = _get_asset(asset_id)
        return jsonify(ok=False, condition=asset.condition or "", version=rules.version(asset),
                       message="This asset was changed by someone else. Its current condition is shown; choose again."), 409
    values = {f.key: getattr(asset, f.key) or "" for f in rules.EDITABLE}
    values["condition"] = wanted
    try:
        changed = rules.apply_edit(asset, values, current_user)
        for f, old, new in changed:
            audit.log_event(rules.EDIT_ACTIONS[f.key], category="USER", remarks=rules.edit_remark(asset, f, old, new))
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to update the condition of IT asset %s.", asset_id)
        return jsonify(ok=False, message="Unable to save the condition. Nothing was changed. Please try again."), 500
    message = (f"Condition of {asset.property_number} set to {asset.condition}." if asset.condition
               else f"Condition of {asset.property_number} cleared.") if changed else "No changes to save."
    return jsonify(ok=True, changed=bool(changed), condition=asset.condition or "", version=rules.version(asset), message=message)


# ------------------------------------------------------------------ importing
def _import_page(**context):
    g.audit_logged = True  # choosing and checking a file changes nothing, so it is not audited activity
    return _no_store(render_template(
        "lab_custodian/it_asset_import.html", nav="it_assets", fields=rules.FIELDS, shown=PREVIEW_SHOWN, **context))


@records_bp.route("/it-assets/import", methods=["GET", "POST"])
@lab_custodian_required
def import_it_assets():
    """The file chosen with Import File: read it and open its review. A refused file goes back to where it was chosen."""
    if request.method == "GET":
        return redirect(url_for("records.it_assets"))
    back = redirect(url_for("records.it_asset_imports" if request.form.get("back") == "imports" else "records.it_assets"))
    storage = request.files.get("file")
    if storage is None or not storage.filename:
        flash("Choose the Excel or CSV file to import.", "error")
        return back
    name = Path(storage.filename).name[-200:]
    body = storage.stream.read(rules.MAX_FILE_BYTES + 1)
    try:
        table = rules.read_file(name, body)
    except rules.ImportError_ as error:
        flash(str(error), "error")
        return back
    except Exception:  # noqa: BLE001
        current_app.logger.exception("An inventory file could not be read.")
        flash("The file could not be read. It may be damaged.", "error")
        return back
    token = rules.hold(current_user.id, name, body, table)
    if _nothing_to_import(token):
        return back
    return redirect(url_for("records.review_it_asset_import", token=token))


def _nothing_to_import(token, plan=None):
    """A file whose records are all saved already: no review page, just the message (and the held file is dropped)."""
    data = rules.held(current_user.id, token)
    plan = plan or (rules.plan_import(data, data["mapping"]) if data else None)
    if plan is None or plan.errors or plan.entries or plan.removed:
        return False
    rules.discard(current_user.id, token)
    flash(f"{data['file_name']} has no changes. Everything in it is already saved.", "success")
    return True


def _held_or_restart(token):
    data = rules.held(current_user.id, token)
    if data is None:
        flash("This import was already saved, cancelled or has expired. Choose the file again if it is still needed.", "warning")
    return data


@records_bp.route("/it-assets/import/<token>")
@lab_custodian_required
def review_it_asset_import(token):
    """What the file will add and update, before Confirm. Its columns are matched automatically."""
    data = _held_or_restart(token)
    if data is None:
        return redirect(url_for("records.it_assets"))
    plan = rules.plan_import(data, data["mapping"])
    if _nothing_to_import(token, plan):
        return redirect(url_for("records.it_assets"))
    return _import_page(data=data, token=token, plan=plan, digest=plan.digest(), headers=data["headers"],
                        file_rows=_file_rows(data, data["mapping"], plan.entries, plan.skipped))


@records_bp.route("/it-assets/import/<token>/cancel", methods=["POST"])
@lab_custodian_required
def cancel_it_asset_import(token):
    rules.discard(current_user.id, token)
    flash("Import cancelled. Nothing was changed.", "info")
    return redirect(url_for("records.it_assets"))


@records_bp.route("/it-assets/import/<token>/confirm", methods=["POST"])
@lab_custodian_required
def confirm_it_asset_import(token):
    data = rules.held(current_user.id, token)
    if data is None:
        flash("This import was already saved, cancelled or has expired. Choose the file again if it is still needed.", "warning")
        return redirect(url_for("records.it_assets"))

    plan = rules.plan_import(data, data["mapping"], lock=True)
    if plan.errors or plan.digest() != request.form.get("digest"):
        db.session.rollback()
        flash("The inventory changed after the preview, so nothing was saved yet. Check the updated preview and confirm again.", "warning")
        return redirect(url_for("records.review_it_asset_import", token=token))
    claimed = rules.claim(current_user.id, token)
    if claimed is None:
        db.session.rollback()
        flash("This import was already saved.", "warning")
        return redirect(url_for("records.it_asset_imports"))
    _, upload = claimed

    extension = Path(data["file_name"]).suffix.lower()
    stored = f"{uuid.uuid4().hex}{extension}"
    target = rules.import_folder() / stored
    try:
        upload.replace(target)
        record = rules.save_import(plan, data, current_user, stored)
        audit.log_event(rules.IMPORT_ACTION, category="USER",
                        remarks=f"Imported “{data['file_name']}”: {rules.import_summary(record)} (Import #{record.import_id})")
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        target.unlink(missing_ok=True)
        flash("Another import added some of these Property Numbers at the same time. Nothing was saved. Import the file again.", "error")
        return redirect(url_for("records.it_assets"))
    except Exception:  # noqa: BLE001
        db.session.rollback()
        target.unlink(missing_ok=True)
        current_app.logger.exception("Unable to import an inventory file.")
        flash("Unable to import the file. Nothing was saved. Please try again.", "error")
        return redirect(url_for("records.it_assets"))
    flash(f"Import complete: {rules.import_summary(record)}.", "success")
    return redirect(url_for("records.it_asset_import_details", import_id=record.import_id))


# ------------------------------------------------------------------ import history
@records_bp.route("/it-assets/imports")
@lab_custodian_required
def it_asset_imports():
    pagination = ItAssetImport.query.order_by(ItAssetImport.imported_at.desc(), ItAssetImport.import_id.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=IMPORTS_PER_PAGE, error_out=False)
    return _no_store(render_template("lab_custodian/it_asset_imports.html", nav="it_assets", pagination=pagination,
                                     summary=rules.import_summary, removed_count=lambda r: len(rules.removed_entries(r))))


def _get_import(import_id):
    record = db.session.get(ItAssetImport, import_id)
    if record is None:
        abort(404)
    return record


@records_bp.route("/it-assets/imports/<int:import_id>")
@lab_custodian_required
def it_asset_import_details(import_id):
    record = _get_import(import_id)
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
        "lab_custodian/it_asset_import_details.html", nav="it_assets", record=record, fields=rules.FIELDS,
        entries=entries, skipped=skipped, columns=columns, change_columns=_change_columns(entries),
        headers=headers, file_rows=file_rows, file_kept=path.is_file(), shown=PREVIEW_SHOWN, removed=removed,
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
