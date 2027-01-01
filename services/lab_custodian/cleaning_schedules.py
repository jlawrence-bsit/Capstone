"""The equipment that is maintained automatically (IT Maintenance > Scheduling, Laboratory Custodian).

A row of Scheduling is a schedule: the name of the equipment (Windows PC, Mac PC, Printer, Air Conditioner, or any other word, "Projector") and its
interval. An item goes on the schedule of its equipment as soon as it is imported; a PC only when it is assigned to a laboratory,
and it leaves it when it is taken out (follows_laboratories). Mac PCs are never with the Windows PCs. The first schedules are the usual ones
(DEFAULTS); one that a person deletes does not come back.

The files say when an item was acquired but not when it was cleaned, so its dates are counted from its own acquisition date: every
interval since then, up to the first one that is today or later, which is its next due date. The earlier ones are worked out when
a page shows them (dates_of) and are never saved as maintenance done: nobody recorded any. From the first real record on, the
next date follows the records (asset_maintenance.save_records).

An item that the inventory has already (matched by its Property Number, asset_imports.Index) keeps its schedule, its next date and its
records, whatever its new file says; one put on another schedule, or taken off, by a person stays so.
"""
import re
from datetime import date, timedelta
from functools import wraps

from flask import current_app, request
from flask_login import current_user
from sqlalchemy import text

from database.connection import db
from database.models import AssetMaintenance, DeletedRecord, ItAsset, ItAssetImport, MaintenanceRecord, MaintenanceSchedule, utcnow
from services.lab_custodian import asset_maintenance as rules
from services.lab_custodian import equipment_disposal, it_assets, laboratories, pc_distribution, serviceable_life_items, serviceable_life_reminders
from services.shared import audit, deleted_records
from services.shared.archive import MAINTENANCE

PC, MAC = laboratories.WINDOWS_PC, laboratories.MAC_PC  # both are a "PC" for laboratories.item_type
PRINTER, AIRCON = "Printer", "Air Conditioner"
DEFAULTS = {PC: -1, MAC: -1, PRINTER: 3, AIRCON: 6}  # {name: interval} of the first schedules
_OTHER_NAMES = ((MAC, r"(?:apple )?(?:i-?mac|mac(?:intosh)?)(?: (?:mini|studio|pro|pc|desktop|computer))?s?"),
                (PC, r"windows|(?:windows )?(?:(?:desktop )?computers?|desktops?|pcs?)"))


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


# ------------------------------------------------------------------ the schedules and what each is for
def named(name):
    """The name of the schedule of the equipment that a name means: Aircon -> Air Conditioner, PC Cleaning -> Windows PC. Another word stays."""
    name = " ".join((name or "").split())
    plain = re.sub(r"(?i)(?:\s+(?:cleaning|maintenance))+$", "", rules.kind_of(name))
    for kind, pattern in _OTHER_NAMES:
        if re.fullmatch(pattern, plain, re.I):
            return kind
    kind = serviceable_life_items.canonical(plain) if plain else ""
    return PC if kind == serviceable_life_items.PC else kind  # CPU, System Unit


def _old(schedule):
    """Whether it was made before: "PC Cleaning", "PC", or another name that a person gave it."""
    return named(schedule.name) != schedule.name


def schedules():
    """{name: its schedule}. Of those that were made before for one kind of equipment (one for each date): the one with the most items."""
    items = dict(db.session.query(AssetMaintenance.schedule_id, db.func.count()).group_by(AssetMaintenance.schedule_id))
    found = {}
    for s in sorted(MaintenanceSchedule.query, key=lambda s: (_old(s), -items.get(s.schedule_id, 0), s.schedule_id)):
        found.setdefault(named(s.name), s)
    return found


def _missing(found):
    """{name: interval} of the first schedules that are not saved yet: all of them before there is any, or those that the schedules
    made before ("PC Cleaning") did not have. One that a person deleted does not come back."""
    before = any(map(_old, found.values())) and not any(s.name in (*DEFAULTS, "PC", "Mac") for s in found.values())
    if not before and (found or deleted_records.ready() and DeletedRecord.query.filter_by(kind=MAINTENANCE).first()):
        return {}
    pc = found[PC].interval_months if PC in found else DEFAULTS[PC]
    return {name: pc if name == MAC else interval for name, interval in DEFAULTS.items()
            if name not in found and (interval > 0 or rules.weeks_ready())}


