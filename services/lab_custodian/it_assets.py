"""IT Equipment Management (Laboratory Custodian): the master inventory of laboratory IT equipment.

Every asset comes from an imported property record; there is no manual Add or Delete. This is the master record of each
physical asset; the imports (their files, their own displays and how their rows are connected to these assets) are in
services/lab_custodian/asset_imports.py. Official fields stay read-only in the system; only the operational fields can be edited.

Serviceable life (shown on every asset here; counted in the figures and reminders only for the items in a laboratory) is a
number of years from the Acquisition Date set by the Administrator (System Configuration > IT Asset
Serviceable Life; five until it is changed), worked out from today's date every time it is shown. It never changes the
condition or the record itself.
"""
import hashlib
import io
import json
import re
import time
import unicodedata
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import current_app
from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string
from sqlalchemy import func, or_

from database.connection import db
from database.models import ItAsset, ItAssetImport
from services.shared.system_settings import system_settings
from services.shared import page_cache, tables
from services.shared.filtering import any_of, count, equals, found, is_id, listed, picked, picks
from services.shared.neat_text import neat, of_column
from services.shared.search import best_first, matches_any

MANILA = ZoneInfo("Asia/Manila")
# Serviceable life settings (system_color row): the values used until the Laboratory Custodian changes them, and the limits.
DEFAULT_SERVICEABLE_LIFE_YEARS = 5
DEFAULT_REMINDER_YEARS = 2
MAX_SERVICEABLE_LIFE_YEARS = 30
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_UNPACKED_BYTES = 80 * 1024 * 1024
MAX_ROWS = 5000
MAX_COLUMNS = 60
HEADER_SEARCH_ROWS = 15
FAR_SEARCH_ROWS = 80  # searched when none of the first rows names two fields
PENDING_SECONDS = 2 * 60 * 60
EXTENSIONS = (".xlsx", ".xls", ".csv")
CONDITIONS = ("Serviceable", "For Repair", "Unserviceable")
BLANK_WORDS = {"", "-", "--", "—", "–", "n/a", "na", "none", "null", "nil"}


class ImportError_(ValueError):
    """A file that cannot be imported, with the reason to show."""


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str = "text"          # text, long, date, money
    official: bool = True
    max_length: int = 255
    synonyms: tuple = ()


def _plain(name):
    """Column names match whatever their capitals, spaces and punctuation: "Property No." is "propertyno"."""
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())


def _heading(name):
    """_plain() of a column's name, with # read as No.: "Property #" is "propertyno"."""
    return _plain(unicodedata.normalize("NFKC", str(name or "")).replace("#", " no "))


_SMALL = {"OF", "THE", "AND", "OR", "TO", "IN", "ON", "BY", "FOR", "PER", "WITH", "FROM"}
_SHORT = {"OLD", "NEW", "NO", "NOS", "QTY", "LAB", "AGE", "END", "USE", "DAY", "SET", "TAG", "BOX", "ACQ", "EST", "AMT", "KEY", "YR", "YRS",
          "NAME", "ITEM"} | _SMALL
_ABBREVIATIONS = {"MOOE", "CCSFP", "CCTV", "HDMI", "RFID", "IMEI", "PPMP", "SSID", "BIOS"}


def tidy_heading(name):
    """A column's name as every page shows it, however its file writes it: "OLD", "PROPERTY NO." and "unit cost" read "Old", "Property No."
    and "Unit Cost"; ICS, CPU and MOOE stay. Exports keep the file's own."""
    name = " ".join(unicodedata.normalize("NFKC", str(name or "")).split())
    small = name.islower()

    def word(found):
        text, upper = found[0], found[0].upper()
        if upper in _ABBREVIATIONS or not (small or text == upper):
            return upper if upper in _ABBREVIATIONS else text
        if upper in _SMALL and found.start():
            return text.lower()
        return text.capitalize() if small or len(text) > 3 or upper in _SHORT else text
    return re.sub(r"[^\W\d_]+(?:['’][^\W\d_]+)?", word, name)


def detail_label(heading):
    """tidy_heading() on a record's page, where a column named only "OLD" says what it holds."""
    return FIELD_BY_KEY["old_property_code"].label if _plain(heading) == "old" else tidy_heading(heading)


def is_old_number(heading):
    """Whether a column holds an earlier property number ("Old Property No.", "Previous Code"): pages show it before the present one."""
    name = _heading(heading)
    return name in FIELD_BY_KEY["old_property_code"].synonyms or bool(re.match(r"(old|prev|former)\w*(prop|code|number|no$)", name))


