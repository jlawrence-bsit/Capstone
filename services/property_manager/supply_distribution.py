"""Supply Distribution (Supply and Property Officer): what was given out, when and to how many people, what each person
uses, and how much to prepare for the next distribution.

How a quantity is suggested (plan):
1. What was needed in a semester = given - left over + lacking.
2. Usage per person = what was needed / the people served, all distributions of the semester together. Employees and
   students are never mixed. A group counted twice in a semester (two distributions) is counted once, at its largest.
3. The average of the last 6 semesters, where each older one counts 0.7 as much as the one after it.
4. Suggested = average x people, plus the allowance, rounded up. To request = suggested - what is in stock.
Fewer than 3 semesters of history: nothing is suggested. A group with enough history of its own uses its own, any other
one that of all the employees (or students).

Stock is what Common-Use Supplies says (an "on hand" column, else its quantity). A distribution changes it only when
that is chosen, and gives back exactly what it took when it is edited or deleted.
"""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from sqlalchemy import exists, text
from sqlalchemy.orm import selectinload

from database.connection import db
from database.models import PropertyRecord, SupplyDistribution, SupplyDistributionItem, utcnow

from services.shared import archive, audit, listing
from services.lab_custodian import it_assets
from services.property_manager import property_records
from services.shared.filtering import count, equals, fold, found, listed
from services.shared.search import best_first, matches_any

SERVED = {"EMPLOYEES": "Employees", "STUDENTS": "Students"}
SEMESTERS = {"FIRST": "1st Semester", "SECOND": "2nd Semester", "SUMMER": "Summer"}
_ORDER = list(SEMESTERS)
MIN_SEMESTERS, LAST_SEMESTERS, OLDER = 3, 6, Decimal("0.7")
TREND = Decimal("0.10")  # the newest semester differs from those before it by more than this: it rises or falls
MAX_PEOPLE, MAX_ITEMS, MAX_QUANTITY, MAX_ALLOWANCE, ALLOWANCE = 1_000_000, 200, Decimal(10_000_000), 100, 10
SUPPLIES = property_records.SECTIONS["common-use-supplies"]
_ON_HAND = ("stockonhand", "onhand", "quantityonhand", "qtyonhand", "balance", "balanceonhand", "quantity", "qty")


def ready():
    """Whether migrations/manual/38_supply_distributions.sql was run."""
    if not _READY:
        if db.session.execute(text("SELECT to_regclass('supply_distribution_items')")).scalar() is None:
            return False
        _READY.append(True)
    return True


_READY = []


# ------------------------------------------------------------------ words
def day_text(day):
    return f"{day:%b} {day.day}, {day.year}" if day else ""


def number(value, places=2):
    """1200 -> "1,200"; 0.50 -> "0.5"."""
    if value is None:
        return "—"
    shown = f"{round(Decimal(value), places):,.{places}f}"
    return shown.rstrip("0").rstrip(".") if "." in shown else shown


def per_person(value):
    """A small rate keeps enough digits to be told from 0."""
    return number(value, 2 if value is None or value >= 1 else 4)


def term(school_year, semester):
    return f"{SEMESTERS[semester]}, {school_year}"


def whom(served, group):
    return f"{group} ({SERVED[served]})" if group else f"All {SERVED[served]}"


def title(record):
    return f"Distribution of {day_text(record.distributed_on)}"


def label(record):
    return f"{title(record)} to {whom(record.served, record.group_name)}"


def today():
    return datetime.now(it_assets.MANILA).date()


def term_of(day):
    """The semester a day is usually in: ("2026-2027", "FIRST"). August to December, January to May, June and July."""
    start = day.year if day.month >= 8 else day.year - 1
    return f"{start}-{start + 1}", "FIRST" if day.month >= 8 else "SECOND" if day.month <= 5 else "SUMMER"


def school_years(chosen=""):
    """Those to choose from: the last ten, and the next one."""
    start = int(term_of(today())[0][:4])
    years = [f"{year}-{year + 1}" for year in range(start + 1, start - 10, -1)]
    return years if chosen in years or not re.fullmatch(r"\d{4}-\d{4}", chosen or "") else [*years, chosen]


# ------------------------------------------------------------------ the list
def list_filters(args):
    served, semester = args.get("served", "").upper(), args.get("semester", "").upper()
    return {"q": args.get("q", "").strip()[:100], "served": served if served in SERVED else "",
            "year": args.get("year", "").strip()[:9], "semester": semester if semester in SEMESTERS else ""}