def plan():
    """[(name, interval, whether it is saved as it is shown)] of the schedules, in the order of rules.kind_order."""
    found = schedules()
    rows = [(name, s.interval_months, not _old(s)) for name, s in found.items()] + [(name, n, False) for name, n in _missing(found).items()]
    return sorted(rows, key=lambda row: rules.kind_order(row[0]))


def _members(names):
    """{name: [(asset id, the id of the schedule it is on or None)]}: the items that each of these schedules is for. A PC only in
    a laboratory. An item belongs to the longest other word in its name, else to its kind."""
    from services.lab_custodian import asset_imports
    A, M, found = ItAsset, AssetMaintenance, {name: [] for name in names}
    rows = (db.session.query(A.asset_id, A.property_number, A.description, A.first_import_id, A.last_import_id, M.schedule_id)
            .outerjoin(M, M.asset_id == A.asset_id).filter(equipment_disposal.in_use()).order_by(A.asset_id).all())
    kinds, known = asset_imports.types_of(rows), {MAC, *(label for label, _ in serviceable_life_items.known_kinds())}
    words = [(serviceable_life_items._word(name), name) for name in sorted(names, key=len, reverse=True) if name not in known]
    pcs = [row for row in rows if kinds[row.asset_id] == serviceable_life_items.PC]
    inside, macs = laboratories.asset_numbers_in_labs() if pcs else (), pc_distribution._macs(pcs)
    for row in rows:
        name = kinds[row.asset_id]
        if name == serviceable_life_items.PC:
            name = None if row.property_number not in inside else MAC if row.asset_id in macs else PC
        elif words:
            head = laboratories._head(row.description)
            name = next((other for word, other in words if word.search(head)), name)
        if name in found:
            found[name].append((row.asset_id, row.schedule_id))
    return found


def _lock():
    db.session.execute(text("SELECT pg_advisory_xact_lock(hashtext('cleaning_schedules'))"))


def first_due(assets, interval):
    """{asset id: when it is due on a schedule it is put on}: counted from its acquisition date (today without one), or from its last
    maintenance when that comes to today or later."""
    today, dates, last = it_assets.today(), _acquired(assets), rules._latest([asset.asset_id for asset in assets])
    found = {}
    for asset in assets:
        found[asset.asset_id] = next_due(next(iter(dates[asset.asset_id]), today), interval, today)
        if last.get(asset.asset_id):
            after = rules.next_date(last[asset.asset_id], interval)
            if after >= today:
                found[asset.asset_id] = after
    return found


def _put(ids, schedule, user, keep_due=False):
    """Put items on a schedule, due from their acquisition date or their last maintenance. keep_due: they stay due when they were.
    Returns how many."""
    assets, have = rules.lock(ids)
    assets = [asset for asset in assets if getattr(have.get(asset.asset_id), "schedule_id", None) != schedule.schedule_id]
    if not assets:
        return 0
    by, first = user.id, first_due(assets, schedule.interval_months)
    for asset in assets:
        item = have.get(asset.asset_id)
        due = item.next_due if item is not None and keep_due else first[asset.asset_id]
        if item is None:
            item = AssetMaintenance(asset_id=asset.asset_id, schedule_id=schedule.schedule_id, next_due=due)
            db.session.add(item)
        item.schedule_id, item.next_due, item.updated_at, item.updated_by = schedule.schedule_id, due, utcnow(), by
    db.session.flush()
    audit.log_event("ASSET_MAINTENANCE_ASSIGNED", category="USER", actor_id=user.id, remarks=
                    f"{rules._items_text(assets)} {'were' if len(assets) != 1 else 'was'} put on the maintenance schedule “{schedule.name}” automatically")
    return len(assets)


def _save(schedule, name, interval, user):
    return rules.save_schedule(schedule, {"name": name, "length": str(abs(interval)), "unit": "weeks" if interval < 0 else "months"}, user)


def prepare(user):
    """Save the first schedules, once. Those made before for one kind of equipment ("PC Cleaning", one for each date) become its one
    schedule: their items go on being due when they were, Mac PCs go apart, and the PCs in no laboratory leave. Returns the names added."""
    _lock()
    found = schedules()
    missing = _missing(found)
    old = [s for s in MaintenanceSchedule.query if _old(s)]
    for s in old:
        keep = found[named(s.name)]
        if s is not keep:
            _put(rules.ids_on(s.schedule_id), keep, user, keep_due=True)
            audit.log_event("MAINTENANCE_SCHEDULE_DELETED", category="USER", actor_id=user.id, remarks=
                            f"Maintenance schedule “{s.name}” was joined with “{named(s.name)}”")
            db.session.delete(s)
    db.session.flush()
    for name, s in found.items():
        if s in old:
            _save(s, name, s.interval_months, user)
    for name, interval in missing.items():
        found[name] = _save(None, name, interval, user)[0]
    if old:
        _leave(user)
        if MAC in found and PC in found:
            on_pc = found[PC].schedule_id
            _put([asset for asset, on in _members([MAC])[MAC] if on == on_pc], found[MAC], user, keep_due=True)
    return set(missing)


