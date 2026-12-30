"""IT asset maintenance (Laboratory Custodian): which items need maintenance, how often, and what was done.

A schedule has a name and an interval in months or weeks. Both are kept in interval_months: 3 is every
3 months, -3 is every 3 weeks (next_date, every). An IT asset follows one schedule at most. Recording a
maintenance sets the item's next due date: the latest maintenance date plus the schedule's interval. The records keep the
schedule's name and the due date as they were, so changing or deleting a schedule never changes them.
"""
import calendar
import re
from datetime import date, timedelta

from flask import current_app, g, has_app_context
from sqlalchemy import Date, case, cast, false, func, or_, text
from sqlalchemy.orm import contains_eager, selectinload

from database.connection import db
from database.models import AdminActivityLog, AssetMaintenance, ItAsset, Laboratory, LabStation, MaintenanceRecord, MaintenanceSchedule, utcnow
from services.shared import audit, deleted_records, listing
from services.lab_custodian import it_assets, laboratories
from services.shared.filtering import count, equals, found, listed
from services.shared.neat_text import neat
from services.shared.search import best_first, matches_any

SOON_DAYS = 30
MAX_INTERVAL = 60  # weeks or months
UNITS = {"weeks": "Weeks", "months": "Months"}
MAX_ITEMS = 2000  # items in one form: all of a maintenance can be recorded together
LONGEST = 4000
MONITORED = {"overdue": "Overdue", "soon": "Due Soon", "ok": "Up to Date"}  # the items on a schedule
STATUSES = {**MONITORED, "none": "No Schedule"}
ITEM_STATES = {"overdue": "Overdue", "today": "Due Today", "soon": "Due Soon", "ok": "Up to Date"}  # the Status filter
PLAN_STATES = {**ITEM_STATES, "empty": "No Items"}
RECORD_SORTS = {"newest": "Newest first", "oldest": "Oldest first"}


# ------------------------------------------------------------------ dates and words
def add_months(day, months):
    """The same day some months later; the last day of a shorter month (Jan 31 + 1 month is Feb 28)."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def next_date(day, interval):
    return day + timedelta(weeks=-interval) if interval < 0 else add_months(day, interval)


def every(interval):
    if interval < 0:
        return "Every week" if interval == -1 else f"Every {-interval} weeks"
    months = interval
    if months % 12 == 0:
        return "Every year" if months == 12 else f"Every {months // 12} years"
    return "Every month" if months == 1 else f"Every {months} months"


def soon_days(interval=None):
    """How many days before its due date an item is "Due Soon": 30, or the last third of a shorter interval in weeks
    (2 days of a week), or it would be due soon from the day it was maintained."""
    return min(SOON_DAYS, -interval * 7 // 3) if interval and interval < 0 else SOON_DAYS


def status_of(next_due, on=None, interval=None):
    if next_due is None:
        return "none"
    left = (next_due - (on or it_assets.today())).days
    return "overdue" if left < 0 else "soon" if left <= soon_days(interval) else "ok"


def mark_class(next_due, on=None, interval=None):
    """The mark of a row or panel, as on the event schedule: red when due today or overdue, amber when due soon. It
    follows the due date only, so it stays until the maintenance is recorded (or the date is changed)."""
    on = on or it_assets.today()
    return "is-due-today" if next_due and next_due <= on else "is-due-soon" if status_of(next_due, on, interval) == "soon" else ""


def due_text(next_due, on=None):
    """"5 days overdue", "Due today", "In 12 days"; a date further away needs no count."""
    if next_due is None:
        return ""
    left = (next_due - (on or it_assets.today())).days
    days = f"{abs(left)} day{'s' if abs(left) != 1 else ''}"
    return f"{days} overdue" if left < 0 else "Due today" if left == 0 else f"In {days}" if left <= SOON_DAYS else ""


def days_left(next_due, on=None):
    """"1 day", "1,204 days": the days until a date that is still to come."""
    left = (next_due - (on or it_assets.today())).days
    return f"{left:,} day{'s' if left != 1 else ''}"


def day_text(day):
    return f"{day:%b} {day.day}, {day.year}" if day else ""


# ------------------------------------------------------------------ where the items are
def _lab_items():
    """[(laboratory id, name, the Property Numbers in it)], by the two links of Laboratory Management: put at a station,
    or named by a station's serial number. Kept for the rest of the request."""
    cached = getattr(g, "_maintenance_labs", None) if has_app_context() else None
    if cached is not None:
        return cached
    labs = Laboratory.query.options(selectinload(Laboratory.stations).selectinload(LabStation.assets)).order_by(
        laboratories._natural(Laboratory.name), Laboratory.lab_id).all()
    serials = {}
    for lab in labs:
        keys = laboratories.serial_columns(lab)
        serials[lab.lab_id] = {laboratories.plain_serial(laboratories.detail_of(s, k)) for s in lab.stations for k in keys} - {""}
    matched = laboratories.match_serials({s for found in serials.values() for s in found})
    result = [(lab.lab_id, lab.name, {matched[s] for s in serials[lab.lab_id] if s in matched}
               | {a.property_number for s in lab.stations for a in s.assets}) for lab in labs]
    if has_app_context():
        g._maintenance_labs = result
    return result


