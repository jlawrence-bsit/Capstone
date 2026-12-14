"""Supply and Property Officer: read-only view of Delivery Monitoring (items on delivery, their details and history)."""

from flask import url_for

from auth.authentication import property_officer_required
from procurement.delivery import get_item, render_delivery_details, render_delivery_list, send_proof

from . import property_bp


@property_bp.route("/delivery-status")
@property_officer_required
def delivery_status():
    return render_delivery_list("property_officer/delivery_status.html", nav="delivery_status",
                                can_edit=False, list_endpoint="property.delivery_status",
                                details_endpoint="property.delivery_details")


@property_bp.route("/delivery-status/items/<int:item_id>")
@property_officer_required
def delivery_details(item_id):
    return render_delivery_details(
        get_item(item_id), "property_officer/delivery_details.html", nav="delivery_status", can_edit=False,
        back_url=url_for("property.delivery_status"), back_label="Delivery Status",
        proof_endpoint="property.delivery_proof", receipt_values={}, receipt_errors=[],
    )


@property_bp.route("/delivery-status/items/<int:item_id>/proof/<int:transaction_id>")
@property_officer_required
def delivery_proof(item_id, transaction_id):
    return send_proof(item_id, transaction_id)
