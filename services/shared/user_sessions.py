"""Who is signed in: one row per browser, checked on every page (app.py), listed and ended in Active Sessions."""
import re
import secrets
import time

from flask import request, session

from services.shared import system_controls
from services.super_admin.monitor_store import connect

SEEN_EVERY = 30              # seconds between two updates of "last active"
LIFETIME = 8 * 3600          # PERMANENT_SESSION_LIFETIME: a browser not seen for longer has no session left
KEEP = 31 * 24 * 3600        # ended rows are kept as long as a "remember me" cookie lives, to refuse it
MOBILE_APP = "CCSFP Notifications (Android)"  # the agent of a session of the mobile app (account/mobile_app.py)
# Requests a page makes by itself: they do not show that someone is there.
BACKGROUND = {"system_theme_api", "account.new_notifications", "account.terms_update", "procurement.due_reminders",
              "procurement.notification_urgency_state", "records.notification_urgency_state",
              "admin.notification_urgency_state", "superadmin.notification_urgency_state"}


def check(user_id):
    """Record this request. Returns None, "ended" (ended in Active Sessions) or "idle" (Security Policy)."""
    now, sid = time.time(), session.get("sid")
    with connect() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE sid = ? AND user_id = ?", (sid, user_id)).fetchone() if sid else None
        if row is None:  # the first page after signing in; the requests it makes at the same time share its row
            row = conn.execute("SELECT * FROM sessions WHERE user_id = ? AND signed_in_at = ? AND agent = ? ORDER BY started_at DESC",
                               (user_id, session.get("signed_in_at"), request.headers.get("User-Agent", "")[:300])).fetchone()
            if row is not None:
                session["sid"] = sid = row["sid"]
        if row is None:
            session["sid"] = secrets.token_urlsafe(18)
            conn.execute("DELETE FROM sessions WHERE last_seen < ?", (now - KEEP,))
            conn.execute("INSERT INTO sessions (sid, user_id, signed_in_at, started_at, last_seen, address, agent) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (session["sid"], user_id, session.get("signed_in_at"), now, now, request.remote_addr,
                          request.headers.get("User-Agent", "")[:300]))
            return None
        if row["ended_at"]:
            return "ended"
        idle = system_controls.get("policy")["idle_minutes"] * 60
        if idle and now - row["last_seen"] > idle:
            conn.execute("UPDATE sessions SET ended_at = ?, ended_by = 'Idle' WHERE sid = ?", (now, sid))
            return "idle"
        if request.endpoint not in BACKGROUND and (
                now - row["last_seen"] > SEEN_EVERY or row["signed_in_at"] != session.get("signed_in_at")):
            conn.execute("UPDATE sessions SET last_seen = ?, signed_in_at = ?, address = ? WHERE sid = ?",
                         (now, session.get("signed_in_at"), request.remote_addr, sid))
    return None


def end(sid, by):
    """The user id of the session that was ended, or None when it had ended already."""
    with connect() as conn:
        row = conn.execute("SELECT user_id FROM sessions WHERE sid = ? AND ended_at IS NULL", (sid,)).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE sessions SET ended_at = ?, ended_by = ? WHERE sid = ?", (time.time(), by, sid))
        return row["user_id"]


def sign_in_ended(user_id, signed_in_at):
    """Whether the sign-in a "remember me" cookie was made for has been ended."""
    with connect() as conn:
        return conn.execute("SELECT 1 FROM sessions WHERE user_id = ? AND signed_in_at = ? AND ended_at IS NOT NULL",
                            (user_id, signed_in_at)).fetchone() is not None


def active():
    """Rows of the browsers that may still be signed in, the last active first."""
    with connect() as conn:
        return conn.execute("SELECT * FROM sessions WHERE ended_at IS NULL AND last_seen > ? ORDER BY last_seen DESC",
                            (time.time() - LIFETIME,)).fetchall()


def device(agent):
    """'Edge on Windows' from a User-Agent header."""
    agent = agent or ""
    if agent == MOBILE_APP:
        return "Mobile app on Android"
    browser = next((name for mark, name in (("Edg", "Edge"), ("OPR", "Opera"), ("Firefox", "Firefox"), ("Chrome", "Chrome"),
                                             ("Safari", "Safari")) if mark in agent), "Unknown browser")
    system = next((name for mark, name in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"),
                                            ("iPad", "iPad"), ("Mac OS", "Mac"), ("Linux", "Linux")) if re.search(mark, agent)), None)
    return f"{browser} on {system}" if system else browser
