"""Backup & Recovery: backups, checks, restore and backup reports."""
from types import SimpleNamespace

from flask import abort, current_app, flash, redirect, render_template, request, send_file, session, url_for
from flask_login import current_user, logout_user
from sqlalchemy import func

from auth.authentication import clear_remember_cookie, super_admin_required
from database.connection import db
from database.models import AdminActivityLog, User
from extensions import limiter
from services import audit, backup_service, reports, system_health
from services.backup_service import BackupError
from services.notification_service import as_utc, safe_notify_admins
from services.positions import ensure_default_positions

from admin.routes import (
    _day_bounds,
    _effective_dates,
    _export_response,
    _log,
    _range_filters,
    _range_label,
)

from . import superadmin_bp

RESTORE_PHRASE = "RESTORE"
BACKUPS_PER_PAGE = 10
# Backup History: an icon and a colour for each kind of entry
HISTORY_TONES = {
    "BACKUP_CREATED": ("ok", "database"), "BACKUP_VERIFIED": ("ok", "check"),
    "BACKUP_DOWNLOADED": ("info", "download"), "BACKUP_RESTORED": ("warn", "restore"),
    "BACKUP_DELETED": ("muted", "trash"), "BACKUP_FAILED": ("bad", "alert"),
}
SYSTEM_ACTIONS = ("BACKUP_CREATED", "BACKUP_DOWNLOADED", "BACKUP_VERIFIED", "BACKUP_DELETED", "BACKUP_RESTORED", "BACKUP_FAILED")


def _backup_filters():
    kind = request.args.get("kind", "").strip()
    date_range, date_from, date_to = _range_filters(request.args)
    return {
        "kind": kind if kind in ("manual", "pre-restore") else "",
        "range": date_range,
        "date_from": date_from,
        "date_to": date_to,
    }


def _filtered_backups(filters):
    start, end = _day_bounds(*_effective_dates(filters))
    items = []
    for item in backup_service.list_backups():
        stamp = as_utc(item["created_at"] or item["modified_at"])
        if filters["kind"] and item["kind"] != filters["kind"]:
            continue
        if start and stamp < start or end and stamp >= end:
            continue
        items.append(item)
    return items


