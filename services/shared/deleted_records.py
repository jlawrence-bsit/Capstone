"""The Laboratory Custodian's deleted laboratories, maintenance schedules and maintenance records, for the Archive.

keep() stores the record whole (its rows as JSON) in deleted_records just before it is deleted from its own tables, so no
other page has to leave deleted records out. restore() writes the rows again with the ids they had; purge() drops the copy.
What was changed since the deletion is never undone: an item that was put at another PC or on another maintenance stays there.

Every function changes the session only: the caller commits. Until migrations/manual/37_deleted_records.sql is run nothing
is kept, and deleting is permanent as before.
"""
from datetime import date, datetime

from sqlalchemy import Date, DateTime, bindparam, func, text

from database.connection import db
from database.models import (AssetMaintenance, DeletedRecord, ItAsset, Laboratory, LabStation, MaintenanceRecord,
                             MaintenanceSchedule, User, utcnow)

from services.shared import audit
from services.shared.archive import LABORATORY, MAINTENANCE, MAINTENANCE_RECORD, ArchiveError, actor_name

KINDS = (LABORATORY, MAINTENANCE, MAINTENANCE_RECORD)
RESTORED = {LABORATORY: "LAB_RESTORED", MAINTENANCE: "MAINTENANCE_SCHEDULE_RESTORED", MAINTENANCE_RECORD: "ASSET_MAINTENANCE_RESTORED"}
PURGED = {LABORATORY: "LAB_PURGED", MAINTENANCE: "MAINTENANCE_SCHEDULE_PURGED", MAINTENANCE_RECORD: "ASSET_MAINTENANCE_PURGED"}
_PEOPLE = ("updated_by", "recorded_by")


def ready():
    """Whether migrations/manual/37_deleted_records.sql was run."""
    if not _READY:
        if db.session.execute(text("SELECT to_regclass('deleted_records')")).scalar() is None:
            return False
        _READY.append(True)
    return True


_READY = []


# ------------------------------------------------------------------ rows and JSON
def _row(record):
    values = {c.key: getattr(record, c.key) for c in record.__table__.columns}
    return {key: value.isoformat() if isinstance(value, (date, datetime)) else value for key, value in values.items()}


def _write(model, rows):
    """Write kept rows again: {the id each had: its record}. A row gets a new id when another record took its own meanwhile
    (possible only after a backup was restored)."""
    table, key = model.__table__, model.__mapper__.primary_key[0]
    ids = [row[key.key] for row in rows]
    taken = {i for (i,) in db.session.query(key).filter(key.in_(ids))}
    accounts = {row[column] for row in rows for column in _PEOPLE if row.get(column)}
    accounts = {i for (i,) in db.session.query(User.id).filter(User.id.in_(accounts))} if accounts else set()
    ready_rows = []
    for row in rows:
        values = {}
        for column in table.columns:
            value = row.get(column.key)
            if value is not None and isinstance(column.type, (Date, DateTime)):
                value = (datetime if isinstance(column.type, DateTime) else date).fromisoformat(value)
            elif column.key in _PEOPLE and value not in accounts:
                value = None  # the account was deleted meanwhile
            values[column.key] = value
        ready_rows.append(values)
    same = [values for values in ready_rows if values[key.key] not in taken]
    if same:  # the database gives these ids itself unless it is told to take the ones given
        names = [column.key for column in table.columns]
        db.session.execute(text(
            f"INSERT INTO {table.name} ({', '.join(names)}) OVERRIDING SYSTEM VALUE VALUES ({', '.join(f':{name}' for name in names)})"
        ).bindparams(*(bindparam(column.key, type_=column.type) for column in table.columns)), same)
    records = {getattr(record, key.key): record for record in model.query.filter(key.in_([values[key.key] for values in same]))}
    for values in ready_rows:
        old = values.pop(key.key) if values[key.key] in taken else None
        if old is not None:
            records[old] = model(**values)
            db.session.add(records[old])
    db.session.flush()
    return records