def has_filters(filters):
    return any(filters[name] for name in ("q", "served", "year", "semester"))


def _with_item(like, _word):
    I = SupplyDistributionItem
    return exists().where(I.distribution_id == SupplyDistribution.distribution_id, I.name.ilike(like))


def _conditions(filters):
    D, used = SupplyDistribution, {}
    if filters["q"]:
        used["q"] = matches_any(filters["q"], D.group_name, D.remarks, D.created_by_name, _with_item, among=_all())
    if filters["served"]:
        used["served"] = D.served == filters["served"]
    if filters["year"]:
        used["year"] = equals(D.school_year, filters["year"])
    if filters["semester"]:
        used["semester"] = D.semester == filters["semester"]
    return used


def _all():
    return SupplyDistribution.query.select_from(SupplyDistribution).filter(SupplyDistribution.is_deleted.is_(False))


def list_query(filters):
    D, used = SupplyDistribution, _conditions(filters)
    return (_all().filter(*used.values()).options(selectinload(D.items))
            .order_by(*best_first(used), D.distributed_on.desc(), D.distribution_id.desc()))


def list_options(filters):
    D = SupplyDistribution
    n = count(_all(), _conditions(filters), {"served": D.served, "year": D.school_year, "semester": D.semester})
    return {"served": listed("Served", SERVED, n["served"]),
            "year": found("All School Years", n["year"], filters["year"], reverse=True),
            "semester": listed("All Semesters", SEMESTERS, n["semester"])}


# ------------------------------------------------------------------ Common-Use Supplies: names, units and stock
@dataclass
class Supply:
    name: str
    unit: str
    stock: Decimal = None                     # None: its list has no quantity
    records: list = field(default_factory=list)  # [(record id, its stock)]


def _key(name, unit):
    return fold(name), fold(unit)


def _stock_column(listing_):
    return next((key for key in _ON_HAND if key in listing_.headers), None)


def supplies():
    """{(name, unit): Supply} of Common-Use Supplies; the same item in several rows counts together."""
    listing_ = property_records.load(SUPPLIES)
    column, items = _stock_column(listing_), {}
    for record_id, cells in listing_.records:
        name, unit = (" ".join(cells.get(key, "").split()) if key else "" for key in (listing_.description, listing_.unit))
        if not name:
            continue
        item = items.setdefault(_key(name, unit), Supply(name, unit))
        amount = property_records.number(cells.get(column)) if column else None
        if amount is not None:
            item.stock = (item.stock or 0) + amount
            item.records.append((record_id, amount))
    return items


def _move(changes):
    """Add these amounts to the stock of these records: {record id: amount}."""
    column, now = _stock_column(property_records.load(SUPPLIES)), utcnow()
    for record in PropertyRecord.query.filter(PropertyRecord.record_id.in_(changes)).with_for_update().populate_existing():
        cells = []
        for name, value, *mark in record.cells:
            amount = property_records.number(value) if property_records.plain(name) == column and not mark else None
            cells.append([name, number(amount + changes[record.record_id]) if amount is not None else value, *mark])
        record.cells, record.updated_at = cells, now
    db.session.flush()


def give_back(record):
    """Undo what the distribution took from the stock. Its items keep the note of it (take_again)."""
    changes = Counter()
    for item in record.items:
        for record_id, amount in item.stock_taken:
            changes[record_id] += Decimal(str(amount))
    if changes:
        property_records.lock(SUPPLIES)
        _move(changes)


def _take(items):
    """Subtract the items from the stock. Those not listed there are left alone. Returns the problems; with any, nothing
    was subtracted."""
    property_records.lock(SUPPLIES)
    known, problems, changes = supplies(), [], Counter()
    for item in items:
        item.stock_taken = []
        supply = known.get(_key(item.name, item.unit))
        if supply is None or supply.stock is None:
            continue
        if supply.stock < item.quantity:
            problems.append(f"{supply.name}: only {number(supply.stock)} {supply.unit} in stock.")
            continue
        left, taken = item.quantity, []
        for record_id, amount in supply.records:
            part = min(left, max(amount, Decimal(0)))
            if part > 0:
                taken.append([record_id, str(part)])
                changes[record_id] -= part
                left -= part
        item.stock_taken = taken
    if not problems and changes:
        _move(changes)
    return problems


