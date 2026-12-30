"""Editable Excel files: written for people to fill in or change, then read back (see users/procurement_officer/excel_files.py).

Unlike a report (services/shared/reports.py), the first row holds the column names and every row below it is one record, so a
file that was exported can be imported again. Reading never trusts the file: its size, contents and rows are checked,
formulas are never run and every value comes back as text, ready for the same validation as the forms.

A checked file waits for "Confirm" as a small JSON file in instance/imports, for an hour and for one use only.
"""
import io
import json
import re
import time
import uuid
import zipfile
from datetime import date, datetime
from pathlib import Path

from flask import Response, current_app
from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

MIMETYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_ROWS = 2000                      # rows in one file, exported or imported
MAX_FILE_BYTES = 4 * 1024 * 1024     # below the request limit of the app
MAX_UNPACKED_BYTES = 60 * 1024 * 1024
MAX_COLUMNS = 50
HEADER_SEARCH_ROWS = 10              # the column names may sit below a title someone added
PENDING_SECONDS = 60 * 60
EXPORT_ROWS = 10_000                 # in the exports of the imported lists, which leave nothing out

_FORMULA_START = ("=", "+", "-", "@")
_TEXT_DATES = ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y")
_FORMATS = {"number": "#,##0", "money": "#,##0.00", "date": "yyyy-mm-dd", "text": "@", "long": "General"}


class SheetError(ValueError):
    """The file cannot be used; the message is shown to the user as is."""


class Column:
    """kind: text, long (wraps), number, money (two decimals, never checked while typing) or date. info: shown for reference and ignored when imported.
    required: the file must have this column. low/high: the numbers Excel accepts while typing."""

    def __init__(self, key, label, kind="text", width=18, required=False, info=False, low=1, high=1_000_000):
        self.key, self.label, self.kind, self.width = key, label, kind, width
        self.required, self.info, self.low, self.high = required, info, low, high


def add_columns(order, columns):
    """Add to `order` (a list of columns) those of another file that it does not have, each after the one it follows there."""
    after = 0
    for column in columns:
        if column in order:
            after = order.index(column) + 1
        else:
            order.insert(after, column)
            after += 1


# ------------------------------------------------------------------ writing
def _text(value):
    return ILLEGAL_CHARACTERS_RE.sub("", str(value)).replace("\r\n", "\n").replace("\r", "\n")


def _write(cell, value):
    if value is None or value == "":
        return
    if not isinstance(value, str):
        cell.value = value
        return
    cell.value = _text(value)
    cell.data_type = "s"  # always text: a value such as "=1+1" must never become a formula
    if value.startswith(_FORMULA_START):
        cell.quotePrefix = True


def _typing_rule(column, letter):
    """Excel warns about a wrong number or date while it is typed."""
    if column.kind == "number":
        rule = DataValidation(type="whole", operator="between", formula1=str(column.low), formula2=str(column.high))
        rule.error = f"Enter a whole number from {column.low:,} to {column.high:,}."
    else:
        rule = DataValidation(type="date", operator="between", formula1="DATE(2000,1,1)", formula2="DATE(2100,12,31)")
        rule.error = "Enter a date, for example 2027-03-05."
    rule.allow_blank = True
    rule.showErrorMessage = True
    rule.errorTitle = column.label
    rule.add(f"{letter}2:{letter}{MAX_ROWS + 1}")
    return rule


def workbook(sheet_name, columns, rows, instructions=None):
    """The .xlsx file as bytes. `rows`: dicts by column key. `instructions`: (heading, [lines]) for the second sheet of a
    file that can be imported again."""
    book = Workbook()
    _fill(book.active, sheet_name, columns, rows, instructions)
    if instructions:
        guide = book.create_sheet("Instructions", 1)
        guide.column_dimensions["A"].width = 110
        for heading, lines in instructions:
            guide.append([heading])
            guide.cell(row=guide.max_row, column=1).font = Font(bold=True, size=12)
            for text in lines:
                guide.append([f"•  {text}"])
                guide.cell(row=guide.max_row, column=1).alignment = Alignment(wrap_text=True, vertical="top")
            guide.append([" "])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def workbook_of(pages):
    """An .xlsx file of several sheets, as bytes: `pages` [(sheet name, columns, rows, lines above the table)], in that
    order (the lines are optional: the first one is the sheet's title). A name is made fit for Excel (at most 31
    characters, none of [ ] : * ? / \\, each once)."""
    book, used = Workbook(), set()
    for number, (name, columns, rows, *top) in enumerate(pages or [("Sheet", [], [])]):
        sheet = book.active if number == 0 else book.create_sheet()
        _fill(sheet, sheet_title(name, used), columns, rows, top=top[0] if top else ())
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def sheet_title(name, used):
    """A sheet name Excel accepts, not in `used` (whatever its capitals); it is added to `used`."""
    base = re.sub(r"[\[\]:*?/\\]", " ", name or "").strip(" '") or "Sheet"
    title, count = base[:31].strip(), 1
    while title.lower() in used:
        count += 1
        tail = f" ({count})"
        title = base[:31 - len(tail)].strip() + tail
    used.add(title.lower())
    return title


