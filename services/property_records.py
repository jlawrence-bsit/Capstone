"""Property and MOOE, and Common-Use Supplies (Supply and Property Officer): lists filled from imported files.

A record keeps the columns of its file, so each list shows the columns its files have. A row of a file is the record that
has all the same values, else the only one with its number and description, its number, or its description; any other row
is a new record. Importing never deletes.
"""
import hashlib
import json
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from flask_sqlalchemy.pagination import Pagination
from sqlalchemy import func, text

from database.connection import db
from database.models import PropertyRecord, utcnow
from services import asset_imports, audit, filtering, it_assets, listing, sheets
from services.sheets import Column

ImportError_ = it_assets.ImportError_
MAX_RECORDS = 10_000        # in one list
MAX_FILTERS = 4
LONGEST_CELL = 4000


@dataclass(frozen=True)
class Section:
    key: str                # property_records.section
    slug: str               # in the address, and the name of the exported file
    title: str
    noun: str
    icon: str
    nav: str                # the sidebar link, and the name of the page: property.<nav>
    numbers: tuple          # names of the column that identifies a record, the first ones first
    number_label: str


_PROPERTY_NUMBERS = tuple(name for f in it_assets.FIELDS if f.key in ("property_number", "new_property_code", "old_property_code")
                          for name in f.synonyms)
_STOCK_NUMBERS = ("stocknumber", "stockno", "stockcode", "itemcode", "supplycode", "productcode", "sku", "code")
SECTIONS = {s.slug: s for s in (
    Section("PROPERTY_MOOE", "property-mooe", "Property and MOOE", "property and MOOE record", "boxes", "property_mooe",
            _PROPERTY_NUMBERS + _STOCK_NUMBERS, "Property Number"),
    Section("COMMON_USE", "common-use-supplies", "Common-Use Supplies", "common-use supply", "shopping-cart",
            "common_use_supplies", _STOCK_NUMBERS + _PROPERTY_NUMBERS, "Stock Number"),
)}
_DESCRIPTIONS = next(f.synonyms for f in it_assets.FIELDS if f.key == "description") + (
    "supply", "supplies", "nameofsupply", "itemdescriptionspecification", "itemdescriptionspecifications", "product", "productname")
_UNITS = ("unit", "unitofmeasure", "unitofmeasurement", "uom", "unitofissue")

# Names of the same column in different files: "Property No." and "Property Number", "Qty" and "Quantity". Only names that
# always mean the same: a unit cost is not a total cost, a status not always a condition, a room not a building.
_SAME = tuple(f.synonyms for f in it_assets.FIELDS if f.key not in ("description", "acquisition_cost", "location", "condition")) + (
    _DESCRIPTIONS, _STOCK_NUMBERS, _UNITS, ("quantity", "qty", "noofunits"), ("unitcost", "unitprice", "unitvalue", "costperunit"),
    ("totalcost", "totalamount", "totalvalue", "totalprice"), ("stockonhand", "onhand", "quantityonhand", "qtyonhand", "balance", "balanceonhand"),
    ("category", "classification"), ("supplier", "vendor"))

_AMOUNT = re.compile(r"cost|amount|price|value|qty|quantity|total|balance|onhand|(^|instock|available)stocks?$|stockonhand")
_DATED = re.compile(r"date|year|acquired")
_WANTED = re.compile(r"status|condition|office|department|location|room|building|category|class|type|fund|account|brand|supplier|date|year")
_NUMBER = re.compile(r"-?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$")
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_ROW_NUMBERS = ("", "no", "number", "itemno", "itemnumber", "rowno", "seqno", "sequence", "seq")
_TOTALS = re.compile(r"(sub|grand|over ?all)?[ -]*total\b", re.IGNORECASE)

plain = it_assets._plain


def ready():
    """Whether migrations/manual/34_property_records.sql was run."""
    if not _READY:
        if db.session.execute(text("SELECT to_regclass('property_records')")).scalar() is None:
            return False
        _READY.append(True)
    return True


_READY = []


