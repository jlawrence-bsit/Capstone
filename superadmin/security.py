"""Security Monitoring (Super Administrator only).

Built from the existing audit records of category SECURITY: sign-ins, failed and blocked sign-ins,
denied access, password changes and resets. It is separate from the Administrator's Activity Logs,
which no longer show security events."""
from datetime import datetime, timedelta

from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func

from admin.routes import (
    RANGE_PRESETS,
    _action_choices,
    _activity_filters,
    _activity_position_options,
    _activity_query,
    _export_response,
    _range_label,
)
from auth.authentication import keep_this_session, super_admin_required
from database.connection import db
from database.models import AdminActivityLog, User, utcnow
from services import audit, reports, system_controls
from services.date_filters import MANILA
from services.notification_service import as_utc
from services import activity_text

from . import superadmin_bp

SUSPICIOUS_THRESHOLD = 5  # failed sign-ins from one source within 24 hours
# How long an address stays blocked: (minutes, words); 0 is until someone unblocks it.
BLOCK_DURATIONS = ((60, "1 hour"), (1440, "24 hours"), (10080, "7 days"), (0, "Until unblocked"))
AUTO_ATTEMPTS = (5, 8, 10)  # the sign-in page itself refuses an address after 10 tries in 15 minutes
PROBLEM_ACTIONS = ("LOGIN_FAILED", "LOGIN_BLOCKED", "ACCESS_DENIED")

# How each event is tagged in the log: (tone, icon).
EVENT_TONES = {
    "LOGIN_SUCCESS": ("ok", "check"), "LOGOUT": ("muted", "logout"), "LOGIN_FAILED": ("bad", "x"),
    "LOGIN_BLOCKED": ("warn", "lock"), "ACCESS_DENIED": ("bad", "shield"), "SESSIONS_ENDED": ("info", "logout"),
}


def _hourly(since):
    """Sign-ins of the last 24 hours, one bar per hour (Manila time): [{label, ok, problems}] and the peak."""
    now = datetime.now(MANILA).replace(minute=0, second=0, microsecond=0)
    hours = [now - timedelta(hours=n) for n in range(23, -1, -1)]
    buckets = {h: [0, 0] for h in hours}
    rows = db.session.query(AdminActivityLog.action, AdminActivityLog.created_at).filter(
        AdminActivityLog.category == "SECURITY", AdminActivityLog.created_at >= since,
        AdminActivityLog.action.in_(("LOGIN_SUCCESS",) + PROBLEM_ACTIONS))
    for action, created in rows:
        hour = as_utc(created).astimezone(MANILA).replace(minute=0, second=0, microsecond=0)
        if hour in buckets:
            buckets[hour][0 if action == "LOGIN_SUCCESS" else 1] += 1
    bars = [{"hour": h, "label": h.strftime("%I %p").lstrip("0"), "ok": ok, "problems": bad}
            for h, (ok, bad) in buckets.items()]
    return bars, max([b["ok"] + b["problems"] for b in bars] + [1])