def any_location(schedule_id):
    """Whether an item of the maintenance has a Location (from its imported file). Without one, Location is not shown."""
    return db.session.query(ItAsset.asset_id).join(AssetMaintenance, AssetMaintenance.asset_id == ItAsset.asset_id).filter(
        AssetMaintenance.schedule_id == schedule_id, func.btrim(ItAsset.location) != "").first() is not None


# ------------------------------------------------------------------ the maintenances and their items
def list_filters(args, schedule_id):
    status = args.get("status", "")
    return {
        "q": args.get("q", "").strip()[:100],
        "status": status if status in ITEM_STATES else "",
        "condition": args.get("condition", "").strip()[:100],
        "location": args.get("location", "").strip()[:255],
        "schedule": schedule_id,
        "lab": args.get("lab", type=int),
    }


def _last_done():
    return (db.session.query(MaintenanceRecord.asset_id.label("asset_id"), func.max(MaintenanceRecord.done_on).label("last"))
            .group_by(MaintenanceRecord.asset_id).subquery())


def _soon_days_of(schedule_id):
    return soon_days(db.session.query(MaintenanceSchedule.interval_months).filter_by(schedule_id=schedule_id).scalar())


def _status_conditions(on, due, days):
    """days: how long before its date an item is due soon, as a number or as an SQL expression."""
    soon = on + timedelta(days=days) if isinstance(days, int) else cast(on, Date) + days
    return {"overdue": due < on, "today": due == on, "soon": (due > on) & (due <= soon), "ok": due > soon}


def _item_labs():
    """{laboratory id: query condition that the item is in it}."""
    return {str(lab_id): ItAsset.property_number.in_(numbers) for lab_id, _, numbers in _lab_items() if numbers}


def _by_laboratory():
    """The order of every list of items: laboratory by laboratory (Laboratory 2 before Laboratory 10), then the items in no
    laboratory by their Location; in each place those that are due first, then by Property Number."""
    A, labs = ItAsset, list(_item_labs().values())
    place = [case(*((inside, at) for at, inside in enumerate(labs)), else_=len(labs))] if labs else []
    outside = func.nullif(func.btrim(A.location), "")
    if labs:  # inside a laboratory the Location of the file says nothing
        outside = case((or_(*labs), None), else_=outside)
    return [*place, laboratories._natural(outside).asc().nulls_last(), AssetMaintenance.next_due.asc().nulls_last(), func.lower(A.property_number)]


def _items_of(filters):
    A, M = ItAsset, AssetMaintenance
    return db.session.query(A).select_from(M).join(A, A.asset_id == M.asset_id).filter(M.schedule_id == filters["schedule"])


