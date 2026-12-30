"""Supply and Property Officer: the Property and MOOE and the Common-Use Supplies lists (services/property_manager/property_records.py).
Delivery and Acquisition is in users/property_manager/delivery_acquisition.py."""

from pathlib import Path

from flask import abort, current_app, flash, make_response, redirect, render_template, request, url_for
from flask_login import current_user

from auth.authentication import property_officer_required
from database.connection import db
from database.models import PropertyRecord
from services.lab_custodian import asset_imports, it_assets
from services.shared import audit, import_reply, sheets, transfer_history
from services.property_manager import property_records as rules

from . import property_bp

_PAGES = f"/<any({', '.join(repr(slug) for slug in rules.SECTIONS)}):page>"


def _no_store(page):
    response = make_response(page)
    response.headers["Cache-Control"] = "no-store"
    return response


def _home(section):
    return url_for(f"property.{section.nav}")


def _list(slug):
    """The list, or only its results when the search or filters change (static/js/live_filters.js)."""
    section = rules.SECTIONS[slug]
    view = rules.View(section, request.args)
    page = "_records_results" if request.headers.get("X-Requested-With") == "fetch" else "records"
    file_name = rules.newest_file(section) if page == "records" and view.found.records else None
    response = _no_store(render_template(f"property_manager/{page}.html", nav=section.nav, section=section, view=view,
                                         found=view.found, shown=rules.table_columns(view.found), pagination=view.pagination(), is_amount=rules.is_amount,
                                         file_name=file_name))
    response.headers["Vary"] = "X-Requested-With"
    return response


@property_bp.route("/property-mooe")
@property_officer_required
def property_mooe():
    return _list("property-mooe")


@property_bp.route("/common-use-supplies")
@property_officer_required
def common_use_supplies():
    return _list("common-use-supplies")


@property_bp.route(f"{_PAGES}/export")
@property_officer_required
def export_records(page):
    section = rules.SECTIONS[page]
    view = rules.View(section, request.args)
    if not view.records:
        flash("There are no records to export.", "warning")
        return redirect(_home(section) + (f"?{request.query_string.decode('latin-1')}" if request.query_string else ""))
    body = rules.workbook(view)
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"{section.title} (XLSX), {len(view.records)} record(s)")
    db.session.commit()
    used = [("Search", view.q)] if view.q else []
    used += [(label, next((choice[1] for choice in options if str(choice[0]).lower() == chosen.lower()), chosen))
             for _, label, options, chosen in view.filters if chosen]
    return transfer_history.exported(sheets.download(body, section.slug), section.title, len(view.records), used)


# ------------------------------------------------------------------ one record
def _record(section, record_id, lock=False):
    query = PropertyRecord.query.filter_by(record_id=record_id, section=section.key) if rules.ready() else None
    if query is not None and lock:
        query = query.with_for_update().populate_existing()
    record = query.first() if query is not None else None
    return record or abort(404)


def _record_page(section, record, editing=False, typed=None, problems=(), status=200):
    """The record; editing: the same page with boxes around what can be edited. typed: the form that was not saved."""
    title, official, condition, others = rules.details(section, record)
    if typed is not None:
        condition, *others = [(key, name, typed.get(f"c_{key}", value) if longest else value, longest) for key, name, value, longest in (condition, *others)]
    back = request.values.get("back", "")
    return _no_store((render_template(
        "property_manager/record.html", nav=section.nav, section=section, record=record, title=title, official=official,
        condition=condition, others=others, is_long=rules.is_long, editing=editing, problems=problems, unsaved=typed is not None,
        version=rules.version(record), back=back, back_url=_home(section) + (f"?{back}" if back else ""),
        from_list=request.values.get("opened") == "list"), status))


@property_bp.route(f"{_PAGES}/records/<int:record_id>")
@property_officer_required
def view_record(page, record_id):
    section = rules.SECTIONS[page]
    return _record_page(section, _record(section, record_id))


@property_bp.route(f"{_PAGES}/records/<int:record_id>/edit", methods=["GET", "POST"])
@property_officer_required
def edit_record(page, record_id):
    section = rules.SECTIONS[page]
    if request.method == "GET":
        return _record_page(section, _record(section, record_id), True)
    record = _record(section, record_id, lock=True)
    if request.form.get("version") != rules.version(record):
        db.session.rollback()
        flash("This record was changed by someone else while you were editing. Check the values below and save again.", "warning")
        return _record_page(section, _record(section, record_id), True, request.form, status=409)
    try:
        changed, problems = rules.edit(section, record, request.form, current_user)
        if problems:
            db.session.rollback()
            return _record_page(section, _record(section, record_id), True, request.form, problems, 400)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to update property record %s.", record_id)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return _record_page(section, _record(section, record_id), True, request.form, status=500)
    flash("Record updated." if changed else "No changes to save.", "success" if changed else "info")
    return redirect(url_for("property.view_record", page=page, record_id=record_id, back=request.form.get("back") or None))


