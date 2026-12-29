"""Procurement Officer: Activity Logs and own Notifications.

Activity Logs read the shared audit table (admin_activity_logs): the same rows the Administrator and
Super Administrator Activity Logs show, limited here to the accounts of the position (admin/team_activity.py),
their sign-ins and sign-outs included. Notifications are the
in-system channel of the shared notifications table. Neither needs a schema change.
"""
from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from users.shared import team_activity, import_export_history as transfer_pages
from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import Notification, utcnow
from services.shared import archive as archive_service
from services.shared import audit
from services.shared import notification_urgency, notification_view

from . import procurement_bp, excel_files as sheets

NOTIFICATIONS_PER_PAGE = 15


# ------------------------------------------------------------------ activity logs
@procurement_bp.route("/activity")
@procurement_officer_required
def activity():
    return team_activity.page()


@procurement_bp.route("/activity/export")
@procurement_officer_required
def activity_export():
    return team_activity.export()


# ------------------------------------------------------------------ import and export history
def _history_shown():
    if not sheets.EXPORTS_SHOWN:  # nothing to import or export: no history either
        abort(404)


@procurement_bp.route("/import-export-history")
@procurement_officer_required
def transfers():
    _history_shown()
    return transfer_pages.page("procurement_officer/base.html")


@procurement_bp.route("/import-export-history/<int:transfer_id>")
@procurement_officer_required
def transfer_details(transfer_id):
    _history_shown()
    return transfer_pages.details("procurement_officer/base.html", transfer_id)


@procurement_bp.route("/import-export-history/<int:transfer_id>/file")
@procurement_officer_required
def transfer_file(transfer_id):
    _history_shown()
    return transfer_pages.file(transfer_id)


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
    """The Inbox on the tab, search and page the user came from (source: request.form or request.args)."""
    return url_for("procurement.notifications", **notification_view.list_args(source))


def _back():
    return redirect(_list_url(request.form))


@procurement_bp.route("/notifications")
@procurement_officer_required
def notifications():
    inbox = notification_view.inbox(_base_query(), request.args, NOTIFICATIONS_PER_PAGE)
    return render_template(
        "procurement_officer/notifications.html",
        nav="notifications",
        statuses=notification_urgency.for_items(inbox["pagination"].items),
        **inbox,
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