# ------------------------------------------------------------------ the records of a list
@dataclass
class Listing:
    """Every record of a list with the columns of all its files."""
    records: list           # (record id, {column key: value})
    headers: dict           # {column key: its name}, in order
    number: str = None      # the column that identifies a record, the description and the unit: their keys, or None
    description: str = None
    unit: str = None


_kept, _lock = {}, threading.Lock()  # {section: (stamp, Listing)}: read again only when something changed


def load(section):
    if not ready():
        return Listing([], {})
    stamp = tuple(db.session.query(func.count(), func.max(PropertyRecord.record_id), func.max(PropertyRecord.updated_at))
                  .filter(PropertyRecord.section == section.key).one())
    with _lock:
        kept = _kept.get(section.key)
    if kept and kept[0] == stamp:
        return kept[1]
    rows = (db.session.query(PropertyRecord.record_id, PropertyRecord.cells).filter(PropertyRecord.section == section.key)
            .order_by(PropertyRecord.record_id).all())
    headers, records = {}, []
    for record_id, cells in rows:
        for name, _ in cells:
            headers.setdefault(plain(name) or name, name)
        records.append((record_id, {plain(name) or name: value for name, value in cells}))
    filled = {key for _, cells in records for key, value in cells.items() if value}
    headers = {key: name for key, name in headers.items() if key in filled}  # a column without any value is not shown
    found = Listing(records, headers, *_known(section, headers))
    with _lock:
        _kept[section.key] = (stamp, found)
    return found


def _known(section, headers):
    """The number, description and unit columns, by the names in use."""
    return [next((name for name in names if name in headers), None) for names in (section.numbers, _DESCRIPTIONS, _UNITS)]


def readable(header):
    """"UNIT COST" reads "Unit Cost"; short ones (ICS, QTY) and MOOE stay."""
    return header if header != header.upper() else re.sub(r"(?!MOOE)[A-Z]{4,}", lambda m: m[0].capitalize(), header)


# ------------------------------------------------------------------ search, filters and sort
def _years(value):
    return tuple(sorted(set(_YEAR.findall(value))))


def _filterable(found):
    """[(column key, dated)]: the columns whose values repeat, those people look records up by first."""
    chosen = []
    for key in found.headers:
        if key in (found.number, found.description) or (_AMOUNT.search(key) and not _DATED.search(key)):
            continue
        values = [cells[key] for _, cells in found.records if cells.get(key)]
        dated = bool(_DATED.search(key)) and any(_years(v) for v in values)
        if dated:
            values = [year for v in values for year in _years(v)]
        spelled = {v.lower() for v in values}
        if not values or len(spelled) > 40 or max(map(len, spelled)) > 60 or (len(spelled) > 2 and len(spelled) > len(values) * .6):
            continue
        if len(spelled) + (len(values) < len(found.records)) < 2:
            continue
        chosen.append((key, dated))
    order = list(found.headers)
    first = sorted(chosen, key=lambda pair: not _WANTED.search(pair[0]))[:MAX_FILTERS]
    return sorted(first, key=lambda pair: order.index(pair[0]))


def sorts(section, found):
    choices = {"": "Order Added"}
    if found.description:
        choices["name"] = "Description A–Z"
    if found.number:
        choices["number"] = section.number_label
    quantity = _quantity(found)
    if quantity:
        choices["low"] = "Lowest Quantity"
    return choices


def _quantity(found):
    keys = [k for k in found.headers if re.search(r"balance|onhand|qty|quantity|stocks?$", k)]
    return next((k for word in ("balance", "onhand") for k in keys if word in k), keys[0] if keys else None)


def _natural(value):
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.findall(r"\d+|\D+", value.lower())]


def number(value):
    """The number a cell shows, or None."""
    value = (value or "").replace("₱", "").replace("PHP", "").strip()
    try:
        return Decimal(value.replace(",", "")) if _NUMBER.match(value) else None
    except InvalidOperation:
        return None


