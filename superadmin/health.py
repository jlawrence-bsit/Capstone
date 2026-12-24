"""System Health: the services the system depends on, undelivered messages and technical information."""
from datetime import datetime

from flask import render_template

from auth.authentication import super_admin_required
from services import backup_service, system_health
from services.date_filters import MANILA

from . import superadmin_bp


@superadmin_bp.route("/health")
@super_admin_required
def health():
    results = system_health.checks()
    return render_template(
        "super_admin/health.html",
        nav="health",
        checks=results,
        overall=system_health.overall(results),
        info=backup_service.system_information(),
        deliveries=system_health.delivery_totals(),
        failures=system_health.recent_failures(),
        delivery_days=system_health.DELIVERY_DAYS,
        now_text=datetime.now(MANILA).strftime("today at %I:%M %p").replace(" 0", " "),
    )
