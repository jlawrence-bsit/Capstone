"""Delivery Monitoring: property and supply items on delivery, their receipts, final confirmation and history.

The Procurement Officer adds, edits, receives, confirms and corrects deliveries here; the Supply and Property Officer
sees the same list and details read-only (property_office/routes.py). The rules live in services/delivery.py.
"""

import uuid
from pathlib import Path

from flask import abort, current_app, flash, make_response, redirect, render_template, request, send_from_directory, url_for
from flask_login import current_user
from werkzeug.utils import secure_filename

from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import DeliveryItem, DeliveryTransaction
from services import audit
from services import delivery as rules

from . import procurement_bp
from .schedule import MIME_TYPES, _extension, _signature_ok, _stream_size

PROOF_EXTENSIONS = ("pdf", "png", "jpg", "jpeg")
MAX_PROOF_BYTES = 10 * 1024 * 1024


@procurement_bp.app_context_processor
def _delivery_sidebar_counts():
    # A function, not a number: the query runs only where a sidebar asks for it (Procurement and Property Officer).
    return {"deliveries_expected_today_count": rules.expected_today_count}


# ------------------------------------------------------------------ shared by both roles
def render_delivery_list(page_template, **extra):
    """The full page, or only the results when the live filters ask for them (X-Requested-With: fetch)."""
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = make_response(render_template(
        "_delivery_results.html" if partial else page_template, **rules.list_context(request.args), **extra))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "X-Requested-With"
    return response


def render_delivery_details(item, page_template, **extra):
    on = rules.today()
    response = make_response(render_template(
        page_template, item=item, history=item.transactions, statuses=rules.STATUSES, item_types=rules.ITEM_TYPES,
        history_labels=rules.HISTORY_LABELS, status_label=rules.status_label, status_class=rules.status_class,
        overdue=rules.is_overdue(item, on), expected_today=rules.is_expected_today(item, on),
        version=rules.version_of(item), today=on, proof_extensions=PROOF_EXTENSIONS,
        proof_max_mb=MAX_PROOF_BYTES // (1024 * 1024), **extra,
    ))
    response.headers["Cache-Control"] = "no-store"
    return response


def get_item(item_id):
    item = db.session.get(DeliveryItem, item_id)
    if item is None or item.stage != rules.STAGE:
        abort(404)
    return item


