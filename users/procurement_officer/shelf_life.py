"""IT Asset Shelf Life in the Settings of the Procurement Officer: the same page as in System Configuration."""
from flask import url_for

from auth.authentication import procurement_officer_required
from users.shared import shelf_life

from . import procurement_bp


@procurement_bp.route("/it-asset-shelf-life", methods=["GET", "POST"])
@procurement_officer_required
def shelf_life_settings():
    return shelf_life.page(url_for("procurement.shelf_life_settings"), base_template="procurement_officer/base.html", nav="shelf_life")
