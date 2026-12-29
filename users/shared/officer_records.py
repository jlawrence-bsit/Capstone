"""Laboratory Custodian and Supply and Property Officer: Activity Logs, Archive and Notifications.

The same pages as the Procurement Officer's (procurement/activity.py, procurement/archive.py), with the same
templates, for the roles that have no records of their own to delete: their Activity Logs are the work of every
account in their position, their Notifications are the in-system notifications sent to them, and their Archive holds the notifications they deleted,
with the deleted delivery records of Delivery and Acquisition (Supply and Property Officer) or the deleted laboratories, maintenance
and maintenance records (Laboratory Custodian, services/deleted_records.py).
"""
from datetime import datetime, timezone
from functools import wraps

from flask import abort, current_app, flash, g, jsonify, make_response, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException

from users.shared import team_activity, import_export_history as transfer_pages
from database.connection import db
from database.models import DeletedRecord, DeliveryRecord, Notification, SupplyDistribution, utcnow
from services.lab_custodian import asset_maintenance, maintenance_reminders, shelf_life_reminders
from services.shared import audit, deleted_records, listing, notification_urgency, notification_view
from services.property_manager import supply_distribution
from services.shared import archive as archive_service
from services.property_manager import delivery as delivery_rules
from services.procurement_officer import proposals as proposal_rules
from users.property_manager.delivery_acquisition import (_po_directory, _proof_directory, render_delivery_details, send_delivery_record,
                                                         send_document, send_po_file, send_proof)
from services.property_manager import delivery_flow

from users.shared.records_blueprint import records_bp

# Each role's own sidebar and top bar.
LAYOUTS = {
    "Laboratory Custodian": "lab_custodian/base.html",
    "Supply and Property Officer": "property_officer/base.html",
}
NOTIFICATIONS_PER_PAGE = 15
SORTS = {"newest": "Newest first", "oldest": "Oldest first"}
KIND = "notifications"  # the kind of record every one of these roles can delete


def _position():
    return (getattr(current_user, "position", None) or "").strip()


def records_user_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        if not current_user.is_approved or _position() not in LAYOUTS:
            abort(403)
        return view(*args, **kwargs)
    return wrapped


@records_bp.context_processor
def _layout():
    return {"layout": LAYOUTS.get(_position(), "lab_custodian/base.html")}


def _quiet():
    """Reading, marking and deleting one's own notifications is housekeeping, not audited activity."""
    g.audit_logged = True


# ------------------------------------------------------------------ activity logs
@records_bp.route("/activity")
@records_user_required
def activity():
    return team_activity.page()


@records_bp.route("/activity/export")
@records_user_required
def activity_export():
    return team_activity.export()


# ------------------------------------------------------------------ import and export history
@records_bp.route("/import-export-history")
@records_user_required
def transfers():
    return transfer_pages.page(LAYOUTS[_position()])


@records_bp.route("/import-export-history/<int:transfer_id>")
@records_user_required
def transfer_details(transfer_id):
    return transfer_pages.details(LAYOUTS[_position()], transfer_id)


@records_bp.route("/import-export-history/<int:transfer_id>/file")
@records_user_required
def transfer_file(transfer_id):
    return transfer_pages.file(transfer_id)


# ------------------------------------------------------------------ notifications
def _base_query():
    return Notification.query.filter_by(recipient_user_id=current_user.id, channel="IN_SYSTEM", is_deleted=False)


def _own(notification_id):
    _quiet()
    item = _base_query().filter_by(notification_id=notification_id).first()
    if item is None:
        abort(404)
    return item


def _list_url(source):
    return url_for("records.notifications", **notification_view.list_args(source))


@records_bp.route("/notifications")
@records_user_required
def notifications():
    inbox = notification_view.inbox(_base_query(), request.args, NOTIFICATIONS_PER_PAGE)
    statuses = notification_urgency.for_items(inbox["pagination"].items)
    return render_template(
        "procurement_officer/notifications.html",
        nav="notifications",
        statuses=statuses,
        **inbox,
    )


