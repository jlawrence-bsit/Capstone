"""The cleaning schedules that an import sets by itself (Asset Maintenance, Laboratory Custodian): PCs every week,
printers every three months, air conditioners every six months.

The files say when an item was acquired but not when it was cleaned, so its dates are counted from its acquisition date: every
interval since then, up to the first one that is today or later, which is its next due date. The earlier ones are worked out when
a page shows them (dates_of) and are never saved as maintenance done: nobody recorded any. From the first real record on, the
next date follows the records (asset_maintenance.save_records).

They are ordinary schedules: their name, interval, work and items can be changed, or they can be deleted. Once a kind has its
schedule, the items that are new with an import get a schedule of their own ("PC Cleaning 2"), with the same interval: they were
acquired at another time, and the schedules that are followed already stay as they are. An item that the inventory has already (matched
by its Property Number, asset_imports.Index) keeps its schedule, its next date and its records, whatever its new file says; one taken
off by a person stays off.
"""
import re
from collections import Counter
from datetime import date, timedelta

from flask import current_app
from sqlalchemy import text

from database.connection import db
from database.models import AdminActivityLog, AssetMaintenance, ItAsset, ItAssetImport, MaintenanceRecord, MaintenanceSchedule, utcnow
from services.lab_custodian import asset_maintenance as rules
from services.lab_custodian import it_assets, laboratories, pc_distribution
from services.shared import audit

PC, PRINTER, AIRCON = "PC", "Printer", "Air Conditioner"  # as laboratories.item_type names them
KINDS = {  # kind: (name of its schedule, interval, work to do)
    PC: ("PC Cleaning", -1, "Clean the system unit, monitor, keyboard and mouse\nCheck the cables and connections"),
    PRINTER: ("Printer Cleaning", 3, "Clean the outside, the paper tray and the rollers\nClean the print head and check the ink or toner\nPrint a test page"),
    AIRCON: ("Air Conditioner Cleaning", 6, "Clean the filters\nClean the indoor and outdoor units\nCheck the drain and the cooling"),
}


# ------------------------------------------------------------------ the dates, without the database
def nth(start, interval, n):
    """The date n intervals after the start. Months are counted from the start itself, so Jan 31 stays the last day of a month."""
    return start + timedelta(weeks=-interval * n) if interval < 0 else rules.add_months(start, interval * n)


def _first_on(start, interval, day):
    """The number of the first date that is on that day or later (the acquisition itself is not one)."""
    passed = (day - start).days // (-interval * 7) if interval < 0 else ((day.year - start.year) * 12 + day.month - start.month) // interval
    n = max(1, passed)
    while nth(start, interval, n) < day:
        n += 1
    return n


def next_due(start, interval, today):
    return nth(start, interval, _first_on(start, interval, today))


def dates_before(start, interval, day):
    """Every date counted from the start that is before that day, the earliest first."""
    return [nth(start, interval, n) for n in range(1, _first_on(start, interval, day))]


# ------------------------------------------------------------------ the items
def _acquired(assets):
    """{asset id: its possible acquisition dates}: the full dates of its files, the first file's first, then January 1 of its year for
    when only the year is known."""
    came = {n for a in assets for n in (a.first_import_id, a.last_import_id) if n}
    found = {a.asset_id: [] for a in assets}
    for record in ItAssetImport.query.filter(ItAssetImport.import_id.in_(came)).order_by(
            ItAssetImport.imported_at, ItAssetImport.import_id) if came else ():
        for asset_id, day in pc_distribution.import_dates(record).items():
            if asset_id in found:
                found[asset_id].append(day)
    for asset in assets:
        year = asset.acquisition_year
        found[asset.asset_id] = [day for day in found[asset.asset_id] if year in (None, day.year)] + ([date(year, 1, 1)] if year else [])
    return found


def _counted_from(days, interval, due):
    """The one of its possible acquisition dates that an item's due date was counted from: a later file may give it another date, which
    changes nothing for it. None when the due date was counted from none of them (a record, or a date a person chose)."""
    return next((day for day in days if next_due(day, interval, due) == due), None)