class View:
    """A list as asked for by the page: its filters with how many records each choice has, and the records found."""

    def __init__(self, section, args):
        self.section, self.found = section, load(section)
        found = self.found
        self.q = (args.get("q") or "").strip()[:100]
        self.columns = _filterable(found)
        self.chosen = {key: (args.get(f"c_{key}") or "").strip()[:100] for key, _ in self.columns}
        self.sorts = sorts(section, found)
        self.sort = args.get("sort") if args.get("sort") in self.sorts else ""
        self.per_page = listing.page_size(args)
        self.page = max(1, args.get("page", 1, type=int) or 1)
        self.has_filters = bool(self.q or any(self.chosen.values()))

        words = self.q.lower().split()
        counts = {key: Counter() for key, _ in self.columns}
        every = {key: Counter() for key, _ in self.columns}
        self.records = []
        for record in found.records:
            cells = record[1]
            values = {key: self._values(cells.get(key, ""), dated) for key, dated in self.columns}
            for key, own in values.items():
                every[key].update(own)
            if words:
                text_ = "\n".join(cells.values()).lower()
                if not all(word in text_ for word in words):
                    continue
            missed = [key for key, value in self.chosen.items() if value and value.lower() not in (v.lower() or filtering.BLANK for v in values[key])]
            if not missed:
                self.records.append(record)
            for key, own in values.items():
                if not missed or missed == [key]:
                    counts[key].update(own)
        self.options = {}
        for key, dated in self.columns:
            counted = {value: counts[key][value] for value in every[key]}
            self.options[f"c_{key}"] = filtering.found("All", counted, self.chosen[key], blank="Blank", reverse=dated,
                                                       key=(lambda v: v) if dated else _natural)
        if self.sort:
            self._sort()

    @staticmethod
    def _values(value, dated):
        """What a record counts as: its value, the years of its date, or "" when it has none."""
        return (_years(value) or ("",)) if dated else (value,)

    def _sort(self):
        found = self.found
        if self.sort == "low":
            key, last = _quantity(found), Decimal("Infinity")

            def rank(record):
                amount = number(record[1].get(key))
                return last if amount is None else amount
        else:
            key = found.description if self.sort == "name" else found.number

            def rank(record):
                value = record[1].get(key, "")
                return (not value, _natural(value))
        self.records = sorted(self.records, key=rank)

    @property
    def filters(self):
        """[(name in the address, column name, choices, chosen)]"""
        return [(f"c_{key}", readable(self.found.headers[key]), self.options[f"c_{key}"], self.chosen[key]) for key, _ in self.columns]

    def pagination(self):
        return _Pages(page=self.page, per_page=self.per_page, error_out=False, records=self.records)


class _Pages(Pagination):
    def _query_items(self):
        start = (self.page - 1) * self.per_page
        return self._query_args["records"][start:start + self.per_page]

    def _query_count(self):
        return len(self._query_args["records"])


def is_amount(found, key):
    return key != found.number and bool(_AMOUNT.search(key)) and not _DATED.search(key)


def workbook(view):
    """The records found as an Excel file that can be imported again."""
    found, columns, kinds = view.found, [], {}
    for key, header in found.headers.items():
        values = [cells[key] for _, cells in view.records if cells.get(key)]
        kind = "text"
        if values and is_amount(found, key) and all(number(v) is not None for v in values):
            kind = "money" if any("." in v for v in values) else "number"
        elif any(len(v) > 60 for v in values):
            kind = "long"
        kinds[key] = kind
        longest = max([len(header)] + [len(v) for v in values])
        columns.append(Column(key, header, kind, 44 if kind == "long" else min(max(longest + 3, 12), 34)))
    rows = [{key: number(value) if kinds[key] in ("money", "number") and value else value for key, value in cells.items()}
            for _, cells in view.records]
    return sheets.workbook(sheets.sheet_title(view.section.title, set()), columns, rows)


# ------------------------------------------------------------------ importing
KINDS = {"add": ("import-add", "New"), "update": ("import-update", "Updated"), "same": ("import-same", "Unchanged"),
         "skip": ("import-same", "Not imported")}


@dataclass
class Row:
    row: int
    kind: str
    cells: list                                  # as shown: one a column
    record_id: int = None
    was: dict = field(default_factory=dict)      # {column position: the value it replaces}
    note: str = ""


