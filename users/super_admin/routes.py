"""Super Administrator: dashboard, users and activity logs."""
from datetime import timedelta

from flask import abort, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func
from sqlalchemy.orm import aliased, selectinload

from auth.authentication import super_admin_required
from database.connection import db
from database.models import AdminActivityLog, Notification, User, utcnow
from services.shared import audit, module_access, system_controls
from services.super_admin import incidents, system_health
from services.admin import module_stats
from services.shared import activity_text
from services.shared import notification_urgency, notification_view

from . import superadmin_bp


@superadmin_bp.route("/")
@super_admin_required
def dashboard():
    counts = _counts()
    since = utcnow() - timedelta(hours=24)
    reviewed = system_controls.moment(system_controls.get("reviewed_at"))
    if reviewed:  # "Mark as Reviewed" in Security Monitoring
        since = max(since, reviewed)

    security = dict(
        db.session.query(AdminActivityLog.action, func.count())
        .filter(AdminActivityLog.created_at >= since, AdminActivityLog.action.in_(audit.SECURITY_ALERT_ACTIONS))
        .group_by(AdminActivityLog.action)
        .all()
    )
    failed, blocked, denied = (security.get(k, 0) for k in ("LOGIN_FAILED", "LOGIN_BLOCKED", "ACCESS_DENIED"))

    actor, target = aliased(User), aliased(User)
    recent = (
        db.session.query(AdminActivityLog, actor, target)
        .outerjoin(actor, actor.id == AdminActivityLog.administrator_id)
        .outerjoin(target, target.id == AdminActivityLog.target_user_id)
        .filter(AdminActivityLog.category.notin_(SECURITY_CATEGORIES))  # sign-ins are on Security Monitoring
        .order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc())
        .limit(6)
        .all()
    )

    checks = system_health.checks()
    alerts = []
    if system_controls.get("maintenance"):
        alerts.append({"level": "warn", "text": "Maintenance mode is on: only you can use the system",
                       "url": url_for("superadmin.health") + "#access", "cta": "Open"})
    waiting = [row for row in incidents.find("active") if row["severity"] in ("critical", "high")]
    if waiting:
        alerts.append({"level": "alert", "text": f"{len(waiting)} serious {'incident is' if len(waiting) == 1 else 'incidents are'} not resolved",
                       "url": url_for("superadmin.incident_list", status="active"), "cta": "Open"})
    limited = [module_access.MODULES[key][0] for key in system_controls.get("modules")]
    if limited:
        alerts.append({"level": "warn", "text": f"Limited by you: {', '.join(limited)}", "url": url_for("superadmin.modules"), "cta": "Open"})
    if counts["requests"]:
        alerts.append({"level": "action", "text": f"{counts['requests']} {'registration is' if counts['requests'] == 1 else 'registrations are'} ready for review",
                       "url": url_for("superadmin.users", status="Pending", verification="ready"), "cta": "Review"})
    if failed >= 5 or blocked or denied:
        parts = [f"{n} {one if n == 1 else many}" for n, one, many in (
            (failed, "failed sign-in", "failed sign-ins"),
            (blocked, "blocked sign-in", "blocked sign-ins"),
            (denied, "denied access attempt", "denied access attempts"),
        ) if n]
        alerts.append({"level": "alert", "text": f"{', '.join(parts)} in the last 24 hours",
                       "url": url_for("superadmin.security", alerts=1), "cta": "Investigate"})
    issues = [check for check in checks if check["level"] != "ok"]
    for check in issues:
        if check["key"] in ("backups", "storage"):
            alerts.append({"level": "alert" if check["level"] == "bad" else "warn", "text": f"{check['name']}: {check['detail']}",
                           "url": url_for("superadmin.maintenance"), "cta": "Open"})
    services = [check["name"] for check in issues if check["key"] not in ("backups", "storage")]
    if services:
        alerts.append({"level": "alert" if any(check["level"] == "bad" for check in issues if check["name"] in services) else "warn",
                       "text": f"{len(services)} {'service needs' if len(services) == 1 else 'services need'} attention: {', '.join(services)}",
                       "url": url_for("superadmin.health"), "cta": "Open"})

    # Unread notifications, and read ones that are still urgent or whose action is still open: reading a
    # notification never takes it off the dashboard while it needs attention. Urgent ones first.
    latest = (
        Notification.query
        .filter_by(recipient_user_id=current_user.id, channel="IN_SYSTEM")
        .order_by(Notification.created_at.desc(), Notification.notification_id.desc())
        .limit(100)
        .all()
    )
    statuses = notification_urgency.for_items(latest)
    rank = {"urgent": 0, "soon": 1}
    shown = [n for n in latest if not n.is_read or statuses[n.notification_id]["urgency"] is not None
             or statuses[n.notification_id]["action"] == notification_urgency.OPEN]
    shown.sort(key=lambda n: rank.get((statuses[n.notification_id]["urgency"] or {}).get("level"), 2))  # stable: newest first within a rank
    notifications = shown[:6]

    return render_template(
        "super_admin/dashboard.html",
        nav="dashboard",
        counts=counts,
        recent=recent,
        alerts=alerts,
        notifications=notifications,
        statuses=statuses,
        security={"failed": failed, "blocked": blocked, "denied": denied},
        checks=checks,
        health=system_health.overall(checks),
        roles=_position_totals(),
        action_label=audit.action_label,
        procurement=_admin_overview._safe(module_stats.procurement),
        laboratory=_admin_overview._safe(module_stats.laboratory),
    )


