"""The server side of the mobile app (mobile_app/): signing in, and the user's own notifications, as JSON.

The app shows what the Notifications page shows, from the same rules (services/shared/notification_*.py). It has no cookies:
signing in gives it a signed token that it sends back with every request. The token stops working after TOKEN_DAYS, when the app signs out,
when its session is ended in Active Sessions, and when the account's status or password changes, as a browser's sign-in does.
Registration stays on the website.
"""
import secrets
import time
from functools import wraps

from flask import Blueprint, current_app, g, jsonify, request, url_for
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy.exc import SQLAlchemyError

from auth.authentication import _changed_after, normalize_email
from auth.routes import _find_user_by_email, _status_message
from config import DEFAULT_SYSTEM_NAME
from database.connection import db
from database.models import Notification, User, utcnow
from extensions import limiter
from services.lab_custodian import condition_reminders, maintenance_reminders, serviceable_life_reminders
from services.shared import (activity_text, appearance_images, audit, notification_popups, notification_urgency, notification_view, positions, system_controls,
                             user_sessions)
from services.shared.security import record_failed_login
from services.shared.system_settings import system_settings
from services.super_admin.monitor_store import connect

mobile_bp = Blueprint("mobile", __name__, url_prefix="/api/app")

TOKEN_DAYS = 30  # as "remember me"; an ended session is remembered a day longer than this (user_sessions.KEEP)
NOTIFIED = ("Procurement Officer", "Supply and Property Officer", "Laboratory Custodian")
PER_PAGE = 25


def _fail(message, status, **more):
    return jsonify(error=message, **more), status


@mobile_bp.after_request
def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@mobile_bp.errorhandler(429)
def _too_many(_error):
    return _fail("Too many sign-in attempts. Please try again later.", 429)


# ------------------------------------------------------------------ the sign-in of the app
def _serializer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="ccsfp-mobile-app")