@superadmin_bp.route("/security")
@super_admin_required
def security():
    filters = _activity_filters(allow_alerts=True)
    pagination = _activity_query(filters, only="SECURITY").paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False
    )

    since = utcnow() - timedelta(hours=24)
    # Alerts already marked as reviewed no longer count in the status; the figures and the log keep them.
    reviewed = system_controls.moment(system_controls.get("reviewed_at"))
    alerts_from = max(since, reviewed) if reviewed else since
    window = db.session.query(AdminActivityLog.action, func.count()).filter(
        AdminActivityLog.category == "SECURITY", AdminActivityLog.created_at >= since
    ).group_by(AdminActivityLog.action).all()
    by_action = dict(window)

    suspicious = (
        db.session.query(AdminActivityLog.ip_address, func.count().label("attempts"), func.max(AdminActivityLog.created_at))
        .filter(AdminActivityLog.action == "LOGIN_FAILED", AdminActivityLog.created_at >= alerts_from, AdminActivityLog.ip_address.isnot(None))
        .group_by(AdminActivityLog.ip_address)
        .having(func.count() >= SUSPICIOUS_THRESHOLD)
        .order_by(func.count().desc())
        .limit(10)
        .all()
    )

    # The same failures grouped by the email that was typed: one account tried from several addresses.
    targeted = [
        (remarks.removeprefix("Failed sign-in for "), attempts, latest) for remarks, attempts, latest in
        db.session.query(AdminActivityLog.remarks, func.count(), func.max(AdminActivityLog.created_at))
        .filter(AdminActivityLog.action == "LOGIN_FAILED", AdminActivityLog.created_at >= alerts_from,
                AdminActivityLog.remarks.like("Failed sign-in for %"))
        .group_by(AdminActivityLog.remarks)
        .having(func.count() >= SUSPICIOUS_THRESHOLD)
        .order_by(func.count().desc()).limit(10).all()
    ]

    summary = {
        "failed": by_action.get("LOGIN_FAILED", 0),
        "blocked": by_action.get("LOGIN_BLOCKED", 0),
        "denied": by_action.get("ACCESS_DENIED", 0),
        "success": by_action.get("LOGIN_SUCCESS", 0),
    }
    accounts = {user.email.lower(): user for user in User.query.filter(
        func.lower(User.email).in_([email for email, _, _ in targeted]), User.account_role != "SUPER_ADMINISTRATOR")} if targeted else {}
    suspicious = ([("IP address", *row, None) for row in suspicious]
                  + [("Account", *row, accounts.get(row[0])) for row in targeted])
    problems = AdminActivityLog.query.filter(
        AdminActivityLog.category == "SECURITY", AdminActivityLog.action.in_(PROBLEM_ACTIONS),
        AdminActivityLog.created_at >= alerts_from).count()
    if suspicious:
        status = {"level": "bad", "label": "Suspicious activity detected",
                  "text": f"{len(suspicious)} {'source has' if len(suspicious) == 1 else 'sources have'} "
                          f"{SUSPICIOUS_THRESHOLD} or more failed sign-ins in the last 24 hours."}
    elif problems:
        status = {"level": "warn", "label": "Some sign-ins were refused",
                  "text": f"{problems} failed, blocked or denied {'attempt' if problems == 1 else 'attempts'} in the last "
                          f"24 hours, none of them repeated from one source."}
    else:
        status = {"level": "ok", "label": "No security concerns",
                  "text": "Every alert was reviewed." if alerts_from > since else
                          "No failed, blocked or denied sign-ins in the last 24 hours."}
    hourly, peak = _hourly(since)

    return render_template(
        "super_admin/security.html",
        nav="security",
        pagination=pagination,
        filters=filters,
        action_choices=_action_choices(filters, only="SECURITY"),
        action_label=audit.action_label,
        alert_actions=audit.SECURITY_ALERT_ACTIONS,
        summary=summary,
        suspicious=suspicious,
        status=status,
        hourly=hourly,
        peak=peak,
        threshold=SUSPICIOUS_THRESHOLD,
        event_tones=EVENT_TONES,
        position_options=_activity_position_options(True),
        has_filters=any(filters[k] for k in ("q", "position", "action", "alerts", "range")),
        filters_query={k: v for k, v in filters.items() if v and k not in ("per_page", "category")},
        range_presets=RANGE_PRESETS,
        blocked=[(address, entry, system_controls.moment(entry["at"]), system_controls.moment(entry["until"]))
                 for address, entry in system_controls.blocked_addresses()],
        blocked_set={address for address, _ in system_controls.blocked_addresses()},
        can_block=lambda address: address != request.remote_addr and system_controls.clean_address(address)[0] is not None,
        problem_actions=PROBLEM_ACTIONS,
        durations=BLOCK_DURATIONS,
        own_address=request.remote_addr,
    )


