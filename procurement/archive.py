"""Archive panel (Procurement Officer): archived events, proposals, deliveries and notifications in one list."""

from datetime import datetime, timezone

from flask import abort, current_app, flash, make_response, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException

from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import DeliveryRecord, ProgramEvent, Notification, ProcurementProposal
from services import archive as archive_service
from services import audit, listing, notification_urgency, notification_view
from services import delivery as delivery_rules
from services import proposals as proposal_rules

from . import procurement_bp
from .delivery import (_po_directory, _proof_directory, render_delivery_details, send_delivery_record, send_po_file,
                       send_proof)
from .proposals import _contents as proposal_contents
from .proposals import send_proposal_record
from .schedule import _render_details as render_event
from .schedule import send_event_record

KINDS = {"events": archive_service.EVENT, "proposals": archive_service.PROPOSAL, "deliveries": archive_service.DELIVERY,
         "notifications": archive_service.NOTIFICATION}
# Where a restored record goes back to (the confirmation dialogs say it).
HOMES = {"events": "Program & Activity Schedule", "proposals": "Proposal Management", "deliveries": "Delivery Monitoring",
         "notifications": "Notifications"}
SORTS = {"newest": "Newest first", "oldest": "Oldest first"}


def _filters():
    kind = request.args.get("type", "")
    start, end = listing.date_span(request.args)
    sort = request.args.get("sort", "newest")
    return {
        "type": KINDS.get(kind),
        "type_key": kind if kind in KINDS else "",
        "q": request.args.get("q", "").strip()[:100],
        "date_from": start,
        "date_to": end,
        "sort": sort if sort in SORTS else "newest",
        "per_page": listing.page_size(request.args),
    }


def _safe_next(default):
    target = request.form.get("next", "")
    return target if target.startswith("/procurement-officer/") and "//" not in target[:2] else default


def _archive_url():
    return url_for("procurement.archive")


@procurement_bp.route("/archive")
@procurement_officer_required
def archive():
    filters = _filters()
    as_of = datetime.now(timezone.utc)
    query = archive_service.unified_query(current_user, filters)
    page = request.args.get("page", 1, type=int)
    pagination = query.paginate(page=page, per_page=filters["per_page"], error_out=False)
    if not pagination.items and pagination.total:  # the last page was emptied: show the one before it
        pagination = query.paginate(page=pagination.pages, per_page=filters["per_page"], error_out=False)
    context = dict(
        nav="archive",
        pagination=pagination,
        filters=filters,
        has_filters=bool(filters["type"] or filters["q"] or filters["date_from"] or filters["date_to"]),
        sorts=SORTS,
        type_labels=archive_service.TYPE_LABELS,
        notice_labels=notification_view.TYPE_LABELS,
        next_url=request.full_path.rstrip("?"),
        # Opening a record keeps the filters for the way back.
        back_to=request.full_path if request.query_string else None,
        # "Restore all" and "Delete all" act on what these filters show, across every page.
        bulk_url=url_for("procurement.bulk_archive", **{
            key: value for key, value in (
                ("type", filters["type_key"]), ("q", filters["q"]),
                ("from", filters["date_from"] and filters["date_from"].isoformat()),
                ("to", filters["date_to"] and filters["date_to"].isoformat())) if value}),
        bulk_filtered=bool(filters["type"] or filters["q"] or filters["date_from"] or filters["date_to"]),
        as_of=as_of.isoformat(),
        stamp=proposal_rules.format_short,
        route_kinds={record_type: kind for kind, record_type in KINDS.items()},
        homes=HOMES,
    )
    # The filters reload only the results (fetch); a normal visit or a reload gets the whole page.
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = make_response(render_template(
        "procurement_officer/_archive_results.html" if partial else "procurement_officer/archive.html", **context))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "X-Requested-With"
    return response


# ------------------------------------------------------------------ moving records into the Archive
@procurement_bp.route("/events/<int:event_id>/delete", methods=["POST"])
@procurement_officer_required
def archive_event(event_id):
    event = db.session.get(ProgramEvent, event_id)
    back = redirect(_safe_next(url_for("procurement.program_activity_schedule")))
    if event is None or event.is_deleted:
        abort(404)
    try:
        archive_service.archive_event(event, current_user)
        audit.log_event("PROCUREMENT_EVENT_ARCHIVED", category="USER",
                        remarks=f"Event {event.event_code}: {event.event_title}")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to archive event %s.", event_id)
        flash("Unable to delete the event. Nothing was changed.", "error")
        return back
    flash(f"Event {event.event_code} was moved to the Archive.", "success")
    return back


@procurement_bp.route("/proposals/<int:proposal_id>/delete", methods=["POST"])
@procurement_officer_required
def archive_proposal(proposal_id):
    proposal = db.session.get(ProcurementProposal, proposal_id)
    back = redirect(_safe_next(url_for("procurement.proposal_management")))
    if proposal is None or proposal.event_id is None or proposal.is_deleted:
        abort(404)
    try:
        archive_service.archive_proposal(proposal, current_user)
        audit.log_event("PROCUREMENT_PROPOSAL_ARCHIVED", category="USER", remarks=f"PROP NO. {proposal.proposal_code}")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to archive proposal %s.", proposal_id)
        flash("Unable to delete the proposal. Nothing was changed.", "error")
        return back
    flash(f"Proposal {proposal.proposal_code} was moved to the Archive.", "success")
    return back


