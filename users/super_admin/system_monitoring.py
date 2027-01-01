"""Watching and handling the system: Incidents, Performance and Database (Super Administrator)."""
import re
from collections import Counter

from flask import abort, current_app, render_template, request
from flask_login import current_user

from auth.authentication import super_admin_required
from database.connection import db
from extensions import limiter
from services.super_admin import database_care, incidents, performance
from services.shared import system_controls
from services.super_admin.backup_service import system_information
from services.shared.filtering import listed, picked, picks

from . import superadmin_bp
from .common import done, moment
from .security_monitoring import BLOCK_DURATIONS

ERROR_LIMITS, SLOW_LIMITS = (5, 10, 25), (2, 5, 10)


@superadmin_bp.context_processor
def _open_incidents():
    return {"open_incidents": incidents.counts()["active"]}


# ------------------------------------------------------------------ incidents
def _incident(row):
    return {**dict(row), "created": moment(row["created_at"]), "updated": moment(row["updated_at"]), "resolved": moment(row["resolved_at"])}


@superadmin_bp.route("/incidents")
@super_admin_required
def incident_list():
    status = picked(request.args, "status", ("active", *incidents.STATUSES))
    severity = picked(request.args, "severity", incidents.SEVERITIES)
    q = request.args.get("q", "").strip()[:100]
    matching = [_incident(r) for r in incidents.find(q=q)]
    chosen_severities = picks(severity) or tuple(incidents.SEVERITIES)

    def fits(item, chosen):
        return not chosen or item["status"] in picks(chosen) or "active" in picks(chosen) and item["status"] != "resolved"
    found = [i for i in matching if fits(i, status) and i["severity"] in chosen_severities]
    choices = {"active": "Not Resolved", **incidents.STATUSES}
    options = {
        "status": listed("All Statuses", choices, {
            key: sum(fits(i, key) for i in matching if i["severity"] in chosen_severities) for key in choices}),
        "severity": listed("All Severities", incidents.SEVERITIES, Counter(i["severity"] for i in matching if fits(i, status)))}
    return render_template("super_admin/incidents.html", nav="incidents", items=found[:200], total=len(found), counts=incidents.counts(), options=options,
                           status=status, severity=severity, q=q, statuses=incidents.STATUSES, severities=incidents.SEVERITIES)


@superadmin_bp.route("/incidents", methods=["POST"])
@super_admin_required
def create_incident():
    title = " ".join(request.form.get("title", "").split())
    severity = request.form.get("severity")
    if len(title) < 5 or severity not in incidents.SEVERITIES:
        return done("incident_list", "Enter a title of at least 5 characters and choose a severity.", level="error")
    number = incidents.create(title, request.form.get("details", "").strip()[:2000], severity, current_user.full_name)
    return done("incident_details", "The incident was created.", "INCIDENT_CREATED", f"Incident {number} was created: {title[:160]}",
                incident_id=number)


@superadmin_bp.route("/incidents/<int:incident_id>")
@super_admin_required
def incident_details(incident_id):
    row, notes = incidents.get(incident_id)
    if row is None:
        abort(404)
    address = system_controls.clean_address(row["subject"])[0] if row["subject"] else None
    return render_template(
        "super_admin/incident.html", nav="incidents", item=_incident(row), notes=[{**dict(n), "when": moment(n["at"])} for n in notes],
        statuses=incidents.STATUSES, severities=incidents.SEVERITIES, durations=BLOCK_DURATIONS,
        address=row["subject"], can_block=bool(address and address != request.remote_addr and not system_controls.is_blocked(address)),
        is_blocked=bool(address and system_controls.is_blocked(address)))


@superadmin_bp.route("/incidents/<int:incident_id>", methods=["POST"])
@super_admin_required
def update_incident(incident_id):
    row, _ = incidents.get(incident_id)
    status, severity = request.form.get("status"), request.form.get("severity")
    note = request.form.get("note", "").strip()[:2000]
    if row is None:
        abort(404)
    if status not in incidents.STATUSES or severity not in incidents.SEVERITIES:
        return done("incident_details", "Choose one of the listed values.", level="error", incident_id=incident_id)
    if status == "resolved" and row["status"] != "resolved" and len(note) < 5:
        return done("incident_details", "A resolution note of at least 5 characters is required.", level="error", incident_id=incident_id)
    if not incidents.update(incident_id, status, severity, note, current_user.full_name):
        return done("incident_details", "Nothing was changed.", level="warning", incident_id=incident_id)
    return done("incident_details", "The incident was updated.", "INCIDENT_UPDATED",
                f"Incident {incident_id} was updated ({incidents.STATUSES[status].lower()}): {row['title']}", incident_id=incident_id)