def _own_notification(notification_id):
    item = Notification.query.filter_by(
        notification_id=notification_id, recipient_user_id=current_user.id, channel="IN_SYSTEM"
    ).first()
    if item is None:
        abort(404)
    return item


@superadmin_bp.route("/notifications/<int:notification_id>")
@super_admin_required
def notification_details(notification_id):
    """A dashboard notification in full, with a link to the record it is about. Opening it marks it read."""
    item = _own_notification(notification_id)
    if notification_view.mark_read(item, utcnow()):
        db.session.commit()
    return render_template(
        "super_admin/notification_details.html",
        nav="dashboard",
        item=item,
        details=notification_view.details(item, "superadmin"),
        status=notification_urgency.status(item),
        back_url=url_for("superadmin.dashboard") + "#alerts",
    )


@superadmin_bp.route("/notifications/urgency")
@super_admin_required
def notification_urgency_state():
    """Live urgency marks for the notifications shown on a page (static/js/notification_urgency.js)."""
    response = jsonify(notification_urgency.payload(current_user.id, notification_urgency.parse_ids(request.args.get("ids"))))
    response.headers["Cache-Control"] = "no-store"
    return response


@superadmin_bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
@super_admin_required
def mark_notification(notification_id):
    item = _own_notification(notification_id)
    read = request.form.get("read", "1") == "1"
    item.is_read, item.read_at = read, (utcnow() if read else None)
    db.session.commit()
    return redirect(url_for("superadmin.dashboard") + "#alerts")


@superadmin_bp.route("/alerts/read", methods=["POST"])
@super_admin_required
def mark_alerts_read():
    now = utcnow()
    for item in Notification.query.filter_by(recipient_user_id=current_user.id, channel="IN_SYSTEM", is_read=False).all():
        item.is_read, item.read_at = True, now
    db.session.commit()
    return redirect(url_for("superadmin.dashboard") + "#alerts")


@superadmin_bp.route("/change-password")
@super_admin_required
def change_password():
    """The password is changed in My Profile now; old links still arrive."""
    return redirect(url_for("account.profile") + "#password")


# Users: everyone who has registered or signed up, in one list.

from flask import request  # noqa: E402
from sqlalchemy import and_  # noqa: E402

from users.admin import routes as _admin  # noqa: E402
from users.admin import dashboard as _admin_overview  # noqa: E402
from users.shared import import_export_history as transfer_pages  # noqa: E402
from config import STATUS_APPROVED, STATUS_INACTIVE, STATUS_PENDING, STATUS_REJECTED, STATUS_SUSPENDED  # noqa: E402
from database.models import RegistrationPosition, UserAccountStatus, UserAuthentication  # noqa: E402
from services.shared import reports  # noqa: E402

