"""IT Asset Management (Laboratory Custodian): the master inventory of laboratory IT equipment.

Every asset comes from an official property record imported from an Excel (.xlsx) or CSV file; there is no manual
Add or Delete. Files are imported one after another into the same inventory: each matches assets by Property Number
(whatever its capitals or spacing), adds the new ones and updates the saved ones (keeping their station; a blank cell
in one of the file's columns empties that saved value, as the file has it; a column the file does not have changes
nothing). An asset a file does not list stays as it is. Nothing is saved before the preview is confirmed. Official
fields stay read-only in the system; only the operational fields can be edited.

Shelf life (shown on every asset here; counted in the figures and reminders only for the items in a laboratory) is a
number of years from the Acquisition Date set by the Administrator (System Configuration > IT Asset
Shelf Life; five until it is changed), worked out from today's date every time it is shown. It never changes the
condition or the record itself.
"""
import csv
import hashlib
import io
import json
import re
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import current_app
from openpyxl import load_workbook
from sqlalchemy import func, or_

from database.connection import db
from database.models import ItAsset, ItAssetImport, SystemColor
from services import listing
from services.search import like_pattern

MANILA = ZoneInfo("Asia/Manila")
# Shelf life settings (system_color row): the values used until the Administrator changes them, and the limits.
DEFAULT_SHELF_LIFE_YEARS = 5
DEFAULT_REMINDER_YEARS = 2
MAX_SHELF_LIFE_YEARS = 30
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_UNPACKED_BYTES = 80 * 1024 * 1024
MAX_ROWS = 5000
MAX_COLUMNS = 60
HEADER_SEARCH_ROWS = 15
PENDING_SECONDS = 2 * 60 * 60
EXTENSIONS = (".xlsx", ".csv")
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


FIELDS = (
    Field("property_number", "Property Number", max_length=100, synonyms=(
        "propertynumber", "propertyno", "propno", "propertynum", "propertynbr", "propertyid", "propertycode",
        "parno", "icsno", "inventorynumber", "inventoryno", "assetnumber", "assetno", "assettag", "tagno", "tagnumber")),
    Field("old_property_code", "Old Property Code", max_length=100, synonyms=(
        "oldpropertycode", "oldpropertyno", "oldpropertynumber", "oldcode", "oldpropno", "previouspropertycode",
        "previouspropertyno", "formerpropertyno", "oldpropertynum")),
    Field("new_property_code", "New Property Code", max_length=100, synonyms=(
        "newpropertycode", "newpropertyno", "newpropertynumber", "newcode", "newpropno", "currentpropertycode",
        "newpropertynum")),
    Field("description", "Description", "long", max_length=4000, synonyms=(
        "description", "itemdescription", "descriptionofproperty", "propertydescription", "articledescription",
        "particulars", "article", "item", "itemname", "equipment", "equipmentdescription", "nameofitem",
        "articleitem", "descriptionofitem", "specifications", "specification")),
    # Only the year of acquisition is kept (from a date, a year or the property code).
    Field("acquisition_year", "Acquisition Date", "year", synonyms=(
        "acquisitiondate", "dateacquired", "dateofacquisition", "acquireddate", "acqdate", "datepurchased",
        "purchasedate", "dateofpurchase", "datereceived", "acquisitiondateyear", "acquisitionyear", "yearacquired",
        "yearofacquisition", "acqyear")),
    Field("acquisition_cost", "Acquisition Cost", "money", synonyms=(
        "acquisitioncost", "cost", "unitcost", "unitvalue", "amount", "acqcost", "costofacquisition", "totalcost",
        "value", "price", "unitprice", "bookvalue", "totalvalue", "costamount")),
    Field("accountable_person", "Accountable Person", official=False, synonyms=(
        "accountableperson", "accountableofficer", "accountable", "personaccountable", "accountableemployee",
        "accountablepersonnel", "custodian", "propertycustodian", "nameofaccountableofficer", "officerincharge")),
    Field("assigned_to", "Assigned To", official=False, synonyms=(
        "assignedto", "assignee", "enduser", "user", "usedby", "issuedto", "assignedperson", "assigneduser",
        "personassigned")),
    Field("office", "Office", synonyms=(
        "office", "department", "officedepartment", "college", "division", "officeunit", "section",
        "responsibilitycenter", "officename")),
    Field("location", "Location", official=False, synonyms=(
        "location", "assignedlocation", "room", "roomlocation", "whereabouts", "laboratory", "lab", "site", "area",
        "currentlocation", "roomno", "building", "physicallocation", "locationroom")),
    Field("condition", "Condition", official=False, max_length=100, synonyms=(
        "condition", "status", "physicalcondition", "conditionstatus", "equipmentcondition", "conditionofproperty",
        "state")),
    Field("remarks", "Remarks", "long", official=False, max_length=4000, synonyms=(
        "remarks", "remark", "notes", "note", "comments", "comment", "observation", "observations")),
)
FIELD_BY_KEY = {f.key: f for f in FIELDS}
EDITABLE = tuple(f for f in FIELDS if not f.official)  # condition, location, accountable person, assigned to, remarks