# ------------------------------------------------------------------ the form
def blank():
    day = today()
    school_year, semester = term_of(day)
    return {"distributed_on": day.isoformat(), "school_year": school_year, "semester": semester, "served": "EMPLOYEES",
            "group_name": "", "people": "", "remarks": "", "from_stock": False, "items": [{}]}


def values_of(record):
    return {"distributed_on": record.distributed_on.isoformat(), "school_year": record.school_year, "semester": record.semester,
            "served": record.served, "group_name": record.group_name, "people": str(record.people), "remarks": record.remarks,
            "from_stock": any(item.stock_taken for item in record.items),
            "items": [{"name": item.name, "unit": item.unit, "quantity": _plain(item.quantity),
                       "left_over": _plain(item.left_over) if item.left_over else "",
                       "lacking": _plain(item.lacking) if item.lacking else ""} for item in record.items]}


def _plain(value):
    return number(value).replace(",", "")


def read_form(form):
    """The form as typed: the values of blank()."""
    columns = [form.getlist(name) for name in ("item_name", "item_unit", "quantity", "left_over", "lacking")]
    items = [dict(zip(("name", "unit", "quantity", "left_over", "lacking"), (cell.strip() for cell in row))) for row in zip(*columns)]
    return {**{name: form.get(name, "").strip() for name in ("distributed_on", "school_year", "semester", "served", "people")},
            "group_name": it_assets.clean_text(form.get("group_name", "")), "remarks": it_assets.clean_long(form.get("remarks", "")),
            "from_stock": form.get("from_stock") == "1", "items": [row for row in items if any(row.values())] or [{}]}


def whole(value, highest):
    value = (value or "").replace(",", "").strip()
    return int(value) if value.isdecimal() and len(value) < 12 and 0 < int(value) <= highest else None


def _amount(value):
    """A quantity typed: at most two decimals. Blank: 0. Not one: None."""
    value = (value or "").replace(",", "").strip()
    try:
        amount = Decimal(value or 0)
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and 0 <= amount <= MAX_QUANTITY and amount == round(amount, 2) else None


def check(values):
    """(the columns of the record, its items, problems)."""
    problems, items, seen = [], [], set()
    day = listing.iso_date(values["distributed_on"])
    if day is None or day < date(2000, 1, 1):
        problems.append("Choose the date distributed.")
    elif day > today():
        problems.append("The date distributed cannot be in the future.")
    years = re.fullmatch(r"(\d{4})-(\d{4})", values["school_year"])
    if not years or int(years[2]) != int(years[1]) + 1:
        problems.append("Choose the school year.")
    if values["semester"] not in SEMESTERS:
        problems.append("Choose the semester.")
    if values["served"] not in SERVED:
        problems.append("Choose who was served.")
    if len(values["group_name"]) > 150:
        problems.append("The office or group can have at most 150 characters.")
    if len(values["remarks"]) > 4000:
        problems.append("The remarks can have at most 4,000 characters.")
    people = whole(values["people"], MAX_PEOPLE)
    if people is None:
        problems.append(f"Enter the number of people served, from 1 to {MAX_PEOPLE:,}.")
    for row in values["items"]:
        if not row:
            continue
        name, unit = it_assets.clean_text(row["name"]), it_assets.clean_text(row["unit"])
        quantity, left_over, lacking = (_amount(row[key]) for key in ("quantity", "left_over", "lacking"))
        called = name or "An item"
        if not name or not unit or len(name) > 255 or len(unit) > 50:
            problems.append(f"{called[:80]}: enter its name and unit.")
        elif _key(name, unit) in seen:
            problems.append(f"{called} is listed twice.")
        elif not quantity:
            problems.append(f"{called}: enter the quantity given, more than 0 and with at most two decimals.")
        elif left_over is None or lacking is None:
            problems.append(f"{called}: left over and lacking are numbers, or blank.")
        elif left_over > quantity:
            problems.append(f"{called}: more is left over than was given.")
        elif left_over and lacking:
            problems.append(f"{called}: it cannot be both left over and lacking.")
        else:
            items.append(SupplyDistributionItem(name=name, unit=unit, quantity=quantity, left_over=left_over, lacking=lacking, stock_taken=[]))
        seen.add(_key(name, unit))
    if not any(values["items"]):
        problems.append("Add at least one item.")
    if len(values["items"]) > MAX_ITEMS:
        problems.append(f"A distribution can have at most {MAX_ITEMS} items.")
    columns = {"distributed_on": day, "people": people,
               **{name: values[name] for name in ("school_year", "semester", "served", "group_name", "remarks")}}
    return columns, items, problems


