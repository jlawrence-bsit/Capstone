"""Supply and Property Officer: read-only view of Delivery Monitoring (records, their items and delivery history)."""

from flask import url_for

from auth.authentication import property_officer_required
from procurement.delivery import (get_record, render_delivery_details, render_delivery_list, send_delivery_record,
                                  send_po_file, send_proof)

from . import property_bp


@property_bp.route("/delivery-status")
@property_officer_required
def delivery_status():
    return render_delivery_list("property_officer/delivery_status.html", nav="delivery_status",
                                can_edit=False, list_endpoint="property.delivery_status",
                                details_endpoint="property.delivery_details")


@property_bp.route("/delivery-status/records/<int:record_id>")
@property_officer_required
def delivery_details(record_id):
    return render_delivery_details(
        get_record(record_id), "property_officer/delivery_details.html", nav="delivery_status", can_edit=False,
        back_url=url_for("property.delivery_status"), back_label="Delivery Status",
        proof_endpoint="property.delivery_proof", po_file_endpoint="property.delivery_po_file",
        record_endpoint="property.delivery_record",
    )


@property_bp.route("/delivery-status/records/<int:record_id>/record")
@property_officer_required
def delivery_record(record_id):
    return send_delivery_record(record_id)


@property_bp.route("/delivery-status/records/<int:record_id>/proof/<int:transaction_id>")
@property_officer_required
def delivery_proof(record_id, transaction_id):
    return send_proof(record_id, transaction_id)


@property_bp.route("/delivery-status/records/<int:record_id>/purchase-order/<int:file_id>")
@property_officer_required
def delivery_po_file(record_id, file_id):
    return send_po_file(record_id, file_id)