ALL_STATUSES = (STATUS_PENDING, STATUS_APPROVED, STATUS_REJECTED, STATUS_SUSPENDED, STATUS_INACTIVE)
STATUS_LABELS = {STATUS_PENDING: "Pending approval"}
ADMIN_POSITION = "Administrator"


def _people():
    """Every operational user and Administrator (never the Super Administrator)."""
    return (
        User.query.filter(User.account_role.in_(("ADMINISTRATOR", "OPERATIONAL")))
        .outerjoin(UserAccountStatus, UserAccountStatus.user_id == User.id)
        .outerjoin(UserAuthentication, UserAuthentication.user_id == User.id)
    )


_user_filters = _admin._user_filters


def _filtered(filters):
    return _admin._apply_user_filters(_people(), filters)


def _counts():
    rows = (
        db.session.query(UserAccountStatus.account_status, func.count())
        .join(User, User.id == UserAccountStatus.user_id)
        .filter(User.account_role.in_(("ADMINISTRATOR", "OPERATIONAL")))
        .group_by(UserAccountStatus.account_status)
        .all()
    )
    counts = {status: 0 for status in ALL_STATUSES}
    counts.update(dict(rows))
    ready = _people().filter(UserAccountStatus.account_status == STATUS_PENDING, _admin._ready_clause()).count()
    return {
        "total": sum(counts.values()),
        "requests": ready,
        "pending": counts[STATUS_PENDING],
        "approved": counts[STATUS_APPROVED],
        "suspended": counts[STATUS_SUSPENDED],
        "inactive": counts[STATUS_INACTIVE],
        "rejected": counts[STATUS_REJECTED],
    }


def _position_totals():
    """Accounts of every position, for the Dashboard: Administrators first, then the registration positions."""
    rows = (
        _people().with_entities(func.lower(User.position), UserAccountStatus.account_status, func.count())
        .group_by(func.lower(User.position), UserAccountStatus.account_status).all()
    )
    counts = {(position, status): total for position, status, total in rows}
    names = [ADMIN_POSITION] + [
        p.name for p in RegistrationPosition.query.order_by(RegistrationPosition.sort_order, RegistrationPosition.name)
        if p.name != ADMIN_POSITION
    ]
    return [{
        "name": name,
        "active": counts.get((name.lower(), STATUS_APPROVED), 0),
        "pending": counts.get((name.lower(), STATUS_PENDING), 0),
        "total": sum(total for (position, _), total in counts.items() if position == name.lower()),
    } for name in names]


@superadmin_bp.route("/users")
@super_admin_required
def users():
    filters = _user_filters()
    pagination = _filtered(filters).options(
        selectinload(User.account_status_record), selectinload(User.authentication_record),
    ).paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False
    )

    names = [p.name for p in RegistrationPosition.query.order_by(
        RegistrationPosition.sort_order, RegistrationPosition.name).all()]
    if ADMIN_POSITION not in names:
        names.append(ADMIN_POSITION)

    return render_template(
        "admin/users.html",
        nav="users",
        ns="superadmin",
        base_template="super_admin/base.html",
        counts=_counts(),
        pagination=pagination,
        last_sign_ins=_admin.last_sign_ins([u.id for u in pagination.items]),
        filters=filters,
        options=_admin._user_options(_people(), filters, names),
        sorts=_admin.USER_SORTS,
        range_presets=_admin.RANGE_PRESETS,
        has_filters=any(filters[k] for k in ("q", "status", "verification", "position", "range")),
        filters_query={k: v for k, v in filters.items() if v and k != "per_page"},
    )


