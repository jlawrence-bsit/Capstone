"""IT asset maintenance (Laboratory Custodian): which items need maintenance, every how many months, and what was done.

A schedule has a name, an interval in months and the work to do. An IT asset follows one schedule at most. Recording a
maintenance sets the item's next due date: the latest maintenance date plus the schedule's months. The records keep the
schedule's name and the due date as they were, so changing or deleting a schedule never changes them.
"""
import calendar
from datetime import date

from flask import current_app, g, has_app_context
from sqlalchemy import case, false, func
from sqlalchemy.orm import contains_eager, selectinload

from database.connection import db
from database.models import AssetMaintenance, ItAsset, Laboratory, LabStation, MaintenanceRecord, MaintenanceSchedule, utcnow
from services import audit, it_assets, laboratories, listing
from services.filtering import count, equals, found, listed
from services.search import matches

SOON_DAYS = 30
MAX_MONTHS = 60
MAX_ITEMS = 2000  # items in one form: all of a maintenance can be recorded together
LONGEST = 4000
MONITORED = {"overdue": "Overdue", "soon": "Due Soon", "ok": "Up to Date"}  # the items on a schedule
STATUSES = {**MONITORED, "none": "No Schedule"}
ITEM_STATES = {"overdue": "Overdue", "today": "Due Today", "soon": "Due Soon", "ok": "Up to Date"}  # the Status filter
PLAN_STATES = {**ITEM_STATES, "empty": "No Items"}
SORTS = {"due": "Next Due", "last": "Longest Since Maintenance", "property": "Property Number"}
PLAN_SORTS = {"due": "Next Due", "name": "Name", "newest": "Newest first"}
RECORD_SORTS = {"newest": "Newest first", "oldest": "Oldest first"}