# The names files use for the same thing, the surest first: when a file has two of them, the first one here is the field.
FIELDS = (
    Field("property_number", "Property Number", max_length=100, synonyms=(
        "propertynumber", "propertyno", "propno", "propertynum", "propertynbr", "propertyid", "propertycode",
        "propcode", "propertytag", "propertytagno", "propertytagnumber", "propertystickerno", "propertystickernumber",
        "parno", "icsno", "inventorynumber", "inventoryno", "inventorycode", "inventoryitemno", "inventoryitemnumber",
        "assetnumber", "assetno", "assetcode", "assetid", "assettag", "tagno", "tagnumber", "stickerno")),
    Field("old_property_code", "Old Property Code", max_length=100, synonyms=(
        "oldpropertycode", "oldpropertyno", "oldpropertynumber", "oldcode", "oldpropno", "previouspropertycode",
        "previouspropertyno", "formerpropertyno", "oldpropertynum", "oldpropcode", "oldno", "oldnumber", "old")),
    Field("new_property_code", "New Property Code", max_length=100, synonyms=(
        "newpropertycode", "newpropertyno", "newpropertynumber", "newcode", "newpropno", "currentpropertycode",
        "newpropertynum", "newpropcode")),
    Field("description", "Description", "long", max_length=4000, synonyms=(
        "description", "itemdescription", "descriptionofproperty", "propertydescription", "articledescription",
        "particulars", "article", "item", "itemname", "equipment", "equipmentdescription", "nameofitem",
        "articleitem", "descriptionofitem", "articles", "items", "propertyname", "nameofproperty", "assetname",
        "nameofequipment", "desc", "specifications", "specification")),
    # Only the year of acquisition is kept (from a date, a year or the property code).
    Field("acquisition_year", "Acquisition Date", "year", synonyms=(
        "acquisitiondate", "dateacquired", "dateofacquisition", "acquireddate", "acqdate", "datepurchased",
        "purchasedate", "dateofpurchase", "datereceived", "acquisitiondateyear", "acquisitionyear", "yearacquired",
        "yearofacquisition", "acqyear", "yearpurchased", "yearofpurchase", "acquired", "deliverydate", "datedelivered")),
    Field("acquisition_cost", "Acquisition Cost", "money", synonyms=(
        "acquisitioncost", "cost", "unitcost", "unitvalue", "amount", "acqcost", "costofacquisition",
        "value", "price", "unitprice", "costperunit", "priceperunit", "purchasecost", "purchaseprice", "acquisitionvalue",
        "acquisitionprice", "originalcost", "costamount", "totalcost", "totalvalue", "bookvalue")),
    Field("accountable_person", "Accountable Person", official=False, synonyms=(
        "accountableperson", "accountableofficer", "accountable", "personaccountable", "accountableemployee",
        "accountablepersonnel", "custodian", "propertycustodian", "nameofaccountableofficer", "officerincharge",
        "personresponsible", "responsibleperson", "responsibleofficer", "personincharge", "incharge", "accountabilityofficer",
        "accountabilityname", "accountableofficername")),
    Field("assigned_to", "Assigned To", official=False, synonyms=(
        "assignedto", "assignee", "enduser", "user", "usedby", "issuedto", "assignedperson", "assigneduser",
        "personassigned")),
    Field("office", "Office", synonyms=(
        "office", "department", "officedepartment", "college", "division", "officeunit", "section",
        "responsibilitycenter", "officename")),
    Field("location", "Location", official=False, synonyms=(
        "location", "assignedlocation", "room", "roomlocation", "whereabouts", "laboratory", "lab", "site", "area",
        "currentlocation", "roomno", "building", "physicallocation", "locationroom", "roomnumber",
        "roomname", "roomassignment", "labroom", "laboratoryroom", "place")),
    Field("condition", "Condition", official=False, max_length=100, synonyms=(
        "condition", "status", "physicalcondition", "conditionstatus", "equipmentcondition", "conditionofproperty",
        "state")),
    Field("remarks", "Remarks", "long", official=False, max_length=4000, synonyms=(
        "remarks", "remark", "notes", "note", "comments", "comment", "observation", "observations")),
)
FIELD_BY_KEY = {f.key: f for f in FIELDS}
EDITABLE = tuple(f for f in FIELDS if not f.official)  # condition, location, accountable person, assigned to, remarks
# The standard columns, whatever an imported file has or calls them: its other columns are on a record's View page.
STANDARD = {"property_number": "Property Code", "acquisition_year": "Acquisition Date", "description": "Description",
            "accountable_person": "Accountable Person", "acquisition_cost": "Acquisition Cost / Unit Value", "location": "Location"}
# Those of the IT equipment list: the condition instead of the accountable person, who is on the View page and found by the search.
# The condition is the file's or the one saved since; an item without one has no value there.
LISTED = {**{key: label for key, label in STANDARD.items() if key != "accountable_person"}, "condition": "Condition"}
FIXED = "accountable_person"  # shown on the Edit pages, never changed there: only an import gives it

SERVICEABLE_LIFE = {
    "within": "Within Serviceable Life",
    "ending": "Ending Within 12 Months",
    "beyond": "Beyond Serviceable Life",
    "unknown": "No Valid Acquisition Date",
}
SORTS = {
    "property": "Property Number",
    "description": "Description",
    "acquired_new": "Newest Acquisition",
    "acquired_old": "Oldest Acquisition",
    "cost_high": "Highest Cost",
    "cost_low": "Lowest Cost",
    "accountable": "Accountable Person",
    "location": "Location",
    "condition": "Condition",
}


def today():
    return datetime.now(MANILA).date()


def by_id(ids):
    """{asset id: asset} of these ids; the same ones are read once for a page."""
    ids = frozenset(ids)
    return page_cache.once(("assets", ids), lambda: {a.asset_id: a for a in ItAsset.query.filter(ItAsset.asset_id.in_(ids))}) if ids else {}


# ------------------------------------------------------------------ serviceable life
def serviceable_life_years():
    """Years of serviceable life of the Windows PCs from the acquisition year. (The Mac PCs and the other items: serviceable_life_items.)"""
    years = getattr(system_settings(), "serviceable_life_years", None)
    return years if years and 1 <= years <= MAX_SERVICEABLE_LIFE_YEARS else DEFAULT_SERVICEABLE_LIFE_YEARS


def reminder_years():
    """The Laboratory Custodian is reminded once this many years (or fewer) of the serviceable life are left."""
    years = getattr(system_settings(), "serviceable_life_reminder_years", None)
    years = DEFAULT_REMINDER_YEARS if years is None or years < 0 else years
    return min(years, serviceable_life_years() - 1)


def _years(n):
    return f"{n} year{'s' if n != 1 else ''}"


