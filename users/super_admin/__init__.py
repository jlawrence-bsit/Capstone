"""Super Administrator panel (system developers).

Modules: Dashboard, User Management, System Health, Performance, Database, Activity Logs, Security Monitoring, Incidents,
Active Sessions, Security Policy, Module Access, System Configuration,
Backup & Recovery, Terms & Conditions. Every route in this blueprint is protected by the guard below, so a new route
cannot be left unprotected by mistake.
"""
from flask import Blueprint, abort, redirect, request, url_for
from flask_login import current_user

superadmin_bp = Blueprint("superadmin", __name__, url_prefix="/super-admin")


@superadmin_bp.before_request
def _super_admin_only():
    if not current_user.is_authenticated:
        return redirect(url_for("auth.login"))

    if not (current_user.is_approved and current_user.is_super_admin):
        abort(403)


@superadmin_bp.after_request
def _no_cache(response):
    response.headers["Cache-Control"] = "no-store"
    return response


from . import routes, user_management, terms_and_conditions, backup_recovery, security_monitoring, system_health, access_control, system_monitoring  # noqa: E402,F401
from users.admin import system_configuration as _configuration, routes as _admin_routes  # noqa: E402

# User-management views are shared with the Administrator panel. They scope their data by the
# viewer's role: the Super Administrator only ever sees Administrator accounts.
_SHARED = (
    ("/users/<int:user_id>/status", "change_account_status", ["POST"]),
    ("/registrations/<int:user_id>", "registration_details", ["GET"]),
    ("/registrations/<int:user_id>/certificate", "certificate", ["GET"]),
    ("/registrations/<int:user_id>/verify-certificate", "verify_certificate", ["POST"]),
    ("/registrations/<int:user_id>/reject-certificate", "reject_certificate", ["POST"]),
    ("/registrations/<int:user_id>/approve", "approve", ["POST"]),
    ("/registrations/<int:user_id>/reject", "reject", ["POST"]),
)

for _rule, _endpoint, _methods in _SHARED:
    superadmin_bp.add_url_rule(_rule, endpoint=_endpoint, view_func=getattr(_admin_routes, _endpoint), methods=_methods)

# System Configuration: the same pages and settings as the Administrator's.
_SETTINGS = (
    ("/settings", _configuration.settings, ["GET"]),
    ("/settings/general", _configuration.update_general_settings, ["POST"]),
    ("/settings/positions", _configuration.positions, ["GET"]),
    ("/settings/positions", _configuration.update_positions, ["POST"]),
    ("/settings/offices", _configuration.offices, ["GET"]),
    ("/settings/offices", _configuration.create_office, ["POST"]),
    ("/settings/offices/<int:office_id>", _configuration.update_office, ["POST"]),
    ("/settings/offices/<int:office_id>/move", _configuration.move_office, ["POST"]),
    ("/settings/offices/<int:office_id>/status", _configuration.toggle_office, ["POST"]),
    ("/settings/shelf-life", _configuration.shelf_life_settings, ["GET", "POST"]),
    ("/settings/appearance", _admin_routes.appearance_settings, ["GET", "POST"]),
    ("/settings/appearance/sign-in-preview", _configuration.sign_in_preview, ["GET"]),
    ("/settings/appearance/background", _admin_routes.upload_background, ["POST"]),
    ("/settings/appearance/background/reset", _admin_routes.reset_background, ["POST"]),
    ("/settings/appearance/logo", _admin_routes.upload_logo, ["POST"]),
    ("/settings/appearance/logo/reset", _admin_routes.reset_logo, ["POST"]),
    ("/settings/appearance/reset", _admin_routes.reset_appearance_settings, ["POST"]),
)

for _rule, _view, _methods in _SETTINGS:
    superadmin_bp.add_url_rule(_rule, endpoint=_view.__name__, view_func=_view, methods=_methods)