def save(record, values, user):
    """Save the form as a new distribution (record: None) or over this one. Returns (record, problems): with any, the
    caller rolls back. Logged; the caller commits."""
    columns, items, problems = check(values)
    if problems:
        return record, problems
    new = record is None
    if new:
        record = SupplyDistribution(created_by=user.id, created_by_name=archive.actor_name(user))
    else:
        give_back(record)
    for name, value in columns.items():
        setattr(record, name, value)
    record.updated_at = utcnow()
    if values["from_stock"]:
        problems = _take(items)
        if problems:
            return record, problems
    record.items = items
    db.session.add(record)
    db.session.flush()
    audit.log_event(f"SUPPLY_DISTRIBUTION_{'CREATED' if new else 'UPDATED'}", category="USER", remarks=(
        f"{label(record)}: {record.people:,} people, {len(items)} item{'s' if len(items) != 1 else ''}"))
    return record, []


def version(record):
    return record.updated_at.isoformat()


# ------------------------------------------------------------------ the Archive
def delete(record, user):
    give_back(record)
    archive._mark(record, user)
    audit.log_event("SUPPLY_DISTRIBUTION_DELETED", category="USER", remarks=label(record))


def restore(record, user):
    """It takes from the stock again, if it did before."""
    items = [item for item in record.items if item.stock_taken]
    if items:
        problems = _take(items)
        if problems:
            raise archive.ArchiveError("Its quantities can no longer be subtracted from Common-Use Supplies. " + " ".join(problems))
    archive._unmark(record)
    audit.log_event("SUPPLY_DISTRIBUTION_RESTORED", category="USER", remarks=label(record))


def purge(record):
    audit.log_event("SUPPLY_DISTRIBUTION_PURGED", category="USER", remarks=label(record))
    db.session.delete(record)
    return []


# ------------------------------------------------------------------ usage
@dataclass
class Period:
    """An item in one semester."""
    school_year: str
    semester: str
    given: Decimal = Decimal(0)
    left_over: Decimal = Decimal(0)
    lacking: Decimal = Decimal(0)
    groups: dict = field(default_factory=dict)  # {group: its people}

    @property
    def people(self):
        """All of them, when a distribution was for all (the groups are part of them); else the groups together."""
        return max(self.groups.get("", 0), sum(people for group, people in self.groups.items() if group))

    @property
    def needed(self):
        return self.given - self.left_over + self.lacking

    @property
    def rate(self):
        return self.needed / self.people

    @property
    def term(self):
        return term(self.school_year, self.semester)


@dataclass
class Usage:
    """An item given to employees or to students: its semesters, the oldest first."""
    served: str
    name: str
    unit: str
    periods: list = field(default_factory=list)

    @property
    def given(self):
        return sum(period.given for period in self.periods)

    @property
    def average(self):
        """Per person: the last semesters, each older one counting less."""
        rates = [period.rate for period in reversed(self.periods[-LAST_SEMESTERS:])]
        weights = [OLDER ** n for n in range(len(rates))]
        return sum(rate * weight for rate, weight in zip(rates, weights)) / sum(weights)

    @property
    def enough(self):
        return len(self.periods) >= MIN_SEMESTERS

    @property
    def trend(self):
        """The newest semester against the average of those before it: up, down, steady, or "" without enough history."""
        if not self.enough:
            return ""
        before = [period.rate for period in self.periods[-LAST_SEMESTERS:-1]]
        usual, newest = sum(before) / len(before), self.periods[-1].rate
        if usual == newest or (usual and abs(newest - usual) <= usual * TREND):
            return "steady"
        return "up" if newest > usual else "down"


TRENDS = {"up": ("is-up", "Increasing"), "down": ("is-down", "Decreasing"), "steady": ("is-steady", "Steady"),
          "": ("is-new", "Not enough history")}