def serviceable_life(asset, on=None):
    """Age, remaining serviceable life and classification of an asset, in whole years from its acquisition year.
    {status: within/ending/beyond/unknown, label, age, remaining, ends (year or None), problem (text or None)}, or None
    for an asset that has none: only the PCs and the items added in Laboratory Management > Serviceable Life have one."""
    from services.lab_custodian import serviceable_life_items
    item_id = serviceable_life_items.item_of(asset)
    if item_id is None:
        return None
    on = on or today()
    year = asset.acquisition_year
    if year is None:
        problem = (f"“{asset.acquisition_date_text}” is not a valid year" if asset.acquisition_date_text
                   else "No acquisition year")
        return {"status": "unknown", "label": SERVICEABLE_LIFE["unknown"], "age": None, "remaining": None, "ends": None,
                "problem": problem}
    if year > on.year:
        return {"status": "unknown", "label": SERVICEABLE_LIFE["unknown"], "age": None, "remaining": None, "ends": None,
                "problem": "The acquisition year is in the future"}
    life = serviceable_life_items.rule(item_id).life if item_id else serviceable_life_years()
    age, ends = on.year - year, year + life
    if age >= life:
        status, remaining = "beyond", (f"Ended {_years(on.year - ends)} ago" if on.year > ends else "Ends this year")
        if on.year > ends:  # past its serviceable life: Beyond Serviceable Life on the Laboratories pages
            return {"status": status, "label": SERVICEABLE_LIFE[status], "age": _years(age), "remaining": remaining,
                    "ends": ends, "problem": None, "passed": True,
                    "note": f"Serviceable life ended in {ends} ({remaining.lower()})"}
    else:
        status, remaining = ("ending" if age == life - 1 else "within"), _years(ends - on.year)
    return {"status": status, "label": SERVICEABLE_LIFE[status], "age": _years(age) if age else "Less than a year",
            "remaining": remaining, "ends": ends, "problem": None}


def with_end(life, acquired):
    """A serviceable life (serviceable_life()) with `until`, when it ends: the acquisition date (as its file wrote it) in the year it ends
    ("05/01/2028"), or only that year when the full date is not known."""
    if not life or not life["ends"]:
        return life
    day = parse_date(acquired)[0] if acquired else None
    if day is None:
        return {**life, "until": str(life["ends"])}
    try:
        day = day.replace(year=life["ends"])
    except ValueError:  # acquired on February 29
        day = day.replace(year=life["ends"], day=28)
    return {**life, "until": f"{day:%m/%d/%Y}"}


def life_text(life):
    """A serviceable life (serviceable_life()) in words: "4 years left", "Ends this year", or Beyond Serviceable Life once it has passed."""
    if not life:
        return ""
    if life.get("passed"):
        return SERVICEABLE_LIFE["beyond"]
    if not life["remaining"]:
        return life["label"]
    return life["remaining"] + (" left" if life["status"] in ("within", "ending") else "")


def serviceable_choices():
    """The choices of the Serviceable Life filter, the most urgent first: {value: text}, the texts of life_text(). A number is
    the years left: nearly every item is "within" its serviceable life, so that alone would not narrow the list."""
    from services.lab_custodian import serviceable_life_items
    longest = max(rule.life for rule in serviceable_life_items.rules())
    return {"beyond": SERVICEABLE_LIFE["beyond"], "0": "Ends this year",
            **{str(n): f"{_years(n)} left" for n in range(1, longest + 1)}, "unknown": SERVICEABLE_LIFE["unknown"]}


def _serviceable_filter(choice, on):
    """The assets of one of serviceable_choices(), as a query condition with the boundaries of serviceable_life()."""
    from services.lab_custodian import serviceable_life_items
    from services.lab_custodian.laboratories import pcs
    lives = {rule.item_id: rule.life for rule in serviceable_life_items.added()}

    def chosen(item_id, year):
        if year is None or year > on.year or choice == "unknown":
            return choice == "unknown" and (year is None or year > on.year)
        left = year + lives[item_id] - on.year
        return left < 0 if choice == "beyond" else left == int(choice)

    others = [asset for asset, (item_id, year) in serviceable_life_items.members().items() if chosen(item_id, year)] if lives else []
    found = or_(*(_pc_filter(choice, on, pcs() & serviceable_life_items.pcs_of(rule.item_id), rule.life) for rule in serviceable_life_items.pc_rules()))
    return found | ItAsset.asset_id.in_(others) if others else found


def _pc_filter(choice, on, pcs, life):
    A = ItAsset.acquisition_year
    if choice == "unknown":
        return pcs & (A.is_(None) | (A > on.year))
    first = on.year - life  # acquired in this year: ends this year
    return pcs & (A < first if choice == "beyond" else A == first + int(choice))


# ------------------------------------------------------------------ the list
def list_filters(args):
    sort = args.get("sort", "property")
    return {
        "q": args.get("q", "").strip()[:100],
        "office": picked(args, "office"),
        "location": picked(args, "location"),
        "condition": picked(args, "condition", longest=100),
        "accountable": picked(args, "accountable"),
        "serviceable": picked(args, "serviceable", serviceable_choices()),
        # The acquisition years (one from a serviceable life reminder's "View items").
        "acquired": picked(args, "acquired", is_id),
        "sort": sort if sort in SORTS else "property",
    }


def has_filters(filters):
    return any(filters.get(k) for k in ("q", *_COLUMNS, "serviceable", "acquired"))


_COLUMNS = {"office": ItAsset.office, "location": ItAsset.location, "condition": ItAsset.condition,
            "accountable": ItAsset.accountable_person}  # filters whose choices are the values in use


