"""Property and MOOE, and Common-Use Supplies (Supply and Property Officer): lists filled from imported files.

A record keeps every column of its file, whatever they are. The list of Property and MOOE shows the standard columns (table()), the
list of Common-Use Supplies those its files have; a record's View page shows all of them. A row of a file is the record that
has all the same values, else the only one with its number and description, its number, or its description; any other row
is a new record. Importing never deletes.

As in IT Asset Management, what a file says is not edited here, except the Condition and the columns of EDITABLE (location,
assigned user, remarks; the accountable person is only shown), on a record's Edit page. The tables of the lists leave
the Condition and the Remarks out: they are in the import's preview, where they can be typed, and on a record's View and Edit pages. A blank one in a file
never empties a saved one.
"""
import hashlib
import json
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, text

from database.connection import db
from database.models import AdminActivityLog, PropertyRecord, utcnow
from services.lab_custodian import asset_imports, it_assets
from services.shared import audit, filtering, listing, sheets
from services.shared.sheets import Column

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
    kept: tuple = ("condition",)  # the columns of KEPT that are typed in the preview, when the file has them


_PROPERTY_NUMBERS = tuple(name for f in it_assets.FIELDS if f.key in ("property_number", "new_property_code", "old_property_code")
                          for name in f.synonyms)
_STOCK_NUMBERS = ("stocknumber", "stockno", "stockcode", "itemcode", "supplycode", "productcode", "sku", "code")
SECTIONS = {s.slug: s for s in (
    Section("PROPERTY_MOOE", "property-mooe", "Property and MOOE", "property and MOOE record", "boxes", "property_mooe",
            _PROPERTY_NUMBERS + _STOCK_NUMBERS, ("remarks", "condition")),
    Section("COMMON_USE", "common-use-supplies", "Common-Use Supplies", "common-use supply", "office-supplies",
            "common_use_supplies", _STOCK_NUMBERS + _PROPERTY_NUMBERS),
)}
_DESCRIPTIONS = next(f.synonyms for f in it_assets.FIELDS if f.key == "description") + (
    "supply", "supplies", "nameofsupply", "itemdescriptionspecification", "itemdescriptionspecifications", "product", "productname")
_UNITS = ("unit", "unitofmeasure", "unitofmeasurement", "uom", "unitofissue")

# What one item costs, whatever a file calls it; and the names of a place, and of a room.
_ONE_COST = re.compile(r"^(cost|price)$|^(unit|acquisition|acq|purchase|original).*(cost|price|value)|^(cost|price)per|^costofacq")
_PLACES = ("location", "currentlocation", "assignedlocation", "physicallocation", "whereabouts", "locationroom", "roomlocation")
_ROOMS = ("room", "roomno", "roomnumber", "roomname", "roomassignment")

# Names of the same column in different files: "Property No." and "Property Number", "Qty" and "Quantity". Only names that
# always mean the same: a unit cost is not a total cost, a status not always a condition, a room not a building.
_SAME = tuple(f.synonyms for f in it_assets.FIELDS if f.key not in ("description", "acquisition_cost", "location", "condition")) + (
    _DESCRIPTIONS, _STOCK_NUMBERS, _UNITS, ("quantity", "qty", "noofunits"), ("unitcost", "unitprice", "unitvalue", "costperunit"),
    ("totalcost", "totalamount", "totalvalue", "totalprice"), ("stockonhand", "onhand", "quantityonhand", "qtyonhand", "balance", "balanceonhand"),
    ("category", "classification"), ("supplier", "vendor"), _PLACES, _ROOMS)

_AMOUNT = re.compile(r"cost|amount|price|value|qty|quantity|total|balance|onhand|(^|instock|available)stocks?$|stockonhand")
_DATED = re.compile(r"date|year|acquired")
_WANTED = re.compile(r"status|condition|office|department|location|room|building|category|class|type|fund|account|brand|supplier|date|year")
_NUMBER = re.compile(r"-?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$")
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_ROW_NUMBERS = ("", "no", "number", "itemno", "itemnumber", "rowno", "seqno", "sequence", "seq")
_TOTALS = re.compile(r"(sub|grand|over ?all)?[ -]*total\b", re.IGNORECASE)

