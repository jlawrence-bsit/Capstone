"""Application errors kept for System Health, one JSON line each in SYSTEM_STATE_FOLDER/errors.jsonl.

Only the kind of error, where it happened and the page are kept. The text of an exception is left out: a database
error repeats the values of the record, which can be personal data. The full trace stays in the server's own log."""
import json
import logging
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path

from flask import current_app, has_request_context, request

KEEP = 200
_LOCK = threading.Lock()


class ErrorLogHandler(logging.Handler):
    def __init__(self, app):
        super().__init__(level=logging.ERROR)
        self.app = app

    def emit(self, record):
        try:
            kind, where = "", f"{Path(record.pathname).name}:{record.lineno}"
            if record.exc_info and record.exc_info[1] is not None:
                kind = record.exc_info[0].__name__
                root = str(Path(self.app.root_path))
                frames = [f for f in traceback.extract_tb(record.exc_info[2])
                          if f.filename.startswith(root) and ".venv" not in f.filename]
                if frames:
                    where = f"{Path(frames[-1].filename).relative_to(root).as_posix()}:{frames[-1].lineno}"
            entry = {"at": datetime.now(timezone.utc).isoformat(), "message": " ".join(record.getMessage().split())[:240],
                     "kind": kind, "where": where,
                     "page": f"{request.method} {request.path}"[:160] if has_request_context() else "Background job"}
            with _LOCK:
                path = _path(self.app)
                lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
                lines = lines[-(KEEP - 1):] + [json.dumps(entry, ensure_ascii=False)]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:  # noqa: BLE001 - logging must never break the page
            pass


def _path(app):
    folder = Path(app.config.get("SYSTEM_STATE_FOLDER") or app.instance_path)
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "errors.jsonl"


def install(app):
    root = logging.getLogger()
    for handler in [h for h in root.handlers if isinstance(h, ErrorLogHandler)]:
        root.removeHandler(handler)
    root.addHandler(ErrorLogHandler(app))


def latest(limit=5):
    """(the newest errors, how many are kept); the same error in a row is one entry with "times"."""
    path = _path(current_app)
    with _LOCK:
        lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    groups = []
    for line in reversed(lines):
        try:
            entry = json.loads(line)
            entry["at"] = datetime.fromisoformat(entry["at"])
        except (ValueError, KeyError):
            continue
        key = (entry["message"], entry["kind"], entry["where"])
        if groups and groups[-1]["key"] == key:
            groups[-1]["times"] += 1
        else:
            groups.append({**entry, "key": key, "times": 1})
    return groups[:limit], len(lines)


def clear():
    with _LOCK:
        _path(current_app).unlink(missing_ok=True)
