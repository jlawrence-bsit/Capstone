"""The Laboratory Custodian's files imported before Import & Export History was there, added to it once by
`flask add-older-imports` (first `--list`, which saves nothing).

They come from what the system already kept: the imports of IT Asset Management (it_asset_imports, each with its file)
and the entries of the Activity Logs. Of a laboratory only the last imported file was kept, so its earlier ones are added
without a file. Nothing is changed or removed, and running it again adds nothing twice.
"""
import re
import shutil
import uuid
from datetime import timedelta
from pathlib import Path

from flask import current_app
from sqlalchemy import or_

from database.connection import db
from database.models import AdminActivityLog, ItAssetImport, TransferHistory

from services.lab_custodian import it_assets, laboratories
from services.shared.transfer_history import FROM_LOGS, IMPORT, folder, ready

ROLE = "Laboratory Custodian"
ASSETS, LABS = "IT Asset Management", "Laboratory Management"  # as saved in the history (transfer_history.SAVED_PAGES)
SAME = timedelta(seconds=60)  # an import, its log entry, its kept file and its history are saved within moments
_REMARK = re.compile(r"Imported “(?P<name>.+)”(?: (?:into|as the new laboratory) (?P<lab>.+?))?: (?P<did>.*)", re.S)
_COUNT = re.compile(r"([\d,]+) (added|new|updated|unchanged|skipped)\b")


def read_remark(remark):
    """(file name, {"added", "updated", "unchanged", "skipped"}) of an import's log entry, or None."""
    found = _REMARK.match(remark or "")
    if not found:
        return None
    counts = dict.fromkeys(("added", "updated", "unchanged", "skipped"), 0)
    for number, what in _COUNT.findall(found["did"]):
        counts["added" if what == "new" else what] += int(number.replace(",", ""))
    return found["name"], counts


def unmatched(items, others):
    """The items that have no record of the same page and file name, saved within SAME of them, among the others. Each of
    the others stands for one item only. Both: dicts with page, name and at."""
    left, missing = list(others), []
    for item in sorted(items, key=lambda i: i["at"]):
        near = [o for o in left if (o["page"], o["name"]) == (item["page"], item["name"]) and abs(o["at"] - item["at"]) <= SAME]
        if near:
            left.remove(min(near, key=lambda o: abs(o["at"] - item["at"])))
        else:
            missing.append(item)
    return missing


def _imports():
    """The imports of IT Asset Management."""
    I = ItAssetImport
    rows = db.session.query(I.file_name, I.stored_name, I.total_rows, I.added_count, I.updated_count, I.unchanged_count,
                            I.skipped_count, I.imported_by, I.imported_by_name, I.imported_at).all()
    return [{"page": ASSETS, "name": r.file_name, "at": r.imported_at, "by": r.imported_by, "by_name": r.imported_by_name,
             "file": it_assets.import_folder() / Path(r.stored_name).name, "total": r.total_rows, "log": False,
             "added": r.added_count, "updated": r.updated_count, "unchanged": r.unchanged_count, "skipped": r.skipped_count}
            for r in rows]


def _logged():
    """The imports the Activity Logs tell of."""
    L, pages, found = AdminActivityLog, {it_assets.IMPORT_ACTION: ASSETS, laboratories.IMPORT_ACTION: LABS}, []
    for entry in L.query.filter(or_(*(L.action == action for action in pages))).all():
        read = read_remark(entry.remarks)
        if read:
            name, counts = read
            user = entry.administrator
            found.append({"page": pages[entry.action], "name": name, "at": entry.created_at, "by": entry.administrator_id,
                          "by_name": user.full_name if user else None, "file": None, "log": True, "total": sum(counts.values()), **counts})
    return found


def _lab_files(items):
    """Gives each kept laboratory file to the import it was saved with: the one logged just before the file was written."""
    kept = Path(current_app.root_path) / "uploads" / "laboratory_files"
    free = [i for i in items if i["page"] == LABS]
    for path in sorted(kept.glob("*.*")) if kept.is_dir() else ():
        written = path.stat().st_mtime
        near = [i for i in free if i["file"] is None and Path(i["name"]).suffix.lower() == path.suffix.lower()
                and -2 <= written - i["at"].timestamp() <= SAME.total_seconds()]
        if near:
            min(near, key=lambda i: abs(written - i["at"].timestamp()))["file"] = path


def missing():
    """The older imports that are not in the history yet, oldest first."""
    T = TransferHistory
    history = [{"page": page, "name": name, "at": at} for page, name, at in
               db.session.query(T.page, T.file_name, T.done_at).filter(T.kind == IMPORT, T.page.in_((ASSETS, LABS)))]
    imports = _imports()
    found = imports + unmatched(_logged(), imports)
    _lab_files(found)
    return unmatched(found, history)


def add(items):
    """Saves them all, or none. Returns how many have their file."""
    if not ready():
        raise RuntimeError("Run migrations/manual/35_transfer_history.sql first.")
    copies = []
    try:
        folder().mkdir(parents=True, exist_ok=True)
        for item in items:
            stored = size = None
            if item["file"] is not None and item["file"].is_file():
                stored = f"{uuid.uuid4().hex}{item['file'].suffix.lower()}"
                copies.append(folder() / stored)
                shutil.copyfile(item["file"], copies[-1])
                size = copies[-1].stat().st_size
            db.session.add(TransferHistory(
                kind=IMPORT, role=ROLE, page=item["page"], file_name=item["name"][-255:], stored_name=stored, file_size=size,
                total_rows=item["total"], added_count=item["added"], updated_count=item["updated"],
                unchanged_count=item["unchanged"], skipped_count=item["skipped"], filters=[FROM_LOGS] if item["log"] else [],
                done_by=item["by"], done_by_name=(item["by_name"] or "Not recorded")[:255], done_at=item["at"]))
        db.session.commit()
    except Exception:
        db.session.rollback()
        for path in copies:
            path.unlink(missing_ok=True)
        raise
    return len(copies)