@records_bp.route("/notifications/urgency")
@records_user_required
def notification_urgency_state():
    _quiet()
    response = jsonify(notification_urgency.payload(
        current_user.id, notification_urgency.parse_ids(request.args.get("ids"))))
    response.headers["Cache-Control"] = "no-store"
    return response


@records_bp.route("/notifications/<int:notification_id>")
@records_user_required
def notification_details(notification_id):
    item = _own(notification_id)
    if notification_view.mark_read(item, utcnow()):
        db.session.commit()
    return render_template(
        "procurement_officer/notification_details.html",
        nav="notifications",
        item=item,
        details=notification_view.details(item, "records"),
        status=notification_urgency.status(item),
        back_url=_list_url(request.args),
    )


@records_bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
@records_user_required
def mark_notification(notification_id):
    item = _own(notification_id)
    read = request.form.get("read", "1") == "1"
    item.is_read, item.read_at = read, (utcnow() if read else None)
    db.session.commit()
    return redirect(_list_url(request.form))


@records_bp.route("/notifications/<int:notification_id>/delete", methods=["POST"])
@records_user_required
def delete_notification(notification_id):
    item = _own(notification_id)
    try:
        archive_service.archive_notification(item, current_user)
        audit.log_event("PROCUREMENT_NOTIFICATION_ARCHIVED", category="USER", remarks=f"Notification \"{item.title}\"")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        flash("Unable to delete the notification. Nothing was changed.", "error")
        return redirect(_list_url(request.form))
    flash("Notification moved to the Archive.", "success")
    return redirect(_list_url(request.form))


@records_bp.route("/notifications/bulk", methods=["POST"])
@records_user_required
def bulk_notifications():
    _quiet()
    action = request.form.get("action")
    query = _base_query()
    if action == "read_all":
        changed = query.filter(Notification.is_read.is_(False)).update(
            {"is_read": True, "read_at": utcnow()}, synchronize_session=False)
        flash(f"{changed} notification(s) marked as read." if changed else "Nothing to mark as read.",
              "success" if changed else "info")
    elif action == "delete_read":
        items = query.filter(Notification.is_read.is_(True)).all()
        for item in items:
            archive_service.archive_notification(item, current_user)
        if items:
            audit.log_event("PROCUREMENT_NOTIFICATION_ARCHIVED", category="USER",
                            remarks=f"{len(items)} read notification(s) moved to the Archive")
        flash(f"{len(items)} read notification(s) moved to the Archive." if items
              else "There are no read notifications to delete.", "success" if items else "info")
    else:
        abort(400)
    db.session.commit()
    return redirect(url_for("records.notifications"))


# ------------------------------------------------------------------ archive
# What each role's Archive holds: everyone's own deleted notifications, the Supply and Property Officer's deleted delivery
# records, and the Laboratory Custodian's deleted laboratories and maintenance (each shared by everyone in the position).
PROPERTY_OFFICER = "Supply and Property Officer"
CUSTODIAN_KINDS = {"laboratories": archive_service.LABORATORY, "maintenance": archive_service.MAINTENANCE,
                   "maintenance-records": archive_service.MAINTENANCE_RECORD}
OFFICER_KINDS = {"deliveries": archive_service.DELIVERY, "distributions": archive_service.DISTRIBUTION}
HOMES = {"deliveries": "Delivery and Acquisition", "laboratories": "Laboratory Management", "maintenance": "Asset Maintenance",
         "maintenance-records": "Maintenance History", "distributions": "Supply Distribution", KIND: "Notifications"}
PLURALS = {"deliveries": "Deliveries", "laboratories": "Laboratories", "maintenance": "Maintenance",
           "maintenance-records": "Maintenance Records", "distributions": "Supply Distributions", KIND: "Notifications"}


def _kinds():
    """{route kind: record type} of this user's Archive."""
    own = OFFICER_KINDS if _position() == PROPERTY_OFFICER else CUSTODIAN_KINDS if deleted_records.ready() else {}
    if "distributions" in own and not supply_distribution.ready():
        own = {kind: record_type for kind, record_type in own.items() if kind != "distributions"}
    return {**own, KIND: archive_service.NOTIFICATION}