def _item_conditions(filters, on):
    """The filters in use on the items of a maintenance: {name: query condition}."""
    A, used = ItAsset, {}
    if filters["q"]:
        used["q"] = matches_any(filters["q"], A.property_number, A.old_property_code, A.new_property_code, A.description,
                                A.location, A.accountable_person, among=_items_of(filters))
    if filters["status"]:
        used["status"] = _status_conditions(on, AssetMaintenance.next_due, _soon_days_of(filters["schedule"]))[filters["status"]]
    for key in ("condition", "location"):
        if filters[key]:
            used[key] = equals(getattr(A, key), filters[key])
    if filters["lab"]:
        used["lab"] = _item_labs().get(str(filters["lab"]), false())
    return used


def item_options(filters):
    """The choices of the dropdowns of a maintenance's items, with the items each one has. A laboratory without any of
    the items is left out."""
    A, M, on = ItAsset, AssetMaintenance, it_assets.today()
    n = count(_items_of(filters), _item_conditions(filters, on), {"status": _status_conditions(on, M.next_due, _soon_days_of(filters["schedule"])), "condition": A.condition,
                                                    "location": A.location, "lab": _item_labs()})
    labs = {str(lab_id): name for lab_id, name, _ in _lab_items() if str(lab_id) in n["lab"] or lab_id == filters["lab"]}
    return {"status": listed("All Statuses", ITEM_STATES, n["status"]),
            "condition": found("All Conditions", n["condition"], filters["condition"], "No Condition", text=neat),
            "location": found("All Locations", n["location"], filters["location"], "No Location", text=neat),
            "lab": listed("All Laboratories", labs, n["lab"])}


def items_query(filters=None, on=None, ids=None):
    """(IT asset, its AssetMaintenance or None, its schedule or None, last maintenance date or None): of the items of a
    maintenance that match the filters, or of the chosen ids whether they have a schedule or not."""
    A, M, S, last = ItAsset, AssetMaintenance, MaintenanceSchedule, _last_done()
    query = (db.session.query(A, M, S, last.c.last).outerjoin(M, M.asset_id == A.asset_id)
             .outerjoin(S, S.schedule_id == M.schedule_id).outerjoin(last, last.c.asset_id == A.asset_id))
    if ids is not None:
        return query.filter(A.asset_id.in_(ids)).order_by(*_by_laboratory())
    used = _item_conditions(filters, on or it_assets.today())
    return query.filter(M.schedule_id == filters["schedule"], *used.values()).order_by(*best_first(used), *_by_laboratory())


def pick_list(schedule=None):
    """The IT assets to choose the items of a schedule from, as items_query gives them: its own first, then those without a
    schedule, each by laboratory. An item of another schedule is not listed; it is moved from its own page or from that schedule.
    Nor is a PC in no laboratory: it is not maintained yet."""
    A, M, S, last = ItAsset, AssetMaintenance, MaintenanceSchedule, _last_done()
    query = (db.session.query(A, M, S, last.c.last).outerjoin(M, M.asset_id == A.asset_id)
             .outerjoin(S, S.schedule_id == M.schedule_id).outerjoin(last, last.c.asset_id == A.asset_id))
    mine = [case((M.schedule_id == schedule.schedule_id, 0), else_=1)] if schedule else []
    free = M.schedule_id.is_(None)
    found = query.filter(or_(free, M.schedule_id == schedule.schedule_id) if schedule else free).order_by(*mine, *_by_laboratory()).all()
    out = unplaced([row[0] for row in found if row[1] is None])
    return [row for row in found if row[0].asset_id not in out]


def unplaced(assets):
    """The ids of the PCs (Macs too) among these assets that are in no laboratory: they have no maintenance until they are assigned."""
    from services.lab_custodian import asset_imports, laboratories
    kinds = asset_imports.types_of(assets)
    pcs = [asset for asset in assets if kinds[asset.asset_id] == "PC"]
    inside = laboratories.asset_numbers_in_labs() if pcs else ()
    return {asset.asset_id for asset in pcs if asset.property_number not in inside}


def ids_on(schedule_id):
    return [i for (i,) in db.session.query(AssetMaintenance.asset_id).filter_by(schedule_id=schedule_id).order_by(AssetMaintenance.asset_id)]