def _keep(kind, title, summary, details, data, created_at, user):
    db.session.add(DeletedRecord(
        kind=kind, title=title[:255], summary=summary[:500], details=details, data=data, created_at=created_at,
        deleted_at=utcnow(), deleted_by=user.id, deleted_by_name=actor_name(user)))


def _many(n, what):
    return f"{n:,} {what}{'s' if n != 1 else ''}"


def label(row):
    return f"{'Maintenance record' if row.kind == MAINTENANCE_RECORD else 'Maintenance' if row.kind == MAINTENANCE else 'Laboratory'} “{row.title}”"


# ------------------------------------------------------------------ keeping (just before the record is deleted)
def keep_laboratory(lab, user):
    """Its PCs, the items at them, the other items assigned to it, and its table as the page showed it."""
    from services.lab_custodian import laboratories, laboratory_items
    if not ready():
        return False
    headings, rows = laboratories.export_lab(lab)
    others = [asset.asset_id for asset in laboratory_items.items_in(lab)]
    data = {"laboratory": _row(lab), "stations": [_row(station) for station in lab.stations],
            "items": [[asset.asset_id, station.station_id, asset.station_slot] for station in lab.stations for asset in station.assets],
            "others": others, "headings": [heading for _, heading in headings], "rows": [[str(row.get(key) or "") for key, _ in headings] for row in rows]}
    place = [value for value in (lab.room, lab.building) if value]
    _keep(LABORATORY, lab.name, " · ".join([*place, _many(len(lab.stations), "PC"), *([_many(len(others), "other item")] if others else [])]), " ".join(place), data, lab.created_at, user)
    return True


def keep_schedule(schedule, user):
    """With the items that follow it and when each is due."""
    from services.lab_custodian import asset_maintenance as rules
    if not ready():
        return False
    items = (db.session.query(AssetMaintenance, ItAsset).join(ItAsset, ItAsset.asset_id == AssetMaintenance.asset_id)
             .filter(AssetMaintenance.schedule_id == schedule.schedule_id).order_by(AssetMaintenance.next_due, ItAsset.property_number).all())
    data = {"schedule": _row(schedule), "items": [
        {"asset_id": asset.asset_id, "number": asset.property_number, "description": asset.description or "", "next_due": item.next_due.isoformat()}
        for item, asset in items]}
    _keep(MAINTENANCE, schedule.name, f"{rules.every(schedule.interval_months)} · {_many(len(items), 'item')}", "",
          data, schedule.created_at, user)
    return True


def keep_record(record, change, user):
    """change: what deleting it put back on its item (services/lab_custodian/asset_maintenance.py delete_record)."""
    from services.lab_custodian import asset_maintenance as rules
    if not ready():
        return False
    asset = record.asset
    data = {"record": _row(record), "number": asset.property_number, "description": asset.description or "", "change": change}
    _keep(MAINTENANCE_RECORD, f"Maintenance of {asset.property_number}",
          " · ".join(filter(None, (f"Done {rules.day_text(record.done_on)}", record.schedule_name))),
          " ".join(filter(None, (asset.description, record.work_done, record.performed_by, record.remarks))), data, record.created_at, user)
    return True


# ------------------------------------------------------------------ restoring
def restore(row, user):
    """Write the record again. Returns what the user should know (""), or raises ArchiveError with nothing changed."""
    note = {LABORATORY: _restore_laboratory, MAINTENANCE: _restore_schedule, MAINTENANCE_RECORD: _restore_record}[row.kind](row, user)
    audit.log_event(RESTORED[row.kind], category="USER", remarks=f"{label(row)} was restored from the Archive")
    db.session.delete(row)
    return note


def _elsewhere(count, where):
    return f"{_many(count, 'item')} {'are' if count != 1 else 'is'} {where} now and stayed there." if count else ""