def _archive_filters():
    start, end = listing.date_span(request.args)
    sort = request.args.get("sort", "newest")
    kinds = _kinds()
    key = request.args.get("type", "")
    key = key if key in kinds and len(kinds) > 1 else ""
    return {
        "type": kinds[key] if key else (archive_service.NOTIFICATION if len(kinds) == 1 else None),
        "type_key": key,
        "q": request.args.get("q", "").strip()[:100],
        "date_from": start,
        "date_to": end,
        "sort": sort if sort in SORTS else "newest",
        "per_page": listing.page_size(request.args),
    }


def _archive_url():
    return url_for("records.archive")


def _safe_next(default):
    target = request.form.get("next", "")
    return target if target.startswith(_archive_url()) and "//" not in target[:2] else default


def _find(kind, record_id):
    """An archived row of a kind this Archive holds (a notification only the user's own); anything else is a 404."""
    row = None
    if kind == KIND:
        row = Notification.query.filter_by(
            notification_id=record_id, recipient_user_id=current_user.id, channel="IN_SYSTEM").first()
    elif kind == "deliveries" and kind in _kinds():
        row = db.session.get(DeliveryRecord, record_id)
    elif kind == "distributions" and kind in _kinds():
        row = db.session.get(SupplyDistribution, record_id)
    elif kind in CUSTODIAN_KINDS and kind in _kinds():
        row = DeletedRecord.query.filter_by(deleted_id=record_id, kind=CUSTODIAN_KINDS[kind]).first()
    if row is None or not row.is_deleted:
        abort(404)
    return row


def _label(kind, row):
    if kind == "deliveries":
        return f"Delivery {delivery_rules.archive_label(row)}"
    if kind == "distributions":
        return supply_distribution.label(row)
    if kind in CUSTODIAN_KINDS:
        return deleted_records.label(row)
    return f"Notification \"{row.title}\""


@records_bp.route("/archive")
@records_user_required
def archive():
    filters = _archive_filters()
    kinds = _kinds()
    query = archive_service.unified_query(current_user, filters, kinds.values())
    pagination = query.paginate(page=request.args.get("page", 1, type=int), per_page=filters["per_page"],
                                error_out=False)
    if not pagination.items and pagination.total:
        pagination = query.paginate(page=pagination.pages, per_page=filters["per_page"], error_out=False)
    filtered = bool(filters["type_key"] or filters["q"] or filters["date_from"] or filters["date_to"])
    several = len(kinds) > 1
    context = dict(
        nav="archive",
        pagination=pagination,
        filters=filters,
        has_filters=filtered,
        sorts=SORTS,
        type_labels=archive_service.TYPE_LABELS,
        notice_labels=notification_view.TYPE_LABELS,
        next_url=request.full_path.rstrip("?"),
        back_to=request.full_path if request.query_string else None,
        bulk_url=url_for("records.bulk_archive", **{
            key: value for key, value in (
                ("type", filters["type_key"]), ("q", filters["q"]),
                ("from", filters["date_from"] and filters["date_from"].isoformat()),
                ("to", filters["date_to"] and filters["date_to"].isoformat())) if value}),
        bulk_filtered=filtered,
        as_of=datetime.now(timezone.utc).isoformat(),
        stamp=proposal_rules.format_short,
        route_kinds={record_type: kind for kind, record_type in kinds.items()},
        homes={kind: HOMES[kind] for kind in kinds},
        options={"type": archive_service.type_options(current_user, filters, kinds, {kind: PLURALS[kind] for kind in kinds})} if several else {},
        empty_text="Deleted notifications appear here." if not several else "Deleted delivery records, supply distributions and notifications appear here."
        if _position() == PROPERTY_OFFICER else "Deleted laboratories, maintenance, maintenance records and notifications appear here.",
    )
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = make_response(render_template(
        "procurement_officer/_archive_results.html" if partial else "procurement_officer/archive.html", **context))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "X-Requested-With"
    return response


