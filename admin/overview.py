"""Administrator dashboard: live statistics, pending work and operational status."""
from collections import Counter
from datetime import timedelta

from flask import current_app, render_template, url_for
from flask_login import current_user
from sqlalchemy import func, or_, text

from auth.authentication import admin_required
from config import STATUS_APPROVED
from database.connection import db
from database.models import (
    AdminActivityLog,
    RegistrationPosition,
    User,
    UserAccountStatus,
    UserAuthentication,
    utcnow,
)
from services import audit
from services.notification_service import as_utc, unread_count

from .routes import ACTIVITY_HIDDEN_CATEGORIES as ACTIVITY_HIDDEN, _account_counts, _registrations, admin_bp

QUIET_ACTIONS = ("LOGIN_SUCCESS", "LOGOUT")


def _registration_trend(days=7):
    since = (utcnow() - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    buckets = Counter(
        as_utc(created).astimezone().date()
        for (created,) in _registrations().filter(User.created_at >= since).with_entities(User.created_at)
    )
    today = utcnow().astimezone().date()
    series = [(today - timedelta(days=offset)) for offset in range(days - 1, -1, -1)]
    values = [buckets.get(day, 0) for day in series]
    return [{"label": day.strftime("%a"), "date": day.strftime("%b %d"), "value": value} for day, value in zip(series, values)], max(values + [1])


def _position_distribution():
    rows = (
        _registrations()
        .join(UserAccountStatus, UserAccountStatus.user_id == User.id)
        .filter(UserAccountStatus.account_status == STATUS_APPROVED)
        .with_entities(func.lower(User.position), func.min(User.position), func.count())
        .group_by(func.lower(User.position))
        .all()
    )
    rows = sorted(((name, count) for _l, name, count in rows), key=lambda r: (-r[1], r[0]))
    peak = max([count for _n, count in rows] + [1])
    return [{"name": name, "count": count, "percent": round(count / peak * 100)} for name, count in rows]


@admin_bp.route("/")
@admin_required
def dashboard():
    now = utcnow()
    day_ago, week_ago = now - timedelta(days=1), now - timedelta(days=7)
    counts = _account_counts()

    review_queue = (
        _registrations()
        .join(UserAccountStatus, UserAccountStatus.user_id == User.id)
        .join(UserAuthentication, UserAuthentication.user_id == User.id)
        .filter(UserAccountStatus.account_status == "Pending", UserAuthentication.email_verified_at.isnot(None))
        .order_by(User.created_at.asc())
        .limit(5)
        .all()
    )
    awaiting_email = counts["pending"] - counts["review"]

    super_ids = db.session.query(User.id).filter(User.account_role == "SUPER_ADMINISTRATOR")

    recent_activity = (
        db.session.query(AdminActivityLog)
        .filter(AdminActivityLog.action.notin_(QUIET_ACTIONS))
        .filter(AdminActivityLog.category.notin_(ACTIVITY_HIDDEN))
        .filter(AdminActivityLog.action.notin_(audit.SECURITY_ALERT_ACTIONS))
        .filter(or_(AdminActivityLog.administrator_id.is_(None), AdminActivityLog.administrator_id.notin_(super_ids)))
        .filter(or_(AdminActivityLog.target_user_id.is_(None), AdminActivityLog.target_user_id.notin_(super_ids)))
        .order_by(AdminActivityLog.created_at.desc())
        .limit(8)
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
        "active_positions": RegistrationPosition.query.count(),
    }

    tasks = []
    if counts["review"]:
        tasks.append({"level": "action", "text": f"{counts['review']} registration(s) awaiting certificate review", "url": url_for("admin.users", view="requests", verification="ready"), "cta": "Review"})
    if awaiting_email:
        tasks.append({"level": "info", "text": f"{awaiting_email} application(s) have not finished email or mobile verification", "url": url_for("admin.users", view="requests", verification="incomplete"), "cta": "View"})

    trend, trend_peak = _registration_trend()

    return render_template(
        "admin/dashboard_home.html",
        nav="dashboard",
        counts=counts,
        new_week=_registrations().filter(User.created_at >= week_ago).count(),
        review_queue=review_queue,
        recent_activity=recent_activity,
        action_label=audit.action_label,
        operations=operations,
        tasks=tasks,
        trend=trend,
        trend_peak=trend_peak,
        distribution=_position_distribution(),
        unread=unread_count(current_user.id),
    )