def _restore_laboratory(row, user):
    from services.lab_custodian import laboratories, laboratory_items, pc_distribution
    kept = row.data["laboratory"]
    if laboratories.name_taken(kept["name"]):
        raise ArchiveError(f"There is already a laboratory named “{kept['name']}”. Rename that one first, then restore this.")
    given = pc_distribution.given_places()  # its PCs that an inventory import put in another laboratory meanwhile
    lab = _write(Laboratory, [kept])[kept["lab_id"]]
    stations = _write(LabStation, [{**values, "lab_id": lab.lab_id} for values in row.data["stations"]])
    items = {asset_id: (stations.get(station_id), slot) for asset_id, station_id, slot in row.data["items"]}
    away = 0
    for asset in _in_use(items):
        station, slot = items[asset.asset_id]
        if asset.station_id is not None:
            away += 1
        elif station is not None:
            laboratories.place_asset(asset, station, slot, user)
    others = _in_use(row.data.get("others") or []) if laboratory_items.ready() else []
    busy = laboratory_items.labs_of([asset.asset_id for asset in others])
    moved = 0
    for asset in others:
        if asset.station_id is not None or asset.asset_id in busy:
            moved += 1
        else:
            laboratory_items.put(asset, lab, user)
            asset.location = lab.name
    if given and laboratories.serial_columns(lab):
        pc_distribution.settle(given, stations.values(), user)
    return " ".join(filter(None, (_elsewhere(away, "at another PC"), _elsewhere(moved, "in another laboratory"))))


def _restore_schedule(row, user):
    from services.lab_custodian import asset_maintenance as rules
    kept = row.data["schedule"]
    if MaintenanceSchedule.query.filter(func.lower(MaintenanceSchedule.name) == kept["name"].lower()).first() is not None:
        raise ArchiveError(f"There is already a maintenance named “{kept['name']}”. Delete that one in Scheduling first, then restore this.")
    schedule = _write(MaintenanceSchedule, [kept])[kept["schedule_id"]]
    due = {item["asset_id"]: date.fromisoformat(item["next_due"]) for item in row.data["items"]}
    assets = _in_use(due)
    busy = {i for (i,) in db.session.query(AssetMaintenance.asset_id).filter(AssetMaintenance.asset_id.in_(due))} if due else set()
    # An item maintained while the schedule was in the Archive is due again from that maintenance.
    since = rules._latest(list(due), MaintenanceRecord.created_at > row.deleted_at) if due else {}
    for asset in assets:
        if asset.asset_id not in busy:
            day, done = due[asset.asset_id], since.get(asset.asset_id)
            db.session.add(AssetMaintenance(
                asset_id=asset.asset_id, schedule_id=schedule.schedule_id, updated_by=user.id,
                next_due=max(day, rules.next_date(done, schedule.interval_months)) if done else day))
    return _elsewhere(len(busy), "on another maintenance")


def _restore_record(row, user):
    from services.lab_custodian import asset_maintenance as rules
    kept = row.data["record"]
    if not _locked([kept["asset_id"]]):
        raise ArchiveError(f"Property {row.data['number']} is no longer in IT Equipment Management.")
    record = _write(MaintenanceRecord, [kept])[kept["record_id"]]
    rules.redo_record(record, row.data["change"], user)
    return ""


def _locked(ids):
    return (ItAsset.query.filter(ItAsset.asset_id.in_(list(ids))).order_by(ItAsset.asset_id)
            .with_for_update().populate_existing().all()) if ids else []


def _in_use(ids):
    """_locked without the items condemned meanwhile: they stay in Equipment Disposal."""
    from services.lab_custodian import equipment_disposal
    return [asset for asset in _locked(ids) if asset.asset_id not in equipment_disposal.ids()]


# ------------------------------------------------------------------ deleting permanently
def purge(row):
    """Returns the files to remove once the caller commits: the copy of a laboratory's imported file, unless a laboratory
    has that number again."""
    from services.lab_custodian.laboratories import lab_file
    files = []
    if row.kind == LABORATORY:
        lab_id = row.data["laboratory"]["lab_id"]
        path = lab_file(lab_id) if db.session.get(Laboratory, lab_id) is None else None
        files = [path] if path else []
    audit.log_event(PURGED[row.kind], category="USER", remarks=f"{label(row)} was permanently deleted")
    db.session.delete(row)
    return files