# ------------------------------------------------------------------ restore and permanent delete
def _find(kind, record_id):
    """The archived row of this kind. Notifications must be the user's own; anything not archived is a 404."""
    if kind == "events":
        row = db.session.get(ProgramEvent, record_id)
    elif kind == "proposals":
        row = db.session.get(ProcurementProposal, record_id)
        if row is not None and row.event_id is None:
            row = None
    elif kind == "deliveries":
        row = db.session.get(DeliveryRecord, record_id)
    elif kind == "notifications":
        row = Notification.query.filter_by(
            notification_id=record_id, recipient_user_id=current_user.id, channel="IN_SYSTEM"
        ).first()
    else:
        row = None
    if row is None or not row.is_deleted or getattr(row, "purged_at", None):
        abort(404)
    return row


@procurement_bp.route("/archive/<kind>/<int:record_id>")
@procurement_officer_required
def archived_record(kind, record_id):
    """The contents of one archived record, read-only. It can be restored or permanently deleted from here."""
    row = _find(kind, record_id)
    back, home = request.args.get("next", ""), _archive_url()
    titles = {"events": "event_title", "notifications": "title"}
    archived = {
        "kind": kind,
        "id": record_id,
        "label": archive_service.TYPE_LABELS[KINDS[kind]],
        "home": HOMES[kind],
        "title": (getattr(row, titles[kind]) if kind in titles
                  else row.delivery_code if kind == "deliveries" else f"PROP NO. {row.proposal_code}"),
        "back_url": back if back.startswith(home + "?") else home,
        "deleted": proposal_rules.format_stamp(row.deleted_at),
        "deleted_by": row.deleted_by_name,
    }
    if kind == "events":
        return render_event(row, archived=archived)
    if kind == "deliveries":
        return render_delivery_details(
            row, "procurement_officer/delivery_details.html", nav="archive", can_edit=False, archived=archived,
            back_url=archived["back_url"], back_label="Archive",
            proof_endpoint="procurement.archived_delivery_proof", po_file_endpoint="procurement.archived_delivery_po_file",
            record_endpoint="procurement.archived_delivery_record")
    if kind == "proposals":
        event = db.session.get(ProgramEvent, row.event_id)
        if event is None:
            abort(404)
        return render_template("procurement_officer/proposal_details.html",
                               **{**proposal_contents(row, event), "nav": "archive", "archived": archived})
    # Looking at a deleted notification does not mark it read.
    return render_template(
        "procurement_officer/notification_details.html", nav="archive", item=row, archived=archived,
        details=notification_view.details(row, "procurement"), status=notification_urgency.status(row),
        back_url=archived["back_url"])


@procurement_bp.route("/archive/deliveries/<int:record_id>/purchase-order/<int:file_id>")
@procurement_officer_required
def archived_delivery_po_file(record_id, file_id):
    return send_po_file(record_id, file_id, archived=True)


@procurement_bp.route("/archive/events/<int:event_id>/record")
@procurement_officer_required
def archived_event_record(event_id):
    event = db.session.get(ProgramEvent, event_id)
    if event is None or not event.is_deleted or event.purged_at is not None:
        abort(404)
    return send_event_record(event, archived=True)


@procurement_bp.route("/archive/proposals/<int:proposal_id>/record")
@procurement_officer_required
def archived_proposal_record(proposal_id):
    proposal = _find("proposals", proposal_id)
    event = db.session.get(ProgramEvent, proposal.event_id) if proposal.event_id else None
    if event is None:
        abort(404)
    return send_proposal_record(proposal, event, archived=True)


@procurement_bp.route("/archive/deliveries/<int:record_id>/record")
@procurement_officer_required
def archived_delivery_record(record_id):
    return send_delivery_record(record_id, archived=True)


@procurement_bp.route("/archive/deliveries/<int:record_id>/proof/<int:transaction_id>")
@procurement_officer_required
def archived_delivery_proof(record_id, transaction_id):
    return send_proof(record_id, transaction_id, archived=True)


def _label(kind, row):
    if kind == "events":
        return f"Event {row.event_code}: {row.event_title}"
    if kind == "proposals":
        return f"PROP NO. {row.proposal_code}"
    if kind == "deliveries":
        return f"Delivery {delivery_rules.archive_label(row)}"
    return f"Notification \"{row.title}\""


def _restore(kind, row):
    """Restore one archived record and log it. The caller commits."""
    if kind == "events":
        archive_service.restore_event(row)
    elif kind == "proposals":
        archive_service.restore_proposal(row)
    elif kind == "deliveries":
        delivery_rules.restore_record(row)
    else:
        archive_service.restore_notification(row)
    action = {"events": "PROCUREMENT_EVENT_RESTORED", "proposals": "PROCUREMENT_PROPOSAL_RESTORED",
              "deliveries": "PROCUREMENT_DELIVERY_RESTORED", "notifications": "PROCUREMENT_NOTIFICATION_RESTORED"}[kind]
    audit.log_event(action, category="USER", remarks=_label(kind, row))