# The columns that can be edited besides those of Section.kept: {name of a column: its field}
EDITABLE = {name: f for f in it_assets.EDITABLE if f.key != "condition" for name in f.synonyms}
CONDITION, REMARKS = it_assets.FIELD_BY_KEY["condition"], it_assets.FIELD_BY_KEY["remarks"]
KEPT = {"remarks": REMARKS, "condition": CONDITION}

plain = it_assets._heading  # "Property #" is "Property No."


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
    kept: dict = field(default_factory=dict)  # {key of Section.kept that the list has: the key of its column}
    widest: list = ()       # rows made of the widest values of each column in the whole list: {column key: value}
    table: object = None    # what table() made of it
    every: dict = field(default_factory=dict)  # headers with the columns that no page shows, for the export: blank ones, and ...
    counted: dict = field(default_factory=dict)  # {record id: {column key: value}}: ... those that count the rows of a file ("No.")


def _widest(headers, records, rows=3):
    """The widest values of each column, so that its width on the page is the same whichever records are shown."""
    def width(value):
        return sum(.5 if ch in " .,:;-/'()|ilj1" else 1.25 if ch.isupper() else 1 for ch in value)
    columns = {key: sorted({cells.get(key, "")[:60] for _, cells in records}, key=width, reverse=True)[:rows] for key in headers}
    return [{key: values[at] if at < len(values) else "" for key, values in columns.items()} for at in range(rows)]


def import_remarks(section, file_name, done):
    """What the Activity Logs say of an import; newest_file() reads the name of the file from it."""
    return f"Imported “{file_name}” to {section.title}: {done}"


def newest_file(section):
    """The name of the last file that added or updated records of the list, or None."""
    start, end = import_remarks(section, "\0", "").split("\0")
    remarks = (db.session.query(AdminActivityLog.remarks)
               .filter(AdminActivityLog.action == "PROPERTY_RECORDS_IMPORTED", AdminActivityLog.remarks.startswith(start, autoescape=True),
                       AdminActivityLog.remarks.contains(end, autoescape=True))
               .order_by(AdminActivityLog.created_at.desc()).limit(1).scalar())
    return remarks.removeprefix(start).rpartition(end)[0] if remarks else None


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
    names, order, shapes, counted, records = {}, [], set(), {}, []
    for record_id, cells in rows:
        keys = [("#" if mark else "") + (plain(name) or name) for name, _, *mark in cells]
        if tuple(keys) not in shapes:  # the columns of another file
            shapes.add(tuple(keys))
            names = {key: cell[0] for key, cell in zip(keys, cells)} | names
            sheets.add_columns(order, keys)
        records.append((record_id, {key: cell[1] for key, cell in zip(keys, cells) if len(cell) == 2}))
        counted[record_id] = {key: cell[1] for key, cell in zip(keys, cells) if len(cell) > 2}
    every = {key: names[key] for key in order}
    filled = {key for _, cells in records for key, value in cells.items() if value}
    headers = {key: name for key, name in every.items() if key in filled}  # one without any value is not shown
    kept = {}
    for name in section.kept if records else ():
        key = _find(name, headers, lambda key: [cells.get(key, "") for _, cells in records])
        if key is not None:
            kept[name] = key
    found = Listing(records, headers, *_known(section, headers), kept, _widest(headers, records), every=every, counted=counted)
    with _lock:
        _kept[section.key] = (stamp, found)
    return found


def table_columns(found):
    """{column key: its name} of the list's table: all but the remarks and the condition, which are on the View and Edit pages only."""
    return {key: name for key, name in found.headers.items() if key not in found.kept.values() and not asset_imports.off_table(name)}


@dataclass
class Table:
    """What the page of a list shows of its records."""
    columns: dict           # {column key: its heading}
    rows: dict              # {record id: {column key: value}}
    number: str             # the columns of the number and the description, or None, and those of amounts
    description: str
    amounts: set
    widest: list


