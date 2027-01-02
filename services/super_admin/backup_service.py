"""Database and uploaded-file backup and recovery.

A backup is one .zip containing every table as JSON lines, the uploaded files, and a manifest
with per-table row counts and SHA-256 checksums. It is portable (no pg_dump required) and is
read inside a single transaction so it is internally consistent.

Restore verifies the archive, takes a "pre-restore" safety backup, then replaces all data in ONE
transaction: if anything fails the database is left exactly as it was.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import sys
import time
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from importlib import metadata
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import JSON, Integer, bindparam, func, inspect, select, text
from sqlalchemy.dialects.postgresql import JSONB

from database.connection import db
from database.models import User
from services.shared import event_ids

FORMAT_VERSION = 1
MANILA = ZoneInfo("Asia/Manila")

# Tables renamed since older backups were made: name inside the backup -> current name.
LEGACY_TABLE_NAMES = {"institutional_calendar": "program_events"}
# Columns removed from the schema; older backups that still contain them are accepted and those values skipped.
REMOVED_COLUMNS = {
    "program_events": {"source_document_id"},
    "delivery_records": {"po_id", "supplier"},  # po_id: now delivery_code; supplier: dropped (27_delivery_item_columns.sql)
    "delivery_items": {
        "item_type", "supplier", "stage", "status", "expected_date", "remarks", "proposal_id", "receiving_office",
        "delay_reason", "revised_expected_date", "actual_delivery_date", "received_by", "reference_no",
        "confirmed_at", "confirmed_by",
    },
    "delivery_transactions": {"previous_status", "new_status"},
    "users": {"phone_number"},  # mobile numbers and text messages were removed (42_remove_sms_and_phone.sql)
    "user_authentication": {"phone_verified_at"},
}
# Columns renamed since older backups were made (migrations/manual/23_descriptive_column_names.sql):
# table -> {name inside the backup: current name}.
RENAMED_COLUMNS = {
    "procurement_proposals": {"po_code": "proposal_code"},
    "delivery_items": {"aip_ref_no": "aip_reference_number"},
    "delivery_transactions": {"reference_no": "reference_number"},
}


def _is_text_message(table, row):
    """Older backups: a text message, the notice that one failed, or a code for a mobile number. These are not restored."""
    if table == "notifications":
        return row.get("channel") == "SMS" or row.get("event_trigger") == "EVENT_REMINDER_FAILED"
    return table == "user_otp_records" and row.get("otp_purpose") in ("registration_sms", "phone_change")


def _current_life(table, row):
    """Older backups: Serviceable Life was called Shelf Life, also in what its reminders and log entries are saved under."""
    if table == "notifications" and row.get("event_trigger") == "SHELF_LIFE_ENDING":
        row["event_trigger"] = "SERVICEABLE_LIFE_ENDING"
        row["deduplication_key"] = re.sub("^SHELF:", "SERVICEABLE:", row.get("deduplication_key") or "") or None
    elif table == "admin_activity_logs" and row.get("action") == "SHELF_LIFE_SETTINGS_UPDATED":
        row["action"] = "SERVICEABLE_LIFE_SETTINGS_UPDATED"
    else:
        return row
    for column in ("title", "message", "remarks"):
        if row.get(column):
            row[column] = row[column].replace("Shelf life", "Serviceable life").replace("shelf life", "serviceable life")
    return row


def _current_name(table, column):
    return RENAMED_COLUMNS.get(table, {}).get(column, column)


def _backup_tables(manifest):
    """{current table name: (manifest entry, table name used inside the archive)}."""
    return {LEGACY_TABLE_NAMES.get(name, name): (meta, name) for name, meta in manifest["tables"].items()}
NAME_PATTERN = re.compile(r"^ccsfp-backup-\d{8}-\d{6}(?:-(?:manual|pre-restore|auto|uploaded))?\.zip$")
FILE_ROOTS = (("uploads", "files/uploads/"), ("static_uploads", "files/static_uploads/"))
_STARTED = time.time()


class BackupError(Exception):
    """A user-presentable backup or restore failure."""


# ------------------------------------------------------------------ paths
def backup_folder():
    folder = Path(current_app.config["BACKUP_FOLDER"]).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def backup_path(filename):
    if not NAME_PATTERN.match(filename or ""):
        raise BackupError("Invalid backup file name.")
    path = backup_folder() / filename
    if not path.is_file():
        raise BackupError("That backup no longer exists.")
    return path


def _file_roots():
    uploads = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    static_uploads = (Path(current_app.static_folder) / "uploads").resolve()
    roots = {"files/uploads/": uploads, "files/static_uploads/": static_uploads}
    for folder in ("event_proposals", "purchase_orders", "delivery_proofs", "it_asset_imports", "delivery_documents",
                   "laboratory_files", "transfer_history"):
        roots[f"files/{folder}/"] = (Path(current_app.root_path) / "uploads" / folder).resolve()
    return roots


_ADDED_LATER = ("transfer_history", "transfer_files", "deleted_records", "supply_distributions", "supply_distribution_items", "appearance_images", "serviceable_life_items", "condemned_equipment", "equipment_transfers", "equipment_transfer_items", "laboratory_items", "pc_components", "equipment_transfer_files", "inventory_reports")  # tables the system also works without, until their script is run


def database_tables():
    """The tables of this version of the system that are in the database, each after those it refers to."""
    missing = {name for name in _ADDED_LATER if not inspect(db.engine).has_table(name)}
    return [table for table in db.metadata.sorted_tables if table.name not in missing]


def _is_postgres():
    return db.engine.dialect.name == "postgresql"


# ------------------------------------------------------------------ value encoding
def _encode(value):
    if isinstance(value, datetime):
        return {"__t": "dt", "v": value.isoformat()}
    if isinstance(value, date):
        return {"__t": "d", "v": value.isoformat()}
    if isinstance(value, Decimal):
        return {"__t": "dec", "v": str(value)}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"__t": "b64", "v": base64.b64encode(bytes(value)).decode("ascii")}
    return value


def _decode(value):
    if isinstance(value, dict) and set(value) == {"__t", "v"}:
        kind, raw = value["__t"], value["v"]
        if kind == "dt":
            return datetime.fromisoformat(raw)
        if kind == "d":
            return date.fromisoformat(raw)
        if kind == "dec":
            return Decimal(raw)
        if kind == "b64":
            return base64.b64decode(raw)
    return value


# ------------------------------------------------------------------ create
def create_backup(kind="manual", created_by=None):
    from database.models import utcnow

    folder = backup_folder()
    usage = shutil.disk_usage(folder)
    if usage.free < 50 * 1024 * 1024:
        raise BackupError("Not enough free disk space to create a backup (less than 50 MB available).")

    created = utcnow()
    suffix = "" if kind == "manual" else f"-{kind}"
    name = f"ccsfp-backup-{created.strftime('%Y%m%d-%H%M%S')}{suffix}.zip"
    while (folder / name).exists():  # never overwrite an existing backup
        created += timedelta(seconds=1)
        name = f"ccsfp-backup-{created.strftime('%Y%m%d-%H%M%S')}{suffix}.zip"
    final = folder / name
    partial = folder / f"{name}.part"
    tables, file_count, file_bytes = {}, 0, 0

    try:
        with db.engine.connect() as conn, zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
            if _is_postgres():
                conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))

            for table in database_tables():
                digest, count = hashlib.sha256(), 0
                order = list(table.primary_key.columns)
                statement = select(table).order_by(*order) if order else select(table)

                with archive.open(f"data/{table.name}.jsonl", "w") as handle:
                    for row in conn.execute(statement).mappings():
                        line = (json.dumps({k: _encode(v) for k, v in row.items()},
                                           separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
                        handle.write(line)
                        digest.update(line)
                        count += 1

                tables[table.name] = {
                    "rows": count,
                    "sha256": digest.hexdigest(),
                    "columns": [column.name for column in table.columns],
                }
            conn.rollback()

            for prefix, root in _file_roots().items():
                if not root.is_dir():
                    continue
                for path in sorted(root.rglob("*")):
                    if path.is_file() and not path.is_symlink():
                        archive.write(path, prefix + path.relative_to(root).as_posix())
                        file_count += 1
                        file_bytes += path.stat().st_size

            manifest = {
                "format": FORMAT_VERSION,
                "application": "CCSFP Integrated Property Management System",
                "created_at": created.isoformat(),
                "created_by": created_by,
                "kind": kind,
                "database": db.engine.dialect.name,
                "tables": tables,
                "files": {"count": file_count, "bytes": file_bytes},
            }
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))

        os.replace(partial, final)
        try:
            os.chmod(final, 0o600)
        except OSError:
            pass
    except Exception:
        partial.unlink(missing_ok=True)
        raise

    return describe(final, manifest)


# ------------------------------------------------------------------ inspect / verify
def describe(path, manifest=None):
    stat = path.stat()
    info = {
        "filename": path.name,
        "size": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
        "kind": next((k for k in ("pre-restore", "auto", "uploaded") if path.stem.endswith("-" + k)), "manual"),
        "created_by": None,
        "created_at": None,
        "rows": None,
        "tables": None,
        "files": None,
        "readable": True,
    }
    try:
        if manifest is None:
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read("manifest.json"))
        if info["kind"] != "uploaded":
            info["kind"] = manifest.get("kind", "manual")
        info["created_by"] = manifest.get("created_by")
        info["created_at"] = datetime.fromisoformat(manifest["created_at"])
        info["tables"] = len(manifest["tables"])
        info["rows"] = sum(t["rows"] for t in manifest["tables"].values())
        info["files"] = manifest["files"]["count"]
    except Exception:  # noqa: BLE001 - an unreadable archive is listed, not fatal
        info["readable"] = False
    return info


def list_backups():
    items = [describe(p) for p in backup_folder().iterdir() if NAME_PATTERN.match(p.name)]
    items.sort(key=lambda i: i["created_at"] or i["modified_at"], reverse=True)
    return items


def compare(path):
    """[{"table", "saved", "now"}]: the records of every table in the backup and in the database now."""
    try:
        with zipfile.ZipFile(path) as archive:
            saved = {name: meta["rows"] for name, (meta, _) in _backup_tables(json.loads(archive.read("manifest.json"))).items()}
    except (zipfile.BadZipFile, KeyError, ValueError):
        raise BackupError("This backup cannot be read.") from None
    return [{"table": t.name, "saved": saved.get(t.name, 0),
             "now": db.session.execute(select(func.count()).select_from(t)).scalar()} for t in sorted(database_tables(), key=lambda t: t.name)]


def verify_backup(path):
    """Raise BackupError unless the archive is intact and compatible with the current schema."""
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise BackupError("The backup archive is corrupted and cannot be opened.") from None

    with archive:
        if archive.testzip() is not None:
            raise BackupError("The backup archive is corrupted (failed integrity check).")
        try:
            manifest = json.loads(archive.read("manifest.json"))
        except (KeyError, ValueError):
            raise BackupError("The backup has no valid manifest.") from None
        if manifest.get("format") != FORMAT_VERSION:
            raise BackupError("This backup was created by an incompatible version of the system.")

        known = {t.name: {c.name for c in t.columns} for t in db.metadata.sorted_tables}
        for name, (meta, stored) in _backup_tables(manifest).items():
            if name not in known:
                raise BackupError(f"The backup contains an unknown table: {name}.")
            if {_current_name(name, c) for c in meta["columns"]} - known[name] - REMOVED_COLUMNS.get(name, set()):
                raise BackupError(f"The backup does not match the current database structure (table {name}).")
            try:
                data = archive.read(f"data/{stored}.jsonl")
            except KeyError:
                raise BackupError(f"The backup is missing data for table {name}.") from None
            if hashlib.sha256(data).hexdigest() != meta["sha256"]:
                raise BackupError(f"Checksum mismatch in table {name}; the backup was altered or damaged.")
    return manifest


# ------------------------------------------------------------------ restore
def _clear_tables(conn):
    tables = database_tables()
    if _is_postgres():
        names = ", ".join(f'"{t.name}"' for t in tables)
        conn.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE"))
    else:
        for table in reversed(tables):
            conn.execute(table.delete())


def _self_reference_order(table, rows):
    """Order rows so a row that references another row of the same table comes after its target."""
    self_cols = [fk.parent.name for fk in table.foreign_keys if fk.column.table is table]
    pk_cols = [c.name for c in table.primary_key.columns]
    if not self_cols or len(pk_cols) != 1:
        return rows

    pk = pk_cols[0]
    all_ids = {row[pk] for row in rows}
    done, ordered, remaining = set(), [], rows
    while remaining:
        pending = []
        for row in remaining:
            if all(row.get(c) is None or row[c] not in all_ids or row[c] in done for c in self_cols):
                ordered.append(row)
                done.add(row[pk])
            else:
                pending.append(row)
        if len(pending) == len(remaining):
            ordered.extend(pending)
            break
        remaining = pending
    return ordered


def _json_parameters(table, columns):
    """The JSON columns, named as such: the INSERT below is plain SQL, so nothing else says how a list or a dictionary is
    written. A backup keeps an empty value and a JSON null both as null: a column that cannot be empty held a JSON null."""
    return [bindparam(c, type_=JSONB(none_as_null=table.c[c].nullable))
            for c in columns if c in table.c and isinstance(table.c[c].type, JSON)]


def _insert_rows(conn, table, rows):
    if not rows:
        return
    columns = list(rows[0].keys())
    json_parameters = _json_parameters(table, columns)
    for start in range(0, len(rows), 500):
        chunk = rows[start:start + 500]
        if _is_postgres():
            col_sql = ", ".join(f'"{c}"' for c in columns)
            val_sql = ", ".join(f":{c}" for c in columns)
            conn.execute(
                text(f'INSERT INTO "{table.name}" ({col_sql}) OVERRIDING SYSTEM VALUE VALUES ({val_sql})')
                .bindparams(*json_parameters),
                chunk,
            )
        else:
            conn.execute(table.insert(), chunk)


def _read_rows(archive, stored):
    return [{k: _decode(v) for k, v in json.loads(line).items()}
            for line in archive.read(f"data/{stored}.jsonl").decode("utf-8").splitlines() if line]


def _supplier_records(archive, stored_tables):
    """Backups made before supplier records: {table name: rows} with every delivery item in a record of its own.
    The same rules as migrations/manual/16_supplier_deliveries.sql."""
    def read(name):
        return _read_rows(archive, stored_tables[name][1]) if name in stored_tables else []

    if "delivery_records" in stored_tables:
        records = read("delivery_records")
        for record in records:
            if "po_id" in record:  # PO-2026-001, before it was called the Delivery ID
                record["delivery_code"] = "DEL-" + record["po_id"].removeprefix("PO-")
        return {"delivery_records": records}
    if "delivery_items" not in stored_tables:
        return {}

    items = sorted(read("delivery_items"), key=lambda i: (i["created_at"], i["item_id"]))
    transactions = read("delivery_transactions")
    # Backups this old still call the Proposal No. po_code.
    po_codes = {p["proposal_id"]: p.get("proposal_code") or p.get("po_code") for p in read("procurement_proposals")}
    next_id = max((t["transaction_id"] for t in transactions), default=0) + 1
    records, numbers = [], {}

    def text_of(row, key):
        return (row.get(key) or "").strip()

    for number, item in enumerate(items, start=1):
        year = item["created_at"].astimezone(MANILA).year
        numbers[year] = numbers.get(year, 0) + 1
        if "delivered_quantity" not in item:  # before quantities were tracked
            item["delivered_quantity"] = item["quantity"] if item.get("status") == "DELIVERED" else 0
        notes = [text_of(item, "remarks")]
        if text_of(item, "delay_reason"):
            notes.append("Delay: " + text_of(item, "delay_reason"))
        if item.get("stage") == "BIDDING":
            notes.append("Bidding status: " + item["status"].capitalize())
        po_code = po_codes.get(item.get("proposal_id"))
        records.append({
            "record_id": number, "delivery_code": f"DEL-{year}-{numbers[year]:03d}",
            "po_reference_no": f"Proposal No. {po_code}" if po_code else None,
            "supplier": text_of(item, "supplier") or "Not recorded",
            "category": "Property" if item.get("item_type") == "PROPERTY" else "Supply",
            "expected_date": item.get("revised_expected_date") or item.get("expected_date"),
            "receiving_office": item.get("receiving_office"), "remarks": "\n".join(n for n in notes if n) or None,
            **{key: item.get(key) for key in ("created_by", "updated_by", "created_at", "updated_at")},
        })
        item["record_id"] = number

        recorded = sum(t["quantity"] for t in transactions if t["item_id"] == item["item_id"])
        if recorded != item["delivered_quantity"]:
            entry = dict.fromkeys(transactions[0] if transactions else ())
            entry.update(
                transaction_id=next_id, item_id=item["item_id"], action="CORRECTED",
                quantity=item["delivered_quantity"] - recorded, delivered_total=item["delivered_quantity"],
                delivery_date=item.get("actual_delivery_date"), received_by=item.get("received_by"),
                reference_number=item.get("reference_no"), remarks="Recorded before delivery transactions were kept.",
                created_at=item["updated_at"])
            transactions.append(entry)
            next_id += 1
    return {"delivery_records": records, "delivery_items": items, "delivery_transactions": transactions}


def _legacy_po_files(records):
    """Backups made when a delivery record held one purchase order file (po_* columns): the delivery_po_files rows,
    with those columns emptied. The same rules as migrations/manual/18_delivery_archive_po_files.sql."""
    files = []
    for record in records:
        name, stored = (record.get("po_file_name") or "").strip(), record.get("po_stored_name")
        if stored and name:
            files.append({"file_id": len(files) + 1, "record_id": record["record_id"], "file_name": name,
                          "stored_name": stored, "file_size": record.get("po_file_size"),
                          "uploaded_by": record.get("updated_by"), "uploaded_at": record.get("updated_at")})
        for column in ("po_file_name", "po_stored_name", "po_file_size"):
            if column in record:
                record[column] = None
    return files


def _load_tables(conn, archive, manifest):
    inserted, deferred = set(), []
    stored_tables = _backup_tables(manifest)
    converted = _supplier_records(archive, stored_tables)
    legacy_po_files = []
    for table in database_tables():
        meta, stored = stored_tables.get(table.name, (None, None))
        removed = REMOVED_COLUMNS.get(table.name, set())
        rows = converted[table.name] if table.name in converted else _read_rows(archive, stored) if meta else []
        rows = [_current_life(table.name, {_current_name(table.name, k): v for k, v in row.items() if k not in removed})
                for row in rows if not _is_text_message(table.name, row)]
        if table.name == "delivery_records" and "delivery_po_files" not in stored_tables:
            legacy_po_files = _legacy_po_files(rows)
        if table.name == "delivery_po_files" and not meta:
            rows = legacy_po_files
        if table.name == "program_events":  # older backups: 2026-0001, later EVT-2026-0001
            for row in rows:
                if row.get("event_code"):
                    row["event_code"] = event_ids.current(re.sub(r"^(?=\d{4}-\d{4}$)", "EVT-", row["event_code"]))
        rows = _self_reference_order(table, rows)

        # Columns pointing at tables that are not loaded yet (circular references) are set afterwards.
        late_cols = [
            fk.parent.name for fk in table.foreign_keys
            if fk.column.table is not table and fk.column.table.name not in inserted and fk.parent.nullable
        ]
        pk_cols = [c.name for c in table.primary_key.columns]
        if late_cols and pk_cols:
            for row in rows:
                values = {c: row[c] for c in late_cols if row.get(c) is not None}
                if values:
                    deferred.append((table, {c: row[c] for c in pk_cols}, values))
                    for c in values:
                        row[c] = None

        _insert_rows(conn, table, rows)
        inserted.add(table.name)

    for table, key, values in deferred:
        conn.execute(table.update().where(*[table.c[k] == v for k, v in key.items()]).values(**values))


def _reset_sequences(conn):
    for table in database_tables():
        pk = list(table.primary_key.columns)
        if len(pk) != 1 or not isinstance(pk[0].type, Integer):
            continue
        sequence = conn.execute(
            text("SELECT pg_get_serial_sequence(:t, :c)"), {"t": f'"{table.name}"', "c": pk[0].name}
        ).scalar()
        if sequence:
            conn.execute(
                text(f'SELECT setval(:seq, COALESCE((SELECT MAX("{pk[0].name}") FROM "{table.name}"), 0) + 1, false)'),
                {"seq": sequence},
            )


def _restore_files(archive):
    restored = 0
    for member in archive.namelist():
        for prefix, root in _file_roots().items():
            if member.startswith(prefix) and not member.endswith("/"):
                target = (root / member[len(prefix):]).resolve()
                if root not in target.parents:  # path-traversal guard
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, open(target, "wb") as handle:
                    shutil.copyfileobj(source, handle)
                restored += 1
    return restored


def restore_backup(filename, restored_by=None):
    """Replace all data (and uploaded files) with the contents of a stored backup."""
    path = backup_path(filename)
    manifest = verify_backup(path)
    safety = create_backup(kind="pre-restore", created_by=restored_by)

    db.session.rollback()
    db.session.close()

    with zipfile.ZipFile(path) as archive:
        with db.engine.begin() as conn:  # one transaction: any failure rolls everything back
            _clear_tables(conn)
            _load_tables(conn, archive, manifest)
            if _is_postgres():
                _reset_sequences(conn)
        files = _restore_files(archive)

    db.session.remove()
    return {
        "tables": len(manifest["tables"]),
        "rows": sum(t["rows"] for t in manifest["tables"].values()),
        "files": files,
        "safety_backup": safety["filename"],
    }


def store_uploaded(upload):
    """Keep a backup file downloaded earlier or made on another server, after checking all of it. Nothing is restored."""
    folder = backup_folder()
    partial = folder / f"upload-{os.getpid()}-{time.time_ns()}.part"
    try:
        upload.save(partial)
        manifest = verify_backup(partial)
        try:
            created = datetime.fromisoformat(manifest["created_at"]).astimezone(timezone.utc)
        except (KeyError, TypeError, ValueError):
            raise BackupError("The backup does not say when it was created.") from None
        name = f"ccsfp-backup-{created:%Y%m%d-%H%M%S}-uploaded.zip"
        if any((folder / name.replace("-uploaded", suffix)).exists() for suffix in ("-uploaded", "", "-auto", "-pre-restore")):
            raise BackupError("This backup is already in the list.")
        os.replace(partial, folder / name)
        return describe(folder / name, manifest)
    finally:
        partial.unlink(missing_ok=True)


def delete_backup(filename):
    backup_path(filename).unlink()


# ------------------------------------------------------------------ system information
def _package_version(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return "n/a"


def _folder_size(path):
    total = 0
    if Path(path).is_dir():
        for item in Path(path).rglob("*"):
            if item.is_file():
                total += item.stat().st_size
    return total


def system_information():
    engine = db.engine
    info = {"database": {"engine": engine.dialect.name}}
    try:
        if _is_postgres():
            info["database"]["version"] = db.session.execute(text("SHOW server_version")).scalar()
            info["database"]["size"] = db.session.execute(text("SELECT pg_database_size(current_database())")).scalar()
        else:
            info["database"]["version"] = db.session.execute(text("SELECT sqlite_version()")).scalar()
            info["database"]["size"] = None
        info["database"]["status"] = "Connected"
        info["database"]["users"] = db.session.query(func.count(User.id)).scalar()
    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        info["database"].update(status=f"Error: {exc.__class__.__name__}", version=None, size=None, users=None)

    folder = backup_folder()
    backups = list_backups()
    info["backups"] = {
        "count": len(backups),
        "size": sum(b["size"] for b in backups),
        "latest": next((b for b in backups if b["kind"] != "pre-restore"), backups[0] if backups else None),
        "folder": str(folder),
        "free": shutil.disk_usage(folder).free,
    }
    info["storage"] = {
        "uploads": sum(_folder_size(root) for prefix, root in _file_roots().items() if prefix != "files/static_uploads/"),
        "branding": _folder_size(Path(current_app.static_folder) / "uploads"),
    }
    info["runtime"] = {
        "python": sys.version.split()[0],
        "flask": _package_version("flask"),
        "sqlalchemy": _package_version("sqlalchemy"),
        "uptime_seconds": int(time.time() - _STARTED),
        "email": "Configured" if current_app.config.get("RESEND_API_KEY") else "Not configured",
    }
    return info