# ------------------------------------------------------------------ performance
@superadmin_bp.route("/performance")
@super_admin_required
def performance_page():
    summary, bars = performance.summary()
    return render_template(
        "super_admin/performance.html", nav="performance", summary=summary,
        bars=[{"when": moment(h), "requests": n, "errors": e, "average": a} for h, n, e, a in bars],
        peak=max([b[1] for b in bars] + [1]), pages=performance.pages(), server=performance.server(),
        limits=system_controls.get("performance"), error_limits=ERROR_LIMITS, slow_limits=SLOW_LIMITS)


@superadmin_bp.route("/performance", methods=["POST"])
@super_admin_required
def update_performance():
    if request.form.get("action") == "reset":
        performance.reset()
        return done("performance_page", "The figures were cleared.", "PERFORMANCE_UPDATED", "The performance figures were cleared")
    errors, slow = request.form.get("error_percent", type=int), request.form.get("slow_seconds", type=int)
    if errors not in (0,) + ERROR_LIMITS or slow not in (0,) + SLOW_LIMITS:
        return done("performance_page", "Choose one of the listed values.", level="error")
    system_controls.put("performance", {"error_percent": errors, "slow_seconds": slow})
    return done("performance_page", "The limits were saved.", "PERFORMANCE_UPDATED",
                f"Performance limits were set to {f'{errors}% failed pages' if errors else 'no error limit'} and "
                f"{f'{slow} seconds' if slow else 'no time limit'}", anchor="#limits")


# ------------------------------------------------------------------ database
def _safe(work):
    try:
        return work()
    except Exception:  # noqa: BLE001 - the page still opens
        db.session.rollback()
        current_app.logger.exception("A database figure could not be read")
        return None


@superadmin_bp.route("/database")
@super_admin_required
def database_page():
    return render_template("super_admin/database.html", nav="database", info=system_information()["database"],
                           tables=_safe(database_care.tables), connections=_safe(database_care.connections))


@superadmin_bp.route("/database", methods=["POST"])
@super_admin_required
@limiter.limit("60 per hour")
def care_for_database():
    action, table = request.form.get("action"), request.form.get("table")
    try:
        if action == "check":
            problems = database_care.check()
            if problems:
                more = f" {len(problems) - 3} more." if len(problems) > 3 else ""
                return done("database_page", f"The database needs an update: {' '.join(problems[:3])}{more}", "DATABASE_CHECKED",
                            f"The database check found {len(problems)} problem(s): {' '.join(problems)}"[:900], "error")
            return done("database_page", "The database is complete: every table and column was found and can be read.", "DATABASE_CHECKED",
                        "The database was checked and no problem was found")
        if action == "optimize":
            count = database_care.optimize(table or None)
            if not count:
                return done("database_page", "That table does not exist.", level="error")
            what = f"The table {table}" if table else "The database"
            return done("database_page", f"{what} was optimized. No record was changed.", "DATABASE_OPTIMIZED",
                        f"The table {table} was optimized" if table else f"{count} tables were optimized", anchor="#tables" if table else "")
        if action == "end" and re.fullmatch(r"\d{1,9}", request.form.get("pid", "")):
            if database_care.end_connection(int(request.form["pid"])):
                return done("database_page", "The connection was ended.", "CONNECTION_ENDED",
                            f"Database connection {request.form['pid']} was ended", anchor="#connections")
            return done("database_page", "That connection has already closed.", level="warning", anchor="#connections")
    except Exception as exc:  # noqa: BLE001 - reported on the page
        db.session.rollback()
        current_app.logger.exception("Database action %s failed", action)
        return done("database_page", f"This could not be done ({exc.__class__.__name__}). No record was changed.", level="error")
    abort(400)
