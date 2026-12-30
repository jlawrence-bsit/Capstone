"""The cleaning schedules that are set by themselves (IT Maintenance, Laboratory Custodian): PCs and Macs every week,
printers every three months, air conditioners every six months.

Each kind has one schedule for every acquisition date ("PC Cleaning – Mar 6, 2025"; the year alone when the files give no more),
and Macs are never with the other PCs. A PC or Mac has one only while it is in a laboratory: it gets it when it is assigned to one,
and leaves it when it is taken out (follows_laboratories). Printers and air conditioners get theirs with their import.

The files say when an item was acquired but not when it was cleaned, so its dates are counted from its acquisition date: every
interval since then, up to the first one that is today or later, which is its next due date. The earlier ones are worked out when
a page shows them (dates_of) and are never saved as maintenance done: nobody recorded any. From the first real record on, the
next date follows the records (asset_maintenance.save_records).

They are ordinary schedules: their name, interval and items can be changed, or they can be deleted. New items join the schedule
of their acquisition date, or get a new one. An item that the inventory has already (matched by its Property Number,
asset_imports.Index) keeps its schedule, its next date and its records, whatever its new file says; one taken off by a person stays off.
"""
import re
from collections import Counter
from datetime import date, timedelta
from functools import wraps

from flask import current_app, request
from flask_login import current_user
from sqlalchemy import text

from database.connection import db
from database.models import AdminActivityLog, AssetMaintenance, ItAsset, ItAssetImport, MaintenanceRecord, MaintenanceSchedule, utcnow
from services.lab_custodian import asset_maintenance as rules
from services.lab_custodian import it_assets, laboratories, pc_distribution, serviceable_life_reminders
from services.shared import audit

