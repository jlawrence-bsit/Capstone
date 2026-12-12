"""Administrator notifications (in-system channel of the shared notifications table)."""
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from auth.authentication import admin_required
from database.connection import db
from database.models import Notification, utcnow

PER_PAGE = 15
TARGETS = {"user": "admin.registration_details"}


def _own(notification_id):
    item = Notification.query.filter_by(
        notification_id=notification_id, recipient_user_id=current_user.id, channel="IN_SYSTEM"
    ).first()
    if item is None:
        abort(404)
    return item


def _base_query():
    return Notification.query.filter_by(recipient_user_id=current_user.id, channel="IN_SYSTEM")


def _back(default="admin.notifications"):
    state = request.form.get("state", "")
    page = request.form.get("page", type=int)
    return redirect(url_for(default, state=state or None, page=page if page and page > 1 else None))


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
        targets=TARGETS,
    )


@admin_bp.route("/notifications/<int:notification_id>/open", methods=["POST"])
@admin_required
def open_notification(notification_id):
    item = _own(notification_id)
    if not item.is_read:
        item.is_read, item.read_at = True, utcnow()
        db.session.commit()

    endpoint = TARGETS.get(item.reference_type)
    if endpoint and item.reference_id:
        return redirect(url_for(endpoint, user_id=item.reference_id))
    return _back()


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
