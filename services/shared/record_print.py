"""What every printable record (templates/shared/_record_print.html) needs besides its own contents."""

from datetime import datetime
from zoneinfo import ZoneInfo

from flask import url_for

from database.connection import db
from database.models import SystemColor
from services.shared import appearance_images

MANILA = ZoneInfo("Asia/Manila")
DEFAULT_LOGO = "images/ccsfp_logo.png"


def page_context():
    """The system logo (as set in Appearance) and the time the page is generated, in Philippine time."""
    settings = db.session.get(SystemColor, 1)
    logo = appearance_images.shown(appearance_images.LOGO, settings.logo_image_path if settings else None) or DEFAULT_LOGO
    return {"logo_src": url_for("static", filename=logo), "generated_at": datetime.now(MANILA)}