def _every():
    """The assets of the list: not the condemned ones, which are in Equipment Disposal."""
    from services.lab_custodian import equipment_disposal
    return ItAsset.query.select_from(ItAsset).filter(equipment_disposal.in_use())


def _conditions(filters, on):
    """The filters in use: {name: query condition}."""
    A = ItAsset
    used = {key: equals(column, filters[key]) for key, column in _COLUMNS.items() if filters.get(key)}
    if filters["q"]:
        used["q"] = matches_any(filters["q"], A.property_number, A.old_property_code, A.new_property_code, A.description,
                            A.accountable_person, A.assigned_to, A.office, A.location, A.remarks, among=_every())
    if filters["serviceable"]:
        used["serviceable"] = any_of(lambda choice: _serviceable_filter(choice, on), filters["serviceable"])
    if filters.get("acquired"):
        used["acquired"] = A.acquisition_year.in_([int(year) for year in picks(filters["acquired"])])
    return used


def filter_options(filters, on=None):
    """The choices of the list's dropdowns, with the assets each one has."""
    on = on or today()
    serviceable = serviceable_choices()
    n = count(_every(), _conditions(filters, on), {
        **_COLUMNS, "serviceable": {key: _serviceable_filter(key, on) for key in serviceable}, "acquired": ItAsset.acquisition_year})
    return {
        "office": found("All Offices", n["office"], filters["office"], "No Office", text=neat),
        "location": found("All Locations", n["location"], filters["location"], "No Location", text=neat),
        "condition": found("All Conditions", n["condition"], filters["condition"], "No Condition", text=neat),
        "accountable": found("Accountable Person", n["accountable"], filters["accountable"], "No Accountable Person", text=of_column("accountable_person")),
        "serviceable": [choice for choice in listed("All Serviceable Life", serviceable, n["serviceable"])  # only those some asset has
                  if len(choice) == 2 or choice[2] or choice[0] in picks(filters["serviceable"])],
        "acquired": found("All Years", n["acquired"], filters["acquired"], reverse=True),
    }


def assets_query(filters, on=None):
    A = ItAsset
    used = _conditions(filters, on or today())
    query = _every().filter(*used.values())
    order = {
        "property": (*best_first(used), func.lower(A.property_number).asc()),
        "description": (func.lower(A.description).asc().nulls_last(), func.lower(A.property_number)),
        "acquired_new": (A.acquisition_year.desc().nulls_last(), func.lower(A.property_number)),
        "acquired_old": (A.acquisition_year.asc().nulls_last(), func.lower(A.property_number)),
        "cost_high": (A.acquisition_cost.desc().nulls_last(), func.lower(A.property_number)),
        "cost_low": (A.acquisition_cost.asc().nulls_last(), func.lower(A.property_number)),
        "accountable": (func.lower(A.accountable_person).asc().nulls_last(), func.lower(A.property_number)),
        "location": (func.lower(A.location).asc().nulls_last(), func.lower(A.property_number)),
        "condition": (func.lower(A.condition).asc().nulls_last(), func.lower(A.property_number)),
    }[filters["sort"]]
    return query.order_by(*order)


def distinct_values(column):
    """The values in use in one column, for the filters and the edit form (each once, whatever its capitals)."""
    seen = {}
    for (value,) in db.session.query(column).filter(column.isnot(None), func.btrim(column) != "").distinct():
        seen.setdefault(value.lower(), value)
    return sorted(seen.values(), key=str.lower)


# What a condition means, whatever it is called: GC, Good or New are serviceable; Condemned or Defective unserviceable.
_UNSERVICEABLE_WORDS = ("unserviceable", "condemn", "dispos", "beyond repair", "defective", "not working")


def condition_state(condition):
    """3 unserviceable, 2 for repair, 1 serviceable (Serviceable, GC, Good, New, ...), 0 not known (blank)."""
    text = " ".join((condition or "").lower().split())
    if not text:
        return 0
    if any(word in text for word in _UNSERVICEABLE_WORDS):
        return 3
    return 2 if "repair" in text else 1


def condition_tone(condition):
    """The colour a condition chip gets: "serviceable", "for repair", "unserviceable", or "" when not known."""
    return ("", "serviceable", "for repair", "unserviceable")[condition_state(condition)]


def condition_choices(current=None):
    found = {c.lower(): c for c in CONDITIONS}
    for value in distinct_values(ItAsset.condition) + ([current] if current else []):
        found.setdefault(value.lower(), value)
    return list(found.values())


def money(value):
    return "" if value is None else f"₱{value:,.2f}"


# ------------------------------------------------------------------ reading values
def clean_text(value, longest=None):
    text = " ".join(str(value if value is not None else "").replace("\u00a0", " ").split())
    if text.lower() in BLANK_WORDS:
        return ""
    return text[:longest] if longest else text


def clean_long(value):
    lines = [" ".join(line.split()) for line in str(value if value is not None else "").replace("\u00a0", " ").splitlines()]
    text = "\n".join(line for line in lines if line).strip()
    return "" if text.lower() in BLANK_WORDS else text


def property_key(number):
    return clean_text(number).lower()


def parse_date(value):
    """(date or None, problem or None). Excel dates, written dates and Excel day numbers are read."""
    if isinstance(value, datetime):
        return value.date(), None
    if isinstance(value, date):
        return value, None
    text = clean_text(value)
    if not text:
        return None, None
    if re.fullmatch(r"\d{5}(\.0+)?", text):  # an Excel day number such as 43480
        number = int(float(text))
        if 20000 <= number <= 80000:
            return date(1899, 12, 30) + timedelta(days=number), None
    found = tables.written_date(text)
    return (found, None) if found else (None, f"“{text[:60]}” is not a valid date")