def table(section, found):
    """The table of a list. Property and MOOE: the standard columns (it_assets.STANDARD), whatever each file calls them;
    every other column of a file is on the record's View page. Common-Use Supplies, which have other things to tell (stock
    number, unit, quantity): the columns of their files."""
    if found.table is None:
        if section.slug == "property-mooe":
            columns = dict(it_assets.STANDARD)
            read = _standard_reader(section, found.headers)
            rows = {record_id: read(cells) for record_id, cells in found.records}
            found.table = Table(columns, rows, "property_number", "description", {"acquisition_cost"}, _widest(columns, rows.items()))
        else:
            columns = table_columns(found)
            found.table = Table(columns, dict(found.records), found.number, found.description,
                                {key for key in columns if is_amount(found, key)}, found.widest)
    return found.table


def _standard_names(section, headers):
    """{key of it_assets.STANDARD: (the columns named so, those whose name contains a known one: "Location of Property")}"""
    named = {name for f in it_assets.FIELDS for name in f.synonyms} | set(section.numbers)
    names = {}
    for key in it_assets.STANDARD:
        known = {"property_number": section.numbers, "description": _DESCRIPTIONS}.get(key, it_assets.FIELD_BY_KEY[key].synonyms)
        exact = [name for name in dict.fromkeys((*known, *asset_imports.LOOSE.get(key, ()))) if name in headers]
        close = [name for name in headers if name not in named and any(len(one) >= 5 and one in name for one in known)
                 and (key == "acquisition_year" or not _DATED.search(name)) and not asset_imports.off_table(name)]
        names[key] = (exact, close)
    names["acquisition_cost"] = (_cost_columns(headers), [])  # what one item costs, never a total
    return names


def _standard_reader(section, headers):
    """A function that gives a record's values of it_assets.STANDARD. Files name these columns differently, so each record is
    read by the names it has."""
    names = _standard_names(section, headers)

    def read(cells):
        values = {}
        for key, (exact, close) in names.items():
            own = [name for name in exact if name in cells] or [name for name in close if name in cells]
            values[key] = next((cells[name] for name in own if cells[name]), "")
        return values
    return read


def _known(section, headers):
    """The number, description and unit columns, by the names in use."""
    return [next((name for name in names if name in headers), None) for names in (section.numbers, _DESCRIPTIONS, _UNITS)]


def _find(name, keys, values):
    """The column of a file or list that holds one of KEPT, or None. values(key): the values of a column."""
    return _condition(keys, values) if name == "condition" else _remarks(keys)


def _remarks(keys):
    """The column of the remarks, or None: one with a name of theirs, else one like "2025 Remarks"."""
    return next((key for key in keys if key in REMARKS.synonyms), None) or next((key for key in keys if "remark" in key), None)


def _condition(keys, values):
    """The column that holds the condition, or None: one named Condition, else a Status column that holds conditions.
    values(key): the values of a column."""
    named = [key for key in keys if re.search(r"condition(?!ing|er)", key) and not re.search(r"condition(ing|er)", key)]
    if named:
        return "condition" if "condition" in named else named[0]
    for key in keys:
        if key in CONDITION.synonyms:
            held = [[0, value] for value in values(key) if value]
            if held and asset_imports._holds_conditions(held, 0):
                return key
    return None


readable = it_assets.tidy_heading


# ------------------------------------------------------------------ search and filters
# Property and MOOE: an item that costs 50,000 or more is property, a cheaper one is MOOE.
PROPERTY_COST = Decimal(50_000)
TYPES = {"property": "Property", "mooe": "MOOE", filtering.BLANK: "No cost"}
_COST = re.compile(r"cost|price|value|amount")
_NOT_COST = re.compile(r"total|shortage|overage|depreciat|residual|salvage|book|carrying")