def _fill(sheet, sheet_name, columns, rows, instructions=None, top=()):
    """One sheet: `top` (lines above the table, the first one its title, then a blank row), its headings, then one row
    per dict of `rows`."""
    sheet.title = sheet_name
    for number, text in enumerate(top, start=1):
        cell = sheet.cell(row=number, column=1, value=text)
        cell.font = Font(bold=True, size=14, color="000034") if number == 1 else Font(size=11, color="5B6678")
    first = len(top) + 2 if top else 1  # the headings' row
    line = Side(style="thin", color="D5DCE6")
    border = Border(left=line, right=line, top=line, bottom=line)
    grey = PatternFill("solid", fgColor="EEF1F5")

    for index, column in enumerate(columns, start=1):
        letter, wraps = get_column_letter(index), column.kind in ("text", "long")
        heading = sheet.cell(row=first, column=index, value=column.label)
        heading.font = Font(bold=True, color="FFFFFF")
        heading.fill = PatternFill("solid", fgColor="7A8699" if column.info else "000034")
        heading.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        heading.border = border
        sheet.column_dimensions[letter].width = column.width
        # Rows added below the last one get the same format.
        sheet.column_dimensions[letter].number_format = _FORMATS[column.kind]
        align = Alignment(horizontal="left" if wraps else "center", vertical="top", wrap_text=wraps)
        for number, row in enumerate(rows, start=first + 1):
            cell = sheet.cell(row=number, column=index)
            _write(cell, row.get(column.key))
            cell.number_format, cell.alignment, cell.border = _FORMATS[column.kind], align, border
            if column.info:
                cell.fill, cell.font = grey, Font(color="5B6678")
        if instructions and column.kind in ("number", "date") and not column.info:  # money is not checked
            sheet.add_data_validation(_typing_rule(column, letter))
    sheet.row_dimensions[first].height = 30
    sheet.freeze_panes = f"B{first + 1}"
    if columns:
        sheet.auto_filter.ref = f"A{first}:{get_column_letter(len(columns))}{first + max(len(rows), 1)}"


def download(body, stem):
    response = Response(body, mimetype=MIMETYPE)
    response.headers["Content-Disposition"] = f'attachment; filename="{stem}-{datetime.now():%Y%m%d-%H%M}.xlsx"'
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# ------------------------------------------------------------------ reading
def _plain(name):
    """Column names match whatever their capitals, spaces and punctuation: "Event ID *" is "eventid"."""
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())


def _cell(cell, column, problems, row):
    """The value as text. Dates become 2027-03-05; anything unreadable stays as typed, for the validation to refuse."""
    value = cell.value
    if value is None:
        return ""
    if cell.data_type == "e":
        problems.append(f"Row {row}: {column.label} shows the Excel error {value}. Type the value instead.")
        return ""
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = _text(value).strip()
    if column.kind == "date" and text:
        for pattern in _TEXT_DATES:
            try:
                return datetime.strptime(text, pattern).strftime("%Y-%m-%d")
            except ValueError:
                continue
    return text


