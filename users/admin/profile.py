"""The administrator's profile is the shared My Profile page; this keeps the old address working."""
from flask import redirect, url_for

from auth.authentication import admin_required

from .routes import admin_bp


@admin_bp.route("/profile")
@admin_required
def profile():
    return redirect(url_for("account.profile"))