def _cost_columns(headers):
    """The columns that say what one item costs, the surest first. A total covers several items, so it never decides."""
    keys = [key for key in headers if _COST.search(key) and not _NOT_COST.search(key) and not _DATED.search(key)]
    return sorted(keys, key=lambda key: ("unit" not in key, "acquisition" not in key, "cost" not in key))


def type_of(cells, columns):
    """The type of a record (TYPES), by the first of these columns with an amount. Files name the cost differently."""
    for key in columns:
        amount = number(re.sub(r"^\s*(?:PHP|Php|P)\s*(?=\d)", "", cells.get(key) or ""))
        if amount is not None:
            return "property" if amount >= PROPERTY_COST else "mooe"
    return filtering.BLANK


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
        spelled = {filtering.fold(v) for v in values}
        if not values or len(spelled) > 40 or max(map(len, spelled)) > 60 or (len(spelled) > 2 and len(spelled) > len(values) * .6):
            continue
        if len(spelled) + (len(values) < len(found.records)) < 2:
            continue
        chosen.append((key, dated))
    order = list(found.headers)
    first = sorted(chosen, key=lambda pair: not _WANTED.search(pair[0]))[:MAX_FILTERS]
    return sorted(first, key=lambda pair: order.index(pair[0]))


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
        costs = _cost_columns(found.headers) if section.slug == "property-mooe" else []
        self.type = args.get("type") if costs and args.get("type") in TYPES else ""
        self.has_filters = bool(self.q or self.type or any(self.chosen.values()))

        words = self.q.lower().split()
        counts = {key: Counter() for key, _ in self.columns}
        every = {key: Counter() for key, _ in self.columns}
        types, every_type = Counter(), Counter()
        self.records = []
        for record in found.records:
            cells = record[1]
            values = {key: self._values(cells.get(key, ""), dated) for key, dated in self.columns}
            for key, own in values.items():
                every[key].update(own)
            kind = type_of(cells, costs)
            every_type[kind] += 1
            if words:
                text_ = "\n".join(cells.values()).lower()
                if not all(word in text_ for word in words):
                    continue
            missed = [key for key, value in self.chosen.items() if value and filtering.fold(value) not in (filtering.fold(v) or filtering.BLANK for v in values[key])]
            if not missed:
                types[kind] += 1
            if self.type and kind != self.type:
                missed.append("type")
            if not missed:
                self.records.append(record)
            for key, own in values.items():
                if not missed or missed == [key]:
                    counts[key].update(own)
        self.options = {}
        if costs:
            labels = {key: label for key, label in TYPES.items() if key != filtering.BLANK or every_type[key] or self.type == key}
            self.options["type"] = filtering.listed("All", labels, types)
        for key, dated in self.columns:
            counted = {value: counts[key][value] for value in every[key]}
            self.options[f"c_{key}"] = filtering.found("All", counted, self.chosen[key], blank="Blank", reverse=dated,
                                                       key=(lambda v: v) if dated else _natural)

    @staticmethod
    def _values(value, dated):
        """What a record counts as: its value, the years of its date, or "" when it has none."""
        return (_years(value) or ("",)) if dated else (value,)

    @property
    def filters(self):
        """[(name in the address, column name, choices, chosen)]"""
        types = [("type", "Type", self.options["type"], self.type)] if "type" in self.options else []
        return types + [(f"c_{key}", readable(self.found.headers[key]), self.options[f"c_{key}"], self.chosen[key]) for key, _ in self.columns]

    def pagination(self):
        return listing.page_of(self.records)


def is_amount(found, key):
    return key != found.number and bool(_AMOUNT.search(key)) and not _DATED.search(key)


