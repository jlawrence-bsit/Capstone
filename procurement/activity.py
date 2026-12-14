"""Procurement Officer: own Activity Logs and Notifications.

Activity Logs read the shared audit table (admin_activity_logs): the same rows the Administrator and
Super Administrator Activity Logs show, limited here to the work the signed-in officer did. Sign-in and access
events (signed in, signed out, failed or blocked sign-ins, access denied) are left out: those are monitored on
the Administrator and Super Administrator Activity Logs. Notifications are the
in-system channel of the shared notifications table. Neither needs a schema change.
"""
from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from admin import routes as admin_routes
from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import AdminActivityLog, Notification, utcnow
from services import archive as archive_service
from services import activity_text
from services import audit, reports
from services import notification_urgency, notification_view

from . import procurement_bp

NOTIFICATIONS_PER_PAGE = 15


# ------------------------------------------------------------------ activity logs
def _filters():
    filters = admin_routes._activity_filters()
    filters["category"] = ""  # one list of the officer's own activity; no category switch
    return filters


def _query(filters):
    return admin_routes._activity_query(
        filters, exclude=admin_routes.ACTIVITY_HIDDEN_CATEGORIES, actor_id=current_user.id,
        exclude_actions=audit.SIGN_IN_ACTIONS,
    )


@procurement_bp.route("/activity")
@procurement_officer_required
def activity():
    filters = _filters()
    pagination = _query(filters).paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False
    )
    known_actions = [
        row[0] for row in db.session.query(AdminActivityLog.action)
        .filter(AdminActivityLog.administrator_id == current_user.id,
                AdminActivityLog.category.notin_(admin_routes.ACTIVITY_HIDDEN_CATEGORIES),
                AdminActivityLog.action.notin_(audit.SIGN_IN_ACTIONS))
        .distinct().order_by(AdminActivityLog.action)
    ]

    return render_template(
        "procurement_officer/activity.html",
        nav="activity",
        pagination=pagination,
        filters=filters,
        known_actions=known_actions,
        action_label=audit.action_label,
        alert_actions=audit.SECURITY_ALERT_ACTIONS,
        has_filters=any(filters[k] for k in ("q", "action", "range")),
        filters_query={k: v for k, v in filters.items() if v and k != "per_page"},
        chips=admin_routes._filter_chips("procurement.activity", filters, [
            ("q", "Search", None),
            ("action", "Action", audit.action_label),
            ("range", "When", admin_routes._range_label(filters)),
        ]),
        more_count=sum([filters["action"] != "", filters["range"] == "custom", filters["per_page"] != 20]),
        range_presets=admin_routes.RANGE_PRESETS,
    )


@procurement_bp.route("/activity/export")
@procurement_officer_required
def activity_export():
    filters = _filters()
    rows = [
        [activity_text.timestamp(entry.created_at), audit.action_label(entry.action),
         activity_text.describe(entry.action, entry.remarks)]
        for entry, _actor, _target in _query(filters).limit(reports.MAX_ROWS).all()
    ]
    summary = [(label, filters[key]) for key, label in (("q", "Search"), ("action", "Action")) if filters[key]]
    if filters["range"]:
        summary.append(("When", admin_routes._range_label(filters)))

    return admin_routes._export_response(
        request.args.get("format", "csv"),
        title="Procurement Officer Activity Report",
        stem="my-activity",
        columns=["Timestamp", "Action", "Details"],
        rows=rows,
        filters=summary,
    )


# ------------------------------------------------------------------ notifications
def _base_query():
    return Notification.query.filter_by(recipient_user_id=current_user.id, channel="IN_SYSTEM", is_deleted=False)


def _quiet():
    """Reading, marking and deleting one's own notifications is housekeeping, not audited activity."""
    g.audit_logged = True


def _own(notification_id):
    _quiet()
    item = _base_query().filter_by(notification_id=notification_id).first()
    if item is None:
        abort(404)
    return item


def _list_url(source):
    """The notifications list on the tab and page the user came from (source: request.form or request.args)."""
    state = source.get("state", "")
    page = source.get("page", type=int)
    return url_for("procurement.notifications", state=state if state in ("unread", "read") else None,
                   page=page if page and page > 1 else None)


