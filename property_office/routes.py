"""Supply and Property Officer: read-only view of Delivery Monitoring (Bidding and On Delivery status)."""

from flask import render_template

from auth.authentication import property_officer_required
from services import delivery as rules

from . import property_bp


@property_bp.route("/delivery-status")
@property_officer_required
def delivery_status():
    return render_template(
        "property_officer/delivery_status.html", nav="delivery_status", can_edit=False,
        grouped=rules.items_by_stage(), stages=rules.STAGES, item_types=rules.ITEM_TYPES,
        type_groups=rules.ITEM_TYPE_GROUPS,
        tones=rules.STATUS_TONES, status_label=rules.status_label,
    )
