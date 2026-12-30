"""Import from Proposal: the PROCUREMENT items of a proposal's DETAILED BUDGETARY REQUIREMENTS table.

Every reader turns a document into the same stream of rows (lists of cells, in reading order); one parser then finds
the table and its PROCUREMENT section, so every format follows exactly the same rules:

  * Word (DOCX) is read from its XML; DOC, ODT and RTF are first converted to DOCX by LibreOffice.
  * PDF tables are read with pdfplumber. A page without a text layer (a scan) is rendered and read like a photo.
  * Photos and scans: OpenCV finds the ruled table, then Tesseract reads each cell on its own, so rows and columns
    stay together. A table that cannot be found is reported, never guessed.
  * XLSX and CSV are read cell by cell.

Merged cells: a cell covered by a merged cell above it (Category or AIP Ref. No. written once for several items) takes
that cell's value (UP); a cell covered from the left (a heading written across the table) has none of its own (LEFT).

Nothing is saved here. extract_procurement() returns, for each proposal, the rows to put in the Items List and why any
of them needs checking; amounts are checked with Decimal (Qty x Unit Cost = Total) and never changed.
"""

import csv
import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from itertools import product
from pathlib import Path
from xml.etree import ElementTree

from services.shared import pdf_password

UP, LEFT = object(), object()  # cells covered by a merged cell: from above / from the left

DOCUMENT_EXTENSIONS = ("docx", "doc", "odt", "rtf", "pdf", "xlsx", "csv")
IMAGE_EXTENSIONS = ("jpg", "jpeg", "png", "tif", "tiff", "bmp", "webp")
EXTENSIONS = DOCUMENT_EXTENSIONS + IMAGE_EXTENSIONS  # formats read and served (older saved files included)
UPLOAD_EXTENSIONS = ("pdf",)  # formats that can be uploaded
MAX_FILES = 10
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_PAGES = 30  # pages read from one document
CONVERT_SECONDS = 120
OCR_DPI = 300

# The record's limits (services/property_manager/delivery.py): rows past them are still shown, with a warning.
MAX_PARTICULARS, MAX_UNIT, MAX_AIP, MAX_CLASS = 200, 30, 50, 50

# OCR often reads the numeral I as a bar: "|. PROCUREMENT".
SECTION = re.compile(r"(?:[ivxlc|]+|\d+|[a-z])?\s*[.)]?\s*(non)?\s*-?\s*procurement(?:\s+items?)?\s*:?", re.I)
# The space after "B." is often lost on a scan ("B.CO"); without it a word must follow, so "I.T. Equipment" stays whole.
CATEGORY_HEADING = re.compile(r"([a-z]|\d{1,2}|[ivx]{1,4})\s*[.)](?:\s+|(?=[a-z]{2}))(\S.{0,58})", re.I)
ENUMERATOR = re.compile(r"^\s*(?:[a-z]|\d{1,2}|[ivx]{1,4})\s*[.)](?:\s+|(?=[a-z]{2}))", re.I)
# The expense classes. On a scan C and c look the same and one letter can be read as both ("C. CO" as "Cc.cO" or "C.CcoO"),
# so there they are compared in small letters with doubled ones as one ("moe").
SCANNED_CLASSES = {"moe": "MOOE", "ps": "PS", "co": "CO"}
SCANNED_NUMBER = re.compile(r"^[a-z\d|]{1,4}\s*[.)]\s*", re.I)
TOTAL_ROW = re.compile(r"(?:sub\s*-?\s*|grand\s+)?total\b", re.I)
TITLE = re.compile(r"detailed\s+budgetary\s+requirements?", re.I)

# Column names as written in the template, and close variants. Compared without spaces and punctuation.
HEADERS = {
    "category": ("category", "class", "expenseclass", "allotmentclass"),
    "particulars": ("particulars", "particular", "itemdescription", "description", "items", "item"),
    "qty": ("qty", "quantity", "qnty"),
    "unit": ("unit", "uom", "unitofmeasure", "unitofmeasurement"),
    "unit_cost": ("unitcost", "unitprice", "costperunit", "priceperunit", "unitcostphp"),
    "total": ("total", "totalcost", "totalamount", "amount", "totalphp"),
    "aip": ("aiprefno", "aipreferenceno", "aipreferencenumber", "aipref", "aipno", "aipcode"),
}
NUMERIC = ("qty", "unit_cost", "total")


class ProposalError(Exception):
    """The proposal cannot be read; the message is shown to the user as is."""


class MissingDependency(ProposalError):
    pass