@records_bp.route("/archive/<kind>/<int:record_id>")
@records_user_required
def archived_record(kind, record_id):
    """An archived record, read-only; it can be restored or permanently deleted from here."""
    row = _find(kind, record_id)
    back, home = request.args.get("next", ""), _archive_url()
    archived = {
        "kind": kind, "id": record_id, "label": archive_service.TYPE_LABELS[_kinds()[kind]],
        "home": HOMES[kind], "title": row.delivery_code if kind == "deliveries" else supply_distribution.title(row) if kind == "distributions" else row.title,
        "back_url": back if back.startswith(home + "?") else home,
        "deleted": proposal_rules.format_stamp(row.deleted_at), "deleted_by": row.deleted_by_name,
    }
    if kind == "deliveries":
        return render_delivery_details(
            row, "property_officer/delivery_details.html", nav="archive", can_edit=False, archived=archived,
            back_url=archived["back_url"], back_label="Archive",
            proof_endpoint="records.archived_delivery_proof", po_file_endpoint="records.archived_delivery_po_file",
            record_endpoint="records.archived_delivery_record", document_endpoint="records.archived_delivery_document")
    if kind == "distributions":
        response = make_response(render_template(
            "property_officer/distribution.html", nav="archive", record=row, rules=supply_distribution, archived=archived,
            back_url=archived["back_url"]))
        response.headers["Cache-Control"] = "no-store"
        return response
    if kind in CUSTODIAN_KINDS:
        response = make_response(render_template("lab_custodian/archived_record.html", nav="archive", row_created=row.created_at, row_deleted=row.deleted_at, data=row.data, archived=archived,
                                                 back_url=archived["back_url"], rules=asset_maintenance, iso_date=listing.iso_date))
        response.headers["Cache-Control"] = "no-store"
        return response
    return render_template(
        "procurement_officer/notification_details.html", nav="archive", item=row, archived=archived,
        details=notification_view.details(row, "records"), status=notification_urgency.status(row),
        back_url=archived["back_url"])


def _property_officer_only():
    if _position() != PROPERTY_OFFICER:
        abort(404)


@records_bp.route("/archive/deliveries/<int:record_id>/record")
@records_user_required
def archived_delivery_record(record_id):
    _property_officer_only()
    return send_delivery_record(record_id, archived=True)


@records_bp.route("/archive/deliveries/<int:record_id>/proof/<int:transaction_id>")
@records_user_required
def archived_delivery_proof(record_id, transaction_id):
    _property_officer_only()
    return send_proof(record_id, transaction_id, archived=True)


@records_bp.route("/archive/deliveries/<int:record_id>/purchase-order/<int:file_id>")
@records_user_required
def archived_delivery_po_file(record_id, file_id):
    _property_officer_only()
    return send_po_file(record_id, file_id, archived=True)


@records_bp.route("/archive/deliveries/<int:record_id>/documents/<int:document_id>")
@records_user_required
def archived_delivery_document(record_id, document_id):
    _property_officer_only()
    return send_document(record_id, document_id, archived=True)


def _restore(kind, row):
    """Restore one archived record and log it. The caller commits."""
    if kind == "deliveries":
        delivery_rules.restore_record(row)
        audit.log_event("PROCUREMENT_DELIVERY_RESTORED", category="USER", remarks=_label(kind, row))
    elif kind == "distributions":
        supply_distribution.restore(row, current_user)  # logged there
    elif kind in CUSTODIAN_KINDS:
        note = deleted_records.restore(row, current_user)  # logged there
        if note:
            g.setdefault("restore_notes", []).append(note)
    else:
        archive_service.restore_notification(row)
        audit.log_event("PROCUREMENT_NOTIFICATION_RESTORED", category="USER", remarks=_label(kind, row))
    return []


def _purge(kind, row):
    """Permanently delete one archived record and log it. Returns the files to remove once the caller commits."""
    label = _label(kind, row)
    if kind == "deliveries":
        documents = delivery_flow.document_files(row)
        proofs, po_files = delivery_rules.purge_record(row)
        audit.log_event("PROCUREMENT_DELIVERY_PURGED", category="USER", remarks=label)
        return ([_proof_directory() / name for name in proofs] + [_po_directory() / name for name in po_files]
                + [delivery_flow.documents_directory() / name for name in documents])
    if kind == "distributions":
        return supply_distribution.purge(row)  # logged there
    if kind in CUSTODIAN_KINDS:
        return deleted_records.purge(row)  # logged there
    archive_service.purge_notification(row)
    audit.log_event("PROCUREMENT_NOTIFICATION_PURGED", category="USER", remarks=label)
    return []


