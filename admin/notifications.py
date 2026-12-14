"""Administrator notifications (in-system channel of the shared notifications table)."""
from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from auth.authentication import admin_required
from database.connection import db
from database.models import Notification, utcnow
from services import notification_urgency, notification_view

PER_PAGE = 15


def _own(notification_id):
    item = Notification.query.filter_by(
        notification_id=notification_id, recipient_user_id=current_user.id, channel="IN_SYSTEM"
    ).first()
    if item is None:
        abort(404)
    return item


def _base_query():
    return Notification.query.filter_by(recipient_user_id=current_user.id, channel="IN_SYSTEM")


def _list_url(source):
    """The notifications list on the tab and page the user came from (source: request.form or request.args)."""
    state = source.get("state", "")
    page = source.get("page", type=int)
    return url_for("admin.notifications", state=state if state in ("unread", "read") else None,
                   page=page if page and page > 1 else None)


def _back():
    return redirect(_list_url(request.form))


from .routes import admin_bp  # noqa: E402  (blueprint defined before this module is imported)


@admin_bp.route("/notifications")
@admin_required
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
        page=request.args.get("page", 1, type=int), per_page=PER_PAGE, error_out=False
    )
    unread = _base_query().filter(Notification.is_read.is_(False)).count()
    total = _base_query().count()

    return render_template(
        "admin/notifications.html",
        nav="notifications",
        pagination=pagination,
        state=state,
        unread=unread,
        total=total,
        statuses=notification_urgency.for_items(pagination.items),
    )


@admin_bp.route("/notifications/urgency")
@admin_required
def notification_urgency_state():
    """Live urgency marks for the notifications shown on a page (static/js/notification_urgency.js)."""
    response = jsonify(notification_urgency.payload(current_user.id, notification_urgency.parse_ids(request.args.get("ids"))))
    response.headers["Cache-Control"] = "no-store"
    return response


@admin_bp.route("/notifications/<int:notification_id>")
@admin_required
def notification_details(notification_id):
    """The notification in full, with a link to the record it is about. Opening it marks it read."""
    item = _own(notification_id)
    if notification_view.mark_read(item, utcnow()):
        db.session.commit()
    return render_template(
        "admin/notification_details.html",
        nav="notifications",
        item=item,
        details=notification_view.details(item, "admin"),
        status=notification_urgency.status(item),
        back_url=_list_url(request.args),
    )


@admin_bp.route("/notifications/<int:notification_id>/open", methods=["POST"])
@admin_required
def open_notification(notification_id):
    # Older pages posted here; opening a notification now shows its details page.
    _own(notification_id)
    return redirect(url_for("admin.notification_details", notification_id=notification_id))


@admin_bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
@admin_required
def mark_notification(notification_id):
    item = _own(notification_id)
    read = request.form.get("read", "1") == "1"
    item.is_read, item.read_at = read, (utcnow() if read else None)
    db.session.commit()
    return _back()


@admin_bp.route("/notifications/<int:notification_id>/delete", methods=["POST"])
@admin_required
def delete_notification(notification_id):
    db.session.delete(_own(notification_id))
    db.session.commit()
    flash("Notification deleted.", "success")
    return _back()


@admin_bp.route("/notifications/bulk", methods=["POST"])
@admin_required
def bulk_notifications():
    action = request.form.get("action")
    query = _base_query()

    if action == "read_all":
        changed = query.filter(Notification.is_read.is_(False)).update({"is_read": True, "read_at": utcnow()}, synchronize_session=False)
        flash(f"{changed} notification(s) marked as read." if changed else "Nothing to mark as read.", "success" if changed else "info")
    elif action == "delete_read":
        removed = query.filter(Notification.is_read.is_(True)).delete(synchronize_session=False)
        flash(f"{removed} read notification(s) deleted." if removed else "There are no read notifications to delete.", "success" if removed else "info")
    else:
        abort(400)

    db.session.commit()
    return redirect(url_for("admin.notifications"))
