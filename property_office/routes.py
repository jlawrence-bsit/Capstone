"""Supply and Property Officer: Delivery and Acquisition (property_office/delivery.py), and the Property and MOOE and
Common-Use Supplies panels (pages only for now: no records are kept for them yet)."""

from flask import render_template

from auth.authentication import property_officer_required

from . import property_bp


# ------------------------------------------------------------------ panels without records yet
@property_bp.route("/property-mooe")
@property_officer_required
def property_mooe():
    return render_template("property_officer/property_mooe.html", nav="property_mooe")


@property_bp.route("/common-use-supplies")
@property_officer_required
def common_use_supplies():
    return render_template("property_officer/common_use_supplies.html", nav="common_use_supplies")