def _open(storage):
    name = storage.filename or ""
    extension = Path(name).suffix.lower()
    if extension in (".xls", ".csv"):
        raise SheetError("Save the file as an Excel Workbook (.xlsx) first, then import it.")
    if extension != ".xlsx":
        raise SheetError(f"“{name}” is not an Excel Workbook (.xlsx).")
    body = storage.stream.read(MAX_FILE_BYTES + 1)
    if not body:
        raise SheetError(f"“{name}” is empty.")
    if len(body) > MAX_FILE_BYTES:
        raise SheetError(f"“{name}” is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            parts = archive.infolist()
            if "xl/workbook.xml" not in {part.filename for part in parts}:
                raise SheetError(f"“{name}” is not a valid Excel Workbook.")
            if sum(part.file_size for part in parts) > MAX_UNPACKED_BYTES:
                raise SheetError(f"“{name}” is too large to import.")
        return load_workbook(io.BytesIO(body), read_only=True, data_only=True, keep_links=False)
    except SheetError:
        raise
    except Exception:  # noqa: BLE001 - a damaged or password-protected file can fail in many ways
        current_app.logger.info("An Excel file could not be opened.", exc_info=True)
        raise SheetError(f"“{name}” could not be opened. It may be damaged or protected with a password.")


def _find_table(sheet, columns):
    """(row number, {column position: Column}) of the row with the column names, or None."""
    wanted = {_plain(column.label): column for column in columns}
    for number, row in enumerate(sheet.iter_rows(max_row=HEADER_SEARCH_ROWS, max_col=MAX_COLUMNS), start=1):
        found = {}
        for position, cell in enumerate(row):
            column = wanted.get(_plain(cell.value))
            if column is not None and column not in found.values():
                found[position] = column
        if all(column in found.values() for column in columns if column.required):
            return number, found
    return None


def _read_rows(book, sheet_name, columns):
    table = None
    for sheet in sorted(book.worksheets, key=lambda s: s.title.strip().lower() != sheet_name.lower()):
        sheet.reset_dimensions()  # some programs write a wrong size
        table = _find_table(sheet, columns)
        if table:
            break
    if not table:
        needed = ", ".join(column.label for column in columns if column.required)
        raise SheetError(f"The columns were not found. The first row needs these names: {needed}.")
    header, found = table
    rows, problems, blank = [], [], 0
    for number, cells in enumerate(sheet.iter_rows(min_row=header + 1, max_col=MAX_COLUMNS), start=header + 1):
        row = {column.key: _cell(cells[position], column, problems, number) if position < len(cells) else ""
               for position, column in found.items() if not column.info}
        if not any(row.values()):
            blank += 1
            if blank > 5000:  # formatted but empty rows to the end of the sheet
                break
            continue
        blank = 0
        rows.append({"row": number, **row})
        if len(rows) > MAX_ROWS:
            raise SheetError(f"The file has more than {MAX_ROWS:,} rows. Split it into smaller files.")
    if not rows and not problems:
        raise SheetError("The file has no rows to import.")
    return rows, problems


def read(storage, sheet_name, columns):
    """(rows, problems) of an uploaded file. A row is {"row": number in Excel, key: text}. A column that is not in the
    file has no key, so it can be told apart from a cell that was emptied."""
    book = _open(storage)
    try:
        return _read_rows(book, sheet_name, columns)
    except SheetError:
        raise
    except Exception:  # noqa: BLE001
        current_app.logger.info("An Excel file could not be read.", exc_info=True)
        raise SheetError("The file could not be read. It may be damaged.")
    finally:
        book.close()


# ------------------------------------------------------------------ a checked file, waiting for "Confirm"
def _pending_folder():
    folder = Path(current_app.instance_path) / "imports"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def hold(user_id, kind, data):
    """Keep a checked file until it is confirmed. Returns its token."""
    folder = _pending_folder()
    for old in folder.glob("*.json*"):
        try:
            if time.time() - old.stat().st_mtime > PENDING_SECONDS:
                old.unlink(missing_ok=True)
        except OSError:
            continue
    token = uuid.uuid4().hex
    (folder / f"{token}.json").write_text(json.dumps({"user": user_id, "kind": kind, "data": data}), encoding="utf-8")
    return token


def claim(user_id, kind, token):
    """What hold() kept, or None. Works once: a double click cannot add the same records twice."""
    if not re.fullmatch(r"[0-9a-f]{32}", token or ""):
        return None
    path = _pending_folder() / f"{token}.json"
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
        if kept["user"] != user_id or kept["kind"] != kind or time.time() - path.stat().st_mtime > PENDING_SECONDS:
            return None
        taken = path.with_suffix(".json.used")
        path.rename(taken)  # only one request can rename it
        taken.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError):
        return None
    return kept["data"]
