"""Who can use the system and how: Active Sessions, Security Policy and Module Access (Super Administrator)."""
from collections import Counter

from flask import render_template, request, session
from flask_login import current_user

from auth.authentication import super_admin_required
from database.models import User
from services.shared import module_access, system_controls, user_sessions
from services.shared.filtering import found, picked, picks
from services.shared.notification_service import as_utc

from . import superadmin_bp
from .common import done, moment
from .security_monitoring import AUTO_ATTEMPTS, BLOCK_DURATIONS

LOCK_ATTEMPTS, LOCK_MINUTES = (3, 5, 8), (15, 30, 60, 1440)
IDLE_MINUTES = (15, 30, 60, 120)
PASSWORD_LENGTHS = (8, 10, 12, 14)


# ------------------------------------------------------------------ active sessions
def _still_valid(user, signed_in_at):
    """The same rules as load_user in app.py: a changed password or status has ended the sign-in already."""
    if not user or not user.is_approved or system_controls.session_ended(signed_in_at):
        return False
    record = user.account_status_record
    changes = [user.password_changed_at, record.updated_at if record else None]
    return not signed_in_at or all(as_utc(c).timestamp() <= signed_in_at + 1 for c in changes if c)


def _sessions():
    rows = user_sessions.active()
    users = {u.id: u for u in User.query.filter(User.id.in_({r["user_id"] for r in rows}))} if rows else {}
    return [{"sid": r["sid"], "user": users[r["user_id"]], "device": user_sessions.device(r["agent"]), "address": r["address"],
             "signed_in": moment(r["signed_in_at"] or r["started_at"]), "seen": moment(r["last_seen"]),
             "own": r["sid"] == session.get("sid")}
            for r in rows if _still_valid(users.get(r["user_id"]), r["signed_in_at"])]


@superadmin_bp.route("/sessions")
@super_admin_required
def sessions():
    everyone, q = _sessions(), request.args.get("q", "").strip()[:100]
    position = picked(request.args, "position", longest=100)
    words = q.lower().split()
    matching = [s for s in everyone if all(w in " ".join((
        s["user"].full_name, s["user"].email, s["user"].position or "", s["device"], s["address"] or "")).lower() for w in words)]
    counted = {s["user"].position or "": 0 for s in everyone} | Counter(s["user"].position or "" for s in matching)
    return render_template(
        "super_admin/sessions.html", nav="sessions", q=q, position=position,
        sessions=[s for s in matching if not position or (s["user"].position or "").lower() in picks(position.lower())],
        options={"position": found("All Positions", counted, position)}, total=len(everyone),
        people=len({s["user"].id for s in everyone}), signed_out=moment(system_controls.get("sessions_from")),
        idle=system_controls.get("policy")["idle_minutes"])


@superadmin_bp.route("/sessions/end", methods=["POST"])
@super_admin_required
def end_session():
    sid = request.form.get("sid", "")
    if sid == session.get("sid"):
        return done("sessions", "This is the browser you are using. Use Logout instead.", level="warning")
    user_id = user_sessions.end(sid, current_user.full_name)
    if user_id is None:
        return done("sessions", "That session has already ended.", level="warning")
    return done("sessions", "The session was ended. ", "SESSION_ENDED",
                "One signed-in browser of the account was signed out", category="SECURITY", target_id=user_id)


# ------------------------------------------------------------------ security policy
@superadmin_bp.route("/security-policy")
@super_admin_required
def security_policy():
    return render_template(
        "super_admin/policy.html", nav="policy", policy=system_controls.get("policy"),
        lock_attempts=LOCK_ATTEMPTS, lock_minutes=LOCK_MINUTES, idle_minutes=IDLE_MINUTES, password_lengths=PASSWORD_LENGTHS,
        locked=system_controls.locked_accounts(), auto_block=system_controls.get("auto_block"),
        auto_attempts=AUTO_ATTEMPTS, durations=BLOCK_DURATIONS)


def _choice(name, allowed):
    value = request.form.get(name, type=int)
    return value if value in allowed else None


@superadmin_bp.route("/security-policy/<any(lockout, idle, password):part>", methods=["POST"])
@super_admin_required
def update_policy(part):
    if part == "lockout":
        values = {"lock_attempts": _choice("lock_attempts", (0,) + LOCK_ATTEMPTS), "lock_minutes": _choice("lock_minutes", LOCK_MINUTES)}
        said = (f"Accounts are locked for {values['lock_minutes']} minutes after {values['lock_attempts']} failed sign-ins"
                if values["lock_attempts"] else "Account lockout was turned off")
    elif part == "idle":
        values = {"idle_minutes": _choice("idle_minutes", (0,) + IDLE_MINUTES)}
        said = f"Users are signed out after {values['idle_minutes']} minutes without activity" if values["idle_minutes"] else "Idle sign-out was turned off"
    else:
        values = {"password_length": _choice("password_length", PASSWORD_LENGTHS), "password_symbol": request.form.get("password_symbol") == "1"}
        said = f"New passwords need at least {values['password_length']} characters" + (" and a symbol" if values["password_symbol"] else "")
    if None in values.values():
        return done("security_policy", "Choose one of the listed values.", level="error")
    system_controls.change("policy", **values)
    return done("security_policy", f"{said}.", "SECURITY_POLICY_UPDATED", said, anchor=f"#{part}", category="SECURITY")


@superadmin_bp.route("/security-policy/unlock", methods=["POST"])
@super_admin_required
def unlock_account():
    email = request.form.get("email", "")
    if not system_controls.is_locked(email):
        return done("security_policy", "That account is not locked.", level="warning", anchor="#lockout")
    system_controls.lock(email, 0)
    return done("security_policy", f"{email} can sign in again.", "ACCOUNT_UNLOCKED", f"The account {email} was unlocked",
                anchor="#lockout", category="SECURITY")


# ------------------------------------------------------------------ module access
@superadmin_bp.route("/modules")
@super_admin_required
def modules():
    saved = system_controls.get("modules")
    items = []
    for key, (name, users, icon) in module_access.MODULES.items():
        state, message = module_access.state(key)
        entry = saved.get(key, {})
        items.append({"key": key, "name": name, "users": users, "icon": icon, "state": state, "message": message,
                      "by": entry.get("by"), "at": system_controls.moment(entry.get("at"))})
    return render_template("super_admin/modules.html", nav="modules", items=items, states=module_access.STATES)


@superadmin_bp.route("/modules/<module>", methods=["POST"])
@super_admin_required
def update_module(module):
    state = request.form.get("state")
    if module not in module_access.MODULES or state not in module_access.STATES or (
            module == "registration" and state == module_access.VIEW):
        return done("modules", "Choose one of the listed values.", level="error")
    message = " ".join(request.form.get("message", "").split())[:200]
    module_access.put(module, state, message, current_user.full_name)
    name, word = module_access.MODULES[module][0], module_access.STATES[state].lower()
    return done("modules", f"{name} is now {word}.", "MODULE_ACCESS_UPDATED", f"{name} was set to {word}" + (
        f": {message}" if message and state != module_access.OPEN else ""), anchor=f"#{module}")