PC, MAC, PRINTER, AIRCON = "PC", "Mac", "Printer", "Air Conditioner"  # as laboratories.item_type names them; a Mac is a PC there
KINDS = {  # kind: (name of its schedules, before their date; interval)
    PC: ("PC Cleaning", -1),
    MAC: ("Mac Cleaning", -1),
    PRINTER: ("Printer Cleaning", 3),
    AIRCON: ("Air Conditioner Cleaning", 6),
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
    """{kind: [(asset id, its schedule or None)]} of the items that get a cleaning schedule: a PC or Mac only in a laboratory."""
    from services.lab_custodian import asset_imports
    A, M, found = ItAsset, AssetMaintenance, {kind: [] for kind in KINDS}
    rows = (db.session.query(A.asset_id, A.property_number, A.description, A.first_import_id, A.last_import_id, M.schedule_id)
            .outerjoin(M, M.asset_id == A.asset_id).order_by(A.asset_id).all())
    kinds = asset_imports.types_of(rows)
    pcs = [row for row in rows if kinds[row.asset_id] == PC]
    inside, macs = laboratories.asset_numbers_in_labs() if pcs else (), pc_distribution._macs(pcs)
    for row in rows:
        kind = kinds[row.asset_id]
        if kind in found and (kind != PC or row.property_number in inside):
            found[MAC if row.asset_id in macs else kind].append((row.asset_id, row.schedule_id))
    return found


def _by_name(kind, ids):
    """{the name of their schedule: [(asset id, the date to count from or None)]}: one for each acquisition date, the earliest first."""
    assets = ItAsset.query.filter(ItAsset.asset_id.in_(ids)).order_by(ItAsset.asset_id).all() if ids else []
    dates, groups = _acquired(assets), {}
    for asset in assets:
        days = dates[asset.asset_id]
        year_only = len(days) == 1 and asset.acquisition_year is not None  # then January 1 of the year is all there is
        when = "" if not days else f" – {days[0].year}" if year_only else f" – {rules.day_text(days[0])}"
        groups.setdefault((days[0] if days else date.max, KINDS[kind][0] + when), []).append((asset.asset_id, next(iter(days), None)))
    return {name: items for (_, name), items in sorted(groups.items())}


def _finder():
    """A function that gives the id of the schedule with a name, or with the name it was given since (asset_maintenance.save_schedule
    writes the renames in the Activity Logs); None when there is none."""
    ids = {name.lower(): id_ for id_, name in db.session.query(MaintenanceSchedule.schedule_id, MaintenanceSchedule.name)}
    Log, renames = AdminActivityLog, []
    for (remarks,) in db.session.query(Log.remarks).filter(
            Log.action == "MAINTENANCE_SCHEDULE_UPDATED", Log.remarks.contains(" (was “", autoescape=True)).order_by(Log.created_at):
        found = re.match(r"Maintenance schedule “(.+)” \(was “(.+)”\), every ", remarks)
        if found:
            renames.append((found[2].lower(), found[1].lower()))

    def find(name):
        name = name.lower()
        if name in ids:
            return ids[name]
        for old, new in renames:
            name = new if old == name else name
        return ids.get(name)
    return find


def _add_schedule(name, interval, user):
    schedule = MaintenanceSchedule(name=name, interval_months=interval, updated_by=user.id)
    db.session.add(schedule)
    db.session.flush()
    audit.log_event("MAINTENANCE_SCHEDULE_CREATED", category="USER", actor_id=user.id, remarks=
                    f"Maintenance schedule “{name}”, {rules.every(interval).lower()}, was added automatically")
    return schedule


def _lock():
    db.session.execute(text("SELECT pg_advisory_xact_lock(hashtext('cleaning_schedules'))"))


def waiting():
    """{kind: how many} items without a schedule whose acquisition date has none either: imported before this was automatic, or their
    schedule was deleted."""
    find, found = _finder(), {}
    for kind, items in _inventory().items():
        free = [asset for asset, schedule in items if schedule is None]
        count = sum(len(group) for name, group in _by_name(kind, free).items() if find(name) is None)
        if count:
            found[kind] = count
    return found


def set_up(user, new=None):
    """Give the items without one their cleaning schedule, that of their acquisition date. new: the ids that were just imported or
    assigned to a laboratory; None: a person asked, for those that waiting() counts. Returns {name of the schedule: items added}.
    The caller commits."""
    _lock()
    find, today, done = _finder(), it_assets.today(), {}
    every = dict(db.session.query(MaintenanceSchedule.schedule_id, MaintenanceSchedule.interval_months))
    for kind, items in _inventory().items():
        free = [asset for asset, schedule in items if schedule is None and (new is None or asset in new)]
        if not free:
            continue
        # A new schedule takes over the interval that more than half of the kind follows: a person may have changed it.
        followed = Counter(every[schedule] for _, schedule in items if schedule)
        most = followed.most_common(1)
        interval = most[0][0] if most and most[0][1] * 2 > followed.total() else KINDS[kind][1]
        if interval < 0 and not rules.weeks_ready():
            continue
        for name, group in _by_name(kind, free).items():
            schedule_id = find(name)
            if schedule_id is not None and new is None:
                continue  # taken off by a person
            assets, have = rules.lock([asset for asset, _ in group])
            assets = [asset for asset in assets if asset.asset_id not in have]
            if not assets:
                continue
            schedule = db.session.get(MaintenanceSchedule, schedule_id) if schedule_id else _add_schedule(name, interval, user)
            starts, last = dict(group), rules._latest([asset.asset_id for asset in assets])
            for asset in assets:
                due = next_due(starts[asset.asset_id] or today, schedule.interval_months, today)
                if last.get(asset.asset_id):  # maintained before, and back in a laboratory
                    after = rules.next_date(last[asset.asset_id], schedule.interval_months)
                    due = after if after >= today else due
                db.session.add(AssetMaintenance(asset_id=asset.asset_id, schedule_id=schedule.schedule_id, next_due=due,
                                                updated_at=utcnow(), updated_by=user.id))
            db.session.flush()
            audit.log_event("ASSET_MAINTENANCE_ASSIGNED", category="USER", actor_id=user.id, remarks=
                            f"{rules._items_text(assets)} {'were' if len(assets) != 1 else 'was'} put on the maintenance schedule “{schedule.name}” "
                            "automatically, counted from the acquisition date")
            done[schedule.name] = len(assets)
    return done


def after_import(record, user):
    """set_up() for an import that was just saved. A problem here never stops the import."""
    try:
        laboratories.forget_records()
        with db.session.begin_nested():
            return set_up(user, {id_ for (id_,) in db.session.query(ItAsset.asset_id).filter_by(first_import_id=record.import_id)})
    except Exception:  # noqa: BLE001
        current_app.logger.exception("The cleaning schedules of an import could not be set.")
        return {}


# ------------------------------------------------------------------ the PCs that come into a laboratory, or leave it
def _leave(user):
    """Take the PCs in no laboratory off their schedules; their records stay. A schedule set by itself goes with its last item.
    Returns how many."""
    pcs = ItAsset.query.join(AssetMaintenance, AssetMaintenance.asset_id == ItAsset.asset_id).order_by(ItAsset.asset_id).all()
    out = rules.unplaced(pcs)
    if not out:
        return 0
    assets, items = rules.lock(out)
    left = {item.schedule_id for item in items.values()}
    for item in items.values():
        db.session.delete(item)
    db.session.flush()
    audit.log_event("ASSET_MAINTENANCE_ASSIGNED", category="USER", actor_id=user.id, remarks=
                    f"{rules._items_text(assets)} {'were' if len(assets) != 1 else 'was'} taken off the maintenance schedule automatically: "
                    "in no laboratory")
    _drop_empty(left, user)
    return len(items)


def _drop_empty(schedule_ids, user):
    """Delete those of these schedules that have no items left and are still as they were set by themselves."""
    for schedule in MaintenanceSchedule.query.filter(MaintenanceSchedule.schedule_id.in_(schedule_ids)).all():
        same = any(re.fullmatch(re.escape(name) + r"(?: – .+| \d+)?", schedule.name) and schedule.interval_months == interval
                   for name, interval in KINDS.values())
        if same and not rules.items_on(schedule.schedule_id):
            audit.log_event("MAINTENANCE_SCHEDULE_DELETED", category="USER", actor_id=user.id, remarks=
                            f"Maintenance schedule “{schedule.name}” was deleted automatically: it had no items left")
            db.session.delete(schedule)
    db.session.flush()


def follows_laboratories(view):
    """For the pages whose Save can put PCs in a laboratory or take them out: afterwards those that came in get their cleaning
    schedule, and those in no laboratory leave theirs. Saved apart: a problem here never undoes what the page saved."""
    @wraps(view)
    def saved(*args, **kwargs):
        if request.method != "POST" or not serviceable_life_reminders.is_custodian(current_user):
            return view(*args, **kwargs)
        before = set(laboratories.asset_numbers_in_labs())
        laboratories.forget_records()  # the page reads them itself, after its changes
        response = view(*args, **kwargs)
        try:
            db.session.rollback()  # what the page did not save stays unsaved
            laboratories.forget_records()
            came = set(laboratories.asset_numbers_in_labs()) - before
            changed = _leave(current_user)
            if came:
                changed += sum(set_up(current_user, {id_ for (id_,) in db.session.query(ItAsset.asset_id).filter(
                    ItAsset.property_number.in_(came))}).values())
            if changed:
                db.session.commit()
                from services.lab_custodian import maintenance_reminders
                maintenance_reminders.refresh(current_user)
        except Exception:  # noqa: BLE001
            db.session.rollback()
            current_app.logger.exception("The cleaning schedules could not follow the laboratories.")
        return response
    return saved


def separate(user):
    """Once, for the schedules that were set before each acquisition date had its own ("PC Cleaning", "PC Cleaning 2"): their items go to
    the schedule of their date with the same next due date, Macs apart, and the PCs in no laboratory leave. The maintenance records
    stay. Returns {name of the schedule: items moved to it}. The caller commits."""
    _lock()
    laboratories.forget_records()
    _leave(user)
    old = {s.schedule_id: s for s in MaintenanceSchedule.query.all()
           if any(re.fullmatch(re.escape(name) + r"(?: \d+)?", s.name) for name, _ in KINDS.values())}
    find, done = _finder(), {}
    for kind, items in _inventory().items():
        for from_id, schedule in old.items():
            for name, group in _by_name(kind, [asset for asset, on in items if on == from_id]).items():
                to_id = find(name)
                if to_id == from_id:
                    continue  # no acquisition date
                to = db.session.get(MaintenanceSchedule, to_id) if to_id else _add_schedule(name, schedule.interval_months, user)
                find = _finder()
                assets, rows = rules.lock([asset for asset, _ in group])
                for row in rows.values():
                    row.schedule_id, row.updated_at, row.updated_by = to.schedule_id, utcnow(), user.id
                db.session.flush()
                audit.log_event("ASSET_MAINTENANCE_ASSIGNED", category="USER", actor_id=user.id, remarks=
                                f"{rules._items_text(assets)} {'were' if len(assets) != 1 else 'was'} put on the maintenance schedule “{to.name}” "
                                "automatically, by acquisition date")
                done[to.name] = done.get(to.name, 0) + len(rows)
    _drop_empty(set(old), user)
    return done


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