def ids_due(schedule_id, due=None):
    """The items of a maintenance to record now: those due by that date (a notification's), or, without one, those that
    are due soon, today or overdue. None is due: all of them."""
    by = due or it_assets.today() + timedelta(days=_soon_days_of(schedule_id))
    found = [i for (i,) in db.session.query(AssetMaintenance.asset_id).filter(
        AssetMaintenance.schedule_id == schedule_id, AssetMaintenance.next_due <= by)]
    return found or ([] if due else ids_on(schedule_id))


def items_on(schedule_id):
    return AssetMaintenance.query.filter_by(schedule_id=schedule_id).count()


def plan_filters(args):
    status, unit = args.get("status", ""), args.get("unit", "")
    return {"q": args.get("q", "").strip()[:100], "status": status if status in PLAN_STATES else "",
            "unit": unit if unit in UNITS else "", "every": args.get("every", type=int)}


def _all_plans():
    """(every maintenance as plans_query gives it, its number of items, its earliest due date)."""
    M, S, last, today = AssetMaintenance, MaintenanceSchedule, _last_done(), it_assets.today()
    sums = (db.session.query(M.schedule_id.label("id"), func.count(M.asset_id).label("items"),
                             func.sum(case((M.next_due < today, 1), else_=0)).label("late"),
                             func.min(M.next_due).label("due"), func.max(last.c.last).label("last"))
            .outerjoin(last, last.c.asset_id == M.asset_id).group_by(M.schedule_id).subquery())
    items = func.coalesce(sums.c["items"], 0)
    return (db.session.query(S, items, func.coalesce(sums.c.late, 0), sums.c.due, sums.c.last).select_from(S)
            .outerjoin(sums, sums.c.id == S.schedule_id)), items, sums.c.due


def _with_item(like, _word):
    """The maintenance has an item with this in its Property Number or description."""
    A, M = ItAsset, AssetMaintenance
    return MaintenanceSchedule.schedule_id.in_(db.session.query(M.schedule_id).join(A, A.asset_id == M.asset_id).filter(
        A.property_number.ilike(like) | A.description.ilike(like)))


def _plan_states(items, due):
    interval = MaintenanceSchedule.interval_months
    days = case((interval < 0, func.least(SOON_DAYS, func.div(-interval * 7, 3).cast(db.Integer))), else_=SOON_DAYS)  # soon_days
    return {**_status_conditions(it_assets.today(), due, days), "empty": items == 0}


def _plan_units():
    return {"weeks": MaintenanceSchedule.interval_months < 0, "months": MaintenanceSchedule.interval_months > 0}


def _plan_conditions(filters, items, due):
    """The filters in use on the maintenances: {name: query condition}."""
    S, used = MaintenanceSchedule, {}
    if filters["q"]:
        used["q"] = matches_any(filters["q"], S.name, _with_item, among=MaintenanceSchedule.query)
    if filters["status"]:
        used["status"] = _plan_states(items, due)[filters["status"]]
    if filters["unit"]:
        used["unit"] = _plan_units()[filters["unit"]]
    if filters["every"]:
        used["every"] = S.interval_months == filters["every"]
    return used


def plan_options(filters):
    """The choices of the list's dropdowns, with the maintenances each one has."""
    base, items, due = _all_plans()
    n = count(base, _plan_conditions(filters, items, due),
              {"status": _plan_states(items, due), "unit": _plan_units(), "every": MaintenanceSchedule.interval_months})
    return {"status": listed("All Statuses", PLAN_STATES, n["status"]),
            "unit": listed("Weeks/Months", UNITS, n["unit"]),
            "every": found("All Intervals", n["every"], filters["every"] or "", key=lambda n: next_date(date(2000, 1, 1), int(n)), text=lambda n: every(int(n)))}


def plans_query(filters=None, schedule_id=None):
    """(schedule, items, overdue items, earliest due date or None, latest maintenance date of its items or None): one
    row a maintenance, or just the one asked for. Its status is that of the item due first."""
    S, (query, items, due) = MaintenanceSchedule, _all_plans()
    if schedule_id is not None:
        return query.filter(S.schedule_id == schedule_id)
    used = _plan_conditions(filters, items, due)
    name = func.lower(S.name)
    return query.filter(*used.values()).order_by(*best_first(used), due.asc().nulls_last(), name)