# ------------------------------------------------------------------ entry point
def extract_procurement(files, options=None):
    """files: [(file name, bytes)] in upload order. options: photos_one_proposal (bool), skip_hashes (set of SHA-256
    of proposals already imported in this form), password (of a password-protected PDF, sent with that file alone).
    Returns one result per proposal, in upload order:
    {file_name, file_hash, status (ok | skipped | error | locked), message, method, rows: [...]}; a locked result
    (the PDF needs its password) also has wrong_password. One failure never stops the others."""
    options = options or {}
    skip = set(options.get("skip_hashes") or ())
    documents = _group(files, bool(options.get("photos_one_proposal")))
    results = []
    for name, parts in documents:
        digest = _hash(parts)
        result = {"file_name": name, "file_hash": digest, "status": "error", "message": "", "method": "", "rows": []}
        if digest in skip:
            result.update(status="skipped", message="already imported, skipped")
        else:
            try:
                parts = [(n, pdf_password.unlock(d, options.get("password")) if extension_of(n) == "pdf" else d)
                         for n, d in parts]
                method, rows = _extract(parts)
                checks = sum(1 for row in rows if row["warning"])
                result.update(status="ok", method=method, rows=rows,
                              message=f"{_count(len(rows), 'item')} found" + (f", {checks} to check" if checks else ""))
            except pdf_password.PasswordRequired as locked:
                result.update(status="locked", message=str(locked), wrong_password=locked.wrong)
            except ProposalError as error:
                result["message"] = str(error)
            except Exception:  # noqa: BLE001 - one damaged file must not stop the others
                result["message"] = "the file could not be read. It may be damaged or not a proposal."
        results.append(result)
        skip.add(digest)  # the same proposal twice in one upload is read once
    return results


_ZIP_PARTS = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "odt": "content.xml"}