def _page_of(items, page):
    """One page of a list, with the fields the pager macro reads."""
    pages = max(1, -(-len(items) // BACKUPS_PER_PAGE))
    page = min(max(1, page), pages)
    return SimpleNamespace(
        items=items[(page - 1) * BACKUPS_PER_PAGE: page * BACKUPS_PER_PAGE], total=len(items), page=page, pages=pages,
        has_prev=page > 1, prev_num=page - 1, has_next=page < pages, next_num=page + 1,
    )


@superadmin_bp.route("/maintenance")
@super_admin_required
def maintenance():
    history = (
        AdminActivityLog.query
        .filter(AdminActivityLog.action.in_(SYSTEM_ACTIONS))
        .order_by(AdminActivityLog.created_at.desc())
        .limit(5)
        .all()
    )
    filters = _backup_filters()
    backups = backup_service.list_backups()

    return render_template(
        "super_admin/maintenance.html",
        nav="maintenance",
        info=backup_service.system_information(),
        status=system_health.backup_check(backups),
        manual_total=sum(1 for b in backups if b["kind"] != "pre-restore"),
        safety_total=sum(1 for b in backups if b["kind"] == "pre-restore"),
        pagination=_page_of(_filtered_backups(filters), request.args.get("page", 1, type=int)),
        filters=filters,
        has_filters=bool(filters["kind"] or filters["range"]),
        filters_query={k: v for k, v in filters.items() if v},
        history=history,
        action_label=audit.action_label,
        restore_phrase=RESTORE_PHRASE,
        warn_days=current_app.config["BACKUP_RETENTION_WARNING_DAYS"],
        history_tones=HISTORY_TONES,
        system_actions=SYSTEM_ACTIONS,
    )


@superadmin_bp.route("/maintenance/backups", methods=["POST"])
@super_admin_required
@limiter.limit("20 per hour")
def create_backup():
    try:
        item = backup_service.create_backup(kind="manual", created_by=current_user.email)
    except Exception as exc:  # noqa: BLE001 - reported to the administrator and the audit trail
        db.session.rollback()
        current_app.logger.exception("Backup failed")
        _log("BACKUP_FAILED", None, f"Backup creation failed: {exc.__class__.__name__}", category="SYSTEM")
        db.session.commit()
        flash(f"The backup could not be created: {exc}" if isinstance(exc, BackupError) else "The backup could not be created. See the application log for details.", "error")
        return redirect(url_for("superadmin.maintenance"))

    _log("BACKUP_CREATED", None, f"{item['filename']} ({item['rows']} rows, {item['files']} files)", category="SYSTEM")
    db.session.commit()
    flash(f"Backup created: {item['filename']}", "success")
    return redirect(url_for("superadmin.maintenance"))


@superadmin_bp.route("/maintenance/backups/<filename>/download")
@super_admin_required
def download_backup(filename):
    try:
        path = backup_service.backup_path(filename)
    except BackupError:
        abort(404)

    _log("BACKUP_DOWNLOADED", None, filename, category="SYSTEM")
    db.session.commit()
    response = send_file(path, as_attachment=True, download_name=filename, mimetype="application/zip")
    response.headers["Cache-Control"] = "no-store"
    return response


@superadmin_bp.route("/maintenance/backups/<filename>/verify", methods=["POST"])
@super_admin_required
@limiter.limit("30 per hour")
def verify_backup(filename):
    """Read the whole backup and compare every checksum, without changing anything."""
    try:
        backup_service.verify_backup(backup_service.backup_path(filename))
    except BackupError as exc:
        _log("BACKUP_FAILED", None, f"Backup check failed ({filename}): {exc}", category="SYSTEM")
        flash(str(exc), "error")
    else:
        _log("BACKUP_VERIFIED", None, filename, category="SYSTEM")
        flash("The backup is complete and can be restored.", "success")
    db.session.commit()
    return redirect(url_for("superadmin.maintenance"))


@superadmin_bp.route("/maintenance/backups/<filename>/delete", methods=["POST"])
@super_admin_required
def delete_backup(filename):
    try:
        backup_service.delete_backup(filename)
    except BackupError as exc:
        flash(str(exc), "error")
        return redirect(url_for("superadmin.maintenance"))

    _log("BACKUP_DELETED", None, filename, category="SYSTEM")
    db.session.commit()
    flash("Backup deleted.", "success")
    return redirect(url_for("superadmin.maintenance"))


@superadmin_bp.route("/maintenance/backups/<filename>/restore", methods=["POST"])
@super_admin_required
@limiter.limit("10 per hour")
def restore_backup(filename):
    phrase = request.form.get("confirmation", "").strip()
    password = request.form.get("password", "")

    if phrase != RESTORE_PHRASE:
        flash(f"Type {RESTORE_PHRASE} exactly to confirm the recovery.", "error")
        return redirect(url_for("superadmin.maintenance"))

    if not current_user.check_password(password):
        audit.record_event("BACKUP_FAILED", category="SECURITY", remarks=f"Recovery refused: wrong password ({filename})")
        flash("Your password is incorrect. The database was not changed.", "error")
        return redirect(url_for("superadmin.maintenance"))

    admin_email = current_user.email
    try:
        result = backup_service.restore_backup(filename, restored_by=admin_email)
    except BackupError as exc:
        db.session.rollback()
        audit.record_event("BACKUP_FAILED", category="SYSTEM", remarks=f"Recovery refused ({filename}): {exc}")
        flash(f"Recovery was not performed: {exc}", "error")
        return redirect(url_for("superadmin.maintenance"))
    except Exception as exc:  # noqa: BLE001 - the transaction was rolled back; data is unchanged
        db.session.rollback()
        current_app.logger.exception("Restore failed")
        audit.record_event("BACKUP_FAILED", category="SYSTEM", remarks=f"Recovery failed ({filename}): {exc.__class__.__name__}")
        flash("Recovery failed and the database was left unchanged. See the application log for details.", "error")
        return redirect(url_for("superadmin.maintenance"))

    # The restored database replaces every account, so end this session and record the event in the restored data.
    logout_user()
    session.clear()
    clear_remember_cookie()
    ensure_default_positions()

    restorer = User.query.filter(func.lower(User.email) == admin_email.lower()).first()
    audit.record_event(
        "BACKUP_RESTORED",
        category="SYSTEM",
        actor_id=restorer.id if restorer else None,
        remarks=f"Restored {filename}: {result['rows']} rows, {result['files']} files. Safety copy: {result['safety_backup']}",
    )
    safe_notify_admins(
        "BACKUP_RESTORED", "Database restored",
        f"The database was restored from {filename}. A safety backup was saved as {result['safety_backup']}.",
        reference_type="backup",
    )

    flash("Recovery complete. Please sign in again.", "success")
    return redirect(url_for("auth.login"))


@superadmin_bp.route("/maintenance/export")
@super_admin_required
def maintenance_export():
    filters = _backup_filters()
    items = _filtered_backups(filters)[: reports.MAX_ROWS]
    rows = [[
        item["filename"], "Safety copy before recovery" if item["kind"] == "pre-restore" else "Manual backup",
        item["created_at"] or item["modified_at"], item["created_by"] or "", round(item["size"] / 1024, 1),
        item["tables"] if item["tables"] is not None else "", item["rows"] if item["rows"] is not None else "",
        item["files"] if item["files"] is not None else "", "Yes" if item["readable"] else "No",
    ] for item in items]

    summary = [("Type", filters["kind"])] if filters["kind"] else []
    if filters["range"]:
        summary.append(("Created", _range_label(filters)))
    return _export_response(
        request.args.get("format", "csv"),
        title="Backup and Maintenance Report",
        stem="backup-report",
        columns=["File", "Type", "Created at", "Created by", "Size (KB)", "Tables", "Rows", "Files", "Readable"],
        rows=rows,
        filters=summary,
    )