def _session_ok(sid, user_id, signed_in_at):
    """Record this request in Active Sessions. False when the session was ended there."""
    now = time.time()
    with connect() as conn:
        row = conn.execute("SELECT ended_at, last_seen FROM sessions WHERE sid = ?", (sid,)).fetchone()
        if row is None:  # just signed in, or the list of sessions was started again
            conn.execute("INSERT INTO sessions (sid, user_id, signed_in_at, started_at, last_seen, address, agent) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (sid, user_id, signed_in_at, now, now, request.remote_addr, user_sessions.MOBILE_APP))
        elif row["ended_at"]:
            return False
        elif now - row["last_seen"] > user_sessions.SEEN_EVERY:
            conn.execute("UPDATE sessions SET last_seen = ?, address = ? WHERE sid = ?", (now, request.remote_addr, sid))
    return True


def _has_notifications(user):
    return user.is_admin or user.is_super_admin or (user.position or "").strip() in NOTIFIED


def _signed_in():
    """(the user the token of this request belongs to, the id of its session), or None."""
    kind, _, token = request.headers.get("Authorization", "").partition(" ")
    if kind != "Bearer" or not token:
        return None
    try:
        data = _serializer().loads(token, max_age=TOKEN_DAYS * 24 * 3600)
        user_id, signed_in_at, sid = int(data["uid"]), float(data["at"]), str(data["sid"])
    except (BadData, KeyError, TypeError, ValueError):
        return None
    user = db.session.get(User, user_id)
    if user is None or not user.is_approved or not _has_notifications(user) or system_controls.session_ended(signed_in_at):
        return None
    record = user.account_status_record
    if (record and _changed_after(record.updated_at, signed_in_at)) or _changed_after(user.password_changed_at, signed_in_at):
        return None
    return (user, sid) if _session_ok(sid, user_id, signed_in_at) else None


def app_user_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        found = _signed_in()
        if found is None:
            return _fail("Please sign in again.", 401)
        g.app_user, g.app_sid = found
        g._login_user = found[0]  # current_user, for the rules shared with the pages
        g.audit_logged = True  # reading one's own notifications is not an activity worth a log entry
        return view(*args, **kwargs)
    return wrapped


def _look(user=None):
    """The name, the logo and the colours of the system, or of the user's position."""
    settings = system_settings()
    logo = appearance_images.shown(appearance_images.LOGO, settings.logo_image_path) if settings else None
    background = appearance_images.shown(appearance_images.BACKGROUND, settings.background_image_path) if settings else None
    return {"system_name": ((settings.system_name if settings else "") or "").strip() or DEFAULT_SYSTEM_NAME,
            "primary": (positions.page_primary(user) if user else None) or (settings.primary_color if settings else "#1010CA"),
            "accent": settings.secondary_color if settings else "#D61616",
            "logo": url_for("static", filename=logo) if logo else None, "background": url_for("static", filename=background) if background else None}


def _person(user):
    name = user.full_name or user.email
    return {"id": user.id, "name": name, "initial": name[:1].upper(), "email": user.email, "position": positions.role_name(user)}


@mobile_bp.get("/look")
def look():
    return jsonify(look=_look())


@mobile_bp.post("/sign-in")
@limiter.limit(lambda: f"10 per {current_app.config['OTP_RATE_LIMIT_WINDOW_MINUTES']} minutes")
def sign_in():
    """The same checks, in the same order, as the sign-in page (auth/routes.py login)."""
    g.audit_logged = True
    given = request.get_json(silent=True)
    given = given if isinstance(given, dict) else {}
    typed, password = str(given.get("email") or "").strip(), str(given.get("password") or "")
    errors = {}
    if not typed:
        errors["email"] = "Email is required."
    if not password:
        errors["password"] = "Password is required."
    if errors:
        return _fail("", 400, errors=errors)
    email, problem = normalize_email(typed)
    if problem:
        return _fail("", 400, errors={"email": "Invalid email."})
    try:
        user = _find_user_by_email(email)
        if not user:
            record_failed_login(email)
            return _fail("", 400, errors={"email": "Invalid email."})
        if not user.is_super_admin and system_controls.is_locked(email):
            audit.record_event("LOGIN_BLOCKED", category="SECURITY", actor_id=user.id, target_id=user.id,
                               remarks="Sign-in refused: the account is locked after repeated failed sign-ins")
            minutes = max(1, round((system_controls.lock_end(email) - system_controls.now()).total_seconds() / 60))
            return _fail(f"Too many failed sign-ins. This account is locked for {minutes} more {'minute' if minutes == 1 else 'minutes'}.", 403)
        if not user.check_password(password):
            record_failed_login(email, user)
            return _fail("", 400, errors={"password": "Invalid password."})
        if not (user.is_approved and (user.is_admin or user.is_super_admin)) and not user.email_verified_at:
            return _fail("Please verify your email address on the website before signing in.", 403)
        if not user.is_approved:
            audit.record_event("LOGIN_BLOCKED", category="SECURITY", actor_id=user.id, target_id=user.id,
                               remarks=f"Sign-in refused: account is {user.account_status}")
            return _fail(_status_message(user) or "Your account is not approved for access. Please contact the administrator.", 403)
        if not user.is_super_admin and user.password_changed_at is None:
            return _fail("You still have a temporary password. Please sign in on the website and set your own password first.", 403)
        if not _has_notifications(user):
            return _fail("There are no notifications for your position.", 403)

        signed_in_at, sid = utcnow().timestamp(), secrets.token_urlsafe(18)
        _session_ok(sid, user.id, signed_in_at)
        audit.record_event("LOGIN_SUCCESS", category="SECURITY", actor_id=user.id, target_id=user.id, remarks="Password sign-in (mobile app)")
        # As at the first page after signing in on the website: what became due since then.
        serviceable_life_reminders.check_at_sign_in(user)
        maintenance_reminders.check_at_sign_in(user)
        condition_reminders.check_at_sign_in(user)
        return jsonify(token=_serializer().dumps({"uid": user.id, "at": signed_in_at, "sid": sid}), user=_person(user), look=_look(user))
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Database error during the sign-in of the mobile app.")
        return _fail("The service is temporarily unavailable. Please try again later.", 503)


@mobile_bp.post("/sign-out")
@app_user_required
def sign_out():
    user_sessions.end(g.app_sid, "Signed out")
    audit.record_event("LOGOUT", category="SECURITY", actor_id=g.app_user.id, target_id=g.app_user.id, remarks="Mobile app")
    return jsonify(ok=True)


# ------------------------------------------------------------------ notifications
def _mine():
    return Notification.query.filter_by(recipient_user_id=g.app_user.id, channel="IN_SYSTEM", is_deleted=False)


def _own(notification_id):
    return _mine().filter_by(notification_id=notification_id).first()


def _unread():
    return _mine().filter(Notification.is_read.is_(False)).count()


_COLORS = {"urgent": "red", "soon": "orange", "upcoming": "amber"}
_TAGS = {"resolved": "Completed", "gone": "No longer applicable", "open": "Action required"}


def _row(item, state):
    """One notification as the list shows it, with the marks of templates/shared/macros.html (urgency_tag, action_tag)."""
    urgency = state["urgency"]
    tag = _TAGS.get(state["action"]) if not (state["action"] == "open" and urgency) else None
    return {"id": item.notification_id, "title": activity_text.proposal_label(item.title), "message": activity_text.proposal_label(item.message),
            "read": bool(item.is_read), "when": item.created_at.astimezone().strftime("%b %d, %Y %I:%M %p"),
            "urgency": {"color": _COLORS[urgency["level"]], "label": urgency["label"]} if urgency else None,
            "tag": {"kind": state["action"], "label": tag} if tag else None}


@mobile_bp.get("/notifications")
@app_user_required
def notifications():
    """One page of the Inbox: ?state=unread or read, ?q= and ?page=."""
    N, state = Notification, request.args.get("state", "")
    searched = notification_view._matching(request.args.get("q", "").strip()[:100])
    found = _mine().filter(*searched)
    counts = dict(found.with_entities(N.is_read, db.func.count()).group_by(N.is_read).all())
    shown = found.filter(N.is_read.is_(state == "read")) if state in notification_view.STATES else found
    page = shown.order_by(N.created_at.desc(), N.notification_id.desc()).paginate(
        page=max(1, min(request.args.get("page", 1, type=int), 1_000_000)), per_page=PER_PAGE, error_out=False)
    states = notification_urgency.for_items(page.items)
    newest = _mine().with_entities(db.func.max(N.notification_id)).scalar()
    return jsonify(items=[_row(item, states[item.notification_id]) for item in page.items], more=page.has_next,
                   counts={"all": sum(counts.values()), "unread": counts.get(False, 0), "read": counts.get(True, 0)},
                   unread=_unread(), last=newest or 0, user=_person(g.app_user), look=_look(g.app_user))


@mobile_bp.get("/notifications/new")
@app_user_required
def new_notifications():
    """What the phone announces: the unread notifications after ?after=, as the pop-ups of the website choose them."""
    found = notification_popups.popups(g.app_user, max(0, request.args.get("after", 0, type=int)))
    titles = {n.notification_id: n for n in _mine().filter(Notification.notification_id.in_([one["id"] for one in found["items"]]))} if found["items"] else {}
    return jsonify(unread=found["unread"], last=found["last"], items=[
        {"id": n.notification_id, "title": activity_text.proposal_label(n.title), "message": activity_text.proposal_label(n.message)}
        for one in found["items"] if (n := titles.get(one["id"]))])


@mobile_bp.get("/notifications/<int:notification_id>")
@app_user_required
def notification_details(notification_id):
    """One notification in full (templates/shared/_notification_details.html). Opening it marks it read."""
    item = _own(notification_id)
    if item is None:
        return _fail("This notification is no longer available.", 404)
    if notification_view.mark_read(item, utcnow()):
        db.session.commit()
    state = notification_urgency.status(item)
    kind, related = notification_view.type_label(item), notification_view.related(item, notification_popups._panel(g.app_user))
    received, facts = item.created_at.astimezone(), [["Type", kind, ""]]
    if related and (related.get("id_value") or related.get("title")):
        gone = "Deleted" if related.get("deleted") else ""
        facts += [[related[f"{part}_label"], related["id_value" if part == "id" else "title"], gone] for part in ("id", "title")
                  if related["id_value" if part == "id" else "title"]]
    else:
        facts.append(["Concerns", "", related["concern"] if related else "No particular record"])
    facts.append(["Received", f"{received:%A, %B %d, %Y}", f"{received:%I:%M %p}"])
    if state["action"] == "open":
        facts.append(["Action", state["action_note"] or "Action required", ""])
    elif state["action"] == "resolved" and state["action_note"]:
        facts.append(["Result", state["action_note"], ""])
    if not state["urgency"]:
        facts.append(["Urgency", "Completed", ""] if state["action"] == "resolved" else ["Urgency", "", "Not urgent"])
    read = item.read_at.astimezone() if item.read_at else None
    if item.is_read:
        facts.append(["Read", f"{read:%B %d, %Y}" if read else "Yes", f"{read:%I:%M %p}" if read else ""])
    return jsonify(item={**_row(item, state), "type": kind, "received": f"{received:%B %d, %Y} · {received:%I:%M %p}", "facts": facts}, unread=_unread())


@mobile_bp.post("/notifications/<int:notification_id>/read")
@app_user_required
def mark(notification_id):
    item = _own(notification_id)
    if item is None:
        return _fail("This notification is no longer available.", 404)
    given = request.get_json(silent=True)
    read = not (isinstance(given, dict) and given.get("read") is False)
    item.is_read, item.read_at = read, (utcnow() if read else None)
    db.session.commit()
    return jsonify(ok=True, unread=_unread())


@mobile_bp.post("/notifications/read-all")
@app_user_required
def read_all():
    changed = _mine().filter(Notification.is_read.is_(False)).update({"is_read": True, "read_at": utcnow()}, synchronize_session=False)
    db.session.commit()
    return jsonify(ok=True, changed=changed, unread=0)