def parse_year(value):
    """(year or None, problem or None): only the year is kept, from an Excel date, a written date ("05/30/2025") or a
    year ("2025")."""
    if isinstance(value, (datetime, date)):
        year = value.year
    elif isinstance(value, (int, float)) and not isinstance(value, bool) and float(value).is_integer() \
            and 1950 <= int(value) <= 2100:
        year = int(value)
    else:
        text = clean_text(value)
        if not text:
            return None, None
        if re.fullmatch(r"(19|20)\d{2}(\.0+)?", text):
            year = int(float(text))
        else:
            found, _ = parse_date(text)
            year = found.year if found else tables.written_year(text)
            if year is None:
                return None, f"“{text[:60]}” is not a valid year"
    if not 1950 <= year <= today().year:
        return None, f"“{year}” is not a valid acquisition year"
    return year, None


def year_from_code(code):
    """The acquisition year a property number gives: its first four digits ("2025-05-030-0056-20" is 2025), or those of
    the year-month-day part inside it. None when they are not a year, or the year is in the future."""
    code = str(code or "").strip()
    found = re.match(r"(?:19|20)\d{2}", code)
    if found:
        year = int(found[0])
    else:
        found = re.search(r"(?<!\d)((?:19|20)\d{2})-(\d{1,2})-(\d{1,3})(?!\d)", code)
        if not found or not 1 <= int(found[2]) <= 12:
            return None
        year = int(found[1])
    return year if 1950 <= year <= today().year else None


def parse_cost(value):
    """(Decimal or None, problem or None), however the amount is written ("₱42,500.00", "Php 42,500/unit")."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = Decimal(str(value))
    else:
        text = clean_text(value)
        if not text:
            return None, None
        number = tables.written_amount(text)
        if number is None:
            return None, f"“{text[:60]}” is not an amount"
    if number < 0 or number >= Decimal("1e12"):
        return None, f"“{number}” is not a valid amount"
    return number.quantize(Decimal("0.01")), None


def _value(field_def, raw):
    """(value to save, problem or None) of one cell for one field. A blank cell gives (None, None)."""
    if field_def.kind == "year":
        return parse_year(raw)
    if field_def.kind == "money":
        return parse_cost(raw)
    text = clean_long(raw) if field_def.kind == "long" else clean_text(raw)
    if not text:
        return None, None
    if len(text) > field_def.max_length:
        return None, f"{field_def.label} is longer than {field_def.max_length:,} characters"
    return text, None


def show(field_def, value, asset=None):
    """A value as the pages and the import preview show it."""
    if value is None or value == "":
        if field_def.key == "acquisition_year" and asset is not None and asset.acquisition_date_text:
            return f"{asset.acquisition_date_text} (not a valid year)"
        return "—"
    if field_def.kind == "year":
        return str(value)
    if field_def.kind == "money":
        return money(value)
    return str(value)


# ------------------------------------------------------------------ reading files
def _cell_value(value, number_format=None):
    """A cell as JSON: dates as {"d": "2019-05-03"}, a number that Excel shows formatted as {"v": "83000",
    "t": "83,000.00"} (the value is what is read and saved, the text is how the file shows it), anything else as text."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return {"d": value.date().isoformat()}
    if isinstance(value, date):
        return {"d": value.isoformat()}
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and number_format:
        shown = _excel_number(value, number_format)
        if shown and shown != text:
            return {"v": text, "t": shown}
    return text


def _excel_number(value, number_format):
    """A number the way an Excel number format such as "#,##0.00", "0%" or "[$₱-3409]#,##0.00" shows it;
    None for formats not worth copying (General, text, dates, fractions, scientific)."""
    section = number_format.split(";")[0]
    section = re.sub(r"\[\$([^\]-]*)[^\]]*\]", r'"\1"', section)  # [$₱-3409] -> "₱"
    section = re.sub(r"\[[^\]]*\]", "", section)  # colours and conditions
    codes = re.sub(r'"[^"]*"|\\.', "", section).lower()
    if codes in ("general", "@", "") or any(ch in codes for ch in "eymdhs?/"):
        return None
    digits = re.search(r"[0#][0#,]*(\.[0#]*)?", section)
    if digits is None:
        return None
    literal = lambda text: re.sub(r'"([^"]*)"|\\(.)|[_*].', lambda m: m.group(1) or m.group(2) or "", text)
    pattern = digits.group(0)
    decimals = len(digits.group(1) or "") - 1 if digits.group(1) else 0
    number = abs(value) * (100 if "%" in section else 1)
    whole = pattern.split(".")[0]
    shown = f"{number:{',' if ',' in whole else ''}.{max(decimals, 0)}f}"
    if "," not in whole and whole.count("0") > 1:  # "00000": leading zeros
        head, dot, tail = shown.partition(".")
        shown = head.zfill(whole.count("0")) + dot + tail
    return ("-" if value < 0 else "") + literal(section[:digits.start()]) + shown + literal(section[digits.end():])


def _restore(value):
    """The value of a stored cell: a date, or the text that is read and saved."""
    if isinstance(value, dict):
        return date.fromisoformat(value["d"]) if "d" in value else value.get("v", "")
    return value


def shown_cell(value):
    """A stored cell as the file shows it."""
    if isinstance(value, dict) and "t" in value:
        return value["t"]
    return _restore(value)


_KNOWN = frozenset(s for f in FIELDS for s in f.synonyms)
_NUMBERS = frozenset(s for f in FIELDS if f.key in ("property_number", "old_property_code", "new_property_code") for s in f.synonyms if s != "old")

# Other names that only a heading has: they tell it from the rows under it, in a laboratory's file above all.
_HEADING_WORDS = _KNOWN | {"pcno", "pcnumber", "serial", "serialno", "serialnumber", "brand", "model", "modelno", "modelnumber", "qty", "quantity",
                           "warranty", "unitofmeasure"}