@superadmin_bp.route("/users/export")
@super_admin_required
def users_export():
    filters = _user_filters()
    people = _filtered(filters).limit(reports.MAX_ROWS).all()
    yes_no = lambda v: "Yes" if v else "No"  # noqa: E731
    sign_ins = _admin.last_sign_ins([u.id for u in people])

    rows = [[
        u.id, u.full_name, u.email, u.phone_number or "", u.position,
        yes_no(u.email_verified_at),
        yes_no(u.phone_verified_at) if u.phone_number else "No mobile on file",
        u.account_status, u.created_at, u.approved_at, sign_ins.get(u.id), u.rejection_reason or u.status_reason or "",
    ] for u in people]

    summary = []
    summary += [(label, filters[key]) for key, label in (("q", "Search"), ("status", "Account status"), ("position", "Position")) if filters[key]]
    if filters["verification"]:
        summary.append(("Verification", "Ready for review" if filters["verification"] == "ready" else "Verification incomplete"))
    if filters["range"]:
        summary.append(("Registered", _admin._range_label(filters)))
    summary.append(("Sorted by", _admin.USER_SORTS[filters["sort"]]))

    return _admin._export_response(
        request.args.get("format", "csv"),
        title="Users Report",
        stem="users",
        columns=["User ID", "Full name", "Email", "Mobile number", "Position", "Email verified", "Mobile verified",
                 "Account status", "Registered at", "Approved at", "Last sign-in", "Reason"],
        rows=rows,
        filters=summary,
    )


# Activity Logs: the centralized record of the operational work of every user in every role (Administrators,
# officers, the Super Administrator). Sign-in, sign-out and other security events are not listed here: they
# belong to Security Monitoring (users/super_admin/security_monitoring.py). Both read the same audit table, so each entry is
# stored once and shown in exactly one of the two places.
SECURITY_CATEGORIES = ("SECURITY",)

@superadmin_bp.route("/activity")
@super_admin_required
def activity():
    filters = _admin._activity_filters(all_categories=True)
    pagination = _admin._activity_query(filters, exclude=SECURITY_CATEGORIES).paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False
    )
    return render_template(
        "super_admin/activity.html",
        nav="activity",
        pagination=pagination,
        filters=filters,
        categories={k: v for k, v in _admin.ACTIVITY_CATEGORIES.items() if k not in SECURITY_CATEGORIES},
        options=_admin._activity_options(filters, _admin._activity_position_options(True), exclude=SECURITY_CATEGORIES),
        action_label=audit.action_label,
        alert_actions=audit.SECURITY_ALERT_ACTIONS,
        has_filters=any(filters[k] for k in ("q", "position", "action", "range")),
        filters_query={k: v for k, v in filters.items() if v and k != "per_page"},
        range_presets=_admin.RANGE_PRESETS,
    )


@superadmin_bp.route("/activity/export")
@super_admin_required
def activity_export():
    filters = _admin._activity_filters(all_categories=True)
    rows = []

    for entry, actor, target in _admin._activity_query(filters, exclude=SECURITY_CATEGORIES).limit(reports.MAX_ROWS).all():
        role = ""
        if actor:
            role = ("Super Administrator" if actor.is_super_admin else "Administrator" if actor.account_role == "ADMINISTRATOR" else actor.position)
        rows.append([
            activity_text.timestamp(entry.created_at),
            _admin.ACTIVITY_CATEGORIES.get(entry.category, entry.category),
            audit.action_label(entry.action),
            actor.full_name if actor else "",
            actor.email if actor else "",
            role,
            target.full_name if target else "",
            target.email if target else "",
            activity_text.describe(entry.action, entry.remarks, target),
            entry.ip_address or "",
        ])

    summary = [(label, filters[key]) for key, label in (("q", "Search"), ("position", "Position")) if filters[key]]
    if filters["action"]:
        summary.append(("Action", audit.action_names(filters["action"])))
    if filters["range"]:
        summary.append(("When", _admin._range_label(filters)))

    return _admin._export_response(
        request.args.get("format", "csv"),
        title="Activity Log Report",
        stem="activity-log",
        columns=["Timestamp", "Category", "Action", "Performed by", "Performer email", "Performer role",
                 "Affected user", "Affected email", "Details", "IP address"],
        rows=rows,
        filters=summary,
    )


# Import & Export History: the files of every role.
@superadmin_bp.route("/import-export-history")
@super_admin_required
def transfers():
    return transfer_pages.page("super_admin/base.html")


@superadmin_bp.route("/import-export-history/<int:transfer_id>")
@super_admin_required
def transfer_details(transfer_id):
    return transfer_pages.details("super_admin/base.html", transfer_id)


@superadmin_bp.route("/import-export-history/<int:transfer_id>/file")
@super_admin_required
def transfer_file(transfer_id):
    return transfer_pages.file(transfer_id)
