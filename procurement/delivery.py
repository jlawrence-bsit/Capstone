"""Delivery Monitoring: one record per supplier and category, its items and its delivery transactions.

The Procurement Officer adds and edits records and records deliveries here; the Supply and Property Officer sees the
same list and details read-only (property_office/routes.py). The rules live in services/delivery.py.
"""

import uuid
from pathlib import Path

from flask import abort, current_app, flash, make_response, redirect, render_template, request, send_from_directory, url_for
from flask_login import current_user
from werkzeug.utils import secure_filename

from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import DeliveryRecord, DeliveryTransaction
from services import delivery as rules

from . import procurement_bp
from .schedule import MIME_TYPES, _extension, _signature_ok, _stream_size

FILE_EXTENSIONS = ("pdf", "png", "jpg", "jpeg")
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_REQUEST_BYTES = 3 * MAX_FILE_BYTES  # one file and the form, with room to say that a file is too large


@procurement_bp.app_context_processor
def _delivery_sidebar_counts():
    # A function, not a number: the query runs only where a sidebar asks for it (Procurement and Property Officer).
    return {"delivery_attention_counts": rules.attention_counts}


# ------------------------------------------------------------------ shared by both roles
def render_delivery_list(page_template, **extra):
    """The full page, or only the results when the live filters ask for them (X-Requested-With: fetch)."""
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = make_response(render_template(
        "_delivery_results.html" if partial else page_template, **rules.list_context(request.args), **extra))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "X-Requested-With"
    return response


def render_delivery_details(record, page_template, **extra):
    on = rules.today()
    deliveries, reversed_ids = rules.history(record)
    response = make_response(render_template(
        page_template, record=record, history=deliveries, reversed_ids=reversed_ids, reversible=rules.REVERSIBLE,
        history_labels=rules.HISTORY_LABELS, status_label=rules.status_label, status_class=rules.status_class,
        overdue=rules.is_overdue(record, on), expected_today=rules.is_expected_today(record, on),
        manila_tz=rules.MANILA, **extra,
    ))
    response.headers["Cache-Control"] = "no-store"
    return response


def get_record(record_id):
    return db.session.get(DeliveryRecord, record_id) or abort(404)


def _proof_directory():
    return Path(current_app.root_path) / "uploads" / "delivery_proofs"


def _po_directory():
    return Path(current_app.root_path) / "uploads" / "purchase_orders"


