"""Import & Export History: every file imported to or exported from the system, for the page of each role
(users/shared/import_export_history.py).

imported() and exported() are called once the import or the export is done, and never get in its way: when the history
cannot be written (its table is not there yet, no room for the file, ...) the user still gets the import or the file, and
only the history misses it. The file is kept as it was, in the database (transfer_files) so that every device can download
it, and in uploads/transfer_history of this computer under a name of its own.
Nothing is edited or deleted here.
"""
import os
import uuid
from datetime import datetime, time, timedelta
from pathlib import Path

from flask import current_app
from flask_login import current_user
from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import insert
from werkzeug.http import parse_options_header

from database.connection import db
from database.models import TransferFile, TransferHistory

from services.shared import filtering, listing, search
from services.shared.activity_text import MANILA, short_date

IMPORT, EXPORT = "IMPORT", "EXPORT"
KINDS = {IMPORT: "Import", EXPORT: "Export"}
SUPER_ADMIN, ADMIN = "Super Administrator", "Administrator"
# In filters of an import known only from the Activity Logs (services/lab_custodian/older_imports.py): they tell what it added and
# updated, not the rows of its file.
FROM_LOGS = ["Source", "Activity Logs"]
_SUFFIXES = (".xlsx", ".xls", ".csv", ".pdf")
# What each filter of the exported lists is called.
_LABELS = {"status": "Status", "office": "Office", "building": "Building", "state": "PC Condition", "condition": "Condition",
           "location": "Location", "lab": "Laboratory", "every": "Interval", "unit": "Weeks/Months", "schedule": "Maintenance", "kind": "Equipment", "by": "Performed By",
           "accountable": "Accountable Person", "serviceable": "Serviceable Life", "served": "Served", "year": "School Year", "semester": "Semester", "acquired": "Acquisition Year"}


# Two pages were renamed. The history keeps the names it was saved with, also for new entries, so each page stays one
# choice of the filter; page_name() is what is shown.
SAVED_PAGES = {"IT Equipment Management": "IT Asset Management", "IT Maintenance": "Asset Maintenance"}
_PAGE_NAMES = {saved: name for name, saved in SAVED_PAGES.items()}


def page_name(saved):
    return _PAGE_NAMES.get(saved, saved)


def ready():
    """Whether migrations/manual/35_transfer_history.sql was run."""
    if not _READY:
        if db.session.execute(text("SELECT to_regclass('transfer_history')")).scalar() is None:
            return False
        _READY.append(True)
    return True


def files_ready():
    """Whether migrations/manual/39_transfer_files.sql was run. Without it a file is only on the computer that made it."""
    if not _FILES_READY:
        if db.session.execute(text("SELECT to_regclass('transfer_files')")).scalar() is None:
            return False
        _FILES_READY.append(True)
    return True


_READY, _FILES_READY = [], []


def folder():
    return Path(current_app.root_path) / "uploads" / "transfer_history"


def role_of(user):
    """Whose history an import or export belongs to: that of everyone with the same role."""
    if user.is_super_admin:
        return SUPER_ADMIN
    return ADMIN if user.is_admin else (user.position or "").strip()


# ------------------------------------------------------------------ keeping
def _keep(kind, page, file_name, body, **values):
    path = None
    try:
        if not ready():
            return
        name = "".join(ch for ch in Path(file_name).name if ch.isprintable()).strip() or "file"
        if body:
            suffix = Path(name).suffix.lower()
            path = folder() / f"{uuid.uuid4().hex}{suffix if suffix in _SUFFIXES else '.bin'}"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        filters = values.pop("filters", ())
        item = TransferHistory(
            kind=kind, role=role_of(current_user)[:100], page=SAVED_PAGES.get(page, page)[:100], file_name=name[-255:], stored_name=path.name if path else None,
            file_size=len(body) if body else None, filters=[[label, str(value)] for label, value in (filters() if callable(filters) else filters)],
            done_by=current_user.id, done_by_name=current_user.full_name[:255], **values)
        db.session.add(item)
        if body and files_ready():
            db.session.flush()
            db.session.add(TransferFile(transfer_id=item.transfer_id, body=body))
        db.session.commit()
    except Exception:  # noqa: BLE001 - the import or export itself is already done
        db.session.rollback()
        current_app.logger.exception("The history of an %s could not be saved.", kind.lower())
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def imported(page, file_name, body, total, added=0, updated=0, unchanged=0, skipped=0):
    """After an import was saved. body: the file, or None when it was not kept."""
    _keep(IMPORT, page, file_name, body, total_rows=total, added_count=added, updated_count=updated,
          unchanged_count=unchanged, skipped_count=skipped)


def exported(response, page, records, filters=()):
    """After an export was made: keeps the file of the download and returns it. filters: [(label, value)] of the list it
    was made from, or a function that gives them."""
    _, options = parse_options_header(response.headers.get("Content-Disposition", ""))
    _keep(EXPORT, page, options.get("filename") or "export", response.get_data(), total_rows=records, filters=filters)
    return response