def workbook(view):
    """The records found as an Excel file that can be imported again: with every column of their files, also those that no page shows."""
    found, columns, kinds = view.found, [], {}
    records = [cells | found.counted.get(record_id, {}) for record_id, cells in view.records]
    for key, header in (found.every or found.headers).items():
        values = [cells[key] for cells in records if cells.get(key)]
        kind = "text"
        if values and (is_amount(found, key) or key.startswith("#")) and all(number(v) is not None for v in values):
            kind = "money" if any("." in v for v in values) else "number"
        elif any(len(v) > 60 for v in values):
            kind = "long"
        kinds[key] = kind
        longest = max([len(header)] + [len(v) for v in values])
        columns.append(Column(key, header, kind, 44 if kind == "long" else min(max(longest + 3, 12), 34)))
    rows = [{key: number(value) if kinds[key] in ("money", "number") and value else value for key, value in cells.items()}
            for cells in records]
    return sheets.workbook(sheets.sheet_title(view.section.title, set()), columns, rows)


# ------------------------------------------------------------------ importing
@dataclass
class Row:
    row: int
    kind: str
    cells: list                                  # as shown: one a column
    record_id: int = None
    was: dict = field(default_factory=dict)      # {column position: the value it replaces}
    counts: list = ()                            # [[position in the file, heading, value]] of the columns that count its rows
    note: str = ""
    saved: dict = field(default_factory=dict)    # {key of KEPT: the value of its record}
    carried: list = field(default_factory=list)  # those the file gives no value for: the saved one is shown and kept


@dataclass
class Plan:
    headers: list                                # the columns as the file names them
    keys: list
    names: list                                  # the columns as the list names them
    rows: list
    kept: dict = field(default_factory=dict)     # {key of Section.kept that the file has: the position of its column}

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
    counts = {str(row[0]): [[at, it_assets.clean_text(table["headers"][at], 120), row[at + 1]] for at in range(len(table["headers"])) if at not in keep]
              for row in rows} if len(keep) < len(table["headers"]) else {}
    return {**table, "headers": headers, "rows": kept, "notes": notes, "counts": counts}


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


def _kept_column(name, found, keys, rows):
    """The position of a file's Remarks or Condition, or None when it has none. Its key in `keys` becomes the one of the
    list's (`keys` is changed)."""
    own = found.kept.get(name)
    at = {key: n for n, key in reversed(list(enumerate(keys)))}
    key = _find(name, keys, lambda key: [row[at[key] + 1] for row in rows])
    if (key is None or name not in key) and own in at:
        key = own
    if key is None:
        return None
    if own and own not in at:
        keys[at[key]] = own
    return at[key]


def read_edits(text_, plan):
    """What was typed in the preview (JSON from its page): {position of the row: {key of KEPT: text}}."""
    try:
        sent = json.loads(text_ or "{}")
    except ValueError:
        return {}
    return {int(n): {name: _clean(KEPT[name], typed[name])[:KEPT[name].max_length] for name in plan.kept
                     if isinstance(typed.get(name), str)}
            for n, typed in (sent.items() if isinstance(sent, dict) else ())
            if n.isdecimal() and int(n) < len(plan.rows) and isinstance(typed, dict)}


def _clean(field_, value):
    return (it_assets.clean_long if field_.kind == "long" else it_assets.clean_text)(value)