def _proof_directory():
    path = Path(current_app.root_path) / "uploads" / "delivery_proofs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def send_proof(item_id, transaction_id):
    """Open (PDF, image) or download a proof of delivery. Shared by both roles' routes."""
    tx = db.session.get(DeliveryTransaction, transaction_id)
    if tx is None or tx.item_id != item_id or not tx.proof_stored_name:
        abort(404)
    stored = Path(tx.proof_stored_name).name  # never trust a stored path
    extension = _extension(stored)
    if extension not in PROOF_EXTENSIONS or not (_proof_directory() / stored).is_file():
        abort(404)
    response = send_from_directory(
        str(_proof_directory()), stored, mimetype=MIME_TYPES.get(extension), conditional=True, max_age=0,
        as_attachment=request.args.get("download") == "1",
        download_name=secure_filename(tx.proof_file_name or "") or stored,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


def _save_proof(storage):
    """Validate and store an uploaded proof of delivery. Returns {name, stored, size} or None; raises DeliveryError."""
    if storage is None or not storage.filename:
        return None
    shown = storage.filename
    name = secure_filename(storage.filename) or "proof"
    extension = _extension(name)
    if extension not in PROOF_EXTENSIONS:
        raise rules.DeliveryError(f"\"{shown}\" is not supported. Attach a PDF, PNG or JPG file as proof of delivery.")
    size = _stream_size(storage.stream)
    if not size:
        raise rules.DeliveryError(f"\"{shown}\" is empty or could not be read.")
    if size > MAX_PROOF_BYTES:
        raise rules.DeliveryError(f"\"{shown}\" is larger than {MAX_PROOF_BYTES // (1024 * 1024)} MB.")
    if not _signature_ok(storage.stream, extension):
        raise rules.DeliveryError(f"\"{shown}\" does not look like a valid {extension.upper()} file.")
    stored = f"{uuid.uuid4().hex}.{extension}"
    storage.save(_proof_directory() / stored)
    return {"name": name[:255], "stored": stored, "size": size}


def _remove_files(names):
    for name in names:
        try:
            (_proof_directory() / Path(name).name).unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning("Could not remove delivery proof %s.", name)


# ------------------------------------------------------------------ list and details
@procurement_bp.route("/delivery-monitoring")
@procurement_officer_required
def delivery_monitoring():
    return render_delivery_list("procurement_officer/delivery_monitoring.html", nav="delivery_monitoring",
                                can_edit=True, list_endpoint="procurement.delivery_monitoring",
                                details_endpoint="procurement.delivery_item_details")


@procurement_bp.route("/delivery-monitoring/items/<int:item_id>")
@procurement_officer_required
def delivery_item_details(item_id):
    return render_delivery_details(
        get_item(item_id), "procurement_officer/delivery_details.html", nav="delivery_monitoring", can_edit=True,
        back_url=url_for("procurement.delivery_monitoring"), back_label="Delivery Monitoring",
        proof_endpoint="procurement.delivery_proof", receipt_values={}, receipt_errors=[],
    )


@procurement_bp.route("/delivery-monitoring/items/<int:item_id>/proof/<int:transaction_id>")
@procurement_officer_required
def delivery_proof(item_id, transaction_id):
    return send_proof(item_id, transaction_id)


# ------------------------------------------------------------------ add and edit
def _render_form(values, item=None, status_code=200):
    return render_template(
        "procurement_officer/delivery_item_form.html", nav="delivery_monitoring", values=values, item=item,
        statuses=rules.STATUSES, form_statuses=rules.FORM_STATUSES, item_types=rules.ITEM_TYPES, units=rules.UNITS,
        other_unit=rules.OTHER_UNIT, proposals=rules.proposal_choices(),
    ), status_code


@procurement_bp.route("/delivery-monitoring/items/new", methods=["GET", "POST"])
@procurement_officer_required
def create_delivery_item():
    if request.method == "GET":
        return _render_form(rules.blank_values())

    values, cleaned, errors = rules.parse_form(request.form)
    if errors:
        for error in errors:
            flash(error, "error")
        return _render_form(values, status_code=400)
    try:
        item = rules.create_item(cleaned, current_user)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to add a delivery item.")
        flash("Unable to add the item. Nothing was saved. Please try again.", "error")
        return _render_form(values, status_code=500)
    flash(f"“{item.item_name}” added to Delivery Monitoring.", "success")
    return redirect(url_for("procurement.delivery_item_details", item_id=item.item_id))


@procurement_bp.route("/delivery-monitoring/items/<int:item_id>/edit", methods=["GET", "POST"])
@procurement_officer_required
def edit_delivery_item(item_id):
    item = get_item(item_id)
    if item.is_final:
        flash("This delivery is confirmed and locked. Use Correct to change it.", "error")
        return redirect(url_for("procurement.delivery_item_details", item_id=item_id))
    if request.method == "GET":
        return _render_form(rules.values_from_item(item), item)

    values, cleaned, errors = rules.parse_form(request.form, item)
    if errors:
        for error in errors:
            flash(error, "error")
        return _render_form(values, item, 400)
    try:
        changed = rules.update_item(item, cleaned, current_user)
        db.session.commit()
    except rules.DeliveryError as error:
        db.session.rollback()
        flash(str(error), "error")
        return _render_form(values, item, 400)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to update delivery item %s.", item_id)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return _render_form(values, item, 500)
    flash(f"“{item.item_name}” updated." if changed else "No changes to save.", "success" if changed else "info")
    return redirect(url_for("procurement.delivery_item_details", item_id=item_id))


# ------------------------------------------------------------------ receive, confirm and correct
@procurement_bp.route("/delivery-monitoring/items/<int:item_id>/receive", methods=["POST"])
@procurement_officer_required
def receive_delivery(item_id):
    item = get_item(item_id)
    values, cleaned, errors = rules.parse_receipt(request.form, item)
    proof = None
    if not errors:
        try:
            proof = _save_proof(request.files.get("proof"))
        except rules.DeliveryError as error:
            errors = [str(error)]
    if errors:
        for error in errors:
            flash(error, "error")
        return render_delivery_details(
            item, "procurement_officer/delivery_details.html", nav="delivery_monitoring", can_edit=True,
            back_url=url_for("procurement.delivery_monitoring"), back_label="Delivery Monitoring",
            proof_endpoint="procurement.delivery_proof", receipt_values=values, receipt_errors=errors,
        ), 400
    try:
        final = rules.record_receipt(item, cleaned, current_user, proof)
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        if proof:
            _remove_files([proof["stored"]])
        if isinstance(error, rules.DeliveryError):
            flash(str(error), "error")
        else:
            current_app.logger.exception("Unable to record a delivery for item %s.", item_id)
            flash("Unable to record the delivery. Nothing was saved. Please try again.", "error")
        return redirect(url_for("procurement.delivery_item_details", item_id=item_id))
    if final:
        flash(f"Delivery of “{item.item_name}” confirmed. The record is now complete and locked.", "success")
    else:
        flash(f"Delivery recorded: {item.delivered_quantity:,} of {item.quantity:,} received. "
              f"{item.remaining_quantity:,} remaining.", "success")
    return redirect(url_for("procurement.delivery_item_details", item_id=item_id) + "#history")


@procurement_bp.route("/delivery-monitoring/items/<int:item_id>/correct", methods=["GET", "POST"])
@procurement_officer_required
def correct_delivery(item_id):
    item = get_item(item_id)

    def page(values, errors=(), status_code=200):
        return render_template(
            "procurement_officer/delivery_correct.html", nav="delivery_monitoring", item=item, values=values,
            errors=list(errors), version=rules.version_of(item), status_label=rules.status_label,
            status_class=rules.status_class, today_iso=rules.today().isoformat(),
        ), status_code

    if request.method == "GET":
        return page({
            "delivered_quantity": str(item.delivered_quantity),
            "delivery_date": item.actual_delivery_date.isoformat() if item.actual_delivery_date else "",
            "received_by": item.received_by or "", "reference_no": item.reference_no or "", "reason": "",
        })

    values, cleaned, errors = rules.parse_correction(request.form, item, current_user.check_password)
    if errors:
        if item.is_final and "current_password" in request.form:
            audit.log_event("PROCUREMENT_DELIVERY_CORRECTION_REFUSED", category="SECURITY",
                            remarks=f"Correction of the confirmed delivery \"{item.item_name}\" refused: {errors[0]}")
            db.session.commit()
        for error in errors:
            flash(error, "error")
        values["current_password"] = ""
        return page(values, errors, 400)
    try:
        reopened = rules.correct(item, cleaned, current_user)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to correct delivery item %s.", item_id)
        flash("Unable to save the correction. Nothing was changed. Please try again.", "error")
        return page(values, status_code=500)
    flash("Correction saved." + (" The delivery was reopened: record and confirm the remaining delivery." if reopened else ""),
          "success")
    return redirect(url_for("procurement.delivery_item_details", item_id=item_id) + "#history")


@procurement_bp.route("/delivery-monitoring/items/<int:item_id>/delete", methods=["POST"])
@procurement_officer_required
def delete_delivery_item(item_id):
    item = get_item(item_id)
    if item.is_final:
        flash("A confirmed delivery cannot be deleted. It is kept as a record of what was received.", "error")
        return redirect(url_for("procurement.delivery_item_details", item_id=item_id))
    name = item.item_name
    files = [tx.proof_stored_name for tx in item.transactions if tx.proof_stored_name]
    try:
        audit.log_event(
            "PROCUREMENT_DELIVERY_ITEM_REMOVED", category="USER",
            remarks=f"Deleted the {rules.ITEM_TYPES.get(item.item_type, item.item_type).lower()} item \"{name}\" "
                    f"({item.delivered_quantity:,} of {item.quantity:,} delivered, {rules.status_label(item)})",
        )
        db.session.delete(item)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to remove delivery item %s.", item_id)
        flash("Unable to remove the item. Nothing was changed. Please try again.", "error")
        return redirect(url_for("procurement.delivery_monitoring"))
    _remove_files(files)
    flash(f"“{name}” removed.", "success")
    return redirect(url_for("procurement.delivery_monitoring"))
