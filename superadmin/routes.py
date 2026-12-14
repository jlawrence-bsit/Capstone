"""Super Administrator: dashboard and first-login password change."""
from datetime import timedelta

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_
from sqlalchemy.orm import aliased

from admin.routes import _account_counts
from auth.authentication import super_admin_required, validate_password
from database.connection import db
from database.models import AdminActivityLog, Notification, User, utcnow
from services import audit, backup_service
from services import activity_text
from services import notification_urgency, notification_view

from . import superadmin_bp


@superadmin_bp.route("/")
@super_admin_required
def dashboard():
    counts = _account_counts()  # scoped to Administrator accounts for the Super Administrator
    since = utcnow() - timedelta(hours=24)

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
        .filter(or_(actor.account_role == "ADMINISTRATOR", target.account_role == "ADMINISTRATOR"),
                AdminActivityLog.category.notin_(SECURITY_CATEGORIES))  # sign-ins are on Security Monitoring
        .order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc())
        .limit(8)
        .all()
    )

    alerts = []
    if counts["requests"]:
        alerts.append({"level": "action", "text": f"{counts['requests']} Administrator registration(s) awaiting review",
                       "url": url_for("superadmin.users", position="Administrator", status="Pending"), "cta": "Review"})
    if counts["incomplete"]:
        alerts.append({"level": "info", "text": f"{counts['incomplete']} Administrator application(s) have not finished email or mobile verification",
                       "url": url_for("superadmin.users", position="Administrator", status="Pending"), "cta": "View"})
    if failed >= 5 or blocked or denied:
        alerts.append({"level": "alert", "text": f"{failed} failed sign-in(s), {blocked} blocked sign-in(s) and {denied} denied access attempt(s) in the last 24 hours",
                       "url": url_for("superadmin.security", alerts=1), "cta": "Investigate"})
    try:
        if not backup_service.list_backups():
            alerts.append({"level": "warn", "text": "No database backup has been created yet",
                           "url": url_for("superadmin.maintenance"), "cta": "Back up"})
    except Exception:  # noqa: BLE001 - the dashboard must still load if the backup folder is unavailable
        pass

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
        action_label=audit.action_label,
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


@superadmin_bp.route("/change-password", methods=["GET", "POST"])
@super_admin_required
def change_password():
    forced = current_user.password_changed_at is None
    error = None

    if request.method == "POST":
        current_pw = request.form.get("current_password", "")
        new_pw = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")

        if not current_user.check_password(current_pw):
            error = "Current password is incorrect."
        elif new_pw == current_pw:
            error = "The new password must differ from the current password."
        elif new_pw != confirm:
            error = "New passwords do not match."
        else:
            error = validate_password(new_pw)

        if not error:
            current_user.set_password(new_pw)
            audit.log_event(
                "PASSWORD_CHANGED", category="SECURITY", actor_id=current_user.id, target_id=current_user.id,
                remarks="Super Administrator changed own password" + (" (required at first sign-in)" if forced else ""),
            )
            db.session.commit()
            flash("Your password has been changed.", "success")
            return redirect(url_for("superadmin.dashboard"))

    return render_template("super_admin/change_password.html", nav="account", error=error, forced=forced)


# Users: everyone who has registered or signed up, in one list.

from flask import request  # noqa: E402
from sqlalchemy import and_  # noqa: E402

from admin import routes as _admin  # noqa: E402
from config import STATUS_APPROVED, STATUS_INACTIVE, STATUS_PENDING, STATUS_REJECTED, STATUS_SUSPENDED  # noqa: E402
from database.models import RegistrationPosition, UserAccountStatus, UserAuthentication  # noqa: E402
from services import reports  # noqa: E402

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


@superadmin_bp.route("/users")
@super_admin_required
def users():
    from types import SimpleNamespace

    filters = _user_filters()
    pagination = _filtered(filters).paginate(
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
        show_certificate=True,
        counts=_counts(),
        pagination=pagination,
        filters=filters,
        status_choices=_admin.USER_STATUS_CHOICES,
        position_options=[SimpleNamespace(name=n) for n in names],
        sorts=_admin.USER_SORTS,
        per_page_choices=_admin.PER_PAGE_CHOICES,
        range_presets=_admin.RANGE_PRESETS,
        has_filters=any(filters[k] for k in ("q", "status", "verification", "position", "range")),
        filters_query={k: v for k, v in filters.items() if v and k != "per_page"},
        chips=_admin._filter_chips("superadmin.users", filters, [
            ("q", "Search", None),
            ("status", "Status", None),
            ("verification", "Verification", lambda v: "Ready for review" if v == "ready" else "Incomplete"),
            ("position", "Position", None),
            ("range", "Registered", _admin._range_label(filters)),
        ]),
        more_count=sum([filters["sort"] != "newest", filters["per_page"] != 10, filters["range"] == "custom"]),
    )


@superadmin_bp.route("/users/export")
@super_admin_required
def users_export():
    filters = _user_filters()
    people = _filtered(filters).limit(reports.MAX_ROWS).all()
    yes_no = lambda v: "Yes" if v else "No"  # noqa: E731

    rows = [[
        u.id, u.full_name, u.email, u.phone_number or "", u.position,
        yes_no(u.email_verified_at),
        yes_no(u.phone_verified_at) if u.phone_number else "No mobile on file",
        u.account_status, u.created_at, u.approved_at, u.rejection_reason or u.status_reason or "",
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
                 "Account status", "Registered at", "Approved at", "Reason"],
        rows=rows,
        filters=summary,
    )


# Activity Logs: the centralized record of the operational work of every user in every role (Administrators,
# officers, the Super Administrator). Sign-in, sign-out and other security events are not listed here: they
# belong to Security Monitoring (superadmin/security.py). Both read the same audit table, so each entry is
# stored once and shown in exactly one of the two places.
SECURITY_CATEGORIES = ("SECURITY",)

@superadmin_bp.route("/activity")
@super_admin_required
def activity():
    filters = _admin._activity_filters(all_categories=True)
    pagination = _admin._activity_query(filters, exclude=SECURITY_CATEGORIES).paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False
    )
    known_actions = [
        row[0] for row in db.session.query(AdminActivityLog.action)
        .filter(AdminActivityLog.category.notin_(SECURITY_CATEGORIES))
        .distinct().order_by(AdminActivityLog.action)
    ]

    return render_template(
        "super_admin/activity.html",
        nav="activity",
        pagination=pagination,
        filters=filters,
        categories={k: v for k, v in _admin.ACTIVITY_CATEGORIES.items() if k not in SECURITY_CATEGORIES},
        position_options=_admin._activity_position_options(True),
        known_actions=known_actions,
        action_label=audit.action_label,
        alert_actions=audit.SECURITY_ALERT_ACTIONS,
        has_filters=any(filters[k] for k in ("q", "position", "action", "range")),
        filters_query={k: v for k, v in filters.items() if v and k != "per_page"},
        chips=_admin._filter_chips("superadmin.activity", filters, [
            ("q", "Search", None),
            ("position", "Position", None),
            ("action", "Action", audit.action_label),
            ("range", "When", _admin._range_label(filters)),
        ]),
        more_count=sum([filters["action"] != "", filters["range"] == "custom", filters["per_page"] != 20]),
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

    summary = [(label, filters[key]) for key, label in (("q", "Search"), ("position", "Position"), ("action", "Action")) if filters[key]]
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
