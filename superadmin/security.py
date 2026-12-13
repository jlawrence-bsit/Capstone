"""Security Monitoring (Super Administrator only).

Built from the existing audit records of category SECURITY: sign-ins, failed and blocked sign-ins,
denied access, password changes and resets. It is separate from the Administrator's Activity Logs,
which no longer show security events."""
from datetime import timedelta

from flask import render_template, request
from sqlalchemy import func

from admin.routes import (
    RANGE_PRESETS,
    _activity_filters,
    _activity_query,
    _export_response,
    _filter_chips,
    _range_label,
)
from auth.authentication import super_admin_required
from database.connection import db
from database.models import AdminActivityLog, utcnow
from services import audit, reports
from services import activity_text

from . import superadmin_bp

SUSPICIOUS_THRESHOLD = 5  # failed sign-ins from one source within 24 hours


def _security_actions():
    return [
        row[0] for row in db.session.query(AdminActivityLog.action)
        .filter(AdminActivityLog.category == "SECURITY").distinct().order_by(AdminActivityLog.action)
    ]


@superadmin_bp.route("/security")
@super_admin_required
def security():
    filters = _activity_filters(allow_alerts=True)
    pagination = _activity_query(filters, only="SECURITY").paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False
    )

    since = utcnow() - timedelta(hours=24)
    window = db.session.query(AdminActivityLog.action, func.count()).filter(
        AdminActivityLog.category == "SECURITY", AdminActivityLog.created_at >= since
    ).group_by(AdminActivityLog.action).all()
    by_action = dict(window)

    suspicious = (
        db.session.query(AdminActivityLog.ip_address, func.count().label("attempts"), func.max(AdminActivityLog.created_at))
        .filter(AdminActivityLog.action == "LOGIN_FAILED", AdminActivityLog.created_at >= since, AdminActivityLog.ip_address.isnot(None))
        .group_by(AdminActivityLog.ip_address)
        .having(func.count() >= SUSPICIOUS_THRESHOLD)
        .order_by(func.count().desc())
        .limit(10)
        .all()
    )

    return render_template(
        "super_admin/security.html",
        nav="security",
        pagination=pagination,
        filters=filters,
        known_actions=_security_actions(),
        action_label=audit.action_label,
        alert_actions=audit.SECURITY_ALERT_ACTIONS,
        summary={
            "failed": by_action.get("LOGIN_FAILED", 0),
            "blocked": by_action.get("LOGIN_BLOCKED", 0),
            "denied": by_action.get("ACCESS_DENIED", 0),
            "success": by_action.get("LOGIN_SUCCESS", 0),
        },
        suspicious=suspicious,
        threshold=SUSPICIOUS_THRESHOLD,
        has_filters=any(filters[k] for k in ("q", "action", "alerts", "range")),
        filters_query={k: v for k, v in filters.items() if v and k not in ("per_page", "category")},
        chips=_filter_chips("superadmin.security", filters, [
            ("q", "Search", None),
            ("action", "Event", audit.action_label),
            ("alerts", "Show", "Alerts only"),
            ("range", "When", _range_label(filters)),
        ]),
        more_count=sum([filters["range"] == "custom", filters["per_page"] != 20]),
        range_presets=RANGE_PRESETS,
    )


@superadmin_bp.route("/security/export")
@super_admin_required
def security_export():
    filters = _activity_filters(allow_alerts=True)
    rows = []

    for entry, actor, target in _activity_query(filters, only="SECURITY").limit(reports.MAX_ROWS).all():
        rows.append([
            activity_text.timestamp(entry.created_at),
            audit.action_label(entry.action),
            actor.full_name if actor else "",
            actor.email if actor else "",
            target.email if target else "",
            entry.ip_address or "",
            activity_text.describe(entry.action, entry.remarks, target),
        ])

    summary = [(label, filters[key]) for key, label in (("q", "Search"), ("action", "Event")) if filters[key]]
    if filters["range"]:
        summary.append(("When", _range_label(filters)))
    if filters["alerts"]:
        summary.append(("Show", "Alerts only"))

    return _export_response(
        request.args.get("format", "csv"),
        title="Security Monitoring Report",
        stem="security-events",
        columns=["Timestamp", "Event", "Account", "Account email", "Affected account", "IP address", "Details"],
        rows=rows,
        filters=summary,
    )
