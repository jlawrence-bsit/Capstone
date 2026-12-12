"""Delivery Monitoring: an empty panel for now."""
from flask import render_template

from auth.authentication import procurement_officer_required

from . import procurement_bp


@procurement_bp.route("/delivery-monitoring")
@procurement_officer_required
def delivery_monitoring():
    return render_template("procurement_officer/delivery_monitoring.html", nav="delivery_monitoring")