@dataclass
class Plan:
    headers: list                                # the columns as the file names them
    keys: list
    names: list                                  # the columns as the list names them
    rows: list

    def count(self, *kinds):
        return sum(row.kind in kinds for row in self.rows)

    def digest(self):
        body = json.dumps([(r.row, r.kind, r.record_id, sorted(r.was.items())) for r in self.rows])
        return hashlib.sha256(body.encode()).hexdigest()


def read(name, body):
    """The table of a file, ready for it_assets.hold: its headers (each once) and its rows as text."""
    table = asset_imports.read_import(name, body)
    rows = [[raw[0]] + [asset_imports.cell_text(cell)[:LONGEST_CELL] for cell in raw[1:]] for raw in table["rows"]]
    keep = [at for at, header in enumerate(table["headers"]) if not _is_row_number(header, [row[at + 1] for row in rows])]
    headers, used = [], set()
    for at in keep:
        header, count = it_assets.clean_text(table["headers"][at], 120), 1
        name_ = header
        while (plain(name_) or name_) in used:
            count += 1
            name_ = f"{header} ({count})"
        used.add(plain(name_) or name_)
        headers.append(name_)
    if not headers:
        raise ImportError_("No table was found in the file. Its first rows need the column names.")
    kept, notes = [], {}
    for row in rows:
        cells, note = [row[at + 1] for at in keep], _skipped(row[1:])
        if note:
            notes[str(row[0])] = note  # as text: it is held as JSON
            cells[0] = cells[0] or next(filter(None, row[1:]))  # a heading may be in the column that counts the rows
        elif not any(cells):
            continue
        kept.append([row[0]] + cells)
    return {**table, "headers": headers, "rows": kept, "notes": notes}


def _is_row_number(header, values):
    """A column that only counts the rows (1, 2, 3, ...)."""
    found = [int(v) for v in values if v.isdigit()]
    return (plain(header) in _ROW_NUMBERS and bool(found) and len(found) >= sum(bool(v) for v in values) * .7
            and found == sorted(set(found)) and found[-1] <= len(values) * 2)


def _same(a, b):
    """The same value, however a number is written: 83000 and 83,000.00."""
    if a.split() == b.split():
        return True
    one, two = number(a), number(b)
    return one is not None and one == two and not (a.lstrip("-").startswith("0") and one >= 1) and not (
        b.lstrip("-").startswith("0") and two >= 1)


def _canonical(value):
    amount = number(value)
    if amount is None or (value.lstrip("-").startswith("0") and amount >= 1):
        return " ".join(value.split())
    return format(amount.normalize(), "f")


def _skipped(cells):
    """Why a row of the file is not a record, or ""."""
    filled, width = [cell for cell in cells if cell], len(cells)
    if width > 2 and len(filled) == 1:
        return "Heading or note"
    if filled and _TOTALS.match(filled[0]) and len(filled) * 2 <= width:
        return "Total"
    return ""