def _purge(kind, row):
    """Permanently delete one archived record and log it. Returns the files to remove once the caller commits."""
    label, extra, paths = _label(kind, row), "", []
    if kind == "events":
        paths = archive_service.purge_event(row)
        if paths:
            extra = f"; 0 proposal(s) and {len(paths)} document(s) deleted with it"
    elif kind == "proposals":
        archive_service.purge_proposal(row)
    elif kind == "deliveries":
        proofs, po_files = delivery_rules.purge_record(row)
        paths = [_proof_directory() / name for name in proofs] + [_po_directory() / name for name in po_files]
    else:
        archive_service.purge_notification(row)
    action = {"events": "PROCUREMENT_EVENT_PURGED", "proposals": "PROCUREMENT_PROPOSAL_PURGED",
              "deliveries": "PROCUREMENT_DELIVERY_PURGED", "notifications": "PROCUREMENT_NOTIFICATION_PURGED"}[kind]
    audit.log_event(action, category="USER", remarks=label + extra)
    return paths


@procurement_bp.route("/archive/<kind>/<int:record_id>/restore", methods=["POST"])
@procurement_officer_required
def restore_archived(kind, record_id):
    row = _find(kind, record_id)
    back = redirect(_safe_next(_archive_url()))
    try:
        _restore(kind, row)
        db.session.commit()
    except archive_service.ArchiveError as error:
        db.session.rollback()
        flash(str(error), "error")
        return back
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to restore %s %s.", kind, record_id)
        flash("Unable to restore the record. Nothing was changed.", "error")
        return back
    flash(f"{_label(kind, row)} was restored.", "success")
    return back


@procurement_bp.route("/archive/<kind>/<int:record_id>/purge", methods=["POST"])
@procurement_officer_required
def purge_archived(kind, record_id):
    row = _find(kind, record_id)
    back = redirect(_safe_next(_archive_url()))
    label = _label(kind, row)
    try:
        paths = _purge(kind, row) + archive_service.remove_unreferenced()
        db.session.commit()
    except archive_service.ArchiveError as error:
        db.session.rollback()
        flash(str(error), "error")
        return back
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to permanently delete %s %s.", kind, record_id)
        flash("Unable to permanently delete the record. Nothing was changed.", "error")
        return back
    archive_service.remove_files(paths)
    flash(f"{label} was permanently deleted.", "success")
    return back


# ------------------------------------------------------------------ several records at once
def _posted_records(everything):
    """[(kind, record_id)] for the ticked rows, or for every record matching the filters in the address."""
    if everything:
        filters = _filters()
        # Only what was in the Archive when the page was shown, never something deleted since then.
        try:
            filters["deleted_until"] = datetime.fromisoformat(request.form.get("as_of", ""))
        except ValueError:
            abort(400)
        if filters["deleted_until"].tzinfo is None:
            abort(400)
        kinds = {record_type: kind for kind, record_type in KINDS.items()}
        return [(kinds[r.record_type], r.record_id) for r in archive_service.unified_query(current_user, filters)]

    records = []
    for value in dict.fromkeys(request.form.getlist("item")):
        kind, _, record_id = value.partition(":")
        if kind not in KINDS or not record_id.isdecimal():
            abort(400)
        records.append((kind, int(record_id)))
    return records


@procurement_bp.route("/archive/bulk", methods=["POST"])
@procurement_officer_required
def bulk_archive():
    """Restore or permanently delete several archived records. One that cannot be changed does not stop the rest."""
    back = redirect(_safe_next(_archive_url()))
    # The pressed button posts "restore", "purge", "restore:all" or "purge:all".
    action, _, scope = request.form.get("action", "").partition(":")
    if action not in ("restore", "purge"):
        abort(400)
    records = _posted_records(scope == "all")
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
                    files = _restore(kind, row) if action == "restore" else _purge(kind, row)
                paths += files or []
                done += 1
            except archive_service.ArchiveError as error:
                problems.append(f"{label}: {error}")
            except SQLAlchemyError:
                current_app.logger.exception("Unable to %s %s %s.", action, kind, record_id)
                problems.append(f"{label}: something else still uses this record.")
        if action == "purge":
            paths += archive_service.remove_unreferenced()
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to %s the selected archived records.", action)
        flash("Unable to complete the action. Nothing was changed.", "error")
        return back

    archive_service.remove_files(paths)
    verb = "restored" if action == "restore" else "permanently deleted"
    if done:
        flash(f"{done} record{'s were' if done != 1 else ' was'} {verb}.", "success")
    elif gone and not problems:
        flash("Those records are no longer in the Archive.", "info")
    if problems:
        shown = " ".join(problems[:3]) + (f" And {len(problems) - 3} more." if len(problems) > 3 else "")
        flash(f"{len(problems)} record{'s' if len(problems) != 1 else ''} could not be {verb}. {shown}", "error")
    return back