def waiting():
    """{name: how many} items without a schedule that one of the first schedules is for, while it is not saved yet."""
    names = list(_missing(schedules()))
    found = {name: sum(on is None for _, on in items) for name, items in (_members(names) if names else {}).items()}
    return {name: n for name, n in found.items() if n}


def set_up(user, new=()):
    """Put the items of `new` (ids just imported, or assigned to a laboratory) that have no schedule on that of their equipment, and
    every item of the first schedules when these are saved only now. Returns {name: items added}. The caller commits."""
    made, found, done = prepare(user), schedules(), {}
    for name, items in _members(list(found)).items():
        free = [asset for asset, on in items if on is None and (name in made or asset in new)]
        if free:
            done[name] = _put(free, found[name], user)
    return done


# ------------------------------------------------------------------ the Scheduling page
def save(intervals, new, user):
    """intervals: {name: interval} of the rows. new: (name, interval) of the row to add, or None: every item it is for goes on it, except
    those that a person put on another schedule. Returns whether anything changed. The caller commits."""
    laboratories.forget_records()
    saved = lambda: {(s.schedule_id, s.name, s.interval_months) for s in MaintenanceSchedule.query}
    before = saved()
    set_up(user)
    changed, found = before != saved(), schedules()
    for name, interval in intervals.items():
        if name in found and interval != found[name].interval_months:  # one deleted meanwhile stays deleted
            _save(found[name], name, interval, user)
            changed = True
    if new and new[0] not in found:
        name, interval = new
        was = {asset: found[other].schedule_id for other, items in _members(list(found)).items() for asset, _ in items}
        schedule = _save(None, name, interval, user)[0]
        ids = [asset for asset, on in _members([*found, name])[name] if on is None or on == was.get(asset)]
        if ids:
            _put(ids, schedule, user)
        changed = True
    return changed


def remove(name, user):
    """Move a schedule to the Archive. Its items go to another one that is for them, else they have none; their records stay. Returns
    whether the Archive keeps it, or None when there is no such schedule."""
    laboratories.forget_records()
    set_up(user)
    schedule = schedules().get(name)
    if schedule is None:
        return None
    ids = set(rules.ids_on(schedule.schedule_id))
    kept = rules.delete_schedule(schedule, user)
    db.session.flush()
    set_up(user, ids)
    return kept


def after_import(record, user):
    """set_up() for an import that was just saved. A problem here never stops the import."""
    try:
        laboratories.forget_records()
        with db.session.begin_nested():
            return set_up(user, {id_ for (id_,) in db.session.query(ItAsset.asset_id).filter_by(first_import_id=record.import_id)})
    except Exception:  # noqa: BLE001
        current_app.logger.exception("The maintenance schedules of an import could not be set.")
        return {}


# ------------------------------------------------------------------ the PCs that come into a laboratory, or leave it
def _leave(user):
    """Take the PCs in no laboratory off their schedules; their records stay. Returns how many."""
    pcs = ItAsset.query.join(AssetMaintenance, AssetMaintenance.asset_id == ItAsset.asset_id).order_by(ItAsset.asset_id).all()
    out = rules.unplaced(pcs)
    if not out:
        return 0
    assets, items = rules.lock(out)
    for item in items.values():
        db.session.delete(item)
    db.session.flush()
    audit.log_event("ASSET_MAINTENANCE_ASSIGNED", category="USER", actor_id=user.id, remarks=
                    f"{rules._items_text(assets)} {'were' if len(assets) != 1 else 'was'} taken off the maintenance schedule automatically: "
                    "in no laboratory")
    return len(items)


def follows_laboratories(view):
    """For the pages whose Save can put PCs in a laboratory or take them out: afterwards those that came in get their maintenance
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
            if changed or came:
                db.session.commit()
                from services.lab_custodian import maintenance_reminders
                maintenance_reminders.refresh(current_user)
        except Exception:  # noqa: BLE001
            db.session.rollback()
            current_app.logger.exception("The maintenance schedules could not follow the laboratories.")
        return response
    return saved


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
