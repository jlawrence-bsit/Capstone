"""The small SQLite file (monitor.db in SYSTEM_STATE_FOLDER) behind Active Sessions, Performance and Incidents.

Kept apart from the system's own database, so watching the system adds no load to it, needs no migration, and still
works while that database is down or being restored."""
import sqlite3
from contextlib import contextmanager

from services.shared import system_controls

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (sid TEXT PRIMARY KEY, user_id INTEGER NOT NULL, signed_in_at REAL,
    started_at REAL NOT NULL, last_seen REAL NOT NULL, address TEXT, agent TEXT, ended_at REAL, ended_by TEXT);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions (user_id, signed_in_at);
CREATE TABLE IF NOT EXISTS metrics (hour INTEGER NOT NULL, page TEXT NOT NULL, requests INTEGER NOT NULL,
    errors INTEGER NOT NULL, total_ms REAL NOT NULL, max_ms REAL NOT NULL, PRIMARY KEY (hour, page));
CREATE TABLE IF NOT EXISTS incidents (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, details TEXT NOT NULL,
    severity TEXT NOT NULL, status TEXT NOT NULL, source TEXT NOT NULL, subject TEXT, dedup TEXT, times INTEGER NOT NULL,
    created_at REAL NOT NULL, updated_at REAL NOT NULL, resolved_at REAL);
CREATE TABLE IF NOT EXISTS incident_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id INTEGER NOT NULL,
    at REAL NOT NULL, by TEXT NOT NULL, text TEXT NOT NULL);
"""
_ready = set()


@contextmanager
def connect():
    """A connection whose changes are saved when the block ends without an error."""
    path = str(system_controls.state_folder() / "monitor.db")
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        if path not in _ready:
            conn.executescript(_SCHEMA)
            _ready.add(path)
        yield conn
        conn.commit()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):  # the file was deleted while the app was running: made again next time
            _ready.discard(path)
        raise
    finally:
        conn.close()