def _inventory():
    """{kind: [(asset id, its schedule or None)]} of the items that get a cleaning schedule."""
    from services.lab_custodian import asset_imports
    A, M, found = ItAsset, AssetMaintenance, {kind: [] for kind in KINDS}
    rows = (db.session.query(A.asset_id, A.description, A.first_import_id, A.last_import_id, M.schedule_id)
            .outerjoin(M, M.asset_id == A.asset_id).order_by(A.asset_id).all())
    kinds = {row.asset_id: laboratories.item_type(row.description) for row in rows}
    # The description does not say it surely: the file may, in its Item, Type, Brand or Model column.
    unsure = [row for row in rows if kinds[row.asset_id] in ("Other", "Scanner", "Access Point")
              or kinds[row.asset_id] == PRINTER and not laboratories.printers.is_model(row.description)]
    said = asset_imports.names_of(unsure)
    for row in rows:
        kind = laboratories.item_type(row.description, said[row.asset_id]) if row.asset_id in said else kinds[row.asset_id]
        if kind in found:
            found[kind].append((row.asset_id, row.schedule_id))
    return found


def _schedule_id(kind, items, names):
    """The schedule of a kind: the one with its name, or with the name it was given since; else the one that more than half of its
    items follow (a person made it). names: {name in small letters: schedule id}."""
    for name in (KINDS[kind][0], _renamed(KINDS[kind][0])):
        if name.lower() in names:
            return names[name.lower()]
    most = Counter(schedule for _, schedule in items if schedule).most_common(1)
    return most[0][0] if most and most[0][1] * 2 > len(items) else None


def _renamed(name):
    """The name a schedule has now, from the renames in the Activity Logs (asset_maintenance.save_schedule)."""
    Log = AdminActivityLog
    for (remarks,) in db.session.query(Log.remarks).filter(
            Log.action == "MAINTENANCE_SCHEDULE_UPDATED", Log.remarks.contains(" (was “", autoescape=True)).order_by(Log.created_at):
        found = re.match(r"Maintenance schedule “(.+)” \(was “(.+)”\), every ", remarks)
        if found and found[2].lower() == name.lower():
            name = found[1]
    return name


def _next_name(name, names):
    """"PC Cleaning 2", "PC Cleaning 3": the first one that no schedule has."""
    n = 2
    while f"{name[:140]} {n}".lower() in names:
        n += 1
    return f"{name[:140]} {n}"


def _names():
    return {name.lower(): id_ for id_, name in db.session.query(MaintenanceSchedule.schedule_id, MaintenanceSchedule.name)}


def waiting():
    """{kind: how many} of the kinds that have items but no schedule yet: imported before this was automatic, or its schedule was deleted."""
    names, found = _names(), {}
    for kind, items in _inventory().items():
        free = sum(schedule is None for _, schedule in items)
        if free and _schedule_id(kind, items, names) is None:
            found[kind] = free
    return found