def attention():
    """The maintenances with items due today or overdue: {"today", "overdue", "total"}, for the sidebar and the list's
    title. A problem here must never stop a page from loading."""
    try:
        today = it_assets.today()
        first = [due for (due,) in db.session.query(func.min(AssetMaintenance.next_due)).filter(
            AssetMaintenance.next_due <= today).group_by(AssetMaintenance.schedule_id)]
        late = sum(due < today for due in first)
        return {"today": len(first) - late, "overdue": late, "total": len(first)}
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("The maintenances that are due could not be counted")
        return {"today": 0, "overdue": 0, "total": 0}


def of(asset):
    """The maintenance of one asset, for its page: {schedule, next_due, status, last (its latest record or None), total}."""
    item = db.session.get(AssetMaintenance, asset.asset_id)
    mine = MaintenanceRecord.query.filter_by(asset_id=asset.asset_id)
    return {"schedule": item.schedule if item else None, "next_due": item.next_due if item else None,
            "status": status_of(item.next_due, interval=item.schedule.interval_months) if item else "none", "total": mine.count(),
            "unplaced": bool(unplaced([asset])),
            "last": mine.order_by(MaintenanceRecord.done_on.desc(), MaintenanceRecord.record_id.desc()).first()}


# ------------------------------------------------------------------ changing
def names_text(assets, shown=10):
    numbers = [a.property_number for a in assets]
    return ", ".join(numbers[:shown]) + (f" and {len(numbers) - shown} more" if len(numbers) > shown else "")


def _items_text(assets):
    return f"{len(assets)} item{'s' if len(assets) != 1 else ''} ({names_text(assets)})"


def lock(ids):
    """The chosen assets and their maintenance rows, locked in one order: ([asset], {asset id: AssetMaintenance})."""
    assets = (db.session.query(ItAsset).filter(ItAsset.asset_id.in_(ids)).order_by(ItAsset.asset_id)
              .with_for_update().populate_existing().all())
    rows = db.session.query(AssetMaintenance).filter(AssetMaintenance.asset_id.in_(ids)).populate_existing().all()
    return assets, {row.asset_id: row for row in rows}


def _latest(asset_ids, *conditions):
    return dict(db.session.query(MaintenanceRecord.asset_id, func.max(MaintenanceRecord.done_on))
                .filter(MaintenanceRecord.asset_id.in_(asset_ids), *conditions).group_by(MaintenanceRecord.asset_id))


def record_values(form, only=None):
    """only: the id of an item in a list of items; its row has its own condition and remarks."""
    row = f"_{only}" if only else ""
    clean, lines = it_assets.clean_text, it_assets.clean_long
    return {"done_on": form.get("done_on", "").strip(),
            "work_done": lines(form.get("work_done")), "condition": clean(form.get(f"condition{row}")),
            "remarks": lines(form.get(f"remarks{row}"))}


def record_problems(values):
    problems, done = [], listing.iso_date(values["done_on"])
    if done is None:
        problems.append("Choose the date the maintenance was done.")
    elif done > it_assets.today():
        problems.append("The maintenance date cannot be in the future.")
    elif done.year < 1990:
        problems.append("Check the year of the maintenance date.")
    if not values["work_done"]:
        problems.append("Enter the work done.")
    if not values["condition"]:
        problems.append("Enter the condition after the maintenance.")
    for key, label, longest in (("condition", "Condition", 100),
                                ("work_done", "Work Done", LONGEST), ("remarks", "Remarks", LONGEST)):
        if len(values[key]) > longest:
            problems.append(f"{label} can have at most {longest:,} characters.")
    return problems


