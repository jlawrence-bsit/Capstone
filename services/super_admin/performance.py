"""Performance: how fast pages answer and how many fail, by hour, and the load of the server.

Measured in memory and written to monitor.db every FLUSH seconds, so a page does not wait for it."""
import ctypes
import logging
import os
import threading
import time
from pathlib import Path

from services.super_admin import incidents
from services.shared import system_controls
from services.super_admin.monitor_store import connect

FLUSH, KEEP_HOURS, MIN_REQUESTS = 20, 7 * 24, 20
_LOCK = threading.Lock()
_buffer, _flushed = {}, time.time()


def record(page, ms, failed):
    global _flushed
    now = time.time()
    with _LOCK:
        entry = _buffer.setdefault((int(now // 3600), page), [0, 0, 0.0, 0.0])
        entry[0] += 1
        entry[1] += failed
        entry[2] += ms
        entry[3] = max(entry[3], ms)
        if now - _flushed < FLUSH:
            return
        _flushed = now
    flush()
    _watch(int(now // 3600))


def flush():
    with _LOCK:
        rows = [(hour, page, *values) for (hour, page), values in _buffer.items()]
        _buffer.clear()
    if not rows:
        return
    try:
        with connect() as conn:
            conn.executemany(
                "INSERT INTO metrics VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (hour, page) DO UPDATE SET "
                "requests = requests + excluded.requests, errors = errors + excluded.errors, "
                "total_ms = total_ms + excluded.total_ms, max_ms = MAX(max_ms, excluded.max_ms)", rows)
            conn.execute("DELETE FROM metrics WHERE hour < ?", (time.time() // 3600 - KEEP_HOURS,))
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("The performance figures could not be saved")


def _watch(hour):
    """Open an incident when this hour's pages are too slow or fail too often (the limits are set on the page)."""
    try:
        limits = system_controls.get("performance")
        with connect() as conn:
            n, errors, total = conn.execute("SELECT SUM(requests), SUM(errors), SUM(total_ms) FROM metrics WHERE hour = ?", (hour,)).fetchone()
        if not n or n < MIN_REQUESTS:
            return
        if limits["error_percent"] and errors * 100 / n >= limits["error_percent"]:
            incidents.report(f"errors:{hour}", "Many pages are failing", f"{errors} of {n} pages failed within one hour.", "high")
        if limits["slow_seconds"] and total / n >= limits["slow_seconds"] * 1000:
            incidents.report(f"slow:{hour}", "Pages are slow", f"Pages took {total / n / 1000:.1f} seconds on average within one hour ({n} pages).", "medium")
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("The performance limits could not be checked")


def summary(hours=24):
    """{"requests", "errors", "average", "slowest"} of the last hours, and [(hour as a timestamp, requests, errors, average)]."""
    flush()
    now = int(time.time() // 3600)
    with connect() as conn:
        rows = {r["hour"]: r for r in conn.execute(
            "SELECT hour, SUM(requests) n, SUM(errors) e, SUM(total_ms) t, MAX(max_ms) m FROM metrics WHERE hour > ? GROUP BY hour", (now - hours,))}
    bars = [(h * 3600, rows[h]["n"], rows[h]["e"], rows[h]["t"] / rows[h]["n"]) if h in rows else (h * 3600, 0, 0, 0)
            for h in range(now - hours + 1, now + 1)]
    total = sum(b[1] for b in bars)
    return {"requests": total, "errors": sum(b[2] for b in bars),
            "average": sum(b[1] * b[3] for b in bars) / total if total else 0,
            "slowest": max((r["m"] for r in rows.values()), default=0)}, bars


def pages(hours=24, limit=10):
    with connect() as conn:
        return conn.execute("SELECT page, SUM(requests) n, SUM(errors) e, SUM(total_ms) / SUM(requests) average, MAX(max_ms) slowest "
                            "FROM metrics WHERE hour > ? GROUP BY page ORDER BY average DESC LIMIT ?",
                            (time.time() // 3600 - hours, limit)).fetchall()


def reset():
    with _LOCK:
        _buffer.clear()
    with connect() as conn:
        conn.execute("DELETE FROM metrics")


# ------------------------------------------------------------------ the server
class _Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                *[(f"_{n}", ctypes.c_ulonglong) for n in range(5)]]


def _cpu_times():
    """(idle, all) since the server started."""
    if os.name == "nt":
        idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        return idle.value, kernel.value + user.value
    values = [int(v) for v in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:9]]
    return values[3] + values[4], sum(values)


def server():
    """{"cpu": percent, "memory": percent, "memory_total": bytes}; None for what this server does not tell."""
    found = {"cpu": None, "memory": None, "memory_total": None}
    try:
        idle, total = _cpu_times()
        time.sleep(0.15)
        idle2, total2 = _cpu_times()
        if total2 > total:
            found["cpu"] = round(100 * (1 - (idle2 - idle) / (total2 - total)))
        if os.name == "nt":
            state = _Memory(length=ctypes.sizeof(_Memory))
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state))
            found["memory"], found["memory_total"] = state.load, state.total
        else:
            info = {line.split(":")[0]: int(line.split()[1]) * 1024 for line in Path("/proc/meminfo").read_text().splitlines()}
            found["memory_total"] = info["MemTotal"]
            found["memory"] = round(100 * (1 - info["MemAvailable"] / info["MemTotal"]))
    except (OSError, KeyError, ValueError, AttributeError):
        pass
    return found