def check_file(name, data):
    """Why the upload cannot be a proposal (the problem, shown as is), or None. Checks the content, not only the name."""
    extension = extension_of(name)
    if extension not in UPLOAD_EXTENSIONS:
        return f"{extension.upper() or 'files without an extension'} files are not supported. Upload a PDF file."
    if not data:
        return "the file is empty."
    if len(data) > MAX_FILE_BYTES:
        return f"the file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB."
    head = data[:16]
    if extension in _ZIP_PARTS:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                ok = _ZIP_PARTS[extension] in archive.namelist()
        except zipfile.BadZipFile:
            ok = False
    elif extension == "csv":
        ok = b"\x00" not in data[:65536]
    else:
        ok = {
            "pdf": b"%PDF-" in data[:1024], "doc": head.startswith(b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"),
            "rtf": head.startswith(b"{\\rtf"), "png": head.startswith(b"\x89PNG\r\n\x1a\n"),
            "jpg": head.startswith(b"\xFF\xD8\xFF"), "jpeg": head.startswith(b"\xFF\xD8\xFF"),
            "tif": head[:4] in (b"II*\x00", b"MM\x00*"), "tiff": head[:4] in (b"II*\x00", b"MM\x00*"),
            "bmp": head.startswith(b"BM"), "webp": head[:4] == b"RIFF" and head[8:12] == b"WEBP",
        }[extension]
    return None if ok else f"the file is damaged or is not really a {extension.upper()} file."


def extension_of(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _count(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def _group(files, photos_one_proposal):
    """[(shown name, [(name, bytes)])]: photos together when they are pages of one proposal."""
    photos = [f for f in files if extension_of(f[0]) in IMAGE_EXTENSIONS]
    if not photos_one_proposal or len(photos) < 2:
        return [(name, [(name, data)]) for name, data in files]
    groups, placed = [], False
    for name, data in files:
        if extension_of(name) not in IMAGE_EXTENSIONS:
            groups.append((name, [(name, data)]))
        elif not placed:  # where the first photo was, in upload order
            groups.append((f"{photos[0][0]} (+{_count(len(photos) - 1, 'page')})", photos))
            placed = True
    return groups


def _hash(parts):
    """SHA-256 of the file; of several photos, of their hashes in page order (the same photos in another order are
    another proposal)."""
    if len(parts) == 1:
        return hashlib.sha256(parts[0][1]).hexdigest()
    combined = hashlib.sha256()
    for _, data in parts:
        combined.update(hashlib.sha256(data).digest())
    return combined.hexdigest()


def _extract(parts):
    method, rows = read_rows(parts)
    return method, _parse(rows)


def read_rows(parts):
    """(method, stream): every row of the file, before any table is looked for."""
    extension = extension_of(parts[0][0])
    if extension in IMAGE_EXTENSIONS:
        pages = [page for name, data in parts for page in _image_pages(name, data)]
        return "photo (OCR)", ocr_pages(pages)
    name, data = parts[0]
    if extension == "docx":
        return "Word table", docx_rows(data)
    if extension in ("doc", "odt", "rtf"):
        return f"{extension.upper()} via LibreOffice", docx_rows(convert_to_docx(name, data))
    if extension == "pdf":
        return pdf_rows(data)
    if extension == "xlsx":
        return "Excel sheet", xlsx_rows(data)
    if extension == "csv":
        return "CSV", csv_rows(data)
    raise ProposalError(f"{extension.upper() or 'this'} files are not supported.")


# ------------------------------------------------------------------ the table: one parser for every format
def _plain(text):
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _text(cell):
    return "" if cell is UP or cell is LEFT or cell is None else " ".join(str(cell).split())


def _header_key(cell):
    """Which column a header cell names, or None. Tolerates OCR mistakes (Partlculars, Unlt Cost)."""
    plain = _plain(cell)
    if not plain or len(plain) > 30:
        return None
    best, score = None, 0.0
    for key, names in HEADERS.items():
        for name in names:
            if plain == name:
                ratio = 1.0
            elif len(name) > 3 and plain.startswith(name):
                ratio = 0.95  # 'Particulars / Description', 'Amount (PhP)'
            else:
                ratio = SequenceMatcher(None, plain, name).ratio() if len(name) > 3 else 0
            if ratio > score:
                best, score = key, ratio
    return best if score >= 0.8 else None


def _header(row):
    """{key: column} when the row is the table's header row, else None."""
    columns = {}
    for index, cell in enumerate(row):
        key = _header_key(_text(cell))
        if key and key not in columns:
            columns[key] = index
    needed = {"particulars", "qty", "unit_cost"} <= columns.keys() or {"particulars", "qty", "total"} <= columns.keys()
    return columns if needed and len(columns) >= 4 else None


def _section(row):
    """'PROCUREMENT', 'NON-PROCUREMENT' or None: the row is (only) a section heading."""
    words = []
    for cell in row:
        text = _text(cell)
        if text and text not in words:
            words.append(text)
    if not words or len(" ".join(words)) > 60:
        return None
    match = SECTION.fullmatch(" ".join(words))
    if not match:
        return None
    return "NON-PROCUREMENT" if match.group(1) else "PROCUREMENT"


def _class_name(text, scanned=False):
    """'A. MOOE' -> 'MOOE'."""
    if scanned:
        plain = SCANNED_NUMBER.sub("", text).strip(" :-").lower()
        known = SCANNED_CLASSES.get(re.sub(r"([a-z])\1+", r"\1", plain))
        if known:
            return known
    return ENUMERATOR.sub("", text).strip(" :-")


def _parse(stream):
    """stream: [(row, meta)]: rows of cells in reading order; meta may carry 'confidence' {column: 0-100} (OCR).
    Returns the PROCUREMENT items. Raises ProposalError when the table or the section is not there."""
    columns, section, category, saw_title = None, None, "", False
    seen_sections, items, last = set(), [], None
    for row, meta in stream:
        if not row:
            continue
        if any(TITLE.search(_text(cell)) for cell in row):
            saw_title = True
        header = _header(row)
        if header:  # the first header, or one repeated on a new page
            columns, last = header, None
            continue
        heading = _section(row)
        if heading:
            section, seen_sections, last = heading, seen_sections | {heading}, None
            if heading == "PROCUREMENT":
                category = ""
            continue
        if columns is None or section != "PROCUREMENT" or meta.get("kind") == "paragraph":
            continue  # before the table, outside the PROCUREMENT section, or text between tables
        row = list(row) + [""] * (max(columns.values()) + 1 - len(row))

        def cell(key, row=row):
            return _text(row[columns[key]]) if key in columns else ""

        particulars = cell("particulars")
        numbers = {key: cell(key) for key in NUMERIC}
        unit, aip = cell("unit"), cell("aip")
        own_class, scanned = cell("category"), "confidence" in meta
        if own_class and not (particulars or any(numbers.values()) or unit):
            category, last = _class_name(own_class, scanned), None  # a category row
            continue
        if own_class:
            category = _class_name(own_class, scanned)
        if not particulars:
            continue  # a total row, or an empty one
        if TOTAL_ROW.match(particulars) and not unit and not numbers["qty"]:
            continue
        if not (any(numbers.values()) or unit):
            if CATEGORY_HEADING.fullmatch(particulars):  # 'A. MOOE' on its own row
                category, last = _class_name(particulars, scanned), None
            elif last is not None:  # the next line of a wrapped description, on its own row
                last["particulars"] = f"{last['particulars']} {particulars}".strip()
            continue
        notes = []
        previous = items[-1] if items else None
        if "aip" in columns and row[columns["aip"]] is UP and previous:
            aip = previous["aip_ref"]  # one AIP Ref. No. merged over several items
        elif "aip" in columns and not aip and meta.get("no_merges") and previous and previous["category"] == category \
                and previous["aip_ref"]:
            aip = previous["aip_ref"]  # a CSV cannot keep merged cells: they come out blank
            notes.append("AIP Ref. No. was blank in the file; the one above was used")
        last = {"category": category, "particulars": particulars, "unit": unit, "aip_ref": aip, "notes": notes,
                **numbers, "confidence": meta.get("confidence", {}), "columns": columns}
        items.append(last)

    if columns is None:
        where = "DETAILED BUDGETARY REQUIREMENTS table" if saw_title else "budget table (Particulars, Qty, Unit Cost…)"
        raise ProposalError(f"the {where} was not found.")
    if "PROCUREMENT" not in seen_sections:
        raise ProposalError("PROCUREMENT section not found.")
    if not items:
        raise ProposalError("no items were found in the PROCUREMENT section.")
    return [_checked(item) for item in items]


# ------------------------------------------------------------------ amounts: read, check, never changed
def _amount(text):
    """Decimal from '1,250.00', '₱ 1 250', 'P1,250.00', '1,250.00 php'; None when it is not an amount."""
    cleaned = re.sub(r"(?i)^(php|p|₱)\s*|\s*(php)$", "", (text or "").strip()).replace("₱", "")
    cleaned = re.sub(r"(?<=\d)[ ,](?=\d{3}\b)", "", cleaned).replace(",", "")
    if not re.fullmatch(r"-?\d+(\.\d+)?", cleaned):
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _show(amount):
    return f"₱{amount:,.2f}"


def _checked(item):
    """The row for the Items List: values as read (cleaned of separators), with every problem in `warning`."""
    warnings = list(item.get("notes", ()))
    qty, unit_cost, total = (_amount(item[key]) for key in NUMERIC)
    for key, value, label in (("qty", qty, "Qty"), ("unit_cost", unit_cost, "Unit Cost"), ("total", total, "Total")):
        if item[key] and value is None:
            warnings.append(f"{label} “{item[key]}” is not a number")
    if qty is not None and qty != qty.to_integral_value():
        warnings.append(f"Qty {qty} is not a whole number; a delivery record needs whole numbers")
    if qty is not None and qty <= 0:
        warnings.append("Qty must be at least 1")
    if unit_cost is not None and unit_cost < 0:
        warnings.append("Unit Cost cannot be negative")
    if qty is not None and unit_cost is not None and total is not None:
        expected = (qty * unit_cost).quantize(Decimal("0.01"))
        if abs(expected - total) > Decimal("0.005"):
            warnings.append(f"Total in the proposal is {_show(total)}, but Qty × Unit Cost = {_show(expected)}")
    elif unit_cost is None and not item["unit_cost"]:
        warnings.append("Unit Cost is missing")
    if not item["unit"]:
        warnings.append("Unit is missing")
    for key, limit, label in (("particulars", MAX_PARTICULARS, "Particulars"), ("unit", MAX_UNIT, "Unit"),
                              ("aip_ref", MAX_AIP, "AIP Ref. No."), ("category", MAX_CLASS, "Category")):
        if len(item[key]) > limit:
            warnings.append(f"{label} is longer than {limit} characters")
    unsure = [label for key, label in (("particulars", "Particulars"), ("qty", "Qty"), ("unit", "Unit"),
                                       ("unit_cost", "Unit Cost"), ("total", "Total"), ("aip", "AIP Ref. No."))
              if item["columns"].get(key) is not None and item["confidence"].get(item["columns"][key], 100) < 60]
    if unsure:
        warnings.append("read from a scan, check " + ", ".join(unsure))
    return {
        "category": item["category"],
        "particulars": item["particulars"],
        "qty": _plain_number(qty, item["qty"], whole=True),
        "unit": item["unit"],
        "unit_cost": _plain_number(unit_cost, item["unit_cost"]),
        "total": _plain_number(total, item["total"]),
        "aip_ref": item["aip_ref"],
        "warning": "; ".join(warnings),
    }


def _plain_number(value, text, whole=False):
    """As the form's number fields take it: 1250.00 (2 places) or 10; the text as read when it is not a number."""
    if value is None:
        return text
    if whole and value == value.to_integral_value():
        return str(int(value))
    return f"{value:.2f}" if not whole else str(value.normalize())


# ------------------------------------------------------------------ Word
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _w_text(element):
    paragraphs = []
    for p in element.iter(W + "p"):
        parts = []
        for node in p.iter():
            if node.tag == W + "t" and node.text:
                parts.append(node.text)
            elif node.tag in (W + "tab", W + "br", W + "cr"):
                parts.append(" ")
        paragraphs.append("".join(parts))
    return " ".join(" ".join(paragraphs).split())


def docx_rows(data):
    """Paragraphs and table rows of a Word document, in order. Merged cells are expanded (UP / LEFT)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            body = ElementTree.fromstring(archive.read("word/document.xml")).find(W + "body")
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError):
        raise ProposalError("the Word file is damaged or is not a Word document.") from None
    stream = []
    for block in body:
        if block.tag == W + "p":
            text = _w_text(block)
            if text:
                stream.append(([text], {"kind": "paragraph"}))
        elif block.tag == W + "tbl":
            stream += [(row, {"kind": "table"}) for row in _w_table(block)]
    return stream


def _w_table(table):
    rows = []
    for tr in table.findall(W + "tr"):
        row, column = [], 0
        before = tr.find(W + "trPr/" + W + "gridBefore")
        if before is not None:
            skip = int(before.get(W + "val", "0"))
            row += [""] * skip
            column += skip
        for tc in tr.findall(W + "tc"):
            properties = tc.find(W + "tcPr")
            span, merge = 1, None
            if properties is not None:
                grid = properties.find(W + "gridSpan")
                span = int(grid.get(W + "val", "1")) if grid is not None else 1
                vmerge = properties.find(W + "vMerge")
                if vmerge is not None:
                    merge = vmerge.get(W + "val", "continue")
            if merge == "continue":
                row.append(UP)
            else:
                row.append(_w_text(tc))
            row += [LEFT] * (span - 1)
            column += span
        rows.append(row)
    return rows


def convert_to_docx(name, data):
    """DOC, ODT or RTF -> DOCX bytes, with LibreOffice."""
    office = find_libreoffice()
    if not office:
        raise MissingDependency(f"{extension_of(name).upper()} files need LibreOffice, which is not installed.")
    with tempfile.TemporaryDirectory(prefix="ccsfp-proposal-") as folder:
        source = Path(folder) / f"proposal.{extension_of(name)}"
        source.write_bytes(data)
        profile = Path(folder, "profile").as_uri()  # its own profile: works while LibreOffice is open elsewhere
        try:
            subprocess.run([office, f"-env:UserInstallation={profile}", "--headless", "--convert-to", "docx",
                            "--outdir", folder, str(source)], capture_output=True, timeout=CONVERT_SECONDS, check=False)
        except subprocess.TimeoutExpired:
            raise ProposalError("LibreOffice took too long to open the file.") from None
        target = Path(folder) / "proposal.docx"
        if not target.is_file():
            raise ProposalError("LibreOffice could not open the file. It may be damaged.")
        return target.read_bytes()


def find_libreoffice():
    candidates = [os.environ.get("LIBREOFFICE_PATH"), shutil.which("soffice"), shutil.which("libreoffice"),
                  r"C:\Program Files\LibreOffice\program\soffice.exe",
                  r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"]
    portable = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "LibreOffice" / "program" / "soffice.exe"
    candidates.append(str(portable))
    return next((c for c in candidates if c and Path(c).is_file()), None)


# ------------------------------------------------------------------ PDF
def pdf_rows(data):
    """(method, stream). Pages with a text layer: their ruled tables and the text around them. Pages without one
    (scans): rendered and read like photos."""
    try:
        import pdfplumber
    except ImportError:
        raise MissingDependency("PDF files need the pdfplumber package, which is not installed.") from None
    try:
        document = pdfplumber.open(io.BytesIO(data))
    except Exception:  # noqa: BLE001 - pdfminer raises many kinds
        raise ProposalError("the PDF is damaged or protected.") from None
    stream, scanned, digital = [], [], 0
    with document:
        if len(document.pages) > MAX_PAGES:
            raise ProposalError(f"the PDF has more than {MAX_PAGES} pages.")
        for number, page in enumerate(document.pages):
            if len(page.chars) < 20:
                scanned.append(number)
                continue
            digital += 1
            stream += _pdf_page(page)
    if scanned:
        images = _render_pdf(data, scanned)
        if digital:  # mixed: keep page order
            raise ProposalError("the PDF mixes scanned and typed pages. Upload them as separate files.")
        return "scanned PDF (OCR)", ocr_pages(images)
    return "PDF table", stream


def _pdf_page(page):
    """Rows of the page's tables and its lines of text, top to bottom."""
    settings = {"vertical_strategy": "lines", "horizontal_strategy": "lines", "snap_tolerance": 4, "join_tolerance": 4}
    tables = page.find_tables(settings)
    placed = []
    for table in tables:
        boxes = [tuple(c) for c in table.cells]
        for top, row in _grid_from_boxes(boxes, lambda box: _pdf_cell_text(page, box)):
            placed.append((top, row, {"kind": "table"}))
    outside = page
    for table in tables:
        outside = outside.outside_bbox(table.bbox)
    for line in outside.extract_text_lines(return_chars=False):
        placed.append((line["top"], [line["text"]], {"kind": "paragraph"}))
    placed.sort(key=lambda entry: entry[0])
    return [(row, meta) for _, row, meta in placed]


def _pdf_cell_text(page, box):
    x0, top, x1, bottom = page.bbox
    inside = (max(box[0], x0), max(box[1], top), min(box[2], x1), min(box[3], bottom))  # a table wider than the page
    if inside[2] <= inside[0] or inside[3] <= inside[1]:
        return ""
    return page.within_bbox(inside).extract_text() or ""


def _render_pdf(data, numbers):
    import pypdfium2
    document = pypdfium2.PdfDocument(data)
    try:
        return [document[n].render(scale=OCR_DPI / 72).to_pil() for n in numbers]
    finally:
        document.close()


def _grid_from_boxes(boxes, read, tolerance=6):
    """Cells given as boxes (x0, top, x1, bottom) -> [(top, row)], merged cells marked UP / LEFT."""
    if not boxes:
        return []
    xs = _cluster([b[0] for b in boxes] + [b[2] for b in boxes], tolerance)
    ys = _cluster([b[1] for b in boxes] + [b[3] for b in boxes], tolerance)

    def at(values, value):
        return min(range(len(values)), key=lambda i: abs(values[i] - value))

    grid = [[None] * (len(xs) - 1) for _ in range(len(ys) - 1)]
    for box in sorted(boxes, key=lambda b: (b[1], b[0])):
        c0, c1, r0, r1 = at(xs, box[0]), at(xs, box[2]), at(ys, box[1]), at(ys, box[3])
        if c1 <= c0 or r1 <= r0:
            continue
        value = read(box)
        for r in range(r0, r1):
            for c in range(c0, c1):
                if grid[r][c] is None:
                    grid[r][c] = value if (r, c) == (r0, c0) else UP if c == c0 else LEFT
    return [(ys[r], ["" if v is None else v for v in row]) for r, row in enumerate(grid)]


def _cluster(values, tolerance):
    result = []
    for value in sorted(values):
        if result and value - result[-1][-1] <= tolerance:
            result[-1].append(value)
        else:
            result.append([value])
    return [sum(group) / len(group) for group in result]


# ------------------------------------------------------------------ spreadsheets
def xlsx_rows(data):
    try:
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(data), data_only=True, read_only=False)
    except Exception:  # noqa: BLE001
        raise ProposalError("the Excel file is damaged or is not an XLSX file.") from None
    stream = []
    for sheet in book.worksheets:
        covered = {}
        for merged in sheet.merged_cells.ranges:
            for r in range(merged.min_row, merged.max_row + 1):
                for c in range(merged.min_col, merged.max_col + 1):
                    if (r, c) != (merged.min_row, merged.min_col):
                        covered[(r, c)] = LEFT if r == merged.min_row else UP
        for r, cells in enumerate(sheet.iter_rows(), start=1):
            row = [covered.get((r, c), _cell_text(cell.value)) for c, cell in enumerate(cells, start=1)]
            while row and row[-1] == "":
                row.pop()
            stream.append((row, {"kind": "table"}))
    return stream


def _cell_text(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{Decimal(str(value)):f}"
    return str(value)


def csv_rows(data):
    for encoding in ("utf-16",) if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ProposalError("the CSV file could not be read.")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [(row, {"kind": "table", "no_merges": True}) for row in csv.reader(io.StringIO(text), dialect)]


# ------------------------------------------------------------------ photos and scans
def _image_pages(name, data):
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raise MissingDependency("photos need the Pillow package, which is not installed.") from None
    try:
        image = Image.open(io.BytesIO(data))
        pages = []
        for index in range(getattr(image, "n_frames", 1)):  # a TIFF can hold several pages
            image.seek(index)
            pages.append(ImageOps.exif_transpose(image.convert("RGB")))
            if len(pages) >= MAX_PAGES:
                break
        return pages
    except Exception:  # noqa: BLE001
        raise ProposalError(f"“{name}” is damaged or is not an image.") from None


def find_tesseract():
    candidates = [os.environ.get("TESSERACT_PATH"), shutil.which("tesseract"),
                  r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                  str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe")]
    return next((c for c in candidates if c and Path(c).is_file()), None)


def ocr_pages(images):
    """Rows of the ruled tables on scanned pages or photos, read cell by cell."""
    try:
        import cv2
        import numpy
        import pytesseract
    except ImportError:
        raise MissingDependency("scans and photos need the OpenCV and pytesseract packages, which are not installed.") from None
    command = find_tesseract()
    if not command:
        raise MissingDependency("scans and photos need Tesseract OCR, which is not installed.")
    pytesseract.pytesseract.tesseract_cmd = command
    stream, found, columns = [], 0, None
    for image in images:
        gray = _flatten(cv2, numpy, cv2.cvtColor(numpy.array(image), cv2.COLOR_RGB2GRAY))
        for boxes in _table_cells(cv2, numpy, gray):  # each ruled table of the page, top to bottom
            found += 1
            rows = _grid_from_boxes(boxes, lambda box: box, tolerance=max(6, gray.shape[1] // 250))
            table_rows, columns = _ocr_table(cv2, pytesseract, gray, rows, columns)
            stream += table_rows
    if not found:
        raise ProposalError("no ruled table was found. Take the photo straight on, with the whole table visible.")
    return stream


def _lines(cv2, gray):
    """Only the long straight lines of the page (table rules): text and photos are left out."""
    height, width = gray.shape
    binary = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    horizontal = cv2.morphologyEx(binary, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, width // 40), 1)))
    vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, height // 60))))
    return cv2.dilate(cv2.add(horizontal, vertical), cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))


def _tables(cv2, lines, smallest=8):
    """[(outline, [cell outlines])]: a table is a frame of lines closing in at least `smallest` cells. The edge of the
    paper on a desk closes in one space (the page), so it is not a table."""
    contours, hierarchy = cv2.findContours(lines, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    if hierarchy is None:
        return []
    links = hierarchy[0]  # next, previous, first child, parent
    found = []
    for index, contour in enumerate(contours):
        holes, child = [], links[index][2]
        while child != -1:
            holes.append(contours[child])
            child = links[child][0]
        if len(holes) >= smallest:
            found.append((contour, holes))
    return found


def _flatten(cv2, numpy, gray):
    """Straighten a page: a photo taken at an angle is put back square from its largest table's outline (the whole
    page is transformed, so other tables stay); a scan's tilt is removed."""
    height, width = gray.shape
    if width > 3000:  # very large photos: smaller is faster and reads as well
        scale = 3000 / width
        gray = cv2.resize(gray, (3000, int(height * scale)), interpolation=cv2.INTER_AREA)
        height, width = gray.shape
    lines = _lines(cv2, gray)
    tables = _tables(cv2, lines)
    if tables:
        outline = max((t[0] for t in tables), key=cv2.contourArea)
        corners = cv2.approxPolyDP(outline, 0.02 * cv2.arcLength(outline, True), True).reshape(-1, 2)
        x, y, w, h = cv2.boundingRect(outline)
        if len(corners) == 4:
            points = _order(numpy, corners.astype("float32"))
            square = numpy.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], dtype="float32")
            if numpy.abs(points - square).max() > 0.004 * width:  # not square: seen at an angle or tilted
                w = float(max(numpy.linalg.norm(points[1] - points[0]), numpy.linalg.norm(points[2] - points[3])))
                h = float(max(numpy.linalg.norm(points[3] - points[0]), numpy.linalg.norm(points[2] - points[1])))
                target = numpy.array([[0, 0], [w, 0], [w, h], [0, h]], dtype="float32")
                matrix = cv2.getPerspectiveTransform(points, target)
                page = numpy.array([[[0, 0]], [[width, 0]], [[width, height]], [[0, height]]], dtype="float32")
                moved = cv2.perspectiveTransform(page, matrix).reshape(-1, 2)
                left, top = moved.min(axis=0)
                right, bottom = moved.max(axis=0)
                if right - left < 3 * width and bottom - top < 3 * height:  # a sensible page, not a wild guess
                    shift = numpy.array([[1, 0, -left], [0, 1, -top], [0, 0, 1]], dtype="float64")
                    return cv2.warpPerspective(gray, shift @ matrix, (int(right - left), int(bottom - top)),
                                               borderMode=cv2.BORDER_CONSTANT, borderValue=255)
            return gray
    # No table outline found whole: remove the tilt of the long horizontal lines.
    found = cv2.HoughLinesP(lines, 1, numpy.pi / 720, threshold=200, minLineLength=width // 3, maxLineGap=20)
    if found is not None:
        angles = [numpy.degrees(numpy.arctan2(y2 - y1, x2 - x1)) for x1, y1, x2, y2 in found.reshape(-1, 4)]
        angles = [a for a in angles if abs(a) < 10]
        if angles and abs(float(numpy.median(angles))) > 0.2:
            matrix = cv2.getRotationMatrix2D((width / 2, height / 2), float(numpy.median(angles)), 1.0)
            return cv2.warpAffine(gray, matrix, (width, height), borderMode=cv2.BORDER_CONSTANT, borderValue=255)
    return gray


def _order(numpy, points):
    """Top-left, top-right, bottom-right, bottom-left."""
    total, difference = points.sum(axis=1), numpy.diff(points, axis=1).ravel()
    return numpy.array([points[numpy.argmin(total)], points[numpy.argmin(difference)],
                        points[numpy.argmax(total)], points[numpy.argmax(difference)]], dtype="float32")


def _table_cells(cv2, numpy, gray):
    """The cells of each ruled table on the page, as boxes (x0, top, x1, bottom); tables from top to bottom."""
    height, width = gray.shape
    result = []
    for outline, holes in _tables(cv2, _lines(cv2, gray)):
        boxes = []
        for hole in holes:
            x, y, w, h = cv2.boundingRect(hole)
            if w >= max(8, width // 150) and h >= 10:
                boxes.append((float(x), float(y), float(x + w), float(y + h)))
        if len(boxes) >= 8:
            result.append((cv2.boundingRect(outline)[1], boxes))
    return [boxes for _, boxes in sorted(result, key=lambda entry: entry[0])]


def _ocr_table(cv2, pytesseract, gray, rows, columns):
    """Read every cell on its own, so each value keeps its row and column. Rows are read in order until the header is
    known (columns: from an earlier page, for a table that continues); then the rest at once, the Qty, Unit Cost and
    Total cells with a numbers-only pass, and once more when they do not multiply out. Returns (stream, columns)."""
    from concurrent.futures import ThreadPoolExecutor

    def read(row, columns):
        numeric_columns = {columns[k] for k in NUMERIC if columns and k in columns}
        texts, confidence = [], {}
        for index, box in enumerate(row):
            if not isinstance(box, tuple):
                texts.append(box if box is UP or box is LEFT else "")
                continue
            text, score = _ocr_cell(cv2, pytesseract, gray, box, index in numeric_columns)
            texts.append(text)
            if text:
                confidence[index] = score
        if columns and _header_key(texts[columns["particulars"]] if columns["particulars"] < len(texts) else "") == "particulars":
            return read(row, None)  # the heading repeated on a new page: its Qty, Unit Cost and Total are words
        places = [columns.get(k) for k in NUMERIC] if columns else []
        if places and all(i is not None and i < len(row) and isinstance(row[i], tuple) for i in places) \
                and sum(bool(texts[i]) for i in places) >= 2 and not _multiplies([texts[i] for i in places]):
            again = [_ocr_cell(cv2, pytesseract, gray, row[i], True, again=True) for i in places]
            chosen, unsure = _agreed([(texts[i], confidence.get(i, 0)) for i in places], again)
            for i, (text, score), doubtful in zip(places, chosen, unsure):
                texts[i], confidence[i] = text, 0 if doubtful else score
        return texts, {"kind": "table", "confidence": confidence}

    stream, start = [], 0
    if columns is None:
        for start, (_, row) in enumerate(rows, start=1):
            texts, meta = read(row, None)
            stream.append((texts, meta))
            columns = _header(texts)
            if columns or start >= 6:
                break
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
        stream += list(pool.map(lambda entry: read(entry[1], columns), rows[start:]))
    return stream, columns


def _multiplies(texts):
    """Whether the Qty, Unit Cost and Total, as read, are numbers and Qty x Unit Cost = Total."""
    qty, unit_cost, total = (_amount(text) for text in texts)
    return None not in (qty, unit_cost, total) and abs(qty * unit_cost - total) <= Decimal("0.005")


def _agreed(first, again):
    """Qty, Unit Cost and Total read twice, each as (text, confidence): (the readings kept, which of them are doubtful).
    Only what was read is ever used: the readings that multiply out, when exactly one set of them does; else, cell by
    cell, a reading that is a number, the surer one. A cell read in two ways that nothing settles is doubtful. A total
    that is wrong in the document is read the same twice, so it stays and is flagged as before."""
    def value(reading):
        return _amount(reading[0])

    sets = {}
    for picked in product(*zip(first, again)):
        if _multiplies([text for text, _ in picked]):
            sets.setdefault(tuple(value(reading) for reading in picked), picked)
    if len(sets) == 1:
        return list(next(iter(sets.values()))), [False] * len(first)
    kept = [max(pair, key=lambda reading: (value(reading) is not None, reading[1])) for pair in zip(first, again)]
    return kept, [value(a) != value(b) for a, b in zip(first, again)]


def _prepared(cv2, crop):
    """(the cell without what is left of the table's rules at its sides, how much to enlarge or reduce it). Capitals and
    digits should be about 30 pixels high: Tesseract misreads letters that are too large (a 5 as a 9, or not at all) as
    well as small ones."""
    ink = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    count, _, boxes, _ = cv2.connectedComponentsWithStats(ink)
    letters, sides = [], []
    for x, y, w, h, _ in boxes[1:count].tolist():
        if x == 0 or x + w == crop.shape[1]:
            sides.append((x, y, w, h))
        elif h >= 8 and w <= 3 * h:
            letters.append(h)
    if not letters:
        return crop, 2.0
    height = sorted(letters)[len(letters) * 3 // 4]
    crop = crop.copy()
    for x, y, w, h in sides:
        if h > 1.5 * height and h > 3 * w:  # an upright line, taller than the letters
            crop[max(0, y - 2):y + h + 2, max(0, x - 2):x + w + 2] = 255
    return crop, min(5.0, max(0.5, 30 / height))


def _ocr_cell(cv2, pytesseract, gray, box, numeric, again=False):
    """(text, confidence) of one cell; again: a number read a second, different way."""
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    pad = 3
    crop = gray[max(0, y0 + pad):max(0, y1 - pad), max(0, x0 + pad):max(0, x1 - pad)]
    if crop.size == 0 or crop.min() > 170:  # blank cell
        return "", 100
    crop, scale = _prepared(cv2, crop)
    crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC if scale >= 1 else cv2.INTER_AREA)
    if numeric and not again:
        crop = cv2.addWeighted(crop, 1.6, cv2.GaussianBlur(crop, (0, 0), 3), -0.6, 0)
    elif again:  # words are read best as they are: black and white makes "CO" look like "cO"
        crop = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    crop = cv2.copyMakeBorder(crop, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
    config = "--psm 6" if again or not numeric else "--psm 7 -c tessedit_char_whitelist=0123456789.,₱P"
    data = pytesseract.image_to_data(crop, config=config, output_type=pytesseract.Output.DICT)
    words = [(w, float(c)) for w, c in zip(data["text"], data["conf"]) if str(w).strip() and float(c) >= 0]
    if not words:
        return "", 100
    lines = {}
    for i, word in enumerate(data["text"]):
        if str(word).strip() and float(data["conf"][i]) >= 0:
            lines.setdefault((data["block_num"][i], data["par_num"][i], data["line_num"][i]), []).append(word)
    text = " ".join(" ".join(words_) for words_ in lines.values())
    return " ".join(text.split()), min(c for _, c in words)