def build_plan(section, data, edits=None):
    """What importing a held file would do, row by row. edits: what was typed in the preview (read_edits); it does not
    change which record a row is."""
    found, headers = load(section), list(data["headers"])
    keys = _columns(found, headers, section)
    records = [[row[0], *row[1:]] for row in data["rows"] if str(row[0]) not in data["notes"]]
    kept = {name: _kept_column(name, found, keys, records) for name in section.kept}
    kept = {name: at for name, at in kept.items() if at is not None}
    names = [found.headers.get(key, header) for key, header in zip(keys, headers)]
    number_key, name_key, unit_key = _known(section, keys)
    # The columns that say which record a row is, where the file and the list both have them.
    number_key, name_key, unit_key = (key if key in found.headers else None for key in (number_key, name_key, unit_key))

    def tiers(cells):
        code, name, unit = (" ".join(cells.get(key, "").lower().split()) if key else "" for key in (number_key, name_key, unit_key))
        return ((code, name, unit) if code and name else None, code or None, (name, unit) if name else None)

    apart = [keys[at] for at in kept.values()]

    def whole(cells):  # these apart: the same item in another condition is the same record
        return tuple(_canonical(cells.get(key, "")) for key in keys if key not in apart)

    def alike(one, other):  # how many of these are the same
        return sum(" ".join(one.get(key, "").lower().split()) == " ".join(other.get(key, "").lower().split()) for key in apart)

    rows, pending = [], []
    for raw in data["rows"]:
        cells = raw[1:]
        note = data["notes"].get(str(raw[0]), "")
        row = Row(raw[0], "skip" if note else "add", cells, note=note, counts=data.get("counts", {}).get(str(raw[0]), []))
        rows.append(row)
        if not note:
            pending.append((row, dict(zip(keys, cells))))

    # 1. all the same values, each record once: first those with the same remarks and condition too
    saved, identical, taken = dict(found.records), {}, set()
    for record_id, cells in found.records:
        identical.setdefault(whole(cells), []).append(record_id)
    for least in range(len(apart), -1, -1):
        for row, cells in pending:
            if row.kind != "add":
                continue
            same = identical.get(whole(cells), [])
            match = next((i for i in same if alike(saved[i], cells) >= least), None)
            if match is not None:
                same.remove(match)
                row.kind, row.record_id = "same", match
                taken.add(match)

    # 2. the only one with the same number and description, then number, then description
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
            row.was = {at: old.get(k, "") for at, k in enumerate(keys) if k not in apart and not _same(cells[k], old.get(k, ""))}

    # 3. the remarks and the condition: the typed one, else the file's, else the saved one
    for position, row in enumerate(rows):
        if row.kind == "skip":
            continue
        for name, at in kept.items():
            old = row.saved[name] = saved[row.record_id].get(keys[at], "") if row.record_id else ""
            value = (edits or {}).get(position, {}).get(name, row.cells[at])
            if old and not value:
                value = old
                row.carried.append(name)
            row.cells[at] = value
            if row.record_id and not _same(value, old):
                row.was[at] = old
        if row.record_id:
            row.kind = "update" if row.was else "same"
    if len(found.records) + sum(row.kind == "add" for row in rows) > MAX_RECORDS:
        raise ImportError_(f"The list can hold at most {MAX_RECORDS:,} records.")
    return Plan(headers, keys, names, rows, kept)


def _columns(found, headers, section):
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
    # Named in a way that is in none of these ("Unit Cost" and "Acquisition Cost"): the same when each has only one such column.
    ours, theirs = _standard_names(section, found.headers), _standard_names(section, keys)
    for field_ in it_assets.STANDARD:
        one, other = ([name for group in names[field_] for name in group] for names in (ours, theirs))
        if field_ == "location" or len(one) != 1 or len(other) != 1 or other[0] in found.headers or one[0] in used:
            continue
        if field_ == "acquisition_cost" and not (_ONE_COST.search(one[0]) and _ONE_COST.search(other[0])):
            continue
        keys[keys.index(other[0])] = one[0]
        used.add(one[0])
    return keys


def lock(section):
    """One import at a time in each list."""
    db.session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:name))"), {"name": f"property_records:{section.key}"})


def _add_counts(cells, row):
    """The column that counts the rows of the file ("No."), in its place: kept for the export only, and marked so."""
    for at, header, value in row.counts:
        cells.insert(at, [header, value, "row number"])


def save(section, plan, user):
    now, new = utcnow(), []
    changed = {row.record_id: row for row in plan.rows if row.kind == "update"}
    if changed:
        for record in PropertyRecord.query.filter(PropertyRecord.section == section.key, PropertyRecord.record_id.in_(changed)):
            row = changed[record.record_id]
            values = {plan.keys[at]: row.cells[at] for at in row.was}
            cells = [[name, values.pop(plain(name) or name, value) if not mark else value, *mark] for name, value, *mark in record.cells
                     if not mark or not row.counts]
            had = {plain(cell[0]) or cell[0] for cell in cells if len(cell) == 2}
            cells += [[plan.names[at], row.cells[at]] for at, key in enumerate(plan.keys) if key not in had]
            _add_counts(cells, row)
            record.cells, record.updated_at, record.updated_by = cells, now, user.id
    for row in plan.rows:
        if row.kind == "add":
            cells = [list(pair) for pair in zip(plan.names, row.cells)]
            _add_counts(cells, row)
            new.append({"section": section.key, "cells": cells,
                        "created_at": now, "updated_at": now, "updated_by": user.id})
    if new:
        db.session.execute(PropertyRecord.__table__.insert(), new)