def _send_file(directory, stored_name, shown_name):
    stored = Path(stored_name or "").name  # never trust a stored path
    extension = _extension(stored)
    if extension not in FILE_EXTENSIONS or not (directory / stored).is_file():
        abort(404)
    response = send_from_directory(
        str(directory), stored, mimetype=MIME_TYPES.get(extension), conditional=True, max_age=0,
        as_attachment=request.args.get("download") == "1", download_name=secure_filename(shown_name or "") or stored,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


def send_po_file(record_id):
    """Open the purchase order document of a record. Shared by both roles' routes."""
    record = get_record(record_id)
    return _send_file(_po_directory(), record.po_stored_name, record.po_file_name)


def send_proof(record_id, transaction_id):
    """Open the proof attached to a delivery. Shared by both roles' routes."""
    tx = db.session.get(DeliveryTransaction, transaction_id)
    if tx is None or tx.item.record_id != record_id or not tx.proof_stored_name:
        abort(404)
    return _send_file(_proof_directory(), tx.proof_stored_name, tx.proof_file_name)


# ------------------------------------------------------------------ list and details
@procurement_bp.route("/delivery-monitoring")
@procurement_officer_required
def delivery_monitoring():
    return render_delivery_list("procurement_officer/delivery_monitoring.html", nav="delivery_monitoring",
                                can_edit=True, list_endpoint="procurement.delivery_monitoring",
                                details_endpoint="procurement.delivery_details")


def _details_url(record_id, anchor=None):
    return url_for("procurement.delivery_details", record_id=record_id, _anchor=anchor)


@procurement_bp.route("/delivery-monitoring/records/<int:record_id>")
@procurement_officer_required
def delivery_details(record_id):
    return render_delivery_details(
        get_record(record_id), "procurement_officer/delivery_details.html", nav="delivery_monitoring", can_edit=True,
        back_url=url_for("procurement.delivery_monitoring"), back_label="Delivery Monitoring",
        proof_endpoint="procurement.delivery_proof", po_file_endpoint="procurement.delivery_po_file",
    )


@procurement_bp.route("/delivery-monitoring/records/<int:record_id>/proof/<int:transaction_id>")
@procurement_officer_required
def delivery_proof(record_id, transaction_id):
    return send_proof(record_id, transaction_id)


@procurement_bp.route("/delivery-monitoring/records/<int:record_id>/purchase-order")
@procurement_officer_required
def delivery_po_file(record_id):
    return send_po_file(record_id)


# ------------------------------------------------------------------ purchase order and proof of delivery files
def _check_file(storage, label, errors):
    """An acceptable upload as {storage, name, extension, size}; None, with the reason in `errors`, otherwise."""
    shown, name = storage.filename, secure_filename(storage.filename) or "document"
    extension, size = _extension(shown), _stream_size(storage.stream)
    if extension not in FILE_EXTENSIONS:
        errors.append(f"“{shown}” is not supported. Upload the {label} as a PDF, PNG or JPG file.")
    elif not size:
        errors.append(f"“{shown}” is empty or could not be read.")
    elif size > MAX_FILE_BYTES:
        errors.append(f"“{shown}” is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    elif not _signature_ok(storage.stream, extension):
        errors.append(f"“{shown}” does not look like a valid {extension.upper()} file.")
    else:
        return {"storage": storage, "name": name[-255:], "extension": extension, "size": size}
    return None


def _check_upload(field, label, errors):
    storage = request.files.get(field)
    return _check_file(storage, label, errors) if storage is not None and storage.filename else None


def _store_file(directory, upload):
    """Save a checked upload. Returns {name, stored, size}, or None when there is no upload."""
    if not upload:
        return None
    directory.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}.{upload['extension']}"
    upload["storage"].stream.seek(0)
    upload["storage"].save(directory / stored)
    return {"name": upload["name"], "stored": stored, "size": upload["size"]}


def _remove_files(directory, names):
    for name in filter(None, names):
        try:
            (directory / Path(name).name).unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning("Could not remove delivery file %s.", name)


# ------------------------------------------------------------------ add and edit
def _render_form(values, record=None, version=None, status_code=200):
    return render_template(
        "procurement_officer/delivery_form.html", nav="delivery_monitoring", values=values, record=record,
        units=rules.UNIT_SUGGESTIONS, file_extensions=FILE_EXTENSIONS, file_max_mb=MAX_FILE_BYTES // (1024 * 1024),
        # A browser cannot refill a file field, so a form shown again after an error asks for the file again.
        file_again=status_code != 200 and bool(request.files.get("po_file")),
        version=version, max_rows=rules.MAX_ROWS, max_quantity=rules.MAX_QUANTITY,
    ), status_code


def _failed(error, message, *log_args):
    """Undo everything and tell the user: the broken rule, or `message` for an unexpected problem."""
    db.session.rollback()
    if isinstance(error, rules.DeliveryError):
        flash(str(error), "error")
        return 400
    current_app.logger.exception(*log_args)
    flash(message, "error")
    return 500


def _flash_all(errors):
    for error in errors:
        flash(error, "error")
    if request.files.get("tx_proof"):
        flash("Please attach the proof of delivery again.", "warning")


@procurement_bp.route("/delivery-monitoring/records/new", methods=["GET", "POST"])
@procurement_officer_required
def create_delivery():
    if request.method == "GET":
        return _render_form(rules.blank_values())
    values, cleaned, errors = rules.parse_form(request.form)
    upload = _check_upload("po_file", "purchase order", errors)
    if errors:
        _flash_all(errors)
        return _render_form(values, status_code=400)
    po_file = None
    try:
        po_file = _store_file(_po_directory(), upload)
        record = rules.create_record(cleaned, current_user, po_file)
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        _remove_files(_po_directory(), [po_file and po_file["stored"]])
        code = _failed(error, "Unable to add the delivery record. Nothing was saved. Please try again.",
                       "Unable to add a delivery record.")
        return _render_form(values, status_code=code)
    flash(f"Delivery record {record.delivery_code} was added. Status: {rules.status_label(record.status)}.", "success")
    return redirect(_details_url(record.record_id))


@procurement_bp.route("/delivery-monitoring/records/<int:record_id>/edit", methods=["GET", "POST"])
@procurement_officer_required
def edit_delivery(record_id):
    if request.method == "GET":
        record = get_record(record_id)
        return _render_form(rules.values_from_record(record), record, rules.version_of(record))

    record = rules.lock_record(record_id) or abort(404)
    version = request.form.get("version", "")
    if version != rules.version_of(record):
        db.session.rollback()
        flash(rules.STALE, "error")
        return redirect(url_for("procurement.edit_delivery", record_id=record_id))
    values, cleaned, errors = rules.parse_form(request.form, record)
    upload = _check_upload("po_file", "purchase order", errors)
    if errors:
        db.session.rollback()
        _flash_all(errors)
        return _render_form(values, get_record(record_id), version, 400)
    po_file, old_file = None, record.po_stored_name
    try:
        po_file = _store_file(_po_directory(), upload)
        changed = rules.update_record(record, cleaned, current_user, po_file, request.form.get("po_file_remove") == "1")
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        _remove_files(_po_directory(), [po_file and po_file["stored"]])
        code = _failed(error, "Unable to save the changes. Nothing was changed. Please try again.",
                       "Unable to update delivery record %s.", record_id)
        return _render_form(values, get_record(record_id), version, code)
    if old_file != record.po_stored_name:
        _remove_files(_po_directory(), [old_file])
    if changed:
        flash(f"Delivery record {record.delivery_code} was updated. Status: {rules.status_label(record.status)}.", "success")
    else:
        flash("No changes to save.", "info")
    return redirect(_details_url(record_id))


# ------------------------------------------------------------------ deliveries
def _render_update(record, values, status_code=200):
    return render_template(
        "procurement_officer/delivery_update.html", nav="delivery_monitoring", record=record,
        items=rules.open_items(record), values=values, version=rules.version_of(record),
        status_label=rules.status_label, status_class=rules.status_class, today_iso=rules.today().isoformat(),
        file_extensions=FILE_EXTENSIONS, file_max_mb=MAX_FILE_BYTES // (1024 * 1024),
    ), status_code


@procurement_bp.route("/delivery-monitoring/records/<int:record_id>/update", methods=["GET", "POST"])
@procurement_officer_required
def update_delivery(record_id):
    """Record one delivery of any of the items. The status follows on its own."""
    if request.method == "GET":
        record = get_record(record_id)
        if record.status == "DELIVERED":
            flash("All items of this record are already delivered.", "info")
            return redirect(_details_url(record_id))
        return _render_update(record, rules.blank_delivery())

    record = rules.lock_record(record_id) or abort(404)
    if request.form.get("version", "") != rules.version_of(record):
        db.session.rollback()
        flash(rules.STALE, "error")
        return redirect(url_for("procurement.update_delivery", record_id=record_id))
    values, delivery, errors = rules.parse_delivery(request.form, record)
    upload = _check_upload("tx_proof", "proof of delivery", errors)
    if errors:
        db.session.rollback()
        _flash_all(errors)
        return _render_update(get_record(record_id), values, 400)
    proof, count = None, len(delivery["items"])
    try:
        proof = _store_file(_proof_directory(), upload)
        rules.record_delivery(record, delivery, current_user, proof)
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        _remove_files(_proof_directory(), [proof and proof["stored"]])
        code = _failed(error, "Unable to record the delivery. Nothing was saved. Please try again.",
                       "Unable to record a delivery for record %s.", record_id)
        return _render_update(get_record(record_id), values, code)
    flash(f"Delivery of {count} item{'s' if count != 1 else ''} recorded. Status: {rules.status_label(record.status)}.", "success")
    return redirect(_details_url(record_id, "history"))


@procurement_bp.route("/delivery-monitoring/records/<int:record_id>/deliveries/<int:transaction_id>/reverse", methods=["POST"])
@procurement_officer_required
def reverse_delivery(record_id, transaction_id):
    record = rules.lock_record(record_id) or abort(404)
    try:
        item = rules.reverse(record, transaction_id, current_user)
        db.session.commit()
        flash(f"The delivery of “{item.item_name}” was reversed. Status: {rules.status_label(record.status)}.", "success")
    except Exception as error:  # noqa: BLE001
        _failed(error, "Unable to reverse the delivery. Nothing was changed. Please try again.",
                "Unable to reverse delivery transaction %s.", transaction_id)
    return redirect(_details_url(record_id, "history"))


@procurement_bp.route("/delivery-monitoring/records/<int:record_id>/delete", methods=["POST"])
@procurement_officer_required
def delete_delivery(record_id):
    record = rules.lock_record(record_id) or abort(404)
    delivery_code, po_file = record.delivery_code, record.po_stored_name
    try:
        files = rules.delete_record(record, current_user)
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        _failed(error, "Unable to delete the record. Nothing was changed. Please try again.",
                "Unable to delete delivery record %s.", record_id)
        return redirect(_details_url(record_id))
    _remove_files(_proof_directory(), files)
    _remove_files(_po_directory(), [po_file])
    flash(f"Delivery record {delivery_code} was deleted.", "success")
    return redirect(url_for("procurement.delivery_monitoring"))
