"""Supply and Property Officer: the Property and MOOE and the Common-Use Supplies lists (services/property_records.py).
Delivery and Acquisition is in property_office/delivery.py."""

from pathlib import Path

from flask import abort, current_app, flash, make_response, redirect, render_template, request, url_for
from flask_login import current_user

from auth.authentication import property_officer_required
from database.connection import db
from services import audit, it_assets, sheets
from services import property_records as rules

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
    response = _no_store(render_template(f"property_officer/{page}.html", nav=section.nav, section=section, view=view,
                                         found=view.found, pagination=view.pagination(), is_amount=rules.is_amount))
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
    return sheets.download(body, section.slug)


@property_bp.route(f"{_PAGES}/delete", methods=["POST"])
@property_officer_required
def delete_records(page):
    section = rules.SECTIONS[page]
    ids = list(dict.fromkeys(request.form.getlist("record", type=int)))
    if len(ids) > 200:
        abort(400)
    try:
        count = rules.delete(section, ids, current_user) if ids and rules.ready() else 0
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to delete property records.")
        flash("Unable to delete. Nothing was changed. Please try again.", "error")
    else:
        if count:
            flash(f"{rules.counted(count, 'record')} deleted.", "success")
        else:
            flash("No records were deleted.", "warning")
    back = request.form.get("back", "")
    return redirect(_home(section) + (f"?{back}" if back else ""))


# ------------------------------------------------------------------ importing
@property_bp.route(f"{_PAGES}/import", methods=["GET", "POST"])
@property_officer_required
def import_records(page):
    """The file chosen with Import: read it and open its preview."""
    section = rules.SECTIONS[page]
    back = redirect(_home(section))
    if request.method == "GET":
        return back
    if not rules.ready():
        flash("Importing is not available until the database is updated.", "error")
        return back
    storage = request.files.get("file")
    if storage is None or not storage.filename:
        flash("Choose the Excel, PDF or CSV file to import.", "error")
        return back
    name = Path(storage.filename).name[-200:]
    body = storage.stream.read(it_assets.MAX_FILE_BYTES + 1)
    try:
        table = rules.read(name, body)
        rules.build_plan(section, table)
    except rules.ImportError_ as error:
        flash(str(error), "error")
        return back
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("A property file could not be read.")
        flash("The file could not be read. It may be damaged.", "error")
        return back
    token = it_assets.hold(current_user.id, name, b"", {**table, "section": section.key}, {})
    return redirect(url_for("property.review_records", page=page, token=token))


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
    return _no_store(render_template("property_officer/records_import.html", nav=section.nav, section=section, data=data,
                                     token=token, plan=plan, digest=plan.digest(), kinds=rules.KINDS))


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
    data = _held(section, token)
    if data is None:
        return redirect(_home(section))
    try:
        rules.lock(section)
        plan = rules.build_plan(section, data)
        if plan.digest() != request.form.get("digest"):
            db.session.rollback()
            flash("The records changed after the preview, so nothing was saved yet. Check the updated preview and confirm again.", "warning")
            return redirect(url_for("property.review_records", page=page, token=token))
        claimed = it_assets.claim(current_user.id, token)
        if claimed is None:
            db.session.rollback()
            flash("This import was already saved.", "warning")
            return redirect(_home(section))
        claimed[1].unlink(missing_ok=True)
        added, updated = plan.count("add"), plan.count("update")
        done = f"{added:,} added, {updated:,} updated"
        if added or updated:
            rules.save(section, plan, current_user)
            audit.log_event("PROPERTY_RECORDS_IMPORTED", category="USER",
                            remarks=f"Imported “{data['file_name']}” to {section.title}: {done}")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to import property records.")
        flash("Unable to import the file. Nothing was saved. Please try again.", "error")
        return redirect(_home(section))
    if added or updated:
        flash(f"{data['file_name']} imported: {done}.", "success")
    else:
        flash(f"{data['file_name']} contains no changes.", "info")
    return redirect(_home(section))