def save_records(ids, values, user):
    """One record for each item, its next due date and its condition (the same one typed in other capitals is no change). Performed By is the user who records it.
    The caller commits."""
    assets, items = lock(ids)
    done = date.fromisoformat(values["done_on"])
    before = _latest(ids)
    for asset in assets:
        item, condition = items.get(asset.asset_id), values["condition"]
        if condition.lower() == (asset.condition or "").lower():
            condition = asset.condition
        db.session.add(MaintenanceRecord(
            asset_id=asset.asset_id, done_on=done, due_on=item.next_due if item else None,
            schedule_name=item.schedule.name if item else None, work_done=values["work_done"],
            condition=condition, performed_by=user.full_name,
            remarks=values["remarks"] or None, recorded_by=user.id, recorded_by_name=user.full_name))
        if item:  # an older maintenance added later does not move the date back
            item.next_due = next_date(max(done, before.get(asset.asset_id) or done), item.schedule.interval_months)
            item.updated_at, item.updated_by = utcnow(), user.id
        if condition:
            _set_condition(asset, condition, user)
    if assets:
        audit.log_event("ASSET_MAINTENANCE_RECORDED", category="USER", remarks=
                        f"Maintenance done on {day_text(done)} by {user.full_name} was recorded for {_items_text(assets)}")
    return assets


def _condition_before(record):
    """The condition the item had before this record changed it: saving the record logged the change (save_records). None when
    the record changed nothing, or the log no longer says."""
    if not record.condition:
        return None
    Log, moment = AdminActivityLog, timedelta(minutes=1)
    logged = (db.session.query(Log.remarks).filter(
        Log.action == it_assets.EDIT_ACTIONS["condition"],
        Log.remarks.startswith(f"Property {record.asset.property_number} (", autoescape=True),
        Log.created_at.between(record.created_at - moment, record.created_at + moment))
        .order_by(func.abs(func.extract("epoch", Log.created_at - record.created_at))).all())
    for (remarks,) in logged:
        change = re.search(r"\): Condition changed from “([^”]*)” to “([^”]*)”$", remarks)
        if change and change[2] == record.condition:
            return change[1]
    return None


def _set_condition(asset, condition, user):
    """Logged as on the asset's own Edit page: the inventory reads these entries."""
    for f, old, new in it_assets.apply_edit(asset, {"condition": condition}, user):
        audit.log_event(it_assets.EDIT_ACTIONS[f.key], category="USER", remarks=it_assets.edit_remark(asset, f, old, new))


def delete_record(record, user):
    """Move a record made by mistake to the Archive. If it was the latest, its item's next due date and condition go back to
    what they were before it (a condition changed again since then stays). Returns whether the Archive keeps the record."""
    asset, item = record.asset, db.session.get(AssetMaintenance, record.asset_id, with_for_update=True)
    done, due, others = record.done_on, record.due_on, MaintenanceRecord.record_id != record.record_id
    left = _latest([asset.asset_id], others).get(asset.asset_id)
    change = {"due": None, "due_after": None, "condition": None}
    if item and (left is None or left < done):
        after = next_date(left, item.schedule.interval_months) if left else due or item.next_due
        change["due"], change["due_after"] = item.next_due.isoformat(), after.isoformat()
        item.next_due, item.updated_at, item.updated_by = after, utcnow(), user.id
    newer = db.session.query(MaintenanceRecord.record_id).filter(MaintenanceRecord.asset_id == asset.asset_id, others, (
        MaintenanceRecord.done_on > done) | ((MaintenanceRecord.done_on == done) & (MaintenanceRecord.record_id > record.record_id)))
    before = None if newer.first() or (asset.condition or "") != (record.condition or "") else _condition_before(record)
    if before is not None:
        change["condition"] = before
        _set_condition(asset, before, user)
    kept = deleted_records.keep_record(record, change, user)
    db.session.delete(record)
    audit.log_event("ASSET_MAINTENANCE_DELETED", category="USER", remarks=
                    f"The maintenance record of property {asset.property_number} done on {day_text(done)} was deleted")
    return kept


def redo_record(record, change, user):
    """A record restored from the Archive: its item's next due date and condition again as they were with it, unless they
    were changed since it was deleted. change: what delete_record put back."""
    asset, item = db.session.get(ItAsset, record.asset_id), db.session.get(AssetMaintenance, record.asset_id, with_for_update=True)
    if item and _latest([asset.asset_id]).get(asset.asset_id) == record.done_on:
        same = change["due"] and item.next_due.isoformat() == change["due_after"]
        item.next_due = date.fromisoformat(change["due"]) if same else max(item.next_due, next_date(record.done_on, item.schedule.interval_months))
        item.updated_at, item.updated_by = utcnow(), user.id
    if change["condition"] is not None and (asset.condition or "") == change["condition"]:
        _set_condition(asset, record.condition, user)


