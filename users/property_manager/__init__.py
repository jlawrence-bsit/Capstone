from flask import Blueprint

property_bp = Blueprint("property", __name__, url_prefix="/property-officer")

from . import delivery_acquisition, supply_distribution, property_records, delivery_excel_files  # noqa: E402,F401