def is_field_name(name):
    return _heading(name) in _KNOWN


def _identifies(name):
    """Whether a column's name is one of a Property or Serial Number."""
    name = _heading(name)
    return name in _NUMBERS or name in ("serialno", "serialnumber", "serialnum")


def _header_score(cells):
    names = [_heading(c) for c in cells if isinstance(c, str)]
    exact = sum(1 for n in names if n in _HEADING_WORDS)
    return exact * 10 + sum(1 for n in names if n)


def _table(grid, keep_unnamed=False):
    """(first row of the heading, headers, its last row) of a grid of cells: the row among the first ones that names the most fields,
    with the one over or under it when the names are written over two rows. Unnamed columns get their letter ("Column F"); empty
    unnamed columns at the end are left out."""
    best = None
    start = next((n for n, row in enumerate(grid) if any(not tables.is_blank(c) for c in row)), 0)  # its empty rows do not count
    for index, row in enumerate(grid[start:start + FAR_SEARCH_ROWS], start):
        if index - start >= HEADER_SEARCH_ROWS and (best and best[0] >= 20 or _header_score(row) < 20):
            continue
        score = _header_score(row)
        if score and (best is None or score > best[0]):
            best = (score, index)
    if best is None:
        return None
    first = index = best[1]
    named = grid[index]
    for upper in (index, index - 1):
        both = tables.two_rows(grid, upper, is_field_name)
        if both:
            first, index, named = upper, upper + 1, both
            break
    width = max(len(r) for r in grid[first:]) if grid[first:] else 0
    headers = [clean_text(_restore(named[p])) if p < len(named) and not isinstance(_restore(named[p]), date) else ""
               for p in range(width)]
    while headers and not headers[-1] and not (keep_unnamed and any(
            len(r) >= len(headers) and r[len(headers) - 1] not in ("", None) for r in grid[index + 1:])):
        headers.pop()
    return first, [h or f"Column {_letter(p)}" for p, h in enumerate(headers)], index