@superadmin_bp.route("/security/export")
@super_admin_required
def security_export():
    filters = _activity_filters(allow_alerts=True)
    rows = []

    for entry, actor, target in _activity_query(filters, only="SECURITY").limit(reports.MAX_ROWS).all():
        rows.append([
            activity_text.timestamp(entry.created_at),
            audit.action_label(entry.action),
            actor.full_name if actor else "",
            actor.email if actor else "",
            target.email if target else "",
            entry.ip_address or "",
            activity_text.describe(entry.action, entry.remarks, target),
        ])

    summary = [(label, filters[key]) for key, label in (("q", "Search"), ("position", "Position")) if filters[key]]
    if filters["action"]:
        summary.append(("Event", audit.action_names(filters["action"])))
    if filters["range"]:
        summary.append(("When", _range_label(filters)))
    if filters["alerts"]:
        summary.append(("Show", "Alerts only"))

    return _export_response(
        request.args.get("format", "csv"),
        title="Security Monitoring Report",
        stem="security-events",
        columns=["Timestamp", "Event", "Account", "Account email", "Affected account", "IP address", "Details"],
        rows=rows,
        filters=summary,
    )


# ------------------------------------------------------------------ actions
def _done(message, action=None, remarks=None, level="success", anchor="", page="security"):
    if action:
        audit.record_event(action, category="SECURITY", remarks=remarks)
    flash(message, level)
    return redirect(url_for(f"superadmin.{page}") + anchor)


@superadmin_bp.route("/security/block", methods=["POST"])
@super_admin_required
def block_address():
    address, error = system_controls.clean_address(request.form.get("address"))
    if error:
        return _done(error, level="error", anchor="#blocked")
    if address == system_controls.clean_address(request.remote_addr)[0]:
        return _done("That is the address you are using now, so it was not blocked.", level="error", anchor="#blocked")
    minutes = request.form.get("minutes", type=int)
    words = dict(BLOCK_DURATIONS).get(minutes)
    if words is None:
        return _done("Choose how long to block the address.", level="error", anchor="#blocked")
    reason = " ".join(request.form.get("reason", "").split())[:200]
    system_controls.block(address, minutes or None, reason, current_user.full_name)
    length = "until it is unblocked" if not minutes else f"for {words}"
    return _done(f"{address} is blocked {length}.", "ADDRESS_BLOCKED",
                 f"The address {address} was blocked {length}" + (f": {reason}" if reason else ""), anchor="#blocked")


@superadmin_bp.route("/security/unblock", methods=["POST"])
@super_admin_required
def unblock_address():
    address = request.form.get("address", "")
    if not system_controls.unblock(address):
        return _done("That address is not blocked.", level="warning", anchor="#blocked")
    return _done(f"{address} can use the system again.", "ADDRESS_UNBLOCKED", f"The address {address} was unblocked", anchor="#blocked")


@superadmin_bp.route("/security/auto-block", methods=["POST"])
@super_admin_required
def update_auto_block():
    attempts, minutes = request.form.get("attempts", type=int), request.form.get("minutes", type=int)
    if attempts not in (0,) + AUTO_ATTEMPTS or minutes not in dict(BLOCK_DURATIONS):
        return _done("Choose one of the listed values.", level="error", anchor="#auto-block", page="security_policy")
    system_controls.put("auto_block", {"attempts": attempts, "minutes": minutes})
    if not attempts:
        return _done("Automatic blocking is off.", "AUTO_BLOCK_UPDATED", "Automatic blocking was turned off", anchor="#auto-block", page="security_policy")
    return _done("Automatic blocking was saved.", "AUTO_BLOCK_UPDATED",
                 f"Automatic blocking was set to {attempts} failed sign-ins, {dict(BLOCK_DURATIONS)[minutes].lower()}", anchor="#auto-block", page="security_policy")


@superadmin_bp.route("/security/sign-out-everyone", methods=["POST"])
@super_admin_required
def sign_out_everyone():
    """End every sign-in, including remembered browsers, except this one."""
    system_controls.put("sessions_from", utcnow().timestamp())
    keep_this_session(current_user)
    return _done("Everyone else was signed out and has to sign in again.", "ALL_SIGNED_OUT",
                 "Every account was signed out on every device", page="sessions")


@superadmin_bp.route("/security/reviewed", methods=["POST"])
@super_admin_required
def mark_security_reviewed():
    system_controls.put("reviewed_at", utcnow().isoformat())
    return _done("The alerts were marked as reviewed. New ones will appear here.", "SECURITY_REVIEWED",
                 "The security alerts up to this time were marked as reviewed")
