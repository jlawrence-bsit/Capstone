"""IT Asset imports: every uploaded file gets its own display, and its rows are connected to the same physical assets.

An import (Excel .xlsx or .xls, CSV, or PDF with text or scanned) keeps the file's own columns, order and values. The
display of an import is saved in it_asset_imports.report (JSON), so files with any columns fit without a database
change, and one import never touches another's display:

    {"format": 2, "source", "headers", "remarks", "condition", "rows": [
        {"row", "cells", "kind", "asset", "number", "serial", "condition",
         "warranty", "note", "lines"}]}

Asset identity: a row is connected to its asset (it_assets, the master record) by Property Number and Serial Number,
whatever its columns are called. The file is followed as it is: its Property Number decides, then its Serial Number;
when they differ from the saved ones the row says so. A row with neither is kept in the import only.

What an import may change on a saved asset: its official record (codes, description, acquisition date and cost, office)
is only filled in where it is empty, never replaced (except a year taken from the property number, by a real date), so its age, serviceable life and warranty go on from where they were.
Condition, location, accountable person, assigned user and remarks follow the newest import; the old values stay in
the import's record. A blank cell never empties a saved value.

Remarks and Condition (KEPT; "remarks" and "condition" are the positions of their columns): in the preview, read only like the rest, and on the asset's
View and Edit pages, where they are edited. The main list has the Condition (it_assets.LISTED); an import's own page leaves both out (hidden_columns). None is ever added to a file. A file without one leaves the asset's saved one as it is. In a blank cell of a saved asset,
the asset's saved one stays. A different one replaces it only when the import is confirmed.
"""
import io
import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path

from flask import current_app
from sqlalchemy import false, func, text

from database.connection import db
from database.models import ItAsset, ItAssetImport
from services.lab_custodian import it_assets as base
from services.shared import pdf_password, sheets, tables as written
from services.shared.filtering import count, equals, found, listed
from services.lab_custodian.it_assets import FIELD_BY_KEY, FIELDS, ImportError_, clean_text
from services.shared.search import matches

FORMAT = 2
EXTENSIONS = (".xlsx", ".xls", ".csv", ".pdf")
KEPT = ("remarks", "condition")  # in the preview; the saved value is kept where a cell is blank
CELL_LONGEST = 4000
MAX_FILE_BYTES = 50 * 1024 * 1024  # scans are large
MAX_PAGES = 500          # pages of one PDF
MAX_SCANNED_PAGES = 100  # of them without text: each is read with OCR, which takes seconds a page
OCR_WORKERS = 4          # scanned pages read at the same time
_LIKE_FORMAT = f'{{"format": {FORMAT},%'

KINDS = {  # kind: (pill class, label)
    "add": ("import-add", "New"),
    "update": ("import-update", "Updated"),
    "same": ("import-same", "Existing"),
    "repeat": ("import-skip", "Repeated"),
    "check": ("import-skip", "Not connected"),
}


def reference(record):
    """The import's own reference, e.g. IMP-2026-0007 (from its number, so it is never used twice)."""
    return f"IMP-{record.imported_at.astimezone(base.MANILA).year}-{record.import_id:04d}"


# ------------------------------------------------------------------ Import History
RESULTS = {"added": "Added Equipment", "updated": "Updated Equipment", "skipped": "Skipped Rows"}


def _day(text):
    try:
        return date.fromisoformat((text or "").strip())
    except ValueError:
        return None


def history_filters(args):
    start, end = _day(args.get("from")), _day(args.get("to"))
    if start and end and start > end:
        start, end = end, start
    result = args.get("result", "")
    return {"q": args.get("q", "").strip()[:100], "result": result if result in RESULTS else "",
            "by": args.get("by", "").strip()[:255],
            "from": start.isoformat() if start else "", "to": end.isoformat() if end else ""}


def _by_reference(_like, word):
    """A reference is made from the import's number (reference() above): IMP-2026-0007, 2026-0007 or 0007."""
    number = re.fullmatch(r"(?:imp-)?(?:\d{4}-)?0*(\d{1,9})", word, re.IGNORECASE)
    return ItAssetImport.import_id == int(number.group(1)) if number else false()


def _history_conditions(filters):
    """The filters in use: {name: query condition}."""
    I, used = ItAssetImport, {}
    if filters["q"]:
        used["q"] = matches(filters["q"], I.file_name, I.imported_by_name, _by_reference)
    if filters["result"]:
        used["result"] = getattr(I, filters["result"] + "_count") > 0
    if filters["by"]:
        used["by"] = equals(I.imported_by_name, filters["by"])
    # Whole days in Philippine time.
    if filters["from"]:
        used["from"] = I.imported_at >= datetime.combine(_day(filters["from"]), time.min, base.MANILA)
    if filters["to"]:
        used["to"] = I.imported_at < datetime.combine(_day(filters["to"]) + timedelta(days=1), time.min, base.MANILA)
    return used


def history_query(filters):
    return ItAssetImport.query.filter(*_history_conditions(filters).values())


def history_options(filters):
    """The choices of the dropdowns, with the imports each one has."""
    I = ItAssetImport
    n = count(I.query.select_from(I), _history_conditions(filters),
              {"result": {key: getattr(I, key + "_count") > 0 for key in RESULTS}, "by": I.imported_by_name})
    return {"result": listed("All Results", RESULTS, n["result"]), "by": found("Imported By", n["by"], filters["by"])}


