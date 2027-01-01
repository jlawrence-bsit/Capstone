"""Administrator dashboard: live statistics, pending work, the figures of Procurement and of the Laboratory Custodian's
modules (services.admin.module_stats) and operational status."""
from collections import Counter
from datetime import datetime, time, timedelta

from flask import current_app, render_template
from sqlalchemy import func, or_, text
from sqlalchemy.orm import joinedload

from auth.authentication import admin_required
from config import STATUS_APPROVED
from database.connection import db
from database.models import (
    AdminActivityLog,
    ProcurementOffice,
    RegistrationPosition,
    User,
    UserAccountStatus,
    UserAuthentication,
)
from services.shared import audit
from services.admin import module_stats
from services.shared.date_filters import MANILA, today as manila_today
from services.shared.notification_service import as_utc

from .routes import ACTIVITY_HIDDEN_CATEGORIES as ACTIVITY_HIDDEN, _account_counts, _ready_clause, _registrations, admin_bp

QUIET_ACTIONS = ("LOGIN_SUCCESS", "LOGOUT")


def _registration_trend(days=7):
    """Registrations on each of the last days in Philippine time, and how many came in the same number of days before."""
    today = manila_today()
    first = today - timedelta(days=days - 1)
    since = datetime.combine(first - timedelta(days=days), time.min, tzinfo=MANILA)
    buckets = Counter(
        as_utc(created).astimezone(MANILA).date()
        for (created,) in _registrations().filter(User.created_at >= since).with_entities(User.created_at)
    )
    series = [first + timedelta(days=offset) for offset in range(days)]
    total = sum(buckets[day] for day in series)
    return {
        "days": [{"label": "Today" if day == today else day.strftime("%a"), "date": day.strftime("%b %d"), "value": buckets[day]} for day in series],
        "peak": max([buckets[day] for day in series] + [1]),
        "total": total,
        "before": sum(buckets.values()) - total,
    }


def _position_distribution():
    """Active accounts of every registration position, with its share of all active accounts."""
    rows = (
        _registrations()
        .join(UserAccountStatus, UserAccountStatus.user_id == User.id)
        .filter(UserAccountStatus.account_status == STATUS_APPROVED)
        .with_entities(func.lower(User.position), func.min(User.position), func.count())
        .group_by(func.lower(User.position))
        .all()
    )
    held = {key: (name, count) for key, name, count in rows if key}
    for position in RegistrationPosition.query.all():
        held.setdefault(position.name.lower(), (position.name, 0))
    total = sum(count for _name, count in held.values())
    return [
        {"name": name, "count": count, "percent": round(count / total * 100) if total else 0}
        for name, count in sorted(held.values(), key=lambda row: (-row[1], row[0]))
    ]


@admin_bp.route("/")
@admin_required
def dashboard():
    counts = _account_counts()

    review_queue = (
        _registrations()
        .join(UserAccountStatus, UserAccountStatus.user_id == User.id)
        .join(UserAuthentication, UserAuthentication.user_id == User.id)
        .filter(UserAccountStatus.account_status == "Pending", _ready_clause())
        .order_by(User.created_at.asc())
        .limit(5)
        .all()
    )

    super_ids = db.session.query(User.id).filter(User.account_role == "SUPER_ADMINISTRATOR")

    recent_activity = (
        db.session.query(AdminActivityLog)
        .options(joinedload(AdminActivityLog.administrator), joinedload(AdminActivityLog.target_user))
        .filter(AdminActivityLog.action.notin_(QUIET_ACTIONS))
        .filter(AdminActivityLog.category.notin_(ACTIVITY_HIDDEN))
        .filter(AdminActivityLog.action.notin_(audit.SECURITY_ALERT_ACTIONS))
        .filter(or_(AdminActivityLog.administrator_id.is_(None), AdminActivityLog.administrator_id.notin_(super_ids)))
        .filter(or_(AdminActivityLog.target_user_id.is_(None), AdminActivityLog.target_user_id.notin_(super_ids)))
        .order_by(AdminActivityLog.created_at.desc())
        .limit(5)
        .all()
    )

    # Operational status
    try:
        db.session.execute(text("SELECT 1"))
        database_ok = True
    except Exception:  # noqa: BLE001
        db.session.rollback()
        database_ok = False

    operations = {
        "database_ok": database_ok,
        "email_ok": bool(current_app.config.get("RESEND_API_KEY")),
        "positions": RegistrationPosition.query.count(),
        "offices": ProcurementOffice.query.filter_by(is_active=True).count(),
    }

    return render_template(
        "admin/dashboard_home.html",
        nav="dashboard",
        counts=counts,
        review_queue=review_queue,
        feed=[(entry, entry.administrator, entry.target_user) for entry in recent_activity],
        action_label=audit.action_label,
        operations=operations,
        trend=_registration_trend(),
        distribution=_position_distribution(),
        procurement=_safe(module_stats.procurement),
        laboratory=_safe(module_stats.laboratory),
    )


def _safe(figures):
    """A module's figures, or None when they cannot be read: the dashboard still opens."""
    try:
        return figures()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Could not read the dashboard figures of %s", figures.__name__)
        return None