def used(filters, options, dates="Date"):
    """The filters in use on a list, as [(label, value)] in words. options: the choices of its dropdowns."""
    found = [("Search", filters["q"])] if filters.get("q") else []
    for name, choices in options.items():
        value = filters.get(name)
        if value:
            shown = next((choice[1] for choice in choices if str(choice[0]).lower() == str(value).lower()), value)
            found.append((_LABELS.get(name, name.title()), shown))
    start, end = (listing.iso_date(str(filters.get(f"date_{side}") or filters.get(side) or "")) for side in ("from", "to"))
    if start or end:
        found.append((dates, period(start, end)))
    return found


def period(start, end):
    if start and end:
        return short_date(start) if start == end else f"{short_date(start)} to {short_date(end)}"
    return f"From {short_date(start)}" if start else f"Until {short_date(end)}"


# ------------------------------------------------------------------ showing
def visible():
    """The history the signed-in user may see: that of their own role; the Super Administrator's has every role."""
    query = TransferHistory.query.select_from(TransferHistory)
    if current_user.is_super_admin:
        return query
    return query.filter(func.lower(TransferHistory.role) == role_of(current_user).lower())


def list_filters(args):
    start, end = listing.date_span(args)
    kind = args.get("type", "").upper()
    return {"q": args.get("q", "").strip()[:100], "type": kind if kind in KINDS else "", "page": args.get("module", "").strip()[:100],
            "role": args.get("role", "").strip()[:100] if current_user.is_super_admin else "", "from": start, "to": end}


def _conditions(filters):
    T, found = TransferHistory, {}
    if filters["q"]:
        renamed = [saved for name, saved in SAVED_PAGES.items() if filters["q"].lower() in name.lower()]
        found["q"] = search.matches(filters["q"], T.file_name, T.page, T.done_by_name) | T.page.in_(renamed)
    if filters["type"]:
        found["type"] = T.kind == filters["type"]
    if filters["page"]:
        found["module"] = filtering.equals(T.page, filters["page"])
    if filters["role"]:
        found["role"] = filtering.equals(T.role, filters["role"])
    if filters["from"]:
        found["from"] = T.done_at >= datetime.combine(filters["from"], time.min, MANILA)
    if filters["to"]:
        found["to"] = T.done_at < datetime.combine(filters["to"] + timedelta(days=1), time.min, MANILA)
    return found


def options(filters):
    T = TransferHistory
    n = filtering.count(visible(), _conditions(filters), {"type": T.kind, "module": T.page, "role": T.role})
    choices = {"type": filtering.listed("Import and Export", KINDS, n["type"]),
               "module": filtering.found("All Pages", n["module"], filters["page"], text=page_name)}
    if current_user.is_super_admin:
        choices["role"] = filtering.found("All Roles", n["role"], filters["role"])
    return choices


def query(filters):
    return visible().filter(*_conditions(filters).values()).order_by(TransferHistory.done_at.desc(), TransferHistory.transfer_id.desc())


def records_text(item):
    """"67 added, 0 updated" of an import; "32 records" of an export."""
    if item.kind == IMPORT:
        return f"{item.added_count:,} added, {item.updated_count:,} updated"
    return f"{item.total_rows:,} record{'' if item.total_rows == 1 else 's'}"


def _local(item):
    return folder() / Path(item.stored_name).name if item.stored_name else None


def kept(items):
    """The transfer_id of each of these whose file can be downloaded here."""
    found = {item.transfer_id for item in items if item.stored_name and _local(item).is_file()}
    others = [item.transfer_id for item in items if item.stored_name and item.transfer_id not in found]
    if others and files_ready():
        found.update(db.session.scalars(db.select(TransferFile.transfer_id).where(TransferFile.transfer_id.in_(others))))
    return found


def file_path(item):
    """The kept file, or None when there is none. One that another computer made is first copied here from the database."""
    path = _local(item)
    if path is None or path.is_file():
        return path
    body = db.session.scalar(db.select(TransferFile.body).where(TransferFile.transfer_id == item.transfer_id)) if files_ready() else None
    if body is None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.{uuid.uuid4().hex}.part")  # never seen half written
    try:
        partial.write_bytes(body)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)
    return path


def share():
    """Adds to the database the files that only this computer has: those kept before transfer_files was there."""
    try:
        if not folder().is_dir() or not files_ready():
            return
        T, F = TransferHistory, TransferFile
        missing = db.session.query(T.transfer_id, T.stored_name).outerjoin(F, F.transfer_id == T.transfer_id).filter(
            T.stored_name.isnot(None), F.transfer_id.is_(None)).all()
        for item in missing:
            path = _local(item)
            if path.is_file():
                db.session.execute(insert(F).values(transfer_id=item.transfer_id, body=path.read_bytes()).on_conflict_do_nothing())
                db.session.commit()
    except Exception:  # noqa: BLE001 - the page still opens; tried again the next time
        db.session.rollback()
        current_app.logger.exception("The files of the history could not be added to the database.")