# ------------------------------------------------------------------ importing
@property_bp.route(f"{_PAGES}/import", methods=["GET", "POST"])
@property_officer_required
def import_records(page):
    """The file chosen with Import: read it and open its preview."""
    section = rules.SECTIONS[page]
    back = _home(section)
    if request.method == "GET":
        return redirect(back)
    if not rules.ready():
        return import_reply.refused("Importing is not available until the database is updated.", back)
    storage = request.files.get("file")
    if storage is None or not storage.filename:
        return import_reply.refused("Choose the Excel, PDF or CSV file to import.", back)
    name = Path(storage.filename).name[-200:]
    body = storage.stream.read(asset_imports.MAX_FILE_BYTES + 1)
    try:
        table = rules.read(name, body)
        rules.build_plan(section, table)
    except rules.ImportError_ as error:
        return import_reply.refused(str(error), back)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("A property file could not be read.")
        return import_reply.refused("The file could not be read. It may be damaged.", back)
    token = it_assets.hold(current_user.id, name, body, {**table, "section": section.key}, {})
    return import_reply.opened(url_for("property.review_records", page=page, token=token))


def _held(section, token):
    data = it_assets.held(current_user.id, token)
    if data is None or data.get("section") != section.key:
        flash("This import was already saved, cancelled or has expired. Choose the file again if it is still needed.", "warning")
        return None
    return data


@property_bp.route(f"{_PAGES}/import/<token>")
@property_officer_required
def review_records(page, token):
    section = rules.SECTIONS[page]
    data = _held(section, token)
    if data is None:
        return redirect(_home(section))
    plan = rules.build_plan(section, data)
    return _no_store(render_template("property_manager/records_import.html", nav=section.nav, section=section, data=data,
                                     token=token, plan=plan, digest=plan.digest(),
                                     fields=rules.KEPT, places={at: name for name, at in plan.kept.items()}))


@property_bp.route(f"{_PAGES}/import/<token>/cancel", methods=["POST"])
@property_officer_required
def cancel_records(page, token):
    it_assets.discard(current_user.id, token)
    flash("Import cancelled. Nothing was changed.", "info")
    return redirect(_home(rules.SECTIONS[page]))


@property_bp.route(f"{_PAGES}/import/<token>/confirm", methods=["POST"])
@property_officer_required
def confirm_records(page, token):
    section = rules.SECTIONS[page]
    review = url_for("property.review_records", page=page, token=token)
    data = _held(section, token)
    if data is None:
        return import_reply.opened(_home(section))
    claimed = None
    try:
        rules.lock(section)
        plan = rules.build_plan(section, data)
        if plan.digest() != request.form.get("digest"):
            db.session.rollback()
            flash("The records changed after the preview, so nothing was saved yet. Check the updated preview and confirm again.", "warning")
            return import_reply.opened(review)
        edits = rules.read_edits(request.form.get("edits"), plan)
        if edits:
            plan = rules.build_plan(section, data, edits)
        claimed = it_assets.claim(current_user.id, token)
        if claimed is None:
            db.session.rollback()
            flash("This import was already saved.", "warning")
            return import_reply.opened(_home(section))
        added, updated = plan.count("add"), plan.count("update")
        done = f"{added:,} added, {updated:,} updated"
        if added or updated:
            rules.save(section, plan, current_user)
            audit.log_event("PROPERTY_RECORDS_IMPORTED", category="USER",
                            remarks=rules.import_remarks(section, data["file_name"], done))
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to import property records.")
        if claimed:
            it_assets.restore(token, data)
        return import_reply.refused("Unable to import the file. Nothing was saved. Please try again.", review)
    transfer_history.imported(section.title, data["file_name"], claimed[1].read_bytes() if claimed[1].is_file() else None,
                              len(plan.rows), added, updated, plan.count("same"), plan.count("skip"))
    claimed[1].unlink(missing_ok=True)
    if added or updated:
        flash(f"{data['file_name']} imported: {done}.", "success")
    else:
        flash(f"{data['file_name']} contains no changes.", "info")
    return import_reply.opened(_home(section))
