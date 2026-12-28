from flask import Blueprint

records_bp = Blueprint("records", __name__, url_prefix="/my")

from . import routes, assets, laboratories, maintenance  # noqa: E402,F401
