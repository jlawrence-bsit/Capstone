"""Incidents: problems the Super Administrator follows from discovery to resolution.

Opened by the system (repeated failed sign-ins, blocked addresses, failed backups, slow or failing pages) or by hand.
The same problem happening again adds to its open incident instead of opening another."""
import logging
import time

from services.super_admin.monitor_store import connect
from services.shared.search import like_pattern

SEVERITIES = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}
STATUSES = {"open": "Open", "investigating": "Investigating", "resolved": "Resolved"}
_ORDER = "CASE status WHEN 'resolved' THEN 1 ELSE 0 END, CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 " \
         "WHEN 'medium' THEN 2 ELSE 3 END, updated_at DESC"


def report(dedup, title, details, severity="medium", subject=None):
    """Called by the system. Never raises: watching must not break what is being watched."""
    try:
        now = time.time()
        with connect() as conn:
            row = conn.execute("SELECT id FROM incidents WHERE dedup = ? AND status != 'resolved'", (dedup,)).fetchone()
            if row:
                conn.execute("UPDATE incidents SET times = times + 1, details = ?, updated_at = ? WHERE id = ?",
                             (details, now, row["id"]))
                return row["id"]
            return _add(conn, now, title, details, severity, "System", subject, dedup)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("An incident could not be recorded")
        return None


def _add(conn, now, title, details, severity, source, subject, dedup):
    return conn.execute(
        "INSERT INTO incidents (title, details, severity, status, source, subject, dedup, times, created_at, updated_at) "
        "VALUES (?, ?, ?, 'open', ?, ?, ?, 1, ?, ?)",
        (title[:160], details, severity, source, subject, dedup, now, now)).lastrowid


def create(title, details, severity, by):
    with connect() as conn:
        return _add(conn, time.time(), title, details, severity, by, None, None)


def find(status="", severity="", q=""):
    where, values = [], []
    if status == "active":
        where.append("status != 'resolved'")
    elif status:
        where.append("status = ?")
        values.append(status)
    if severity:
        where.append("severity = ?")
        values.append(severity)
    for word in q.split():
        like = like_pattern(word)
        where.append("(title LIKE ? ESCAPE '\\' OR details LIKE ? ESCAPE '\\')")
        values += [like, like]
    with connect() as conn:
        return conn.execute(f"SELECT * FROM incidents {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY {_ORDER}",
                            values).fetchall()


def get(incident_id):
    """(incident, notes oldest first) or (None, [])."""
    with connect() as conn:
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        notes = conn.execute("SELECT * FROM incident_notes WHERE incident_id = ? ORDER BY id", (incident_id,)).fetchall()
        return row, notes if row else []


def update(incident_id, status, severity, note, by):
    """Change an incident and write down what changed. Returns the sentences noted."""
    with connect() as conn:
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        said, now = [], time.time()
        if status != row["status"]:
            said.append(f"Status changed from {STATUSES[row['status']]} to {STATUSES[status]}.")
        if severity != row["severity"]:
            said.append(f"Severity changed from {SEVERITIES[row['severity']]} to {SEVERITIES[severity]}.")
        if note:
            said.append(note)
        if said:
            conn.execute("UPDATE incidents SET status = ?, severity = ?, updated_at = ?, resolved_at = ? WHERE id = ?",
                         (status, severity, now, (row["resolved_at"] or now) if status == "resolved" else None, incident_id))
            conn.execute("INSERT INTO incident_notes (incident_id, at, by, text) VALUES (?, ?, ?, ?)",
                         (incident_id, now, by, "\n".join(said)))
        return said


def counts():
    """{status: number} and the number not resolved under "active"."""
    try:
        with connect() as conn:
            found = {row["status"]: row["n"] for row in conn.execute("SELECT status, COUNT(*) AS n FROM incidents GROUP BY status")}
    except Exception:  # noqa: BLE001 - only a number beside a menu item
        found = {}
    return {**{key: found.get(key, 0) for key in STATUSES}, "active": found.get("open", 0) + found.get("investigating", 0)}