# ------------------------------------------------------------------ reading files
def read_import(name, body):
    """The table of an uploaded file, with all its sheets that list assets: {"sheet", "source", "headers", "rows": [[row number, cell, ...]]}."""
    extension = Path(name).suffix.lower()
    if extension not in EXTENSIONS:
        raise ImportError_(f"“{name}” is not an Excel (.xlsx, .xls), PDF or CSV file.")
    if not body:
        raise ImportError_(f"“{name}” is empty.")
    if len(body) > MAX_FILE_BYTES:
        raise ImportError_(f"“{name}” is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    if extension == ".pdf":
        grids, source = _pdf_grids(name, body)
    elif extension == ".csv":
        grids, source = [base._csv_grid(body, name)], "CSV"
    elif body.startswith(b"PK"):  # an .xls that is really a newer workbook opens too
        grids, source = list(base._xlsx_grids(body, name)), "Excel"
    else:
        grids, source = _xls_grids(name, body), "Excel"
    table = _all_sheets(grids)
    table["source"] = source
    return table


def _all_sheets(grids):
    """One table of every sheet (and every table of a sheet) that lists assets: the main one (it names the most fields), and those with an
    identifier column or mostly the same columns. Other sheets (notes, summaries) are left out. Columns with the same
    name are one column; with more than one sheet, a first column says which sheet a row is from."""
    grids = base.parts(grids)
    main = base.table_from_grids(grids, keep_unnamed=True)
    names = {base._plain(h) for h in main["headers"]}
    tables, left_out = [], []
    for sheet, grid in grids:
        if sheet == main["sheet"]:
            tables.append(main)
            continue
        try:
            table = base.table_from_grids([(sheet, grid)], keep_unnamed=True)
        except ImportError_:  # an empty sheet
            continue
        own = {base._plain(h) for h in table["headers"]}
        if len(own & names) * 2 >= len(own) or _lists_assets(table):
            tables.append(table)
        else:
            left_out.append(sheet)
    if len(tables) == 1:
        return {**main, "left_out": left_out}
    headers, places = ["Sheet"], {}
    for table in tables:
        seen = {}
        table["at"] = []
        for header in table["headers"]:
            name = base._plain(header) or header
            seen[name] = seen.get(name, 0) + 1  # a name used twice in a sheet stays two columns
            key = (name, seen[name])
            if key not in places:
                places[key] = len(headers)
                headers.append(header)
            table["at"].append(places[key])
    if len(headers) > base.MAX_COLUMNS or sum(len(t["rows"]) for t in tables) > base.MAX_ROWS:
        raise ImportError_("The sheets of the file are too large to import together. Save each as its own file.")
    rows = []
    for table in tables:
        for raw in table["rows"]:
            row = [len(rows) + 2, table["sheet"]] + [""] * (len(headers) - 1)
            for position, value in zip(table["at"], raw[1:]):
                row[position + 1] = value
            rows.append(row)
    return {"sheet": ", ".join(t["sheet"] for t in tables), "headers": headers, "rows": rows,
            "left_out": left_out}


def _lists_assets(table):
    """Whether a sheet with other columns than the main one lists assets too: real column names (not a row of notes
    taken for them), and a Property or Serial Number column that mostly holds numbers or codes."""
    if any(len(h) > 60 or re.search(r"\d{3,}\s*-\s*\d{2,}", h) for h in table["headers"]):
        return False
    known = {s for f in FIELDS if f.key in ("property_number", "old_property_code", "new_property_code") for s in f.synonyms}
    for position, header in enumerate(table["headers"]):
        if base._heading(header) in known or _is_serial(header):
            values = [cell_text(row[position + 1]) for row in table["rows"]]
            if sum(1 for v in values if re.search(r"\d", v)) * 2 > len(values):
                return True
    return False


def _xls_grids(name, body):
    """The sheets of an Excel 97-2003 workbook, as _xlsx_grids gives those of a newer one."""
    try:
        import xlrd
    except ImportError:
        raise ImportError_("Excel 97-2003 (.xls) files need the xlrd package, which is not installed. "
                           "Save the file as .xlsx and import it again.") from None
    try:
        book = xlrd.open_workbook(file_contents=body, formatting_info=True, logfile=io.StringIO())
        grids = []
        for sheet in book.sheets():
            if sheet.nrows > base.MAX_ROWS + base.HEADER_SEARCH_ROWS + 2000:
                raise ImportError_(f"The file has more than {base.MAX_ROWS:,} rows. Split it into smaller files.")
            grid = []
            for r in range(sheet.nrows):
                cells = [_xls_cell(xlrd, book, sheet.cell(r, c)) for c in range(min(sheet.ncols, base.MAX_COLUMNS))]
                while cells and cells[-1] == "":
                    cells.pop()
                grid.append(cells)
            grids.append((sheet.name, written.Grid(grid, [(r0, r1 - 1, c0, c1 - 1) for r0, r1, c0, c1 in sheet.merged_cells])))
        return grids
    except ImportError_:
        raise
    except Exception:  # noqa: BLE001 - a damaged or password-protected file can fail in many ways
        current_app.logger.info("An .xls workbook could not be opened.", exc_info=True)
        raise ImportError_(f"“{name}” could not be opened. It may be damaged or protected with a password.") from None


def _xls_cell(xlrd, book, cell):
    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
        return ""
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            return base._cell_value(xlrd.xldate_as_datetime(cell.value, book.datemode))
        except (ValueError, OverflowError):
            return str(cell.value)
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return str(bool(cell.value))
    number_format = None
    if cell.ctype == xlrd.XL_CELL_NUMBER and cell.xf_index is not None:
        found = book.format_map.get(book.xf_list[cell.xf_index].format_key)
        number_format = found.format_str if found else None
    return base._cell_value(cell.value, number_format)


# ---- PDF
def _pdf_grids(name, body, scans=True):
    """([(name, grid)], source) of a PDF: its ruled tables, else its words lined up under the headings, else its
    "Label: value" lines. Pages without text are read with OCR. A table that goes on over the pages is one table.
    scans: False leaves out the pages without text, whose reading takes long."""
    from services.property_manager import delivery_reading as documents
    from services.shared import proposal_import as reader
    if b"%PDF-" not in body[:1024]:
        raise ImportError_(f"“{name}” is damaged or is not really a PDF file.")
    if pdf_password.is_protected(body):
        raise ImportError_(f"“{name}” is protected with a password. Save a copy without the password and import that.")
    try:
        import pdfplumber
        document = pdfplumber.open(io.BytesIO(body))
        page_count = len(document.pages)
    except Exception:  # noqa: BLE001 - pdfminer raises many kinds
        current_app.logger.info("An inventory PDF could not be opened.", exc_info=True)
        raise ImportError_(f"“{name}” could not be opened. It may be damaged.") from None
    if page_count > MAX_PAGES:
        document.close()
        raise ImportError_(f"The PDF has {page_count:,} pages. Up to {MAX_PAGES} can be imported at once: split it into smaller files.")
    tables, lines, scanned = {}, {}, []
    settings = {"vertical_strategy": "lines", "horizontal_strategy": "lines", "snap_tolerance": 4, "join_tolerance": 4}
    with document:
        for number, page in enumerate(document.pages):
            if len(page.chars) < 20:
                scanned.append(number)
                page.close()
                if not scans:
                    if len(scanned) == page_count:
                        raise ImportError_("This file is a scanned document. Download it to open it.")
                    continue
                if len(scanned) > MAX_SCANNED_PAGES:
                    raise ImportError_(f"The PDF has more than {MAX_SCANNED_PAGES} scanned pages. Split it into smaller "
                                       "files, or import the Excel file or a PDF with text.")
                continue
            found = []
            for table in page.find_tables(settings):
                rows = reader._grid_from_boxes([tuple(c) for c in table.cells],
                                               lambda box, p=page: reader._pdf_cell_text(p, box))
                found.append(documents._tidy_rows([[_unwrapped(v) for v in row] for _, row in rows]))
            words = [(w["x0"], w["top"], w["x1"], w["bottom"], w["text"]) for w in page.extract_words()]
            tables[number], lines[number] = _page_tables(found, words), _word_lines(words)
            page.close()  # a long document would keep every page in memory
    if scanned and scans:
        for number, (found, words) in _ocr_pages(reader, documents, body, scanned).items():
            tables[number], lines[number] = _page_tables(found, words), _word_lines(words)
    grid = _joined([table for number in sorted(tables) for table in tables[number]])
    if grid is None:
        grid = _labelled([" ".join(cell[2] for cell in line) for number in sorted(lines) for line in lines[number]])
    if grid is None:
        raise ImportError_("No table was found in the PDF. Its table needs a row with the column names."
                           + (" For a scan, use a straight, clear copy." if scanned else ""))
    source = "PDF" if not scanned else "Scanned PDF (OCR)" if len(scanned) == page_count else "PDF, partly scanned (OCR)"
    return [(Path(name).stem[:150], grid)], source


def _unwrapped(value):
    """A code broken over two lines at its dash ("2025-05-" / "030-0301-20") is one code again."""
    return re.sub(r"(?<=[A-Za-z0-9])-[ \t]*\n[ \t]*(?=[A-Za-z0-9])", "-", value) if isinstance(value, str) else value


def _ocr_pages(reader, documents, body, numbers):
    """{page: (ruled tables, words)} of scanned pages."""
    try:
        import pytesseract
    except ImportError:
        raise ImportError_("Scanned PDFs need the pytesseract package, which is not installed.") from None
    command = reader.find_tesseract()
    if not command:
        raise ImportError_("This PDF is a scan. Reading it needs Tesseract OCR, which is not installed on this server.")
    pytesseract.pytesseract.tesseract_cmd = command

    def read(image):
        image = documents._upright(pytesseract, documents._clearer(documents._large_enough(image)))
        tables = documents._ruled_tables(pytesseract, [image])
        words = []
        if not tables:
            data = pytesseract.image_to_data(image, config="--psm 6", output_type=pytesseract.Output.DICT)
            words = [(x, y, x + w, y + h, t.strip()) for x, y, w, h, t, c in zip(
                data["left"], data["top"], data["width"], data["height"], data["text"], data["conf"])
                if t.strip() and float(c) >= 30]
        return tables, words

    found = {}
    try:
        # A few pages at a time: rendered here (pypdfium2 is not thread-safe), read side by side.
        with ThreadPoolExecutor(OCR_WORKERS) as pool:
            for at in range(0, len(numbers), OCR_WORKERS):
                batch = numbers[at:at + OCR_WORKERS]
                found.update(zip(batch, pool.map(read, reader._render_pdf(body, batch))))
    except documents.ReadError as error:
        raise ImportError_(f"The scanned PDF could not be read: {error}") from None
    return found


def _named(cells):
    """How many cells of a row are known column names."""
    known = {s for f in FIELDS for s in f.synonyms}
    return sum(1 for c in cells if isinstance(c, str) and (base._heading(c) in known or _is_serial(c) or _is_warranty(c)))


def _page_tables(ruled, words):
    if any(len(table) > 1 and max(map(len, table)) > 1 for table in ruled):
        return ruled
    grid = _grid_from_words(words)
    return [grid] if grid else ruled


def _word_lines(words):
    """Words (x0, top, x1, bottom, text) as lines of cells [(x0, x1, text)]: a wide gap starts another cell."""
    lines = []
    for word in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        middle, height = (word[1] + word[3]) / 2, max(word[3] - word[1], 1)
        if lines and abs(middle - lines[-1]["middle"]) < 0.5 * max(height, lines[-1]["height"]):
            lines[-1]["words"].append(word)
        else:
            lines.append({"middle": middle, "height": height, "words": [word]})
    result = []
    for line in lines:
        cells = []
        for x0, _, x1, _, value in sorted(line["words"]):
            if cells and x0 - cells[-1][1] < 0.8 * line["height"]:
                cells[-1] = (cells[-1][0], x1, f"{cells[-1][2]} {value}")
            else:
                cells.append((x0, x1, value))
        result.append(cells)
    return result


def _grid_from_words(words):
    """A table without rules: each cell goes under the heading it overlaps or is nearest to. A line with one cell only,
    not under the first column, is the rest of the cell above it. None when no line names at least two columns."""
    lines = _word_lines(words)
    named = [(_named([c[2] for c in line]), -n) for n, line in enumerate(lines[:60])]
    if not named or max(named)[0] < 2:
        return None
    start = -max(named)[1]
    heads = lines[start]
    grid = [[c[2] for c in heads]]
    for line in lines[start + 1:]:
        row = [""] * len(heads)
        for x0, x1, value in line:
            place = max(range(len(heads)), key=lambda n: (min(x1, heads[n][1]) - max(x0, heads[n][0]),
                                                          -abs((x0 + x1) - (heads[n][0] + heads[n][1]))))
            row[place] = f"{row[place]} {value}".strip()
        filled = [n for n, value in enumerate(row) if value]
        if len(filled) == 1 and filled[0] and len(grid) > 1:
            grid[-1][filled[0]] = _unwrapped(f"{grid[-1][filled[0]]}\n{row[filled[0]]}")
        else:
            grid.append(row)
    return grid if len(grid) > 1 else None


def _joined(tables):
    """The table that names the most columns, with the tables of the same width that go on from it (their repeated
    headings left out). None when there is no table."""
    best = None
    for index, table in enumerate(tables):
        found = base._table(table)
        if found and len(table) > found[0] + 1:
            score = (_named(table[found[0]]), len(table))
            if best is None or score > best[0]:
                best = (score, index, found[0])
    if best is None or best[0][0] < 1:
        return None
    _, index, at = best
    grid = [row for row in tables[index][at:]]
    heads = [base._plain(c) for c in grid[0]]
    for table in tables[index + 1:]:
        if not table or max(map(len, table)) != max(len(heads), 1):
            continue
        grid += [row for row in table if [base._plain(c) for c in row] != heads]
    return grid


def _labelled(lines):
    """A document with "Label: value" lines and no table: one asset per group of labels. None when it has none."""
    records, current = [], {}
    for line in lines:
        found = re.match(r"\s*([A-Za-z][A-Za-z0-9 ./()#'-]{1,40}?)\s*:\s*(\S.*)$", line)
        if not found:
            continue
        label, value = " ".join(found[1].split()), found[2].strip()
        if label in current:
            records.append(current)
            current = {}
        current[label] = value
    if current:
        records.append(current)
    headers = list(dict.fromkeys(label for record in records for label in record))
    if _named(headers) < 2:
        return None
    return [headers] + [[record.get(h, "") for h in headers] for record in records]


# ------------------------------------------------------------------ which column is which
_SERIAL_NAMES = {"sn", "srno", "serial", "servicetag"}


def _is_serial(header):
    name = base._plain(header)
    return "serial" in name or name in _SERIAL_NAMES


def _is_warranty(header):
    name = base._plain(header)
    return "warranty" in name or "guarantee" in name


# Names that say little: used only when a file has nothing better for the field.
LOOSE = {"property_number": ("code", "codeno", "itemcode"), "description": ("asset", "property"), "acquisition_year": ("acquisition",)}


def map_columns(headers, rows, index=None):
    """{field key: column position}: the inventory's fields (it_assets.auto_map) plus serial_number and warranty.
    Identifiers with unusual column names are found by their values."""
    mapping, names = {}, list(headers)
    serials = [n for n, h in enumerate(headers) if _is_serial(h)]
    warranties = [n for n, h in enumerate(headers) if _is_warranty(h)]
    if serials:
        mapping["serial_number"] = serials[0]
    if warranties:
        mapping["warranty"] = next((n for n in warranties if re.search(r"end|exp|until|valid", headers[n], re.I)), warranties[0])
    for n in serials + warranties:
        names[n] = ""
    names = ["" if re.search(r"condition(ing|er)", base._plain(h)) else h for h in names]  # an air conditioner
    conditions = [n for n, h in enumerate(names) if re.search(r"condition(?!ing|er)", base._plain(h))]
    if conditions:  # a Condition column is the condition, even beside a Status column
        exact = [n for n in conditions if base._plain(names[n]) == "condition"]
        mapping["condition"] = (exact or conditions)[0]
        names[mapping["condition"]] = ""
    for key, position in base.auto_map(names).items():
        if key != "condition" or _holds_conditions(rows, position):
            mapping.setdefault(key, position)
    if "property_number" not in mapping or "serial_number" not in mapping:
        _by_values(mapping, rows, len(headers), index or Index())
    for key, loose in LOOSE.items():
        if key not in mapping:
            position = next((n for n, h in enumerate(names) if base._heading(h) in loose and n not in mapping.values()), None)
            if position is not None:
                mapping[key] = position
    return mapping


_CONDITION_WORDS = re.compile(r"\b(good|gc|new|fair|poor|bad|ok|okay|excellent|usable|(un|non|not )?-?(serviceable(?! life)|working|functional|"
                              r"functioning|operational)|repair|damaged?|broken|defective|condemn(ed)?|obsolete|dispos(al|ed))\b", re.I)


def _holds_conditions(rows, position):
    """Whether a column not named Condition (a Status column) holds conditions, and not e.g. Issued or Returned."""
    values = [v for v in (cell_text(row[position + 1]) for row in rows if position + 1 < len(row)) if v]
    return sum(1 for v in values if _CONDITION_WORDS.search(v)) * 2 >= len(values)


def _by_values(mapping, rows, width, index):
    """Find an identifier column by what it holds: most of its values are saved Property or Serial Numbers, or are
    written like a property number (2025-05-030-0301-20)."""
    used = set(mapping.values())
    for key in ("property_number", "serial_number"):
        if key in mapping:
            continue
        best = None
        for position in range(width):
            if position in used:
                continue
            values = [v for v in (cell_text(row[position + 1]) for row in rows[:500] if position + 1 < len(row)) if v]
            if not values:
                continue
            if key == "property_number":
                hits = sum(1 for v in values if number_key(v) in index.numbers or number_key(v) in index.codes
                           or re.fullmatch(r"(19|20)\d\d(-\d{1,5}){2,4}", number_key(v)) and base.year_from_code(number_key(v)))
            else:
                hits = sum(1 for v in values if serial_key(v) in index.serials)
            if hits >= 0.6 * len(values) and (best is None or hits > best[0]):
                best = (hits, position)
        if best:
            mapping[key] = best[1]
            used.add(best[1])


# ------------------------------------------------------------------ asset identity
def number_key(value):
    """A Property Number compared without its capitals, spaces and kind of dash."""
    return re.sub(r"\s+", "", re.sub(r"[‐-―−]", "-", clean_text(value))).lower()


def serial_key(value):
    from services.lab_custodian import laboratories
    return laboratories.plain_serial(re.sub(r"[‐-―−]", "-", clean_text(value)))


def serial_in(description):
    from services.lab_custodian import laboratories
    return laboratories.serial_in(description)


def report_serials():
    """[(asset id, serial number)] of the imports' Serial Number columns, for the rows connected to an asset."""
    return [(int(id_), serial) for id_, serial in db.session.execute(text(
        "SELECT DISTINCT r.value->>'asset', r.value->>'serial' FROM it_asset_imports i "
        "CROSS JOIN LATERAL jsonb_array_elements(i.report::jsonb->'rows') r "
        "WHERE i.report LIKE :like AND r.value->>'asset' IS NOT NULL AND r.value->>'serial' <> ''"),
        {"like": _LIKE_FORMAT})]


class Index:
    """The identifiers of the saved assets: Property Numbers (and property codes), and Serial Numbers from their
    descriptions and from the imports already connected to them."""

    def __init__(self):
        self.names, self.numbers, self.codes = {}, defaultdict(set), defaultdict(set)
        self.serials, self.of_asset = defaultdict(set), defaultdict(set)
        A = ItAsset
        for id_, number, old, new, description in db.session.query(
                A.asset_id, A.property_number, A.old_property_code, A.new_property_code, A.description):
            self.names[id_] = number
            self.numbers[number_key(number)].add(id_)
            for code in (old, new):
                if number_key(code):
                    self.codes[number_key(code)].add(id_)
            self.add_serial(id_, serial_in(description))
        for id_, serial in report_serials():
            if id_ in self.names:
                self.add_serial(id_, serial)

    def add_serial(self, id_, serial):
        if serial:
            self.serials[serial].add(id_)
            self.of_asset[id_].add(serial)

    def find(self, number, serial):
        """The asset a row is about, as the file says: (its id, a note or ""), ("new", "") or (None, why there is none).
        The Property Number decides; a number that is not saved yet, but with a saved Serial Number, is that asset."""
        by_number = self.numbers.get(number) or self.codes.get(number) or set() if number else set()
        by_serial = self.serials.get(serial) or set() if serial else set()
        if number and not by_number and not serial:  # a laboratory's file calls its serial numbers Property Number
            by_serial = self.serials.get(serial_key(number)) or set()
            if len(by_serial) == 1:
                return next(iter(by_serial)), ""
        if len(by_number) > 1:
            by_number = by_number & by_serial
            if len(by_number) != 1:
                return None, "More than one equipment has this property code"
        if by_number:
            id_ = next(iter(by_number))
            if serial and id_ not in by_serial and self.of_asset.get(id_):
                return id_, f"The saved Serial Number is {', '.join(sorted(self.of_asset[id_]))}."
            return id_, ""
        if len(by_serial) == 1:
            id_ = next(iter(by_serial))
            return id_, f"Known by its Serial Number; the saved Property Number is {self.names[id_]}." if number else ""
        if number:
            return "new", ""
        if by_serial:
            return None, "More than one equipment has this Serial Number"
        return None, "No Property Number, and no saved equipment has this Serial Number" if serial else \
            "No Property Number or Serial Number"


# ------------------------------------------------------------------ the preview: what a file holds and will do
def off_table(name):
    """Whether a column holds remarks or a condition by its name ("2025 Remarks", "Physical Condition"; not an air conditioner)."""
    name = base._plain(name)
    return "remark" in name or bool(re.search(r"condition(?!ing|er)", name))


def hidden_columns(headers, kept=()):
    """The positions of the Remarks and Condition columns of an imported file, which the lists leave out: they are in the
    preview and on the View and Edit pages. `kept`: the positions known to hold them, whatever their names (a Status column, Notes)."""
    return {at for at, name in enumerate(headers) if off_table(name)} | {at for at in kept if at is not None}


def cell_text(value):
    """A stored cell as the file shows it."""
    value = base.shown_cell(value)
    if isinstance(value, date):
        return value.strftime("%m/%d/%Y")
    return "" if value is None else str(value).replace("\x00", "").strip()


@dataclass
class Plan:
    headers: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    kept: dict = field(default_factory=dict)  # {key of KEPT that the file has: the position of its column}

    def count(self, *kinds):
        return sum(1 for r in self.rows if r["kind"] in kinds)

    def digest(self):
        return sha256(json.dumps(self.rows, sort_keys=True, default=str).encode()).hexdigest()


def build_plan(data, lock=False):
    """The preview of a held file: its rows, and the asset each is connected to. Nothing is saved. lock: also lock the
    assets it connects to, for saving."""
    index, mapping = Index(), data["mapping"]
    width = len(data["headers"])
    plan = Plan(headers=list(data["headers"]), kept={key: mapping[key] for key in KEPT if key in mapping})
    used, texts = {}, [[cell_text(cell) for cell in raw[1:width + 1]] for raw in data["rows"]]
    asides, place = written.asides(texts, mapping.get("property_number")), ""
    for n, raw in enumerate(data["rows"]):
        line = "" if n in asides else written.section(texts[n])
        if line and re.search(r"\d", line) and written.place_of(line) == "" and index.find(number_key(line), "")[0] not in (None, "new"):
            line = ""  # a saved number, written with words
        if line or n in asides:
            place = written.place_of(line)
            note = {"Total": "A total, not an item", "Signature": "A signature, not an item"}.get(asides.get(n), "A heading, not an item")
            plan.rows.append({**_match_row([raw[0]], width, {}, index, used), "cells": texts[n] + [""] * (width - len(texts[n])), "note": note})
            continue
        row = _match_row(raw, width, mapping, index, used)
        if place and row["values"].get("location", (None, None))[0] is None:
            row["values"]["location"] = (place[:255], None)  # the items under "COMPUTER LABORATORY 1" are there
        plan.rows.append(row)

    ids = {r["asset"] for r in plan.rows if r["asset"]}
    query = ItAsset.query.filter(ItAsset.asset_id.in_(ids)).order_by(ItAsset.asset_id)
    if lock:
        query = query.with_for_update().populate_existing()
    saved = {a.asset_id: a for a in (query.all() if ids else [])}
    # The Location of a PC, and of any asset in a laboratory, is set by the system (pc_distribution.locate), whatever the file says.
    inside = _numbers_in_labs() if any("location" in row["values"] for row in plan.rows) else ()
    after = {}  # {asset: what it has after its row}, for the rows that repeat it
    for row in plan.rows:
        asset = saved.get(row["asset"])
        values = row.pop("values")
        if asset is not None and _placed_by_system(asset, inside):
            values.pop("location", None)
        own = row["kind"] in ("add", "update")  # the row its asset takes its details from
        key = row["asset"] or number_key(row["number"])
        known = after.get(key, {}) if row["kind"] == "repeat" else {k: getattr(asset, k, None) or "" for k in KEPT}
        values.update(_kept_values(row, plan.kept, known))
        if own:
            after[key] = known | {k: values[k][0] or known[k] for k in plan.kept}
            _changes(row, asset, values)
            if asset is not None and not row["changes"]:
                row["kind"] = "same"
    return plan


def _placed_by_system(asset, inside):
    """Whether an asset's Location is its laboratory or the Storage Room, not what a file says. inside: _numbers_in_labs()."""
    from services.lab_custodian import laboratories
    return asset.property_number in inside or laboratories.slot_for(asset) == "system_unit"


def _numbers_in_labs():
    from services.lab_custodian import laboratories
    return laboratories.asset_numbers_in_labs()


def _kept_values(row, places, known):
    """{key: (value, problem)} of a row's Remarks and Condition, those the file has. Their cells show the saved one where it gives none, and
    row["was"] has the saved ones that it would replace. row["carried"]: the keys of those it gives none for,
    which the preview notes as from the previous record."""
    values, row["was"], row["carried"] = {}, {}, []
    for key, at in places.items():
        value, problem = base._value(FIELD_BY_KEY[key], row["cells"][at])
        held = known.get(key) or ""
        if value is None and not problem and held:
            value = held
            row["carried"].append(key)
        if value is not None:
            row["cells"][at] = value
        if held and value and value != held and row["kind"] == "update":
            row["was"][key] = held
        values[key] = (value, problem)
    row["condition"] = (values["condition"][0] if "condition" in values else known.get("condition")) or ""
    return values


def _match_row(raw, width, mapping, index, used):
    """One row: its cells as shown, its identifiers, and the asset they name."""
    cells, values = [], {}
    for position in range(width):
        value = raw[position + 1] if position + 1 < len(raw) else ""
        cells.append(cell_text(value))
        for key, at in mapping.items():
            if at == position and key in FIELD_BY_KEY:
                values[key] = base._value(FIELD_BY_KEY[key], base._restore(value))
    at = lambda key: cells[mapping[key]] if key in mapping and mapping[key] < width else ""
    number = clean_text(at("property_number")) or clean_text(at("new_property_code")) or clean_text(at("old_property_code"))
    serial = serial_key(at("serial_number")) or serial_in(at("description")) or ""
    row = {"row": raw[0], "cells": cells, "kind": "check", "asset": None, "number": number,
           "serial": serial, "warranty": clean_text(at("warranty"), 100), "note": "", "lines": [], "notes": [],
           "changes": {}, "values": values}
    if len(number) > 100:
        row.update(note="The Property Number is longer than 100 characters", number="")
        return row

    found, note = index.find(number_key(number), serial)
    if found is None:
        row["note"] = note
        return row
    if found == "new":
        row["kind"], key = "add", number_key(number)
    else:
        row.update(kind="update", asset=found, number=index.names[found])
        key = found
        if note:
            row["notes"].append(note)
            if serial not in index.of_asset[found]:
                row["serial"] = ""  # not this asset's own: later files are not matched by it
    if key in used:
        row.update(kind="repeat", note=f"Same equipment as row {used[key]}; the equipment takes its details from that row")
    else:
        used[key] = raw[0]
    return row


def _year_from_codes(*codes):
    return next((year for year in map(base.year_from_code, codes) if year), None)


def _changes(row, asset, values):
    """What the row adds to (or changes on) its asset: row["changes"], and in words row["lines"] and row["notes"]."""
    changes, lines, kept = {}, [], []
    for f in FIELDS[1:]:
        value, problem = values.get(f.key, (None, None))
        old = getattr(asset, f.key) if asset is not None else None
        if problem:
            if f.key == "acquisition_year" and asset is None:
                changes["acquisition_date_text"] = clean_text(problem.split("”")[0].lstrip("“"), 100)
            row["notes"].append(f"{problem}; {'the saved value is kept' if old not in (None, '') else 'left empty'}.")
            continue
        if value is None or value == old:
            continue
        from_code = f.key == "acquisition_year" and asset is not None and old == _year_from_codes(
            asset.property_number, asset.new_property_code, asset.old_property_code)
        # (A year that only came from the property number gives way to a real acquisition date.)
        if f.official and old not in (None, "") and not from_code:
            # The official record is the asset's history: it is filled in once, and a later file never replaces it.
            if not (isinstance(value, str) and " ".join(value.lower().split()) == " ".join(str(old).lower().split())):
                kept.append(f"{f.label} ({base.show(f, old, asset)})")
            continue
        changes[f.key] = value
        lines.append({"label": f.label, "old": None if asset is None else base.show(f, old, asset), "new": base.show(f, value)})
    if "acquisition_year" not in changes and (asset is None or (asset.acquisition_year is None and not asset.acquisition_date_text)):
        # No acquisition date: the first four digits of the property number ("2025-05-030-…") are the year.
        year = _year_from_codes(row["number"], changes.get("new_property_code"), changes.get("old_property_code"))
        if year and "acquisition_date_text" not in changes:
            changes["acquisition_year"] = year
            lines.append({"label": FIELD_BY_KEY["acquisition_year"].label, "old": None if asset is None else "—",
                          "new": f"{year} (from the property number)"})
    elif "acquisition_year" in changes and asset is not None and asset.acquisition_date_text:
        changes["acquisition_date_text"] = None
    if asset is None and row["serial"] and serial_in(changes.get("description")) is None:
        # The inventory and the laboratories know an asset's Serial Number from its description.
        changes["description"] = f"{changes.get('description') or ''} SERIAL NO. {row['serial']}".strip()
    if kept:
        row["notes"].append(f"The saved {', '.join(kept)} {'is' if len(kept) == 1 else 'are'} kept.")
    row["changes"], row["lines"] = base._json_changes(changes), lines


# ------------------------------------------------------------------ saving
def save(plan, data, user, stored_name):
    """Save a confirmed import: its own display, and what it adds to the assets. The caller commits."""
    record = ItAssetImport(
        file_name=data["file_name"][:255], stored_name=stored_name, file_size=data.get("size"),
        sheet_name=(data.get("sheet") or "")[:150] or None,
        column_map=json.dumps({key: data["headers"][position] for key, position in data["mapping"].items()}),
        total_rows=len(plan.rows), added_count=plan.count("add"), updated_count=plan.count("update"),
        unchanged_count=plan.count("same"), skipped_count=plan.count("check", "repeat"),
        imported_by=user.id, imported_by_name=user.full_name,
    )
    db.session.add(record)
    db.session.flush()
    now, added = datetime.now(base.MANILA), {}
    ids = [r["asset"] for r in plan.rows if r["kind"] in ("update", "same")]
    saved = {a.asset_id: a for a in ItAsset.query.filter(ItAsset.asset_id.in_(ids)).all()} if ids else {}
    for row in plan.rows:
        if row["kind"] == "add":
            asset = ItAsset(property_number=row["number"], first_import_id=record.import_id,
                            last_import_id=record.import_id, created_at=now, updated_at=now, updated_by=user.id)
            db.session.add(asset)
            added[number_key(row["number"])] = asset
        elif row["kind"] in ("update", "same"):
            asset = saved[row["asset"]]
            asset.last_import_id = record.import_id
            if row["kind"] == "update":
                asset.updated_at, asset.updated_by = now, user.id
        else:
            continue
        for key, value in row["changes"].items():
            setattr(asset, key, base._from_json(value))
    db.session.flush()
    rows = []
    for row in plan.rows:
        asset = row["asset"]
        if asset is None and row["kind"] in ("add", "repeat"):
            asset = added[number_key(row["number"])].asset_id
        rows.append({**{k: row[k] for k in ("row", "cells", "kind", "number", "serial", "condition", "warranty", "lines")},
                     "asset": asset, "note": " ".join(n for n in (row["note"], *row["notes"]) if n)})
    record.report = json.dumps({
        "format": FORMAT, "source": data.get("source"), "headers": plan.headers, "rows": rows, **plan.kept})
    return record


def same_as_last(path):
    """Whether a file about to be imported is exactly the newest import's file, whatever its name."""
    last = ItAssetImport.query.order_by(ItAssetImport.imported_at.desc(), ItAssetImport.import_id.desc()).first()
    kept = base.import_folder() / Path(last.stored_name).name if last else None
    try:
        return bool(kept) and kept.stat().st_size == path.stat().st_size and kept.read_bytes() == path.read_bytes()
    except OSError:  # its kept file is missing
        return False


def display(record):
    """The saved display of an import, or None for one made before each import kept its own. Earlier imports were saved
    with a Remarks or Condition column that their file does not have ("remarks_added", "condition_added"): left out."""
    try:
        report = json.loads(record.report or "{}")
    except ValueError:
        return None
    if report.get("format") != FORMAT:
        return None
    added = sorted((report.pop(key) for key in KEPT if report.pop(f"{key}_added", False)), reverse=True)
    for at in added:
        for cells in [report["headers"], *(row["cells"] for row in report["rows"])]:
            cells.pop(at)
    for key in KEPT:
        if key in report:
            report[key] -= sum(at < report[key] for at in added)
    return report


def latest():
    """(record, display) of the newest import, for the main page, or None when no import has its own display yet."""
    record = ItAssetImport.query.order_by(ItAssetImport.imported_at.desc(), ItAssetImport.import_id.desc()).first()
    shown = display(record) if record else None
    return (record, shown) if shown else None


def with_edits(record, shown):
    """The display with the details edited on an asset's page since the import (condition, location, ...) up to date,
    and a blank Remarks or Condition filled with the one its asset has. The saved display itself stays as it was imported."""
    from database.models import AdminActivityLog as Log
    keys = {action: key for key, action in base.EDIT_ACTIONS.items()}
    places = {key: shown["headers"].index(name) for key, name in json.loads(record.column_map or "{}").items()
              if name in shown["headers"]}
    places.update({key: shown[key] for key in KEPT if key in shown})
    edited = {}
    for action, remarks in db.session.query(Log.action, Log.remarks).filter(
            Log.action.in_(keys), Log.created_at > record.imported_at):
        if keys[action] in places and (remarks or "").startswith("Property "):
            edited.setdefault(remarks[len("Property "):].split(" (")[0], set()).add(keys[action])
    assets = {a.asset_id: a for a in ItAsset.query.filter(ItAsset.asset_id.in_({r["asset"] for r in shown["rows"] if r["asset"]}))}
    inside = _numbers_in_labs() if "location" in places else ()
    for row in shown["rows"]:
        asset = assets.get(row["asset"])
        if asset is None:
            continue
        if "location" in places and _placed_by_system(asset, inside):
            row["cells"][places["location"]] = asset.location or ""
        for key in edited.get(asset.property_number, ()):
            row["cells"][places[key]] = getattr(asset, key) or ""
        for key in KEPT:
            if key in places:
                row["cells"][places[key]] = row["cells"][places[key]] or getattr(asset, key) or ""
    return shown


def standard_rows(record, shown):
    """The rows of the newest import as the main list shows them: row["main"], its values of base.LISTED, whatever the
    file calls these columns (one that the file does not have: the asset's own value). Office and Assigned To go to the filters
    (row["office"], row["assigned_to"]), and the text of every other column to the search (row["more"])."""
    headers = shown["headers"]
    places = {key: headers.index(name) for key, name in json.loads(record.column_map or "{}").items() if name in headers}
    assets = {a.asset_id: a for a in ItAsset.query.filter(ItAsset.asset_id.in_({r["asset"] for r in shown["rows"] if r["asset"]}))}
    left_out = hidden_columns(headers, [shown.get(key) for key in KEPT])
    left_out |= {places[key] for key in base.LISTED if key in places}

    def own(asset, key):
        if asset is None:
            return ""
        if key == "acquisition_cost":
            return "" if asset.acquisition_cost is None else f"{asset.acquisition_cost:,.2f}"
        value = getattr(asset, key) or (asset.acquisition_date_text if key == "acquisition_year" else "")
        return str(value or "")

    for row in shown["rows"]:
        asset, cells = assets.get(row["asset"]), row["cells"]
        values = {key: cells[places[key]] if key in places else own(asset, key) for key in (*base.LISTED, "office", "assigned_to")}
        values["property_number"] = row["number"] or values["property_number"] or own(asset, "property_number")
        row["office"], row["assigned_to"] = values.pop("office"), values.pop("assigned_to")
        row["main"] = values
        row["more"] = " ".join(cell for at, cell in enumerate(cells) if cell and at not in left_out)
        if "accountable_person" not in places:  # not a column of the list, but still found by the search
            row["more"] = f"{row['more']} {own(asset, 'accountable_person')}".strip()
    return shown


def every_column(assets):
    """The assets with every column of all the files they came from, for the export: ([(key, heading)], [{key: value}]). The columns
    are named and placed as in the files, the newest first. The inventory's own fields have what the asset has now; any other column
    has the asset's newest value in it."""
    order, names, values = [], {}, {asset.asset_id: {} for asset in assets}
    years = {asset.asset_id: asset.acquisition_year for asset in assets}
    for record in ItAssetImport.query.filter(ItAssetImport.report.like(_LIKE_FORMAT)).order_by(
            ItAssetImport.imported_at.desc(), ItAssetImport.import_id.desc()):
        shown = display(record)
        if shown is None:
            continue
        headers, places, keys, seen = shown["headers"], {}, [], {}
        # One column can be the property number and the old or new code: it is that code then.
        for key, name in sorted(json.loads(record.column_map or "{}").items(), key=lambda pair: pair[0] != "property_number"):
            if name in headers:
                places[headers.index(name)] = base.renamed_key(key)
        places.update({shown[key]: key for key in KEPT if key in shown})
        for at, heading in enumerate(headers):
            key = places.get(at)
            if key is None:
                name = base._heading(heading) or heading
                seen[name] = seen.get(name, 0) + 1  # a name used twice in a file stays two columns
                key = f"other:{name}:{seen[name]}"
            keys.append(key)
            names.setdefault(key, heading)
        sheets.add_columns(order, keys)
        for row in shown["rows"]:
            own = values.get(row["asset"])
            if own is None:
                continue
            for key, cell in zip(keys, row["cells"]):
                if not cell or key in own:
                    continue
                if key == "acquisition_year":  # the full date, when it is of the asset's year
                    day, _ = base.parse_date(cell)
                    if day is None or day.year != years[row["asset"]]:
                        continue
                elif key in FIELD_BY_KEY:
                    continue
                own[key] = cell
    rows = []
    for asset in assets:
        row = values[asset.asset_id]
        for f in FIELDS:
            value = getattr(asset, f.key)
            if f.key == "acquisition_cost":
                value = None if value is None else float(value)
            elif f.key == "acquisition_year":
                value = row.get(f.key) or str(value or "") or asset.acquisition_date_text
            row[f.key] = value
        rows.append(row)
    # A field that no file has a column for, but some asset has: in its usual place.
    fields, had = [f.key for f in FIELDS], bool(order)
    for f in FIELDS:
        if f.key not in names and (not had or f.key == "property_number" or any(row[f.key] not in (None, "") for row in rows)):
            before = next((key for key in reversed(fields[:fields.index(f.key)]) if key in order), None)
            order.insert(order.index(before) + 1 if before else 0, f.key)
            names[f.key] = f.label
    return [(key, names[key]) for key in order], rows


def add_facts(shown):
    """What the filters of a list ask that its file has no column for: each row's kind of item (a PC: Windows PC or Mac PC) and its asset's serviceable life today
    (row["type"], row["life"]), read by static/js/table_filter.js."""
    from services.lab_custodian import laboratories as labs, pc_distribution
    ids, on = {r["asset"] for r in shown["rows"] if r["asset"]}, base.today()
    assets = {a.asset_id: a for a in ItAsset.query.filter(ItAsset.asset_id.in_(ids))} if ids else {}
    for row in shown["rows"]:
        asset = assets.get(row["asset"])
        row["type"] = labs.item_type(asset.description, names_in(shown["headers"], row["cells"])) if asset else ""
        row["life"] = base.life_text(base.serviceable_life(asset, on)) if asset else ""
    pcs = [row for row in shown["rows"] if row["type"] == "PC"]
    macs = pc_distribution._macs([assets[row["asset"]] for row in pcs])
    for row in pcs:
        row["type"] = labs.MAC_PC if row["asset"] in macs else labs.WINDOWS_PC
    return shown


_NAMING = re.compile(r"item|article|equipment|type|categor|class|kind|brand|make|model|manufactur", re.I)


def names_in(headers, cells):
    """What a row says in the columns that name an item beside its description: Item, Article, Type, Category, Brand, Model."""
    return " ".join(str(cell) for header, cell in zip(headers, cells) if cell and _NAMING.search(str(header)))


def names_of(assets):
    """{asset id: names_in() of its rows} of the imports it is in (its first and its latest)."""
    wanted, found = {a.asset_id for a in assets}, {}
    came = {n for a in assets for n in (a.first_import_id, a.last_import_id) if n}
    for record in ItAssetImport.query.filter(ItAssetImport.import_id.in_(came)) if came else ():
        shown = display(record)
        if shown and any(_NAMING.search(str(header)) for header in shown["headers"]):
            for row in shown["rows"]:
                if row["asset"] in wanted:
                    found[row["asset"]] = f"{found.get(row['asset'], '')} {names_in(shown['headers'], row['cells'])}".strip()
    return found


_types = {}  # {(asset id, its description, its imports): its kind}: what an import says never changes


def types_of(rows):
    """{asset id: laboratories.item_type} of these assets (asset_id, description, first_import_id, last_import_id)."""
    from services.lab_custodian import laboratories as labs
    keys = {row.asset_id: (row.asset_id, row.description, row.first_import_id, row.last_import_id) for row in rows}
    new = [row for row in rows if keys[row.asset_id] not in _types]
    kinds = {row.asset_id: labs.item_type(row.description) for row in new}
    # The description does not say it surely: the file may, in its Item, Type, Brand or Model column.
    unsure = [row for row in new if kinds[row.asset_id] in ("Other", "Scanner", "Access Point")
              or kinds[row.asset_id] == "Printer" and not labs.printers.is_model(row.description)]
    said = names_of(unsure) if unsure else {}
    kinds.update({row.asset_id: labs.item_type(row.description, said[row.asset_id]) for row in unsure if row.asset_id in said})
    if len(_types) > 50000:
        _types.clear()
        return types_of(rows)
    _types.update({keys[asset]: kind for asset, kind in kinds.items()})
    return {asset: _types[key] for asset, key in keys.items()}


# ------------------------------------------------------------------ one asset across the imports
_old_files = {}  # {import id: the Property Numbers in its kept file}: such a file never changes


def _in_old_file(record):
    if record.import_id not in _old_files:
        numbers = set()
        try:
            path = base.import_folder() / Path(record.stored_name).name
            table = base.read_file(record.file_name, path.read_bytes())
            columns = json.loads(record.column_map or "{}")
            position = table["headers"].index(columns["property_number"]) + 1
            numbers = {number_key(base._restore(r[position])) for r in table["rows"] if position < len(r)}
        except Exception:  # noqa: BLE001 - a missing or damaged file: only the asset's own links are known
            current_app.logger.info("The kept file of import %s could not be read.", record.import_id)
        _old_files[record.import_id] = numbers
    return _old_files[record.import_id]


def appearances(asset):
    """Every import that lists the asset, oldest first: [{"import": record, "row": its row, or None for an import made
    before each kept its own display}]."""
    R = ItAssetImport
    columns = (R.import_id, R.file_name, R.stored_name, R.column_map, R.imported_at, R.imported_by_name)
    found = []
    for record in db.session.query(*columns).filter(func.coalesce(R.report, "").notlike(_LIKE_FORMAT)):
        if record.import_id in (asset.first_import_id, asset.last_import_id) or \
                number_key(asset.property_number) in _in_old_file(record):
            found.append({"import": record, "row": None})
    rows = {}
    for import_id, row in db.session.execute(text(
            "SELECT i.import_id, r.value FROM it_asset_imports i "
            "CROSS JOIN LATERAL jsonb_array_elements(i.report::jsonb->'rows') r "
            "WHERE i.report LIKE :like AND r.value->>'asset' = :asset"),
            {"like": _LIKE_FORMAT, "asset": str(asset.asset_id)}):
        rows.setdefault(import_id, []).append(row)
    if rows:
        for record in db.session.query(*columns).filter(R.import_id.in_(rows)):
            found += [{"import": record, "row": row} for row in rows[record.import_id]]
    return sorted(found, key=lambda e: (e["import"].imported_at, e["import"].import_id))


def other_columns(mapping, headers, kept, rows):
    """[(heading, value)] of a file's columns that are no field of the inventory (Brand, Supplier, a Serial Number of its
    own, ...), in its order, for the rows of one asset. Not its numbering of the rows, nor the warranty (with the serviceable
    life). `kept`: the positions of the Remarks and Condition columns, or None for one it does not have."""
    known = {name for key, name in mapping.items() if key != "serial_number"}
    found = []
    for n, heading in enumerate(headers):
        if n in kept or heading in known or _is_warranty(heading) or base._plain(heading) in ("", "no"):
            continue
        value = next((str(cells[n]).strip() for cells in rows if n < len(cells) and str(cells[n] or "").strip()), "")
        found.append((heading, value))
    return found


def as_listed(asset):
    """How the newest import listing the asset shows it: (the field keys it has a column for, the editable ones among
    them that are blank there), or (None, empty) when no import with its own display lists it. Remarks and Condition are
    always there (a page of one asset always has them, whatever its file has), and never count as blank: the asset's saved ones are shown. A detail edited on the asset's page since that import is not blank any more (see with_edits); a blank
    one keeps its saved value."""
    return listing(asset)[:2]


def listing(asset):
    """as_listed(), and the other columns of that import with the asset's values (other_columns)."""
    from database.models import AdminActivityLog as Log
    found = db.session.execute(text(
        "SELECT i.imported_at, i.column_map, i.report::jsonb->'headers', i.report::jsonb->'remarks', "
        "i.report::jsonb->'condition', l.cells "
        "FROM it_asset_imports i CROSS JOIN LATERAL (SELECT jsonb_agg(r.value->'cells') AS cells "
        "FROM jsonb_array_elements(i.report::jsonb->'rows') r WHERE r.value->>'asset' = :asset) l "
        "WHERE i.report LIKE :like AND l.cells IS NOT NULL ORDER BY i.imported_at DESC, i.import_id DESC LIMIT 1"),
        {"like": _LIKE_FORMAT, "asset": str(asset.asset_id)}).first()
    if found is None:
        return None, set(), []
    imported_at, mapping, headers, remarks, condition, rows = found
    mapping = json.loads(mapping or "{}")
    places = {key: headers.index(name) for key, name in mapping.items() if name in headers}
    blank = {f.key for f in base.EDITABLE if f.key in places and f.key not in KEPT
             and not any(cells[places[f.key]] for cells in rows)}
    if blank:
        edited = {action for (action,) in db.session.query(Log.action).filter(
            Log.action.in_([base.EDIT_ACTIONS[key] for key in blank]), Log.created_at > imported_at,
            Log.remarks.startswith(f"Property {asset.property_number} (", autoescape=True))}
        blank = {key for key in blank if base.EDIT_ACTIONS[key] not in edited}
    return {*places, *KEPT}, blank, other_columns(mapping, headers, (remarks, condition), rows)


def acquired_on(asset):
    """The asset's acquisition date as the newest import that has it wrote it ("05/01/2025"), when it is a full date of
    the saved acquisition year; else None (only the year is known)."""
    for mapping, headers, cells in db.session.execute(text(
            "SELECT i.column_map, i.report::jsonb->'headers', r.value->'cells' FROM it_asset_imports i "
            "CROSS JOIN LATERAL jsonb_array_elements(i.report::jsonb->'rows') r "
            "WHERE i.report LIKE :like AND i.column_map LIKE :dated AND r.value->>'asset' = :asset "
            "ORDER BY i.imported_at DESC, i.import_id DESC"),
            {"like": _LIKE_FORMAT, "dated": '%"acquisition_year"%', "asset": str(asset.asset_id)}):
        name = json.loads(mapping)["acquisition_year"]
        shown = cells[headers.index(name)] if name in headers else ""
        found, _ = base.parse_date(shown)
        if found and found.year == asset.acquisition_year:
            return shown
    return None


def warranty(asset, listed, on=None):
    """The asset's warranty from the first import that gave one, so a later file does not restart it:
    {text, status: active/expired/unknown, detail}, or None."""
    first = next((e["row"]["warranty"] for e in listed if e["row"] and e["row"].get("warranty")), None)
    if not first:
        return None
    on = on or base.today()
    until, _ = base.parse_date(first)
    if until:
        ended, words = until < on, f"{until:%B} {until.day}, {until.year}"
    else:
        years = re.search(r"(\d+)\s*-?\s*(?:years?|yrs?)\b", first, re.I)
        year = re.fullmatch(r"(?:19|20)\d\d", first)
        ends = int(first) if year else asset.acquisition_year + int(years[1]) if years and asset.acquisition_year else None
        if ends is None:
            return {"text": first, "status": "unknown", "detail": ""}
        ended, words = ends < on.year, str(ends)
    return {"text": first, "status": "expired" if ended else "active", "detail": f"{'Ended' if ended else 'Until'} {words}"}