def history():
    """Every item of every distribution: [(served, group, school year, semester, people, name, unit, given, left over, lacking)]."""
    D, I = SupplyDistribution, SupplyDistributionItem
    return (db.session.query(D.served, D.group_name, D.school_year, D.semester, D.people, I.name, I.unit, I.quantity, I.left_over, I.lacking)
            .join(I, I.distribution_id == D.distribution_id).filter(D.is_deleted.is_(False))
            .order_by(D.distributed_on, D.distribution_id, I.item_id).all()) if ready() else []


def usage(rows, group=None):
    """{(served, name, unit): Usage}. group: only what was given to this office or group."""
    items, periods = {}, defaultdict(dict)
    for served, of, school_year, semester, people, name, unit, given, left_over, lacking in rows:
        if group is not None and fold(of) != fold(group):
            continue
        key = (served, *_key(name, unit))
        item = items.setdefault(key, Usage(served, name, unit))
        item.name, item.unit = name, unit  # as written the last time
        period = periods[key].setdefault((school_year, semester), Period(school_year, semester))
        period.given += given
        period.left_over += left_over
        period.lacking += lacking
        period.groups[fold(of)] = max(period.groups.get(fold(of), 0), people)
    for key, item in items.items():
        item.periods = sorted(periods[key].values(), key=lambda period: (period.school_year, _ORDER.index(period.semester)))
    return dict(sorted(items.items(), key=lambda pair: (pair[0][1], pair[0][2], pair[0][0])))


def group_names(rows=None):
    """{served: the offices and groups served before}, each once."""
    names = {served: {} for served in SERVED}
    for served, group in (db.session.query(SupplyDistribution.served, SupplyDistribution.group_name)
                          .filter(SupplyDistribution.is_deleted.is_(False)).distinct() if ready() else ()):
        if group:
            names[served].setdefault(fold(group), group)
    return {served: sorted(found_.values(), key=str.lower) for served, found_ in names.items()}


# ------------------------------------------------------------------ the next distribution
@dataclass
class Advice:
    usage: Usage
    basis: str
    suggested: int = None       # None: not enough history
    stock: Decimal = None       # None: not in Common-Use Supplies

    @property
    def request(self):
        """How much more is needed than what is in stock."""
        return None if self.suggested is None else max(0, _up(self.suggested - (self.stock or 0)))


def _up(value):
    return int(Decimal(value).to_integral_value(rounding=ROUND_CEILING))


def suggest(average, people, allowance):
    """The average of a person for these people, plus the allowance (%), rounded up."""
    return _up(round(average * people * (100 + allowance) / 100, 6))


def plan(served, group, people, allowance, rows=None, stock=None):
    """[Advice] for each item ever given to them."""
    rows = history() if rows is None else rows
    stock = supplies() if stock is None else stock
    every, own = usage(rows), usage(rows, group) if group else {}
    advice = []
    for key, item in every.items():
        if key[0] != served:
            continue
        mine = own.get(key)
        used = mine if mine is not None and mine.enough else item
        semesters = min(len(used.periods), LAST_SEMESTERS)
        supply = stock.get(key[1:])
        whose = "" if not group else " of this group" if used is mine else f" of all {SERVED[served].lower()}"
        basis = (f"Last {semesters}{whose}" if used.enough
                 else f"Only {semesters} of {MIN_SEMESTERS} needed")
        advice.append(Advice(used, basis, suggest(used.average, people, allowance) if used.enough else None, supply.stock if supply else None))
    return advice


def plan_filters(args):
    """What the plan is for; problems when it was asked for and something is missing."""
    served = args.get("served", "").upper()
    values = {"served": served if served in SERVED else "EMPLOYEES", "group": it_assets.clean_text(args.get("group", ""))[:150],
              "people": args.get("people", "").strip()[:12], "allowance": args.get("allowance", str(ALLOWANCE)).strip()[:3]}
    asked = "people" in args
    people = whole(values["people"], MAX_PEOPLE)
    allowance = int(values["allowance"]) if values["allowance"].isdecimal() and int(values["allowance"]) <= MAX_ALLOWANCE else None
    problems = []
    if asked and people is None:
        problems.append(f"Enter the number of people, from 1 to {MAX_PEOPLE:,}.")
    if asked and allowance is None:
        problems.append(f"The allowance is a whole number from 0 to {MAX_ALLOWANCE}.")
    return values, people, allowance, problems, asked and not problems