SHELF_LIFE = {
    "within": "Within Shelf Life",
    "ending": "Ending Within 12 Months",
    "beyond": "Beyond Shelf Life",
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


# ------------------------------------------------------------------ shelf life
def _settings():
    return db.session.get(SystemColor, 1)  # the identity map keeps it for the rest of the request


def shelf_life_years():
    """Years of shelf life from the acquisition year, as the Administrator set them."""
    row = _settings()
    years = getattr(row, "shelf_life_years", None)
    return years if years and 1 <= years <= MAX_SHELF_LIFE_YEARS else DEFAULT_SHELF_LIFE_YEARS


def reminder_years():
    """The Laboratory Custodian is reminded once this many years (or fewer) of the shelf life are left."""
    row = _settings()
    years = getattr(row, "shelf_life_reminder_years", None)
    years = DEFAULT_REMINDER_YEARS if years is None or years < 0 else years
    return min(years, shelf_life_years() - 1)


def _years(n):
    return f"{n} year{'s' if n != 1 else ''}"


def shelf_life(asset, on=None):
    """Age, remaining shelf life and classification of an asset, in whole years from its acquisition year.
    {status: within/ending/beyond/unknown, label, age, remaining, ends (year or None), problem (text or None)}"""
    on = on or today()
    year = asset.acquisition_year
    if year is None:
        problem = (f"“{asset.acquisition_date_text}” is not a valid year" if asset.acquisition_date_text
                   else "No acquisition year")
        return {"status": "unknown", "label": SHELF_LIFE["unknown"], "age": None, "remaining": None, "ends": None,
                "problem": problem}
    if year > on.year:
        return {"status": "unknown", "label": SHELF_LIFE["unknown"], "age": None, "remaining": None, "ends": None,
                "problem": "The acquisition year is in the future"}
    life = shelf_life_years()
    age, ends = on.year - year, year + life
    if age >= life:
        status, remaining = "beyond", (f"Ended {_years(on.year - ends)} ago" if on.year > ends else "Ends this year")
        if on.year > ends:  # past its shelf life: Beyond Shelf Life on the Laboratories pages
            return {"status": status, "label": SHELF_LIFE[status], "age": _years(age), "remaining": remaining,
                    "ends": ends, "problem": None, "passed": True,
                    "note": f"Shelf life ended in {ends} ({remaining.lower()})"}
    else:
        status, remaining = ("ending" if age == life - 1 else "within"), _years(ends - on.year)
    return {"status": status, "label": SHELF_LIFE[status], "age": _years(age) if age else "Less than a year",
            "remaining": remaining, "ends": ends, "problem": None}


def _shelf_filter(status, on):
    """The same boundaries as shelf_life(), as a query condition."""
    A = ItAsset.acquisition_year
    life = shelf_life_years()
    beyond, ending = on.year - life, on.year - life + 1
    return {
        "beyond": A <= beyond,
        "ending": A == ending,
        "within": (A > ending) & (A <= on.year),
        "unknown": A.is_(None) | (A > on.year),
    }[status]


# ------------------------------------------------------------------ the list
def list_filters(args):
    sort = args.get("sort", "property")
    shelf = args.get("shelf", "")
    return {
        "q": args.get("q", "").strip()[:100],
        "office": args.get("office", "").strip()[:255],
        "location": args.get("location", "").strip()[:255],
        "condition": args.get("condition", "").strip()[:100],
        "shelf": shelf if shelf in SHELF_LIFE else "",
        # One acquisition year (from a shelf life reminder's "View items").
        "acquired": args.get("acquired", type=int) if hasattr(args, "getlist") else None,
        "sort": sort if sort in SORTS else "property",
        "per_page": listing.page_size(args, default=25),
    }


def has_filters(filters):
    return any(filters.get(k) for k in ("q", "office", "location", "condition", "shelf", "acquired"))


def assets_query(filters, on=None):
    A = ItAsset
    query = A.query
    if filters["q"]:
        like = like_pattern(filters["q"])
        query = query.filter(or_(*(column.ilike(like) for column in (
            A.property_number, A.old_property_code, A.new_property_code, A.description, A.accountable_person,
            A.assigned_to, A.office, A.location))))
    for key in ("office", "location", "condition"):
        if filters[key]:
            query = query.filter(func.lower(getattr(A, key)) == filters[key].lower())
    if filters["shelf"]:
        query = query.filter(_shelf_filter(filters["shelf"], on or today()))
    if filters.get("acquired"):
        query = query.filter(A.acquisition_year == filters["acquired"])
    order = {
        "property": (func.lower(A.property_number).asc(),),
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


_DATE_PATTERNS = ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%m-%d-%Y", "%m/%d/%y", "%m-%d-%y", "%b %d, %Y", "%B %d, %Y",
                  "%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y", "%b-%d-%Y", "%Y-%m-%d %H:%M:%S",
                  "%m/%d/%Y %H:%M", "%m/%d/%Y %H:%M:%S", "%Y.%m.%d", "%m.%d.%Y")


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
    for pattern in _DATE_PATTERNS:
        try:
            found = datetime.strptime(text, pattern).date()
        except ValueError:
            continue
        if 1950 <= found.year <= 2100:
            return found, None
    return None, f"“{text[:60]}” is not a valid date"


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
            if found is None:
                return None, f"“{text[:60]}” is not a valid year"
            year = found.year
    if not 1950 <= year <= today().year:
        return None, f"“{year}” is not a valid acquisition year"
    return year, None


def year_from_code(code):
    """The acquisition year in a property code that starts its year-month-day part with it ("2025-05-030-0056-20" is
    2025). None when the code has no such part, or the year is in the future."""
    found = re.search(r"(?<!\d)((?:19|20)\d{2})-(\d{1,2})-(\d{1,3})(?!\d)", code or "")
    if not found or not 1 <= int(found[2]) <= 12:
        return None
    year = int(found[1])
    return year if 1950 <= year <= today().year else None


def parse_cost(value):
    """(Decimal or None, problem or None). Peso signs, PHP and thousands separators are allowed."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = Decimal(str(value))
    else:
        text = clean_text(value)
        if not text:
            return None, None
        plain = re.sub(r"(?i)php|p(?=\s*\d)|₱|,|\s", "", text)
        try:
            number = Decimal(plain)
        except InvalidOperation:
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


def _header_score(cells):
    names = [_plain(c) for c in cells if isinstance(c, str)]
    known = {s for f in FIELDS for s in f.synonyms}
    exact = sum(1 for n in names if n in known)
    return exact * 10 + sum(1 for n in names if n)


def _table(grid):
    """(header row index, headers) of a grid of cells: the row among the first ones that names the most fields.
    Unnamed columns get their letter ("Column F"); empty unnamed columns at the end are left out."""
    best = None
    for index, row in enumerate(grid[:HEADER_SEARCH_ROWS]):
        score = _header_score(row)
        if score and (best is None or score > best[0]):
            best = (score, index)
    if best is None:
        return None
    index = best[1]
    width = max(len(r) for r in grid[index:]) if grid[index:] else 0
    named = grid[index]
    headers = [clean_text(_restore(named[p])) if p < len(named) and not isinstance(_restore(named[p]), date) else ""
               for p in range(width)]
    while headers and not headers[-1]:
        headers.pop()
    return index, [h or f"Column {_letter(p)}" for p, h in enumerate(headers)]


def _letter(position):
    letters = ""
    position += 1
    while position:
        position, rest = divmod(position - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _xlsx_grids(body, name):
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
            yield sheet.title, grid
    finally:
        book.close()


def _csv_grid(body, name):
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = body.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    grid = []
    for row in csv.reader(io.StringIO(text), dialect):
        cells = [c for c in row[:MAX_COLUMNS]]
        while cells and not cells[-1].strip():
            cells.pop()
        grid.append(cells)
        if len(grid) > MAX_ROWS + HEADER_SEARCH_ROWS + 2000:
            raise ImportError_(f"The file has more than {MAX_ROWS:,} rows. Split it into smaller files.")
    return Path(name).stem[:150], grid


def read_file(name, body):
    """{"sheet", "headers", "rows": [[row number, cell, ...]]} of the table in an uploaded file."""
    extension = Path(name).suffix.lower()
    if extension == ".xls":
        raise ImportError_("Save the file as an Excel Workbook (.xlsx) or as CSV first, then import it.")
    if extension not in EXTENSIONS:
        raise ImportError_(f"“{name}” is not an Excel Workbook (.xlsx) or a CSV file.")
    if not body:
        raise ImportError_(f"“{name}” is empty.")
    if len(body) > MAX_FILE_BYTES:
        raise ImportError_(f"“{name}” is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")

    grids = list(_xlsx_grids(body, name)) if extension == ".xlsx" else [_csv_grid(body, name)]
    best = None
    for sheet, grid in grids:
        found = _table(grid)
        if found is None:
            continue
        header_index, headers = found
        score = _header_score(grid[header_index])
        if best is None or score > best[0]:
            best = (score, sheet, grid, header_index, headers)
    if best is None:
        raise ImportError_("No table was found in the file. Its first rows need the column names.")
    _, sheet, grid, header_index, headers = best
    rows = []
    for offset, cells in enumerate(grid[header_index + 1:], start=header_index + 2):
        cells = cells[:len(headers)]
        if not any(c not in ("", None) and (isinstance(c, dict) or str(c).strip()) for c in cells):
            continue
        rows.append([offset] + cells + [""] * (len(headers) - len(cells)))
    if not rows:
        raise ImportError_("The file has no rows under its column names.")
    if len(rows) > MAX_ROWS:
        raise ImportError_(f"The file has more than {MAX_ROWS:,} rows. Split it into smaller files.")
    return {"sheet": sheet, "headers": headers, "rows": rows}


# ------------------------------------------------------------------ matching the columns
def auto_map(headers):
    """{field key: column position} for the columns whose names are recognized."""
    plain = [_plain(h) for h in headers]
    mapping, used = {}, set()
    for f in FIELDS:  # the same name
        for position, name in enumerate(plain):
            if position not in used and name in f.synonyms:
                mapping[f.key] = position
                used.add(position)
                break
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


def _row_values(row, mapping):
    """{field key: (value, problem)} of the mapped cells of one row (a blank cell gives (None, None))."""
    values = {}
    for key, position in mapping.items():
        raw = _restore(row[position + 1]) if position + 1 < len(row) else ""
        values[key] = _value(FIELD_BY_KEY[key], raw)
    return values


def plan_import(table, mapping, lock=False):
    plan = Plan(total=len(table["rows"]))
    if "property_number" not in mapping:
        plan.errors.append("Choose the column that holds the Property Number.")
        return plan

    numbers = {}
    for row in table["rows"]:
        position = mapping["property_number"] + 1
        number = clean_text(_restore(row[position]) if position < len(row) else "")
        if number:
            numbers.setdefault(number.lower(), number)
    query = ItAsset.query.filter(func.lower(ItAsset.property_number).in_(list(numbers))) if numbers else None
    if query is not None and lock:
        query = query.with_for_update()
    saved = {a.property_number.lower(): a for a in (query.all() if query is not None else [])}

    seen = {}
    for row in table["rows"]:
        number_row = row[0]
        values = _row_values(row, mapping)
        number, problem = values.get("property_number", (None, None))
        if not number:
            plan.skipped.append({"row": number_row, "number": "", "reason": problem or "No Property Number"})
            continue
        key = number.lower()
        if key in seen:
            plan.skipped.append({"row": number_row, "number": number,
                                 "reason": f"Same Property Number as row {seen[key]}; only the first row is used"})
            continue
        seen[key] = number_row
        asset = saved.get(key)
        lines, notes, changes = [], [], {}
        for f in FIELDS[1:]:
            if f.key not in values:
                continue
            value, problem = values[f.key]
            if problem:
                if f.key == "acquisition_year" and (asset is None or (asset.acquisition_year is None)):
                    text = clean_text(_restore(row[mapping[f.key] + 1]))[:100]
                    if asset is None or asset.acquisition_date_text != text:
                        changes["acquisition_date_text"] = text
                        lines.append({"label": f.label, "old": None if asset is None else show(f, None, asset),
                                      "new": f"{text} (not a valid year)"})
                    continue
                notes.append(f"{problem}; {'the saved value is kept' if asset else 'left empty'}.")
                continue
            if value is None:
                # A blank cell: the record becomes as the file has it, so a saved value is emptied (the Acquisition
                # Date keeps its own rule below: a blank one is read from the property code).
                if asset is None or f.key == "acquisition_year" or getattr(asset, f.key) in (None, ""):
                    continue
                changes[f.key] = None
                lines.append({"label": f.label, "old": show(f, getattr(asset, f.key), asset), "new": "— (emptied)"})
                continue
            old = getattr(asset, f.key) if asset is not None else None
            if asset is not None and old == value and not (f.key == "acquisition_year" and asset.acquisition_date_text):
                continue
            changes[f.key] = value
            if f.key == "acquisition_year":
                changes["acquisition_date_text"] = None
            lines.append({"label": f.label, "old": None if asset is None else show(f, old, asset), "new": show(f, value)})
        if values.get("acquisition_year", (None, None)) == (None, None) and "acquisition_year" not in changes \
                and (asset is None or asset.acquisition_year is None):
            # No acquisition date in the file: a property code that starts with it ("2025-05-030-…") gives the year.
            codes = [changes.get(k) or (getattr(asset, k) if asset is not None else None)
                     for k in ("new_property_code", "old_property_code", "property_number")]
            found = next((y for y in map(year_from_code, codes) if y), None)
            if found:
                f = FIELD_BY_KEY["acquisition_year"]
                changes["acquisition_year"], changes["acquisition_date_text"] = found, None
                lines.append({"label": f.label, "old": None if asset is None else show(f, None, asset),
                              "new": f"{show(f, found)} (from the property code)"})
        name = (changes.get("description") or (asset.description if asset else None) or "")
        if asset is None:
            plan.entries.append({"kind": "add", "row": number_row, "number": number, "name": name, "lines": lines,
                                 "notes": notes, "changes": _json_changes(changes)})
        elif changes:
            plan.entries.append({"kind": "update", "row": number_row, "number": asset.property_number, "name": name,
                                 "lines": lines, "notes": notes, "changes": _json_changes(changes), "id": asset.asset_id})
        else:
            plan.unchanged += 1
            if notes:
                plan.skipped.append({"row": number_row, "number": number, "reason": " ".join(notes) + " Nothing else changed."})

    # Files are imported one after another into the same inventory: an asset a file does not list stays as it is.
    return plan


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


def save_import(plan, held, user, stored_name):
    """Apply a confirmed plan and record the import. The caller commits."""
    headers = held["headers"]
    record = ItAssetImport(
        file_name=held["file_name"][:255], stored_name=stored_name, file_size=held.get("size"),
        sheet_name=(held.get("sheet") or "")[:150] or None,
        column_map=json.dumps({key: headers[position] for key, position in held["mapping"].items()}),
        total_rows=plan.total, added_count=plan.count("add"), updated_count=plan.count("update"),
        unchanged_count=plan.unchanged, skipped_count=len(plan.skipped),
        report=json.dumps({"entries": [{k: e[k] for k in ("kind", "row", "number", "name", "lines", "notes")}
                                       for e in plan.entries], "skipped": plan.skipped,
                           "removed": [{k: r[k] for k in ("number", "name", "lines", "station")} for r in plan.removed]}),
        imported_by=user.id, imported_by_name=user.full_name,
    )
    db.session.add(record)
    db.session.flush()
    now = datetime.now(MANILA)
    for entry in plan.entries:
        changes = {renamed_key(k): _from_json(v) for k, v in entry["changes"].items()}
        if isinstance(changes.get("acquisition_year"), date):
            changes["acquisition_year"] = changes["acquisition_year"].year
        if entry["kind"] == "add":
            asset = ItAsset(property_number=entry["number"], first_import_id=record.import_id,
                            last_import_id=record.import_id, created_at=now, updated_at=now, updated_by=user.id)
            db.session.add(asset)
        else:
            asset = db.session.get(ItAsset, entry["id"])
            asset.last_import_id, asset.updated_at, asset.updated_by = record.import_id, now, user.id
        for key, value in changes.items():
            setattr(asset, key, value)
    return record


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


def hold(user_id, file_name, body, table):
    """Keep an uploaded file and its table until the import is confirmed or cancelled. Returns its token."""
    folder = _pending_folder()
    _sweep(folder)
    token = uuid.uuid4().hex
    (folder / f"{token}.upload").write_bytes(body)
    held = {"user": user_id, "file_name": file_name, "size": len(body), **table, "mapping": auto_map(table["headers"])}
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
    """{field key: text} of the edit form, cleaned, for the operational fields only."""
    values = {}
    for f in EDITABLE:
        raw = form.get(f.key, "")
        values[f.key] = clean_long(raw) if f.kind == "long" else clean_text(raw)
    return values


def edit_problems(values):
    return [f"{FIELD_BY_KEY[key].label} can have at most {FIELD_BY_KEY[key].max_length:,} characters."
            for key, value in values.items() if len(value) > FIELD_BY_KEY[key].max_length]


def apply_edit(asset, values, user):
    """Save the operational fields that changed. Returns [(field, old text, new text)]. The caller logs and commits."""
    changed = []
    for f in EDITABLE:
        old, new = getattr(asset, f.key) or "", values.get(f.key, "")
        if old != new:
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


DATE_FILLED_ACTION = "IT_ASSET_DATE_FILLED"  # an acquisition date read from the property code of a saved asset


def history(asset):
    """The Activity Log entries about one asset, newest first: (entry, actor)."""
    from database.models import AdminActivityLog, User
    prefix = f"Property {asset.property_number} ("
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return (
        db.session.query(AdminActivityLog, User)
        .outerjoin(User, User.id == AdminActivityLog.administrator_id)
        .filter(AdminActivityLog.action.in_([*EDIT_ACTIONS.values(), DATE_FILLED_ACTION]),
                AdminActivityLog.remarks.like(escaped + "%", escape="\\"))
        .order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc())
        .limit(100).all()
    )