def set_up(user, new=None):
    """Give the PCs, printers and air conditioners their cleaning schedules. new: the ids an import added; when their kind already has a
    schedule, only those get one, of their own (None: a person asked, for every item without one). Returns
    {name of the schedule: items added}. The caller commits."""
    db.session.execute(text("SELECT pg_advisory_xact_lock(hashtext('cleaning_schedules'))"))
    names, today, done = _names(), it_assets.today(), {}
    for kind, items in _inventory().items():
        name, interval, tasks = KINDS[kind]
        if interval < 0 and not rules.weeks_ready():
            continue
        schedule_id = _schedule_id(kind, [one for one in items if one[0] not in (new or ())], names)
        ids = [asset for asset, schedule in items if schedule is None and (schedule_id is None or new is None or asset in new)]
        if not ids:
            continue
        if schedule_id is not None and new is not None:  # the followed schedule is not touched: only its interval and work are taken over
            followed = db.session.get(MaintenanceSchedule, schedule_id)
            name, interval, tasks, schedule_id = _next_name(followed.name, names), followed.interval_months, followed.tasks, None
        if schedule_id is None:
            schedule = MaintenanceSchedule(name=name, interval_months=interval, tasks=tasks, updated_by=user.id)
            db.session.add(schedule)
            db.session.flush()
            audit.log_event("MAINTENANCE_SCHEDULE_CREATED", category="USER", remarks=
                            f"Maintenance schedule “{name}”, {rules.every(interval).lower()}, was added automatically")
        else:
            schedule = db.session.get(MaintenanceSchedule, schedule_id)
        assets, have = rules.lock(ids)
        assets = [asset for asset in assets if asset.asset_id not in have]
        since = _acquired(assets)
        for asset in assets:
            start = next(iter(since[asset.asset_id]), None)
            db.session.add(AssetMaintenance(
                asset_id=asset.asset_id, schedule_id=schedule.schedule_id, updated_at=utcnow(), updated_by=user.id,
                next_due=next_due(start or today, schedule.interval_months, today)))
        if assets:
            db.session.flush()
            audit.log_event("ASSET_MAINTENANCE_ASSIGNED", category="USER", remarks=
                            f"{rules._items_text(assets)} {'were' if len(assets) != 1 else 'was'} put on the maintenance schedule “{schedule.name}” "
                            "automatically, counted from the acquisition date")
            done[schedule.name] = len(assets)
    return done


def after_import(record, user):
    """set_up() for an import that was just saved. A problem here never stops the import."""
    try:
        with db.session.begin_nested():
            return set_up(user, {id_ for (id_,) in db.session.query(ItAsset.asset_id).filter_by(first_import_id=record.import_id)})
    except Exception:  # noqa: BLE001
        current_app.logger.exception("The cleaning schedules of an import could not be set.")
        return {}


def recount(items, old, new):
    """The interval of a schedule was changed: its items never maintained whose date was counted from their acquisition date are counted
    again with the new one. A date that a person chose stays. items: AssetMaintenance rows."""
    assets = ItAsset.query.filter(ItAsset.asset_id.in_([item.asset_id for item in items])).all() if items else []
    since, today = _acquired(assets), it_assets.today()
    for item in items:
        start = _counted_from(since.get(item.asset_id, ())[:1], old, item.next_due)  # not a date that only looks counted
        if start:
            item.next_due = next_due(start, new, today)


# ------------------------------------------------------------------ one item: all its dates
def dates_of(asset):
    """(the acquisition date, whether only its year is known, the dates that passed without a record, newest first) of an item on a
    schedule; None when it has no schedule or acquisition date. They end where its records begin."""
    item = db.session.get(AssetMaintenance, asset.asset_id)
    days = _acquired([asset])[asset.asset_id] if item else []
    if not days:
        return None
    start = _counted_from(days, item.schedule.interval_months, item.next_due) or days[0]
    first = (MaintenanceRecord.query.filter_by(asset_id=asset.asset_id)
             .order_by(MaintenanceRecord.done_on, MaintenanceRecord.record_id).first())
    until = min([item.next_due] + ([first.done_on, first.due_on or first.done_on] if first else []))
    known = (start.month, start.day) != (1, 1) or bool(_full_date(asset))
    return start, not known, dates_before(start, item.schedule.interval_months, until)[::-1]


def _full_date(asset):
    from services.lab_custodian import asset_imports
    return asset_imports.acquired_on(asset)


def timeline(asset):
    """Every date of an item, newest first: [{"due", "record"}]. Without a record: a scheduled date that passed and was not recorded."""
    counted = dates_of(asset)
    records = (MaintenanceRecord.query.filter_by(asset_id=asset.asset_id)
               .order_by(MaintenanceRecord.done_on.desc(), MaintenanceRecord.record_id.desc()).all())
    return [{"due": r.due_on, "record": r} for r in records] + [{"due": day, "record": None} for day in (counted[2] if counted else ())]
