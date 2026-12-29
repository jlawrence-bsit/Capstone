"""Event IDs: the year and a running number, 2026-EVT-01, given by the database (schema.sql event_next_code).

They were written EVT-2026-0001 before migrations/manual/41_event_id_format.sql. The events themselves were changed;
activity logs, notifications and backups from before keep what was saved, and are shown and searched with the ID of today.
"""
import re

_OLD = re.compile(r"\bEVT-(\d{4})-(\d{4})\b")
_NOW = re.compile(r"(\d{4})-EVT-(\d{2,4})", re.IGNORECASE)


def current(text):
    """A saved text with its Event IDs as they are written now."""
    return _OLD.sub(lambda m: f"{m[1]}-EVT-{int(m[2]):02d}", text or "")


def former(code):
    """How an Event ID of today was written before, or None when `code` is not a whole Event ID."""
    m = _NOW.fullmatch((code or "").strip())
    return f"EVT-{m[1]}-{int(m[2]):04d}" if m else None