def _back():
    return redirect(_list_url(request.form))


@procurement_bp.route("/notifications")
@procurement_officer_required
def notifications():
    state = request.args.get("state", "")
    query = _base_query()

    if state == "unread":
        query = query.filter(Notification.is_read.is_(False))
    elif state == "read":
        query = query.filter(Notification.is_read.is_(True))
    else:
        state = ""

    pagination = query.order_by(Notification.created_at.desc(), Notification.notification_id.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=NOTIFICATIONS_PER_PAGE, error_out=False
    )
    unread = _base_query().filter(Notification.is_read.is_(False)).count()

    return render_template(
        "procurement_officer/notifications.html",
        nav="notifications",
        pagination=pagination,
        state=state,
        unread=unread,
        total=_base_query().count(),
        statuses=notification_urgency.for_items(pagination.items),
    )


@procurement_bp.route("/notifications/urgency")
@procurement_officer_required
def notification_urgency_state():
    """Live urgency marks for the notifications shown on a page (static/js/notification_urgency.js)."""
    _quiet()
    response = jsonify(notification_urgency.payload(current_user.id, notification_urgency.parse_ids(request.args.get("ids"))))
    response.headers["Cache-Control"] = "no-store"
    return response


@procurement_bp.route("/notifications/<int:notification_id>")
@procurement_officer_required
def notification_details(notification_id):
    """The notification in full, with a link to the record it is about. Opening it marks it read."""
    item = _own(notification_id)
    if notification_view.mark_read(item, utcnow()):
        db.session.commit()
    return render_template(
        "procurement_officer/notification_details.html",
        nav="notifications",
        item=item,
        details=notification_view.details(item, "procurement"),
        status=notification_urgency.status(item),
        back_url=_list_url(request.args),
    )


@procurement_bp.route("/notifications/<int:notification_id>/open", methods=["POST"])
@procurement_officer_required
def open_notification(notification_id):
    # Older pages posted here; opening a notification now shows its details page.
    _own(notification_id)
    return redirect(url_for("procurement.notification_details", notification_id=notification_id))


@procurement_bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
@procurement_officer_required
def mark_notification(notification_id):
    item = _own(notification_id)
    read = request.form.get("read", "1") == "1"
    item.is_read, item.read_at = read, (utcnow() if read else None)
    db.session.commit()
    return _back()


@procurement_bp.route("/notifications/<int:notification_id>/delete", methods=["POST"])
@procurement_officer_required
def delete_notification(notification_id):
    item = _own(notification_id)
    try:
        archive_service.archive_notification(item, current_user)
        audit.log_event("PROCUREMENT_NOTIFICATION_ARCHIVED", category="USER", remarks=f"Notification \"{item.title}\"")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        flash("Unable to delete the notification. Nothing was changed.", "error")
        return _back()
    flash("Notification moved to the Archive.", "success")
    return _back()


@procurement_bp.route("/notifications/bulk", methods=["POST"])
@procurement_officer_required
def bulk_notifications():
    _quiet()
    action = request.form.get("action")
    query = _base_query()

    if action == "read_all":
        changed = query.filter(Notification.is_read.is_(False)).update(
            {"is_read": True, "read_at": utcnow()}, synchronize_session=False
        )
        flash(f"{changed} notification(s) marked as read." if changed else "Nothing to mark as read.",
              "success" if changed else "info")
    elif action == "delete_read":
        items = query.filter(Notification.is_read.is_(True)).all()
        for item in items:
            archive_service.archive_notification(item, current_user)
        removed = len(items)
        if removed:
            audit.log_event("PROCUREMENT_NOTIFICATION_ARCHIVED", category="USER",
                            remarks=f"{removed} read notification(s) moved to the Archive")
        flash(f"{removed} read notification(s) moved to the Archive." if removed else "There are no read notifications to delete.",
              "success" if removed else "info")
    else:
        abort(400)

    db.session.commit()
    return redirect(url_for("procurement.notifications"))
