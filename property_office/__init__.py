from flask import Blueprint

property_bp = Blueprint("property", __name__, url_prefix="/property-officer")

from . import routes  # noqa: E402,F401