def build_plan(section, data):
    """What importing a held file would do, row by row."""
    found, headers = load(section), data["headers"]
    keys = _columns(found, headers)
    names = [found.headers.get(key, header) for key, header in zip(keys, headers)]
    number_key, name_key, unit_key = _known(section, keys)
    # The columns that say which record a row is, where the file and the list both have them.
    number_key, name_key, unit_key = (key if key in found.headers else None for key in (number_key, name_key, unit_key))

    def tiers(cells):
        code, name, unit = (" ".join(cells.get(key, "").lower().split()) if key else "" for key in (number_key, name_key, unit_key))
        return ((code, name, unit) if code and name else None, code or None, (name, unit) if name else None)

    def whole(cells):
        return tuple(_canonical(cells.get(key, "")) for key in keys)

    rows, pending = [], []
    for raw in data["rows"]:
        cells = raw[1:]
        note = data["notes"].get(str(raw[0]), "")
        row = Row(raw[0], "skip" if note else "add", cells, note=note)
        rows.append(row)
        if not note:
            pending.append((row, dict(zip(keys, cells))))

    # 1. all the same values, each record once
    identical, taken = {}, set()
    for record_id, cells in found.records:
        identical.setdefault(whole(cells), []).append(record_id)
    for row, cells in pending:
        same = identical.get(whole(cells))
        if same:
            row.kind, row.record_id = "same", same.pop(0)
            taken.add(row.record_id)

    # 2. the only one with the same number and description, then number, then description
    saved = dict(found.records)
    of_file = {row.row: tiers(cells) for row, cells in pending}
    of_list = {record_id: tiers(cells) for record_id, cells in found.records}
    for tier in range(3):
        in_file = Counter(t[tier] for t in of_file.values() if t[tier])
        in_list = {}
        for record_id, t in of_list.items():
            if t[tier]:
                in_list.setdefault(t[tier], []).append(record_id)
        for row, cells in pending:
            key = of_file[row.row][tier]
            matches = in_list.get(key, ())
            if row.kind != "add" or not key or in_file[key] != 1 or len(matches) != 1 or matches[0] in taken:
                continue
            old = saved[matches[0]]
            if tier == 2 and of_file[row.row][1] and of_list[matches[0]][1]:
                continue  # the same description with another number: another item
            row.record_id, row.kind = matches[0], "update"
            taken.add(row.record_id)
            row.was = {at: old.get(k, "") for at, k in enumerate(keys) if not _same(cells[k], old.get(k, ""))}
    if len(found.records) + sum(row.kind == "add" for row in rows) > MAX_RECORDS:
        raise ImportError_(f"The list can hold at most {MAX_RECORDS:,} records.")
    return Plan(headers, keys, names, rows)


def _columns(found, headers):
    """The column key of each column of a file: the list's column with that name, or with another name for the same
    thing; else a new column."""
    keys = [plain(h) or h for h in headers]
    used = set(keys)
    for at, key in enumerate(keys):
        if key in found.headers:
            continue
        for names in _SAME:
            other = next((n for n in names if n in found.headers and n not in used), None) if key in names else None
            if other:
                keys[at] = other
                used.add(other)
                break
    return keys


def lock(section):
    """One import or deletion at a time in each list."""
    db.session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:name))"), {"name": f"property_records:{section.key}"})


def save(section, plan, user):
    now, new = utcnow(), []
    changed = {row.record_id: row for row in plan.rows if row.kind == "update"}
    if changed:
        for record in PropertyRecord.query.filter(PropertyRecord.section == section.key, PropertyRecord.record_id.in_(changed)):
            row = changed[record.record_id]
            values = {plan.keys[at]: row.cells[at] for at in row.was}
            cells = [[name, values.pop(plain(name) or name, value)] for name, value in record.cells]
            cells += [[plan.names[plan.keys.index(key)], value] for key, value in values.items()]
            record.cells, record.updated_at, record.updated_by = cells, now, user.id
    for row in plan.rows:
        if row.kind == "add":
            new.append({"section": section.key, "cells": [list(pair) for pair in zip(plan.names, row.cells)],
                        "created_at": now, "updated_at": now, "updated_by": user.id})
    if new:
        db.session.execute(PropertyRecord.__table__.insert(), new)


def delete(section, ids, user):
    """Delete these records; how many were."""
    lock(section)
    records = PropertyRecord.query.filter(PropertyRecord.section == section.key, PropertyRecord.record_id.in_(ids)).all()
    if not records:
        return 0
    found, names = load(section), []
    for record in records:
        cells = {plain(name) or name: value for name, value in record.cells}
        names.append(" ".join((cells.get(found.number) or cells.get(found.description) or next(filter(None, cells.values()), "")).split())[:60])
        db.session.delete(record)
    shown = ", ".join(names[:5]) + (f" and {len(names) - 5:,} more" if len(names) > 5 else "")
    audit.log_event("PROPERTY_RECORDS_DELETED", category="USER",
                    remarks=f"Deleted {counted(len(records), 'record')} from {section.title}: {shown}")
    return len(records)


def counted(n, noun):
    return f"{n:,} {noun}{'' if n == 1 else 's'}"