def assign(ids, schedule, next_due, user):
    """Put items on a schedule (None: take them off theirs). next_due None: today plus the interval; an item
    already on the schedule keeps its due date. A PC in no laboratory is not put on one."""
    assets, items = lock(ids)
    if schedule:
        out = unplaced([asset for asset in assets if asset.asset_id not in items])
        assets = [asset for asset in assets if asset.asset_id not in out]
    first = next_due or (next_date(it_assets.today(), schedule.interval_months) if schedule else None)
    for asset in assets:
        item = items.get(asset.asset_id)
        if schedule is None:
            if item:
                db.session.delete(item)
            continue
        if item is None:
            item = AssetMaintenance(asset_id=asset.asset_id)
            db.session.add(item)
        if next_due or item.schedule_id != schedule.schedule_id:
            item.next_due = first
        item.schedule_id = schedule.schedule_id
        item.updated_at, item.updated_by = utcnow(), user.id
    if assets:
        what = f"put on the maintenance schedule “{schedule.name}”" if schedule else "set to no maintenance schedule"
        audit.log_event("ASSET_MAINTENANCE_ASSIGNED", category="USER", remarks=
                        f"{_items_text(assets)} {'were' if len(assets) != 1 else 'was'} {what}")
    return assets


# ------------------------------------------------------------------ schedules
def schedule_choices():
    return MaintenanceSchedule.query.order_by(func.lower(MaintenanceSchedule.name)).all()


