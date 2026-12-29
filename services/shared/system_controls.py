"""What the Super Administrator controls: maintenance mode, paused reminders, automatic backups, blocked addresses,
automatic blocking and "sign out everyone".

Kept in one small file on the server (system_controls.json in SYSTEM_STATE_FOLDER), not in the database: it still works
while the database is down or being restored, and restoring a backup does not undo a block."""
import copy
import ipaddress
import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import current_app

log = logging.getLogger(__name__)
_LOCK = threading.RLock()
_cache = {"path": None, "stamp": None, "data": None}

DEFAULTS = {
    "maintenance": None,      # {"message", "by", "at"} while the system is closed to everyone else
    "reminders_paused": None, # {"by", "at"}
    "auto_backup": {"frequency": "off", "weekday": 0, "hour": 2, "keep": 7, "set_at": None, "last_try": None,
                    "last_ok": None},
    "blocked": {},            # address -> {"until" (None: until unblocked), "reason", "by", "at"}
    "auto_block": {"attempts": 0, "minutes": 60},  # attempts 0: off
    "sessions_from": None,    # sign-ins made before this moment (a timestamp) have ended
    "locked": {},             # email -> {"until", "by"}; kept a day, so failures before it do not count again
    "policy": {"lock_attempts": 0, "lock_minutes": 15, "idle_minutes": 0, "password_length": 8, "password_symbol": False},
    "modules": {},            # services/shared/module_access.py
    "performance": {"error_percent": 10, "slow_seconds": 5},  # limits that open an incident; 0: off
    "reviewed_at": None,      # security alerts up to this moment were reviewed
}


def now():
    return datetime.now(timezone.utc)


def state_folder():
    folder = Path(current_app.config.get("SYSTEM_STATE_FOLDER") or current_app.instance_path)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _path():
    return state_folder() / "system_controls.json"


def _stamp(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size
    except FileNotFoundError:
        return None


def _read():
    """The current settings, read again only when the file has changed (also by another process)."""
    path = _path()
    stamp = _stamp(path)
    if _cache["data"] is not None and _cache["path"] == path and _cache["stamp"] == stamp:
        return _cache["data"]
    data = copy.deepcopy(DEFAULTS)
    if stamp is not None:
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.error("system_controls.json could not be read; the last known settings stay in use")
            return _cache["data"] or data
        for key, default in DEFAULTS.items():
            if key in saved:
                data[key] = {**default, **saved[key]} if isinstance(default, dict) and default else saved[key]
    _cache.update(path=path, stamp=stamp, data=data)
    return data


def get(key):
    with _LOCK:
        return copy.deepcopy(_read()[key])


def put(key, value):
    with _LOCK:
        data = copy.deepcopy(_read())
        data[key] = value
        path = _path()
        partial = path.with_suffix(f".{os.getpid()}.part")
        partial.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(partial, path)
        _cache.update(path=path, stamp=_stamp(path), data=data)


def change(key, **values):
    with _LOCK:
        put(key, {**(get(key) or {}), **values})


def moment(value):
    return datetime.fromisoformat(value) if value else None


# ------------------------------------------------------------------ blocked addresses
def clean_address(value):
    """(address, None) or (None, message)."""
    try:
        address = ipaddress.ip_address((value or "").strip())
    except ValueError:
        return None, "Enter a valid IP address, for example 203.0.113.25."
    if address.is_loopback or address.is_unspecified:
        return None, "That is the server's own address. Blocking it would stop the system."
    return str(address), None


def _active(entry):
    until = moment(entry.get("until"))
    return until is None or until > now()


def blocked_addresses():
    """[(address, entry)] still in force, newest first."""
    return sorted(((a, e) for a, e in get("blocked").items() if _active(e)), key=lambda x: x[1]["at"], reverse=True)


def is_blocked(address):
    with _LOCK:
        entry = _read()["blocked"].get(address or "")
    return entry is not None and _active(entry)


def block(address, minutes, reason, by):
    """minutes None: until someone unblocks it. Blocks that have ended are cleared away at the same time."""
    with _LOCK:
        entries = dict(blocked_addresses())
        entries[address] = {"until": (now() + timedelta(minutes=minutes)).isoformat() if minutes else None,
                            "reason": reason, "by": by, "at": now().isoformat()}
        put("blocked", entries)


def unblock(address):
    with _LOCK:
        entries = get("blocked")
        found = entries.pop(address, None) is not None
        if found:
            put("blocked", entries)
        return found


# ------------------------------------------------------------------ sessions
def session_ended(signed_in_at):
    """Whether "Sign Out Everyone" ended a sign-in made at this moment (a timestamp)."""
    with _LOCK:
        since = _read()["sessions_from"]
    return bool(since and signed_in_at and since > signed_in_at)


# ------------------------------------------------------------------ locked accounts
def lock_end(email):
    """When the lock of an account ends or ended, or None."""
    entry = get("locked").get((email or "").lower())
    return moment(entry["until"]) if entry else None


def is_locked(email):
    until = lock_end(email)
    return until is not None and until > now()


def locked_accounts():
    return sorted((email, moment(entry["until"])) for email, entry in get("locked").items() if moment(entry["until"]) > now())


def lock(email, minutes):
    """Lock an account for some minutes; 0 unlocks it."""
    with _LOCK:
        entries = {e: v for e, v in get("locked").items() if moment(v["until"]) > now() - timedelta(days=1)}
        entries[email.lower()] = {"until": (now() + timedelta(minutes=minutes)).isoformat()}
        put("locked", entries)