def _letter(position):
    letters = ""
    position += 1
    while position:
        position, rest = divmod(position - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _merged(archive, path):
    """The merged cells of a sheet, as tables.Grid keeps them."""
    try:
        text = archive.read(path.lstrip("/")).decode("utf-8", "ignore")
    except KeyError:
        return []
    return [(int(r0) - 1, int(r1) - 1, column_index_from_string(c0) - 1, column_index_from_string(c1) - 1) for c0, r0, c1, r1 in
            re.findall(r'<(?:\w+:)?mergeCell\b[^>]*?\bref="\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)"', text)]


def _xlsx_grids(body, name):
    """The sheets of a workbook: (name, tables.Grid)."""
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            parts = archive.infolist()
            if "xl/workbook.xml" not in {p.filename for p in parts}:
                raise ImportError_(f"“{name}” is not a valid Excel workbook.")
            if sum(p.file_size for p in parts) > MAX_UNPACKED_BYTES:
                raise ImportError_(f"“{name}” is too large to import.")
        book = load_workbook(io.BytesIO(body), read_only=True, data_only=True, keep_links=False)
    except ImportError_:
        raise
    except Exception:  # noqa: BLE001 - a damaged or password-protected file can fail in many ways
        current_app.logger.info("An inventory workbook could not be opened.", exc_info=True)
        raise ImportError_(f"“{name}” could not be opened. It may be damaged or protected with a password.")
    try:
        for sheet in book.worksheets:
            sheet.reset_dimensions()
            grid, blank = [], 0
            for row in sheet.iter_rows(max_col=MAX_COLUMNS):
                cells = [_cell_value(c.value, getattr(c, "number_format", None)) for c in row]
                while cells and cells[-1] == "":
                    cells.pop()
                if not cells:
                    blank += 1
                    if blank > 2000:  # formatted but empty rows to the end of the sheet
                        break
                    grid.append([])
                    continue
                blank = 0
                grid.append(cells)
                if len(grid) > MAX_ROWS + HEADER_SEARCH_ROWS + 2000:
                    raise ImportError_(f"The file has more than {MAX_ROWS:,} rows. Split it into smaller files.")
            with zipfile.ZipFile(io.BytesIO(body)) as archive:
                merged = _merged(archive, getattr(sheet, "_worksheet_path", ""))
            yield sheet.title, tables.Grid(grid, merged)
    finally:
        book.close()


def _csv_grid(body, name):
    grid = []
    for row in tables.csv_rows(body, _header_score):
        cells = [c for c in row[:MAX_COLUMNS]]
        while cells and not cells[-1].strip():
            cells.pop()
        grid.append(cells)
        if len(grid) > MAX_ROWS + HEADER_SEARCH_ROWS + 2000:
            raise ImportError_(f"The file has more than {MAX_ROWS:,} rows. Split it into smaller files.")
    return Path(name).stem[:150], grid


def read_file(name, body):
    """{"sheet", "headers", "rows": [[row number, cell, ...]]} of the table in an uploaded file, without its totals and signatures."""
    extension = Path(name).suffix.lower()
    if extension not in EXTENSIONS:
        raise ImportError_(f"“{name}” is not an Excel (.xlsx, .xls) or a CSV file.")
    if not body:
        raise ImportError_(f"“{name}” is empty.")
    if len(body) > MAX_FILE_BYTES:
        raise ImportError_(f"“{name}” is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")

    if extension == ".csv":
        grids = [_csv_grid(body, name)]
    elif body.startswith(b"PK") or extension == ".xlsx":
        grids = list(_xlsx_grids(body, name))
    else:
        from services.lab_custodian import asset_imports
        grids = asset_imports._xls_grids(name, body)
    table = table_from_grids(grids)
    left_out = tables.asides([[str(shown_cell(cell) or "") for cell in row[1:]] for row in table["rows"]])
    table["rows"] = [row for n, row in enumerate(table["rows"]) if n not in left_out]
    if not table["rows"]:
        raise ImportError_("The file has no rows under its column names.")
    return table


def parts(grids):
    """The sheets, one for each table: a sheet with several tables gives several, each with a name of its own."""
    found, used = [], {sheet for sheet, _ in grids}
    for sheet, grid in grids:
        for n, (title, part) in enumerate(tables.split(grid, is_field_name, _identifies)):
            name = sheet
            if n:
                name = clean_text(title, 100) or f"{sheet} ({n + 1})"
                name = name if name not in used else f"{name} ({n + 1})"
                used.add(name)
            found.append((name, part))
    return found


def table_from_grids(grids, keep_unnamed=False):
    """The table of the sheet whose headings name the most fields. keep_unnamed: a last column without a heading is
    kept (as "Column F") when it has values."""
    best = None
    for sheet, grid in grids:
        found = _table(grid, keep_unnamed)
        if found is None:
            continue
        start, headers, header_index = found
        score = max(_header_score(row) for row in grid[start:header_index + 1] + ([headers] if start != header_index else []))
        if best is None or score > best[0] or not best[5] and len(grid) > header_index + 1:
            best = (score, sheet, grid, header_index, headers, any(any(not tables.is_blank(c) for c in r) for r in grid[header_index + 1:]), start)
    if best is None:
        raise ImportError_("No table was found in the file. Its first rows need the column names.")
    _, sheet, grid, header_index, headers, _, start = best
    plain = lambda cells: [p for p in (_plain(c) if isinstance(c, str) else "?" for c in cells) if p]
    headings = [words for words in map(plain, grid[start:header_index + 1]) if len(words) > 1]
    rows = []
    for offset, cells in enumerate(tables.filled_down(grid, header_index, headers), start=header_index + 2):
        cells = cells[:len(headers)]
        if plain(cells) in headings:
            continue  # the heading again, as on every printed page
        if not any(c not in ("", None) and (isinstance(c, dict) or str(c).strip()) for c in cells):
            continue
        rows.append([offset] + cells + [""] * (len(headers) - len(cells)))
    if not rows:
        raise ImportError_("The file has no rows under its column names.")
    if len(rows) > MAX_ROWS:
        raise ImportError_(f"The file has more than {MAX_ROWS:,} rows. Split it into smaller files.")
    return {"sheet": sheet, "headers": headers, "rows": rows}


# ------------------------------------------------------------------ matching the columns
@lru_cache(maxsize=4096)
def _mistyped(name, key):
    def near(word):
        if len(word) < 7 or abs(len(word) - len(name)) > 2 or word[0] != name[0]:
            return False
        return SequenceMatcher(None, word, name).ratio() >= (0.8 if sorted(word) == sorted(name) else 0.9)  # two letters exchanged: "Loaction"
    return len(name) >= 7 and any(map(near, FIELD_BY_KEY[key].synonyms))


def auto_map(headers):
    """{field key: column position} for the columns whose names are recognized."""
    plain = [_heading(h) for h in headers]
    mapping, used = {}, set()
    for f in FIELDS:  # the same name
        position = next((plain.index(name) for name in f.synonyms if name in plain), None)
        if position is not None:
            mapping[f.key] = position
            used.add(position)
    order = sorted(FIELDS, key=lambda f: f.key != "old_property_code" and f.key != "new_property_code")
    for f in order:  # a name that contains a known one, e.g. "Property No. (PAR)"
        if f.key in mapping:
            continue
        best = None
        for position, name in enumerate(plain):
            if position in used or not name:
                continue
            if f.key == "property_number" and ("old" in name or "new" in name):
                continue
            for synonym in f.synonyms:
                if len(synonym) >= 5 and synonym in name and (best is None or len(synonym) > best[0]):
                    best = (len(synonym), position)
        if best:
            mapping[f.key] = best[1]
            used.add(best[1])
    for f in order:  # a name with a typing mistake: "Desciption", "Acquistion Date"
        if f.key not in mapping:
            position = next((p for p, name in enumerate(plain) if p not in used and _mistyped(name, f.key)), None)
            if position is not None:
                mapping[f.key] = position
                used.add(position)
    if "property_number" not in mapping:  # no Property Number column: the new (else old) property code identifies the item
        code = mapping.get("new_property_code", mapping.get("old_property_code"))
        if code is not None:
            mapping["property_number"] = code
    return mapping


# ------------------------------------------------------------------ the import plan
@dataclass
class Plan:
    entries: list = field(default_factory=list)   # added and updated assets: {kind, row, number, name, lines, notes}
    skipped: list = field(default_factory=list)   # {row, number, reason}
    unchanged: int = 0
    total: int = 0
    errors: list = field(default_factory=list)    # problems that stop the whole import
    removed: list = field(default_factory=list)   # none now: kept so older imports' reports read the same way

    def count(self, kind):
        return sum(1 for e in self.entries if e["kind"] == kind)

    def digest(self):
        body = json.dumps([self.entries, self.skipped, self.unchanged, self.removed], sort_keys=True, default=str)
        return hashlib.sha256(body.encode()).hexdigest()


def removed_entries(record):
    """The assets an import removed (its history keeps them), from its report."""
    try:
        return json.loads(record.report or "{}").get("removed", [])
    except ValueError:
        return []


def _json_changes(changes):
    out = {}
    for key, value in changes.items():
        if isinstance(value, date):
            out[key] = {"d": value.isoformat()}
        elif isinstance(value, Decimal):
            out[key] = {"n": str(value)}
        else:
            out[key] = value
    return out


def _from_json(value):
    if isinstance(value, dict) and "d" in value:
        return date.fromisoformat(value["d"])
    if isinstance(value, dict) and "n" in value:
        return Decimal(value["n"])
    return value


def import_summary(record):
    """What an import did: how many added and updated first, then any unchanged and skipped (and, for an older import
    that still removed the assets its file did not list, those)."""
    parts = [f"{record.added_count:,} added", f"{record.updated_count:,} updated"]
    if record.unchanged_count:
        parts.append(f"{record.unchanged_count:,} unchanged")
    if record.skipped_count:
        parts.append(f"{record.skipped_count:,} skipped")
    removed = len(removed_entries(record))
    if removed:
        parts.append(f"{removed:,} removed")
    return ", ".join(parts)


# ------------------------------------------------------------------ a checked file, waiting for "Confirm"
def _pending_folder():
    folder = Path(current_app.instance_path) / "asset_imports"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _sweep(folder):
    for old in folder.iterdir():
        try:
            if time.time() - old.stat().st_mtime > PENDING_SECONDS:
                old.unlink(missing_ok=True)
        except OSError:
            continue


def hold(user_id, file_name, body, table, mapping):
    """Keep an uploaded file and its table until the import is confirmed or cancelled. Returns its token."""
    folder = _pending_folder()
    _sweep(folder)
    token = uuid.uuid4().hex
    (folder / f"{token}.upload").write_bytes(body)
    held = {"user": user_id, "file_name": file_name, "size": len(body), **table, "mapping": mapping}
    (folder / f"{token}.json").write_text(json.dumps(held), encoding="utf-8")
    return token


def _paths(token):
    if not re.fullmatch(r"[0-9a-f]{32}", token or ""):
        return None
    folder = _pending_folder()
    return folder / f"{token}.json", folder / f"{token}.upload"


def held(user_id, token):
    """What hold() kept for this user, or None when it is gone or expired."""
    paths = _paths(token)
    if paths is None:
        return None
    try:
        if time.time() - paths[0].stat().st_mtime > PENDING_SECONDS:
            return None
        data = json.loads(paths[0].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("user") != user_id:
        return None
    data["mapping"] = {renamed_key(k): int(v) for k, v in data["mapping"].items()}
    return data


# Field keys renamed since a file was held or imported: the acquisition date became the acquisition year.
_RENAMED = {"acquisition_date": "acquisition_year"}


def renamed_key(key):
    return _RENAMED.get(key, key)


def claim(user_id, token):
    """Take a held file for saving: works once, so a double click cannot import the same file twice.
    Returns (data, path of the uploaded file) or None."""
    data = held(user_id, token)
    if data is None:
        return None
    json_path, upload = _paths(token)
    taken = json_path.with_suffix(".taken")
    try:
        json_path.rename(taken)
        taken.unlink(missing_ok=True)
    except OSError:
        return None
    return data, upload


def restore(token, data):
    """Hold a claimed file again: saving it failed, so its preview can still be confirmed."""
    _paths(token)[0].write_text(json.dumps(data), encoding="utf-8")


def discard(user_id, token):
    if held(user_id, token) is None:
        return
    for path in _paths(token):
        path.unlink(missing_ok=True)


def import_folder():
    folder = Path(current_app.root_path) / "uploads" / "it_asset_imports"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# ------------------------------------------------------------------ editing (operational fields only)
def edit_values(form):
    """{field key: text} of the edit form, cleaned, for the operational fields it has (only those of the asset's newest
    import)."""
    values = {}
    for f in EDITABLE:
        if f.key not in form or f.key == FIXED:
            continue
        raw = form[f.key]
        values[f.key] = clean_long(raw) if f.kind == "long" else clean_text(raw)
    return values


def edit_problems(values):
    return [f"{FIELD_BY_KEY[key].label} can have at most {FIELD_BY_KEY[key].max_length:,} characters."
            for key, value in values.items() if len(value) > FIELD_BY_KEY[key].max_length]


def apply_edit(asset, values, user, blank=()):
    """Save the operational fields that changed; one that is not in `values` keeps its value, and so
    does one of `blank` (shown blank on the form, as in the newest import) that was left blank.
    Returns [(field, old text, new text)]. The caller logs and commits."""
    changed = []
    for f in EDITABLE:
        old = "" if f.key in blank else getattr(asset, f.key) or ""
        new = values.get(f.key, old)
        if new not in (old, neat(old, f.key)):  # as the form showed it: not a change
            setattr(asset, f.key, new or None)
            changed.append((f, old, new))
    if changed:
        asset.updated_at, asset.updated_by = datetime.now(MANILA), user.id
    return changed


def version(asset):
    return asset.updated_at.isoformat() if asset.updated_at else ""


# Activity Log actions of an edit, one per field, and the remark they keep: the property, the field, both values.
EDIT_ACTIONS = {
    "condition": "IT_ASSET_CONDITION_UPDATED",
    "location": "IT_ASSET_LOCATION_UPDATED",
    "accountable_person": "IT_ASSET_ACCOUNTABLE_UPDATED",
    "assigned_to": "IT_ASSET_ASSIGNEE_UPDATED",
    "remarks": "IT_ASSET_REMARKS_UPDATED",
}
IMPORT_ACTION = "IT_ASSETS_IMPORTED"


def edit_remark(asset, f, old, new):
    name = clean_text(asset.description or "", 120) or "no description"
    return f"Property {asset.property_number} ({name}): {f.label} changed from “{old}” to “{new}”"