def weeks_ready():
    """Whether migrations/manual/36_maintenance_weeks.sql was run: until then the database takes months only."""
    if not _WEEKS:
        rule = db.session.execute(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_maintenance_schedule_interval'")).scalar()
        if rule is not None and "-60" not in rule:
            return False
        _WEEKS.append(True)
    return True


_WEEKS = []


def schedule_values(form):
    unit = form.get("unit", "months")
    return {"name": it_assets.clean_text(form.get("name")), "length": form.get("length", "").strip(), "unit": unit if unit in UNITS else "months"}


def schedule_problems(values, schedule=None):
    problems = []
    if not values["name"]:
        problems.append("Enter the name of the maintenance.")
    elif len(values["name"]) > 150:
        problems.append("The name can have at most 150 characters.")
    else:
        same = MaintenanceSchedule.query.filter(func.lower(MaintenanceSchedule.name) == values["name"].lower()).first()
        if same is not None and same is not schedule:
            problems.append(f"There is already a maintenance named “{same.name}”.")
    length = values["length"]
    if not (length.isascii() and length.isdigit() and len(length) <= 4 and 1 <= int(length) <= MAX_INTERVAL):
        problems.append(f"Enter the number of {values['unit']}, from 1 to {MAX_INTERVAL}.")
    elif values["unit"] == "weeks" and not weeks_ready():
        problems.append("An interval in weeks can be used after the database is updated.")
    return problems


def save_schedule(schedule, values, user):
    """Add or change a schedule. With a new interval, the items already maintained are due again from their latest
    maintenance, and those counted from their acquisition date are counted again (cleaning_schedules.recount); the others
    keep their due date.
    Returns (schedule, whether anything changed)."""
    interval, new = int(values["length"]) * (-1 if values["unit"] == "weeks" else 1), schedule is None
    if new:
        schedule = MaintenanceSchedule()
        db.session.add(schedule)
    elif (schedule.name, schedule.interval_months) == (values["name"], interval):
        return schedule, False
    moved = not new and schedule.interval_months != interval
    old, before = ("", None) if new else (schedule.name, schedule.interval_months)
    schedule.name, schedule.interval_months = values["name"], interval
    schedule.updated_at, schedule.updated_by = utcnow(), user.id
    db.session.flush()
    if moved:
        items = AssetMaintenance.query.filter_by(schedule_id=schedule.schedule_id).with_for_update().all()
        latest = _latest([item.asset_id for item in items])
        for item in items:
            if latest.get(item.asset_id):
                item.next_due = next_date(latest[item.asset_id], interval)
        from services.lab_custodian import cleaning_schedules
        cleaning_schedules.recount([item for item in items if not latest.get(item.asset_id)], before, interval)
    renamed = f" (was “{old}”)" if old and old != schedule.name else ""
    audit.log_event("MAINTENANCE_SCHEDULE_CREATED" if new else "MAINTENANCE_SCHEDULE_UPDATED", category="USER", remarks=
                    f"Maintenance schedule “{schedule.name}”{renamed}, {every(interval).lower()}, was {'added' if new else 'updated'}")
    return schedule, True


def set_items(schedule, chosen, had, next_due, user):
    """The items ticked on the schedule's page. had: the ones that were on it when the page was opened; only those are
    taken off when they are not ticked any more. The due date is for the items added now. Returns whether anything changed."""
    now = {i for (i,) in db.session.query(AssetMaintenance.asset_id).filter_by(schedule_id=schedule.schedule_id)}
    added = [i for i in chosen if i not in now]
    removed = [i for i in had if i in now and i not in set(chosen)]
    if removed:
        assign(removed, None, None, user)
        db.session.flush()
    return bool((assign(added, schedule, next_due, user) if added else []) or removed)


def delete_schedule(schedule, user):
    """Move it to the Archive. Its items have no schedule then; the maintenance records stay. Returns whether the Archive keeps it."""
    kept = deleted_records.keep_schedule(schedule, user)
    count = AssetMaintenance.query.filter_by(schedule_id=schedule.schedule_id).delete(synchronize_session=False)
    audit.log_event("MAINTENANCE_SCHEDULE_DELETED", category="USER", remarks=
                    f"Maintenance schedule “{schedule.name}” was deleted; {count} item{'s' if count != 1 else ''} followed it")
    db.session.delete(schedule)
    return kept


# ------------------------------------------------------------------ the records
def record_filters(args):
    start, end = listing.date_span(args)
    sort = args.get("sort", "newest")
    return {"q": args.get("q", "").strip()[:100], "from": start, "to": end, "asset": args.get("asset", type=int),
            "schedule": args.get("schedule", "").strip()[:150], "by": args.get("by", "").strip()[:255],
            "sort": sort if sort in RECORD_SORTS else "newest"}


def _record_conditions(filters):
    """The filters in use on the records: {name: query condition}."""
    R, A, used = MaintenanceRecord, ItAsset, {}
    if filters["q"]:
        used["q"] = matches_any(filters["q"], A.property_number, A.description, R.work_done, R.performed_by, R.schedule_name, R.remarks,
                                among=_all_records(filters))
    if filters["schedule"]:
        used["schedule"] = equals(R.schedule_name, filters["schedule"])
    if filters["by"]:
        used["by"] = equals(R.performed_by, filters["by"])
    if filters["from"]:
        used["from"] = R.done_on >= filters["from"]
    if filters["to"]:
        used["to"] = R.done_on <= filters["to"]
    return used


def _all_records(filters):
    """Every record; with filters["asset"], those of that item."""
    R = MaintenanceRecord
    query = R.query.select_from(R).join(R.asset)
    return query.filter(R.asset_id == filters["asset"]) if filters["asset"] else query


def record_options(filters):
    """The choices of the dropdowns, with the records each one has."""
    R = MaintenanceRecord
    n = count(_all_records(filters), _record_conditions(filters), {"schedule": R.schedule_name, "by": R.performed_by})
    return {"schedule": found("All Maintenance", n["schedule"], filters["schedule"], "No Schedule"),
            "by": found("Performed By", n["by"], filters["by"])}


def records_query(filters):
    R = MaintenanceRecord
    used = _record_conditions(filters)
    query = _all_records(filters).options(contains_eager(R.asset)).filter(*used.values())
    if filters["sort"] == "oldest":
        return query.order_by(R.done_on.asc(), R.record_id.asc())
    return query.order_by(*best_first(used), R.done_on.desc(), R.record_id.desc())