def _refresh_reminders(kinds):
    """The maintenance and shelf life notifications follow what came back."""
    if "laboratories" in kinds:
        shelf_life_reminders.refresh(current_user)
    if kinds & {"maintenance", "maintenance-records"}:
        maintenance_reminders.refresh(current_user)


def _one(kind, record_id, change, done_text, failed_text):
    row = _find(kind, record_id)
    back = redirect(_safe_next(_archive_url()))
    label = _label(kind, row)
    try:
        paths = change(kind, row)
        db.session.commit()
    except archive_service.ArchiveError as error:
        db.session.rollback()
        flash(str(error), "error")
        return back
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to change archived %s %s.", kind, record_id)
        flash(failed_text, "error")
        return back
    archive_service.remove_files(paths)
    _refresh_reminders({kind})
    flash(" ".join([f"{label} was {done_text}.", *g.get("restore_notes", [])]), "success")
    return back


@records_bp.route("/archive/<kind>/<int:record_id>/restore", methods=["POST"])
@records_user_required
def restore_archived(kind, record_id):
    return _one(kind, record_id, _restore, "restored", "Unable to restore the record. Nothing was changed.")


@records_bp.route("/archive/<kind>/<int:record_id>/purge", methods=["POST"])
@records_user_required
def purge_archived(kind, record_id):
    return _one(kind, record_id, _purge, "permanently deleted",
                "Unable to permanently delete the record. Nothing was changed.")


@records_bp.route("/archive/bulk", methods=["POST"])
@records_user_required
def bulk_archive():
    """Restore or permanently delete several archived records. One that cannot be changed does not stop the rest."""
    back = redirect(_safe_next(_archive_url()))
    action, _, scope = request.form.get("action", "").partition(":")
    if action not in ("restore", "purge"):
        abort(400)
    kinds = _kinds()
    if scope == "all":
        filters = _archive_filters()
        try:
            filters["deleted_until"] = datetime.fromisoformat(request.form.get("as_of", ""))
        except ValueError:
            abort(400)
        if filters["deleted_until"].tzinfo is None:
            abort(400)
        by_type = {record_type: kind for kind, record_type in kinds.items()}
        records = [(by_type[r.record_type], r.record_id)
                   for r in archive_service.unified_query(current_user, filters, kinds.values())]
    else:
        records = []
        for value in dict.fromkeys(request.form.getlist("item")):
            kind, _, record_id = value.partition(":")
            if kind not in kinds or not record_id.isdecimal():
                abort(400)
            records.append((kind, int(record_id)))
    if not records:
        flash("Select at least one record.", "error")
        return back

    done, gone, problems, paths = 0, 0, [], []
    try:
        for kind, record_id in records:
            try:
                row = _find(kind, record_id)
            except HTTPException:
                gone += 1  # already handled in another tab
                continue
            label = _label(kind, row)
            try:
                with db.session.begin_nested():
                    paths += (_restore if action == "restore" else _purge)(kind, row)
                done += 1
            except archive_service.ArchiveError as error:
                problems.append(f"{label}: {error}")
            except SQLAlchemyError:
                current_app.logger.exception("Unable to %s %s %s.", action, kind, record_id)
                problems.append(f"{label}: something else still uses this record.")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to %s the selected archived records.", action)
        flash("Unable to complete the action. Nothing was changed.", "error")
        return back

    archive_service.remove_files(paths)
    verb = "restored" if action == "restore" else "permanently deleted"
    if done:
        _refresh_reminders({kind for kind, _ in records})
        flash(" ".join([f"{done} record{'s were' if done != 1 else ' was'} {verb}.", *g.get("restore_notes", [])]), "success")
    elif gone and not problems:
        flash("Those records are no longer in the Archive.", "info")
    if problems:
        shown = " ".join(problems[:3]) + (f" And {len(problems) - 3} more." if len(problems) > 3 else "")
        flash(f"{len(problems)} record{'s' if len(problems) != 1 else ''} could not be {verb}. {shown}", "error")
    return back