# ------------------------------------------------------------------ dates and words
def add_months(day, months):
    """The same day some months later; the last day of a shorter month (Jan 31 + 1 month is Feb 28)."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def every(months):
    if months % 12 == 0:
        return "Every year" if months == 12 else f"Every {months // 12} years"
    return "Every month" if months == 1 else f"Every {months} months"


def status_of(next_due, on=None):
    if next_due is None:
        return "none"
    left = (next_due - (on or it_assets.today())).days
    return "overdue" if left < 0 else "soon" if left <= SOON_DAYS else "ok"


def mark_class(next_due, on=None):
    """The mark of a row or panel, as on the event schedule: red when due today or overdue, amber when due soon. It
    follows the due date only, so it stays until the maintenance is recorded (or the date is changed)."""
    on = on or it_assets.today()
    return "is-due-today" if next_due and next_due <= on else "is-due-soon" if status_of(next_due, on) == "soon" else ""


def due_text(next_due, on=None):
    """"5 days overdue", "Due today", "In 12 days"; a date further away needs no count."""
    if next_due is None:
        return ""
    left = (next_due - (on or it_assets.today())).days
    days = f"{abs(left)} day{'s' if abs(left) != 1 else ''}"
    return f"{days} overdue" if left < 0 else "Due today" if left == 0 else f"In {days}" if left <= SOON_DAYS else ""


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
        func.lower(Laboratory.name)).all()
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
    status, sort = args.get("status", ""), args.get("sort", "due")
    return {
        "q": args.get("q", "").strip()[:100],
        "status": status if status in ITEM_STATES else "",
        "condition": args.get("condition", "").strip()[:100],
        "location": args.get("location", "").strip()[:255],
        "schedule": schedule_id,
        "lab": args.get("lab", type=int),
        "sort": sort if sort in SORTS else "due",
        "per_page": listing.page_size(args, default=25),
    }


def _last_done():
    return (db.session.query(MaintenanceRecord.asset_id.label("asset_id"), func.max(MaintenanceRecord.done_on).label("last"))
            .group_by(MaintenanceRecord.asset_id).subquery())


def _status_conditions(on, due=AssetMaintenance.next_due):
    soon = date.fromordinal(on.toordinal() + SOON_DAYS)
    return {"overdue": due < on, "today": due == on, "soon": (due > on) & (due <= soon), "ok": due > soon}


def _item_labs():
    """{laboratory id: query condition that the item is in it}."""
    return {str(lab_id): ItAsset.property_number.in_(numbers) for lab_id, _, numbers in _lab_items() if numbers}


def _item_conditions(filters, on):
    """The filters in use on the items of a maintenance: {name: query condition}."""
    A, used = ItAsset, {}
    if filters["q"]:
        used["q"] = matches(filters["q"], A.property_number, A.old_property_code, A.new_property_code, A.description,
                            A.location, A.accountable_person)
    if filters["status"]:
        used["status"] = _status_conditions(on)[filters["status"]]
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
    base = db.session.query(A).select_from(M).join(A, A.asset_id == M.asset_id).filter(M.schedule_id == filters["schedule"])
    n = count(base, _item_conditions(filters, on), {"status": _status_conditions(on), "condition": A.condition,
                                                    "location": A.location, "lab": _item_labs()})
    labs = {str(lab_id): name for lab_id, name, _ in _lab_items() if str(lab_id) in n["lab"] or lab_id == filters["lab"]}
    return {"status": listed("All Statuses", ITEM_STATES, n["status"]),
            "condition": found("All Conditions", n["condition"], filters["condition"], "No Condition"),
            "location": found("All Locations", n["location"], filters["location"], "No Location"),
            "lab": listed("All Laboratories", labs, n["lab"])}


def items_query(filters=None, on=None, ids=None):
    """(IT asset, its AssetMaintenance or None, its schedule or None, last maintenance date or None): of the items of a
    maintenance that match the filters, or of the chosen ids whether they have a schedule or not."""
    A, M, S, last = ItAsset, AssetMaintenance, MaintenanceSchedule, _last_done()
    query = (db.session.query(A, M, S, last.c.last).outerjoin(M, M.asset_id == A.asset_id)
             .outerjoin(S, S.schedule_id == M.schedule_id).outerjoin(last, last.c.asset_id == A.asset_id))
    number = func.lower(A.property_number)
    if ids is not None:
        return query.filter(A.asset_id.in_(ids)).order_by(number)
    query = query.filter(M.schedule_id == filters["schedule"], *_item_conditions(filters, on or it_assets.today()).values())
    order = {"due": (M.next_due.asc().nulls_last(), number), "last": (last.c.last.asc().nulls_first(), number),
             "property": (number,)}[filters["sort"]]
    return query.order_by(*order)


def pick_list(schedule=None):
    """Every IT asset, as items_query gives it, to choose the items of a schedule from: its own first."""
    A, M, S, last = ItAsset, AssetMaintenance, MaintenanceSchedule, _last_done()
    query = (db.session.query(A, M, S, last.c.last).outerjoin(M, M.asset_id == A.asset_id)
             .outerjoin(S, S.schedule_id == M.schedule_id).outerjoin(last, last.c.asset_id == A.asset_id))
    mine = [case((M.schedule_id == schedule.schedule_id, 0), else_=1)] if schedule else []
    return query.order_by(*mine, func.lower(A.property_number)).all()


def ids_on(schedule_id):
    return [i for (i,) in db.session.query(AssetMaintenance.asset_id).filter_by(schedule_id=schedule_id).order_by(AssetMaintenance.asset_id)]


def ids_due(schedule_id, due=None):
    """The items of a maintenance to record now: those due by that date (a notification's), or, without one, those that
    are due soon, today or overdue. None is due: all of them."""
    by = due or date.fromordinal(it_assets.today().toordinal() + SOON_DAYS)
    found = [i for (i,) in db.session.query(AssetMaintenance.asset_id).filter(
        AssetMaintenance.schedule_id == schedule_id, AssetMaintenance.next_due <= by)]
    return found or ([] if due else ids_on(schedule_id))


def items_on(schedule_id):
    return AssetMaintenance.query.filter_by(schedule_id=schedule_id).count()


def plan_filters(args):
    status, sort = args.get("status", ""), args.get("sort", "due")
    return {"q": args.get("q", "").strip()[:100], "status": status if status in PLAN_STATES else "",
            "every": args.get("every", type=int), "sort": sort if sort in PLAN_SORTS else "due", "per_page": listing.page_size(args)}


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
    return {**_status_conditions(it_assets.today(), due), "empty": items == 0}


def _plan_conditions(filters, items, due):
    """The filters in use on the maintenances: {name: query condition}."""
    S, used = MaintenanceSchedule, {}
    if filters["q"]:
        used["q"] = matches(filters["q"], S.name, S.tasks, _with_item)
    if filters["status"]:
        used["status"] = _plan_states(items, due)[filters["status"]]
    if filters["every"]:
        used["every"] = S.interval_months == filters["every"]
    return used


def plan_options(filters):
    """The choices of the list's dropdowns, with the maintenances each one has."""
    base, items, due = _all_plans()
    n = count(base, _plan_conditions(filters, items, due),
              {"status": _plan_states(items, due), "every": MaintenanceSchedule.interval_months})
    return {"status": listed("All Statuses", PLAN_STATES, n["status"]),
            "every": found("All Intervals", n["every"], filters["every"] or "", key=int, text=lambda months: every(int(months)))}


def plans_query(filters=None, schedule_id=None):
    """(schedule, items, overdue items, earliest due date or None, latest maintenance date of its items or None): one
    row a maintenance, or just the one asked for. Its status is that of the item due first."""
    S, (query, items, due) = MaintenanceSchedule, _all_plans()
    if schedule_id is not None:
        return query.filter(S.schedule_id == schedule_id)
    query = query.filter(*_plan_conditions(filters, items, due).values())
    name = func.lower(S.name)
    return query.order_by(*{"due": (due.asc().nulls_last(), name), "name": (name,),
                            "newest": (S.schedule_id.desc(),)}[filters["sort"]])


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
            "status": status_of(item.next_due if item else None), "total": mine.count(),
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


def _latest(asset_ids):
    return dict(db.session.query(MaintenanceRecord.asset_id, func.max(MaintenanceRecord.done_on))
                .filter(MaintenanceRecord.asset_id.in_(asset_ids)).group_by(MaintenanceRecord.asset_id))


def record_values(form):
    clean, lines = it_assets.clean_text, it_assets.clean_long
    return {"done_on": form.get("done_on", "").strip(), "performed_by": clean(form.get("performed_by")),
            "work_done": lines(form.get("work_done")), "condition": clean(form.get("condition")),
            "remarks": lines(form.get("remarks"))}


def record_problems(values):
    problems, done = [], listing.iso_date(values["done_on"])
    if done is None:
        problems.append("Choose the date the maintenance was done.")
    elif done > it_assets.today():
        problems.append("The maintenance date cannot be in the future.")
    elif done.year < 1990:
        problems.append("Check the year of the maintenance date.")
    if not values["performed_by"]:
        problems.append("Enter who performed the maintenance.")
    if not values["work_done"]:
        problems.append("Enter the work done.")
    for key, label, longest in (("performed_by", "Performed By", 255), ("condition", "Condition", 100),
                                ("work_done", "Work Done", LONGEST), ("remarks", "Remarks", LONGEST)):
        if len(values[key]) > longest:
            problems.append(f"{label} can have at most {longest:,} characters.")
    return problems


def save_records(ids, values, user):
    """One record for each item, its next due date and, when given, its condition. The caller commits."""
    assets, items = lock(ids)
    done = date.fromisoformat(values["done_on"])
    before = _latest(ids)
    for asset in assets:
        item = items.get(asset.asset_id)
        db.session.add(MaintenanceRecord(
            asset_id=asset.asset_id, done_on=done, due_on=item.next_due if item else None,
            schedule_name=item.schedule.name if item else None, work_done=values["work_done"],
            condition=values["condition"] or asset.condition, performed_by=values["performed_by"],
            remarks=values["remarks"] or None, recorded_by=user.id, recorded_by_name=user.full_name))
        if item:  # an older maintenance added later does not move the date back
            item.next_due = add_months(max(done, before.get(asset.asset_id) or done), item.schedule.interval_months)
            item.updated_at, item.updated_by = utcnow(), user.id
        if values["condition"]:  # logged as on the asset's own Edit page: the inventory reads these entries
            for f, old, new in it_assets.apply_edit(asset, {"condition": values["condition"]}, user):
                audit.log_event(it_assets.EDIT_ACTIONS[f.key], category="USER", remarks=it_assets.edit_remark(asset, f, old, new))
    if assets:
        audit.log_event("ASSET_MAINTENANCE_RECORDED", category="USER", remarks=
                        f"Maintenance done on {day_text(done)} by {values['performed_by']} was recorded for {_items_text(assets)}")
    return assets


def delete_record(record, user):
    """Remove a record made by mistake. If it was the latest, the next due date goes back to what it was before it."""
    asset, item = record.asset, db.session.get(AssetMaintenance, record.asset_id, with_for_update=True)
    done, due = record.done_on, record.due_on
    was_latest = _latest([record.asset_id]).get(record.asset_id) == done
    db.session.delete(record)
    db.session.flush()
    left = _latest([asset.asset_id]).get(asset.asset_id)
    if item and was_latest and left != done:
        item.next_due = add_months(left, item.schedule.interval_months) if left else due or item.next_due
        item.updated_at, item.updated_by = utcnow(), user.id
    audit.log_event("ASSET_MAINTENANCE_DELETED", category="USER", remarks=
                    f"The maintenance record of property {asset.property_number} done on {day_text(done)} was deleted")


def assign(ids, schedule, next_due, user):
    """Put items on a schedule (None: take them off theirs). next_due None: counted from each item's latest maintenance,
    or from today for one never maintained."""
    assets, items = lock(ids)
    latest, today = _latest(ids), it_assets.today()
    for asset in assets:
        item = items.get(asset.asset_id)
        if schedule is None:
            if item:
                db.session.delete(item)
            continue
        if item is None:
            item = AssetMaintenance(asset_id=asset.asset_id)
            db.session.add(item)
        item.schedule_id = schedule.schedule_id
        item.next_due = next_due or add_months(latest.get(asset.asset_id) or today, schedule.interval_months)
        item.updated_at, item.updated_by = utcnow(), user.id
    if assets:
        what = f"put on the maintenance schedule “{schedule.name}”" if schedule else "set to no maintenance schedule"
        audit.log_event("ASSET_MAINTENANCE_ASSIGNED", category="USER", remarks=
                        f"{_items_text(assets)} {'were' if len(assets) != 1 else 'was'} {what}")
    return assets


# ------------------------------------------------------------------ schedules
def schedule_choices():
    return MaintenanceSchedule.query.order_by(func.lower(MaintenanceSchedule.name)).all()


def schedule_values(form):
    return {"name": it_assets.clean_text(form.get("name")), "months": form.get("months", "").strip(),
            "tasks": it_assets.clean_long(form.get("tasks"))}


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
    if not (values["months"].isascii() and values["months"].isdigit() and 1 <= int(values["months"][:4]) <= MAX_MONTHS):
        problems.append(f"Enter the number of months, from 1 to {MAX_MONTHS}.")
    if len(values["tasks"]) > LONGEST:
        problems.append(f"Work to Do can have at most {LONGEST:,} characters.")
    return problems


def save_schedule(schedule, values, user):
    """Add or change a schedule. With new months, the items already maintained are due again from their latest
    maintenance; the others keep their due date. Returns (schedule, whether anything changed)."""
    months, new = int(values["months"]), schedule is None
    if new:
        schedule = MaintenanceSchedule()
        db.session.add(schedule)
    elif (schedule.name, schedule.interval_months, schedule.tasks or "") == (values["name"], months, values["tasks"]):
        return schedule, False
    moved = not new and schedule.interval_months != months
    old = "" if new else schedule.name
    schedule.name, schedule.interval_months, schedule.tasks = values["name"], months, values["tasks"] or None
    schedule.updated_at, schedule.updated_by = utcnow(), user.id
    db.session.flush()
    if moved:
        items = AssetMaintenance.query.filter_by(schedule_id=schedule.schedule_id).with_for_update().all()
        latest = _latest([item.asset_id for item in items])
        for item in items:
            if latest.get(item.asset_id):
                item.next_due = add_months(latest[item.asset_id], months)
    renamed = f" (was “{old}”)" if old and old != schedule.name else ""
    audit.log_event("MAINTENANCE_SCHEDULE_CREATED" if new else "MAINTENANCE_SCHEDULE_UPDATED", category="USER", remarks=
                    f"Maintenance schedule “{schedule.name}”{renamed}, {every(months).lower()}, was {'added' if new else 'updated'}")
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
    """Its items have no schedule then; the maintenance records stay."""
    count = AssetMaintenance.query.filter_by(schedule_id=schedule.schedule_id).delete(synchronize_session=False)
    audit.log_event("MAINTENANCE_SCHEDULE_DELETED", category="USER", remarks=
                    f"Maintenance schedule “{schedule.name}” was deleted; {count} item{'s' if count != 1 else ''} followed it")
    db.session.delete(schedule)


# ------------------------------------------------------------------ the records
def record_filters(args):
    start, end = listing.date_span(args)
    sort = args.get("sort", "newest")
    return {"q": args.get("q", "").strip()[:100], "from": start, "to": end, "asset": args.get("asset", type=int),
            "schedule": args.get("schedule", "").strip()[:150], "by": args.get("by", "").strip()[:255],
            "sort": sort if sort in RECORD_SORTS else "newest", "per_page": listing.page_size(args, default=25)}


def _record_conditions(filters):
    """The filters in use on the records: {name: query condition}."""
    R, A, used = MaintenanceRecord, ItAsset, {}
    if filters["q"]:
        used["q"] = matches(filters["q"], A.property_number, A.description, R.work_done, R.performed_by, R.schedule_name, R.remarks)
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
    query = _all_records(filters).options(contains_eager(R.asset)).filter(*_record_conditions(filters).values())
    if filters["sort"] == "oldest":
        return query.order_by(R.done_on.asc(), R.record_id.asc())
    return query.order_by(R.done_on.desc(), R.record_id.desc())