# ------------------------------------------------------------------ one record: its View and Edit pages
_ASSIGNMENT = ("accountable_person", "location", "assigned_to", "remarks")  # their order on a page, as for an IT asset


def details(section, record):
    """(name, official, condition, others): what the record is called, the columns of its file that are not edited,
    [(name, value)], and those that are: (key, name, value, longest), the condition and a list of the others.
    Without a longest length (the accountable person) it is only shown."""
    found = load(section)
    cells = {plain(name) or name: (name, value) for name, value, *mark in record.cells if not mark}
    key = found.kept.get("condition") or "condition"
    remarks = (found.kept.get("remarks") or "remarks") if "remarks" in section.kept else None
    editable = [(key, CONDITION.label, cells.get(key, ("", ""))[1], CONDITION.max_length)]
    official = []
    numbers = [own for own in cells if own in section.numbers and not it_assets.is_old_number(cells[own][0])]
    if numbers:  # an old property number always comes before the present one
        order = [own for own in cells if not it_assets.is_old_number(cells[own][0])]
        at = order.index(numbers[0])
        order[at:at] = [own for own in cells if own not in order]
        cells = {own: cells[own] for own in order}
    for own, (name, value) in cells.items():
        if own == key:
            continue
        if own in EDITABLE or own == remarks:
            field_ = EDITABLE.get(own, REMARKS)
            editable.append((own, readable(name), value, None if field_.key == it_assets.FIXED else field_.max_length))
        elif value or own in found.headers:
            official.append((it_assets.detail_label(name), value))
    if remarks and remarks not in cells:
        editable.append((remarks, readable(found.headers.get(remarks, REMARKS.label)), "", REMARKS.max_length))
    title = next((" ".join(cells[k][1].split()) for k in (found.number, found.description) if k in cells and cells[k][1].strip()), "")
    return title[:120] or f"Record {record.record_id}", official, editable[0], sorted(
        editable[1:], key=lambda one: _ASSIGNMENT.index(EDITABLE.get(one[0], REMARKS).key))


def is_long(key):
    return EDITABLE[key].kind == "long" if key in EDITABLE else "remark" in key


def version(record):
    return record.updated_at.isoformat()


def edit(section, record, form, user):
    """Save the editable columns of a form (named c_<column>); logs what changed. Returns (changes, problems): nothing
    is saved when there are problems. The caller commits."""
    title, _, condition, others = details(section, record)
    changed, problems = {}, []
    for key, name, old, longest in (condition, *others):
        if f"c_{key}" not in form or not longest:
            continue
        clean = it_assets.clean_long if is_long(key) else it_assets.clean_text
        new = clean(form[f"c_{key}"])
        if new == clean(old):
            continue
        if len(new) > longest:
            problems.append(f"{name} can have at most {longest:,} characters.")
        changed[key] = (name, old, new)
    if problems or not changed:
        return changed, problems
    values = {key: new for key, (_, _, new) in changed.items()}
    cells = [[name, value if mark else values.pop(plain(name) or name, value), *mark] for name, value, *mark in record.cells]
    found = load(section)
    cells += [[found.headers.get(key, changed[key][0]), value] for key, value in values.items()]
    record.cells, record.updated_at, record.updated_by = cells, utcnow(), user.id
    for name, old, new in changed.values():
        audit.log_event("PROPERTY_RECORD_UPDATED", category="USER", remarks=(
            f"{section.title}, {title[:80]}: {name} changed from “{old[:200]}” to “{new[:200]}”"))
    return changed, []
