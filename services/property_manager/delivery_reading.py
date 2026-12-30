"""Delivery and Acquisition: reading the uploaded documents (Notice of Delivery, Expected and Delivered Items Lists).

The documents come from different suppliers and offices, so nothing here depends on one template:

  * The files are read with the same readers as Import from Proposal (services/shared/proposal_import.py): pdfplumber for
    PDFs with text, and for scans and photos OpenCV (the ruled tables, cell by cell) and Tesseract (every line of
    text). A password-protected PDF is unlocked with its password (services/shared/pdf_password.py) and only read.
  * Notice details are found by what their labels mean, wherever they are: in a table (label | value), on a line
    ("Control No.: 2026-12-03092", even two on one line) or at the start of a line ("P.R. No. 2026-09-01480").
    Labels are compared without spaces and punctuation, and tolerate small OCR mistakes. A labelled value that is not a
    known detail is kept as it was written, flagged for review.
  * Item tables are found by their headings (Qty, Quantity, Unit, Description, Particulars, Articles...) in any order;
    a table without headings (a continuation page) has its columns worked out from their content: running numbers,
    whole-number quantities, units of measure and the longest text. Every other column is kept under its own heading.
    Text that wraps onto the next row is joined to its item. When no table is found, lines like "18 1000 pc(s)
    ENVELOPE, brown long" are read instead.

Nothing is saved or changed here; what is uncertain is flagged (review) for the officer, never treated as verified.
"""

import io
import re
from datetime import date, datetime
from difflib import SequenceMatcher

from services.shared import pdf_password, tables as written
from services.shared import proposal_import as reader

UPLOAD_EXTENSIONS = ("pdf", "xlsx", "jpg", "jpeg", "png")
IMAGE_EXTENSIONS = ("jpg", "jpeg", "png")
MAX_FILES = 10  # pages (files) of one document
MAX_FILE_BYTES = reader.MAX_FILE_BYTES
MAX_ITEMS = 300
MAX_DESCRIPTION, MAX_UNIT, MAX_NO, MAX_VALUE = 500, 30, 30, 300
MAX_COLUMNS = 24  # columns of an items table


class ReadError(Exception):
    """The document cannot be read; the message is shown as is."""


# ------------------------------------------------------------------ files
def extension_of(name):
    return reader.extension_of(name or "")


def check_file(name, data):
    """Why the upload cannot be read (shown as is), or None. Checks the content, not only the name."""
    extension = extension_of(name)
    if extension not in UPLOAD_EXTENSIONS:
        return f"“{name}”: {extension.upper() or 'files without an extension'} files are not supported. Upload a PDF, Excel (XLSX), JPG or PNG file."
    if not data:
        return f"“{name}” is empty."
    if len(data) > MAX_FILE_BYTES:
        return f"“{name}” is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB."
    ok = {"pdf": b"%PDF-" in data[:1024], "png": data.startswith(b"\x89PNG\r\n\x1a\n"),
          "jpg": data.startswith(b"\xFF\xD8\xFF"), "jpeg": data.startswith(b"\xFF\xD8\xFF"),
          "xlsx": data.startswith(b"PK\x03\x04")}[extension]
    return None if ok else f"“{name}” is damaged or is not really a {extension.upper()} file."


def is_protected(name, data):
    return extension_of(name) == "pdf" and pdf_password.is_protected(data)


# ------------------------------------------------------------------ reading
def read(files, password=None, passwords=None):
    """files: [(name, bytes)], the pages of one document in order. password: for any locked PDF; passwords: one per
    file ("" for none), given when each file was unlocked on its own. Returns
    {"method", "tables": [[[cell, ...], ...], ...], "lines": [text, ...], "ocr": bool}.
    Raises pdf_password.PasswordRequired for a locked PDF, ReadError when nothing can be read."""
    tables, lines, methods, ocr = [], [], [], False
    for index, (name, data) in enumerate(files):
        extension = extension_of(name)
        if extension == "pdf":
            own = passwords[index] if passwords and index < len(passwords) else None
            data = pdf_password.unlock(data, own or password)
            found = _read_pdf(data)
        elif extension == "xlsx":
            found = _read_xlsx(data)
        else:
            try:
                images = reader._image_pages(name, data)
            except reader.ProposalError as error:
                raise ReadError(str(error)) from None
            found = _read_images(images)
        tables += found["tables"]
        lines += found["lines"]
        methods.append(found["method"])
        ocr = ocr or found["ocr"]
    if not tables and not any(line.strip() for line in lines):
        raise ReadError("no text could be read. For a photo, take it straight on, in good light, with the whole page "
                        "visible.")
    return {"method": ", ".join(dict.fromkeys(methods)), "tables": tables, "lines": lines, "ocr": ocr}


def _read_xlsx(data):
    """An Excel workbook: each sheet a table of its cells as shown (merged cells once), and each row as a line."""
    try:
        stream = reader.xlsx_rows(data)
    except reader.ProposalError as error:
        raise ReadError(str(error)) from None
    tables, lines = [], []
    for row, _ in stream:
        cells = [c if isinstance(c, str) else "" for c in row]
        if not any(c.strip() for c in cells):
            continue
        tables.append(cells)
        lines.append("  ".join(c.strip() for c in cells if c.strip()))
    return {"method": "Excel sheet", "tables": [tables] if tables else [], "lines": lines, "ocr": False}


def _read_pdf(data):
    try:
        import pdfplumber
    except ImportError:
        raise ReadError("PDF files need the pdfplumber package, which is not installed.") from None
    try:
        document = pdfplumber.open(io.BytesIO(data))
    except Exception:  # noqa: BLE001 - pdfminer raises many kinds
        raise ReadError("the PDF is damaged.") from None
    tables, lines, scanned = [], [], []
    with document:
        if len(document.pages) > reader.MAX_PAGES:
            raise ReadError(f"the PDF has more than {reader.MAX_PAGES} pages.")
        for number, page in enumerate(document.pages):
            if len(page.chars) < 20:
                scanned.append(number)
                continue
            settings = {"vertical_strategy": "lines", "horizontal_strategy": "lines", "snap_tolerance": 4,
                        "join_tolerance": 4}
            for table in page.find_tables(settings):
                boxes = [tuple(c) for c in table.cells]
                rows = [row for _, row in reader._grid_from_boxes(boxes, lambda box: reader._pdf_cell_text(page, box))]
                tables.append(_tidy_rows(rows))
            lines += (page.extract_text() or "").splitlines()
    method = "PDF text"
    if scanned:
        found = _read_images(reader._render_pdf(data, scanned))
        tables += found["tables"]
        lines += found["lines"]
        method = "scanned PDF (OCR)" if len(scanned) == len(document.pages) else "PDF text and OCR"
    return {"method": method, "tables": tables, "lines": lines, "ocr": bool(scanned)}


def _read_images(images):
    """Every line of text on the pages (Tesseract), and their ruled tables cell by cell (OpenCV and Tesseract)."""
    try:
        import pytesseract
    except ImportError:
        raise ReadError("scans and photos need the pytesseract package, which is not installed.") from None
    command = reader.find_tesseract()
    if not command:
        raise ReadError("scans and photos need Tesseract OCR, which is not installed on this server. Upload a PDF "
                        "with text, or ask the administrator to install Tesseract OCR.")
    pytesseract.pytesseract.tesseract_cmd = command
    images = [_upright(pytesseract, _clearer(_large_enough(image))) for image in images]
    lines, by_words = [], []
    for image in images:
        lines += _page_lines(pytesseract, image)
        by_words += _word_tables(pytesseract, image)
    tables = _ruled_tables(pytesseract, images)
    if by_words:  # a table ruled only between its columns is read by the place of its words; keep what reads better
        def count(found):
            return len(item_rows({"tables": found, "ocr": True})["rows"])
        if count(by_words) > count(tables):
            tables = by_words + [t for t in tables if not count([t])]
    return {"method": "photo (OCR)", "tables": tables, "lines": lines, "ocr": True}


# ------------------------------------------------------------------ properly read?
NOTICE_REQUIRED = ("control_no", "po_no")  # a notice is known by one of these at least
NOTICE_ENOUGH = 4  # of the usual details (SHOWN_ALWAYS), read with a value


def notice_problem(fields):
    """Why a Notice of Delivery was not properly read (its details cannot be checked or corrected), or None."""
    filled = {f["key"] for f in fields if f["key"] and f["value"]}
    if not filled & set(NOTICE_REQUIRED) or len(filled & set(SHOWN_ALWAYS)) < NOTICE_ENOUGH:
        return "Its details (Control No., P.O. No., P.R. No. and the others) could not be read."
    return None


def items_problem(rows):
    """Why an items list was not properly read, or None: every item needs its description and its quantity."""
    if not rows:
        return "No items could be read from it."
    unread = sum(1 for r in rows if not r["description"] or not r["quantity"])
    if unread:
        return f"{unread} of its {len(rows)} item{'s' if len(rows) != 1 else ''} could not be read whole (description or quantity)."
    return None


# ------------------------------------------------------------------ photos: size, orientation, tables without row rules
SMALLEST_SIDE = 2000  # pixels on the longer side: smaller pictures (screenshots, previews) are enlarged first


def _clearer(image):
    """Even out the light of a photo (shadows, a grey page) so faint print and thin rules stand out."""
    try:
        import cv2
        import numpy
        from PIL import Image
    except ImportError:
        return image
    gray = cv2.cvtColor(numpy.array(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
    return Image.fromarray(cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)).convert("RGB")


def _large_enough(image):
    longest = max(image.size)
    if longest >= SMALLEST_SIDE:
        return image
    from PIL import Image
    scale = SMALLEST_SIDE / longest
    return image.resize((round(image.width * scale), round(image.height * scale)), Image.LANCZOS)


def _words_read(pytesseract, image):
    """How many words are read with confidence: a page turned the right way reads many, a sideways one almost none."""
    small = image.convert("L")
    if max(small.size) > 1400:
        scale = 1400 / max(small.size)
        small = small.resize((round(small.width * scale), round(small.height * scale)))
    data = pytesseract.image_to_data(small, config="--psm 6", output_type=pytesseract.Output.DICT)
    return sum(1 for word, confidence in zip(data["text"], data["conf"])
               if float(confidence) >= 70 and re.fullmatch(r"[A-Za-z]{3,}[,.:]?", str(word).strip()))


def _upright(pytesseract, image):
    """The page turned the right way up: a photo taken sideways or upside down is turned to where it reads best."""
    try:
        upright = _words_read(pytesseract, image)
        if upright >= 25:
            return image
        best, turn = upright, 0
        for angle in (90, 270, 180):
            score = _words_read(pytesseract, image.rotate(angle, expand=True))
            if score > best:
                best, turn = score, angle
        return image.rotate(turn, expand=True) if turn and best >= max(8, 2 * upright) else image
    except Exception:  # noqa: BLE001 - a page that cannot be measured is read as it is
        return image


def _column_rules(cv2, numpy, gray):
    """The long vertical rules of a table ruled between its columns, as lines x = slope * y + offset (a photo is
    seldom square to the page), left to right; with the top and bottom of the table. None when there are not at
    least four (three columns)."""
    height, width = gray.shape
    binary = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, height // 40))))
    segments = cv2.HoughLinesP(vertical, 1, numpy.pi / 360, threshold=60, minLineLength=max(40, height // 12),
                               maxLineGap=max(10, height // 60))
    if segments is None:
        return None
    middle, found = height / 2, []
    for x1, y1, x2, y2 in segments.reshape(-1, 4):
        if y1 == y2 or abs(x2 - x1) > 0.35 * abs(y2 - y1):  # within about 20 degrees of upright
            continue
        slope = (x2 - x1) / (y2 - y1)
        found.append((x1 + slope * (middle - y1), slope, x1, y1, x2, y2, abs(y2 - y1)))
    found.sort()
    clusters = []
    for entry in found:
        if clusters and entry[0] - clusters[-1][-1][0] <= max(8, width / 80):
            clusters[-1].append(entry)
        else:
            clusters.append([entry])
    rules = []
    for cluster in clusters:
        length = sum(e[6] for e in cluster)
        if length < 0.2 * height:
            continue
        ys = numpy.array([y for e in cluster for y in (e[3], e[5])], dtype=float)
        xs = numpy.array([x for e in cluster for x in (e[2], e[4])], dtype=float)
        slope, offset = numpy.polyfit(ys, xs, 1) if numpy.ptp(ys) > 0 else (0.0, float(xs.mean()))
        rules.append((float(slope), float(offset), float(ys.min()), float(ys.max())))
    if len(rules) < 4:
        return None
    rules.sort(key=lambda r: r[0] * middle + r[1])
    top = float(numpy.median([r[2] for r in rules]))
    bottom = float(numpy.median([r[3] for r in rules]))
    return [(r[0], r[1]) for r in rules], top, bottom


def _word_tables(pytesseract, image):
    """Tables ruled only between their columns (requisition and issue slips, delivery lists). The page is turned
    square to its rules, each column is read on its own (so a line of text cannot run into the next row), and the
    rows are put together by height: the headings are the lines above the first quantity, and an item takes every
    line from the one with its quantity (or its number) down to the next item. [] when the page has no such table,
    or its headings are not found."""
    try:
        import cv2
        import numpy
    except ImportError:
        return []
    gray = reader._flatten(cv2, numpy, cv2.cvtColor(numpy.array(image.convert("RGB")), cv2.COLOR_RGB2GRAY))
    found = _column_rules(cv2, numpy, gray)
    if not found:
        return []
    tilt = _horizontal_tilt(cv2, numpy, gray)  # the text runs along the horizontal rules
    if tilt is None:
        tilt = -float(numpy.degrees(numpy.arctan(numpy.median([slope for slope, _ in found[0]]))))
    if abs(tilt) > 0.15:
        height, width = gray.shape
        matrix = cv2.getRotationMatrix2D((width / 2, height / 2), tilt, 1.0)
        turned = cv2.warpAffine(gray, matrix, (width, height), borderMode=cv2.BORDER_CONSTANT, borderValue=255)
        found = _column_rules(cv2, numpy, turned) or found
        gray = turned if found is not None else gray
    rules, top, bottom = found
    top, bottom = max(0.0, top - 4), min(float(gray.shape[0]), bottom + 4)
    entries = []  # (column, middle height, text, line height)
    for column in range(len(rules) - 1):
        (s1, o1), (s2, o2) = rules[column], rules[column + 1]
        inset = 6
        source = numpy.array([[s1 * top + o1 + inset, top], [s2 * top + o2 - inset, top],
                              [s2 * bottom + o2 - inset, bottom], [s1 * bottom + o1 + inset, bottom]], dtype="float32")
        width = int(max(20, numpy.mean([source[1][0] - source[0][0], source[2][0] - source[3][0]])))
        height = int(bottom - top)
        target = numpy.array([[0, 0], [width, 0], [width, height], [0, height]], dtype="float32")
        strip = cv2.warpPerspective(gray, cv2.getPerspectiveTransform(source, target), (width, height),
                                    borderMode=cv2.BORDER_CONSTANT, borderValue=255)
        words = _strip_words(cv2, pytesseract, strip)
        for line in _by_height(words):
            text = _clean_cell(" ".join(w for *_, w in sorted(line)))
            if text:
                entries.append((column, sum(w[1] for w in line) / len(line), text, max(w[2] for w in line)))
    return _rows_by_height(entries, len(rules) - 1)


def _drift(heights, starts, line):
    """(a, b): the column's lines moved by a * height + b stand level with the item starts; the move that puts the
    most lines level, then fitted to them. (0, 0) when no move does better."""
    import bisect

    def level(a, b):
        hits = []
        for y in heights:
            moved = y + a * y + b
            i = bisect.bisect_left(starts, moved)
            near = min((starts[j] for j in (i - 1, i) if 0 <= j < len(starts)), key=lambda s: abs(s - moved))
            if abs(near - moved) < 0.25 * line:
                hits.append((y, near))
        return hits

    best, move = level(0.0, 0.0), (0.0, 0.0)
    for step in range(-30, 31):
        a = step * 0.002
        for b in range(-int(2 * line), int(2 * line) + 1, 2):
            hits = level(a, b)
            if len(hits) > len(best):
                best, move = hits, (a, float(b))
    if len(best) >= 3 and move != (0.0, 0.0):
        ys = [y for y, _ in best]
        if max(ys) > min(ys):
            import numpy
            slope, offset = numpy.polyfit(ys, [near - y for y, near in best], 1)
            return float(slope), float(offset)
    return move


def _horizontal_tilt(cv2, numpy, gray):
    """The angle (degrees) to turn the page by so its long horizontal rules are level, or None without any."""
    height, width = gray.shape
    binary = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    horizontal = cv2.morphologyEx(binary, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, width // 20), 1)))
    segments = cv2.HoughLinesP(horizontal, 1, numpy.pi / 720, threshold=80, minLineLength=width // 4,
                               maxLineGap=max(10, width // 80))
    if segments is None:
        return None
    angles = [numpy.degrees(numpy.arctan2(y2 - y1, x2 - x1)) for x1, y1, x2, y2 in segments.reshape(-1, 4)]
    angles = [a for a in angles if abs(a) < 10]
    return float(numpy.median(angles)) if angles else None


def _strip_words(cv2, pytesseract, strip):
    """[(left, middle height, height, word, line)] read in one column: as photographed, or made black and white when
    that reads little (faint print, a grey photo)."""
    found = []
    for image in (strip, cv2.adaptiveThreshold(strip, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 41, 15)):
        image = cv2.copyMakeBorder(image, 0, 0, 12, 12, cv2.BORDER_CONSTANT, value=255)
        data = pytesseract.image_to_data(image, config="--psm 6", output_type=pytesseract.Output.DICT)
        words = [(data["left"][i], data["top"][i] + data["height"][i] / 2, data["height"][i], str(w).strip(),
                  (data["block_num"][i], data["par_num"][i], data["line_num"][i]))
                 for i, w in enumerate(data["text"])
                 if str(w).strip() and float(data["conf"][i]) >= 30 and re.search(r"[A-Za-z0-9]", str(w))]
        if len(words) > len(found):
            found = words
        if len(found) >= 6:
            break
    return found


def _by_height(words):
    """Words of one column in lines: the lines OCR found, each split again where its words stand a line apart."""
    found = {}
    for word in words:
        found.setdefault(word[4], []).append(word)
    lines = []
    for group in found.values():
        group.sort(key=lambda w: w[1])
        height = sorted(w[2] for w in group)[len(group) // 2]
        start = len(lines)
        for word in group:
            if len(lines) > start and abs(word[1] - sum(w[1] for w in lines[-1]) / len(lines[-1])) > 0.6 * max(height, 12):
                lines.append([word])
            elif len(lines) > start:
                lines[-1].append(word)
            else:
                lines.append([word])
    return [[w[:4] for w in line] for line in sorted(lines, key=lambda l: sum(w[1] for w in l) / len(l))]


def _rows_by_height(entries, width):
    """[(column, height, text, line height)] -> [[headings] + item rows] (see _word_tables), or []."""
    if not entries:
        return []
    line = float(sorted(e[3] for e in entries)[len(entries) // 2])
    table_height = max(e[1] for e in entries)
    heads = [e for e in entries if e[1] < 0.35 * table_height and _heading_key(e[2], misread=False) and not re.search(r"\d{2}", e[2])]
    if not heads:
        return []
    parts = [[] for _ in range(width)]
    head_bottom = max(e[1] for e in heads) + 0.6 * line
    for column, middle, text, _ in sorted(entries, key=lambda e: e[1]):
        if middle <= head_bottom:
            parts[column].append(text)
    mapping = _parts_header(parts)
    if not mapping:
        return []
    headings = []
    for column, column_parts in enumerate(parts):
        key = mapping.get(column)
        label = next((p for p in reversed(column_parts) if _heading_key(p, misread=False) == key), None) if key else None
        label = label or next((p for p in reversed(column_parts) if _heading_key(p, misread=False)), " ".join(column_parts))
        headings.append(label.strip(" \u201c\u201d\"'|[]{}_~-"))  # marks OCR reads at the edge of a cell
    numeric = [c for c in range(width) if mapping.get(c) in ("quantity", "no")
               or _heading_key(headings[c], misread=False) in ("quantity", "no")]  # a second Quantity column marks items too
    reference = next((c for c, k in mapping.items() if k == "quantity"), numeric[0] if numeric else None)
    body = [e for e in entries if e[1] > head_bottom]

    def marks(entry):  # a quantity or a number, even misread ("+0", "4-7")
        first = entry[2].split()[0]
        return len(first) <= 7 and sum(ch.isdigit() for ch in first) * 2 >= len(first)

    starts = []
    for _, middle, _, _ in sorted((e for e in body if e[0] == reference and marks(e)), key=lambda e: e[1]):
        if not starts or middle - starts[-1] > 0.6 * line:
            starts.append(middle)
    if not starts:
        return []
    # A photo is seldom flat: each column drifts a little from the quantity column further down the page. The drift is
    # measured on the lines that start an item (they stand level with its quantity) and taken off.
    shifts = {reference: (0.0, 0.0)}
    for column in range(width):
        if column != reference:
            shifts[column] = _drift([e[1] for e in body if e[0] == column], starts, line)
    for column in numeric:  # an item whose quantity was not read keeps its place by its other number
        if column == reference:
            continue
        a, b = shifts[column]
        for entry in body:
            if entry[0] == column and marks(entry):
                moved = entry[1] + a * entry[1] + b
                if all(abs(moved - start) > 0.6 * line for start in starts):
                    starts.append(moved)
    starts.sort()
    items = [[[] for _ in range(width)] for _ in starts]
    for column, middle, text, _ in sorted(body, key=lambda e: e[1]):
        a, b = shifts[column]
        moved = middle + a * middle + b
        at = max((n for n, start in enumerate(starts) if moved >= start - 0.4 * line), default=None)
        if at is not None:
            items[at][column].append(text)
    rows = [[" ".join(cell) for cell in item] for item in items]
    for column, key in mapping.items():
        if key == "unit":
            for row in rows:
                row[column] = _read_unit(row[column])
    return [[headings] + rows]


def _read_unit(text):
    """A unit misread by OCR ("pe(s)", "pets)", "p<(s)") as the unit it is closest to; else as read."""
    forms = sorted({form for written in UNITS.values() for form in written}, key=len)
    if not text or text.lower() in forms:
        return text
    seen = _unit_shape(text)
    best = max(forms, key=lambda form: (SequenceMatcher(None, seen, _unit_shape(form)).ratio(),
                                        SequenceMatcher(None, text.lower(), form).ratio()))
    return best if SequenceMatcher(None, seen, _unit_shape(best)).ratio() >= 0.7 else text


# Letters OCR takes for one another in a blurred unit: round letters (c e o), the opening bracket and letters
# like it (( t { [), f for r, the closing one () ] } j), thin strokes (i l 1 |).
_UNIT_SHAPES = str.maketrans("eo(t{[f)]}jl1|", "cc((((r))))iii")


def _unit_shape(text):
    return text.lower().replace(" ", "").translate(_UNIT_SHAPES)


def _ruled_tables(pytesseract, images):
    """The ruled tables of the pages, cell by cell (each cell read on its own keeps its row and column). Rows a
    broken rule ran together are parted again."""
    try:
        import cv2
        import numpy
    except ImportError:
        raise ReadError("scans and photos need the OpenCV package, which is not installed.") from None
    from concurrent.futures import ThreadPoolExecutor
    import os
    tables = []
    for image in images:
        gray = reader._flatten(cv2, numpy, cv2.cvtColor(numpy.array(image.convert("RGB")), cv2.COLOR_RGB2GRAY))
        for boxes in reader._table_cells(cv2, numpy, gray):
            boxes = _part_run_together(cv2, numpy, gray, boxes)
            grid = reader._grid_from_boxes(boxes, lambda box: box, tolerance=max(6, gray.shape[1] // 250))
            cells = [box for _, row in grid for box in row if isinstance(box, tuple)]
            with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
                texts = dict(zip(cells, pool.map(lambda box: _read_cell(cv2, numpy, pytesseract, gray, box), cells)))
            rows = [[texts[v] if isinstance(v, tuple) else v for v in row] for _, row in grid]
            # A quantity or number that did not read as one is read again with digits only: in the columns the
            # headings name, or without headings in the columns of numbers.
            start, mapping = _items_header(rows, ocr=True)
            if start is None:  # no headings read: the columns of numbers are known by their cells
                start = -1
                width = max((len(row) for row in rows), default=0)
                numeric = []
                for c in range(width):
                    column = [row[c] for row in rows if c < len(row) and isinstance(row[c], str) and row[c]]
                    if len(column) >= 3 and sum(bool(re.match(r"^\d[^-/]{0,7}$", t)) for t in column) >= 0.6 * len(column):
                        numeric.append(c)
            else:
                numeric = [c for c, key in mapping.items() if key in ("quantity", "no")]
            if numeric:
                again = [(n, c, grid[n][1][c]) for n in range(start + 1, len(rows)) for c in numeric
                         if c < len(rows[n]) and isinstance(grid[n][1][c], tuple) and whole_number(rows[n][c]) is None
                         and not re.search(r"[-/]|\d\D*\d\D*\d\D*\d\D*\d\D*\d\D*\d", rows[n][c])]  # not a code or date
                with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
                    found = list(pool.map(lambda e: _read_cell(cv2, numpy, pytesseract, gray, e[2], digits_only=True), again))
                for (n, c, _), text in zip(again, found):
                    if whole_number(text) is not None:
                        rows[n][c] = text
            tables.append(_tidy_rows(rows))
    return [t for t in tables if t]


def _ink_lines(cv2, numpy, crop):
    """How many lines of text a cell holds, from the rows of ink across it."""
    if crop.size == 0:
        return 0
    ink = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    rows = (ink > 0).sum(axis=1) > max(2, crop.shape[1] // 60)
    count, inside = 0, False
    for filled in rows:
        if filled and not inside:
            count += 1
        inside = bool(filled)
    return count


def _text_height(cv2, numpy, crop):
    """The height of the tallest line of text in a cell, in pixels (0 when none)."""
    ink = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    rows = (ink > 0).sum(axis=1) > max(2, crop.shape[1] // 60)
    tallest = run = 0
    for filled in rows:
        run = run + 1 if filled else 0
        tallest = max(tallest, run)
    return tallest


def _without_rules(cv2, numpy, crop):
    """A cell cut close, with what is left of its rules turned white: long straight strokes along it, as long as
    most of the cell is tall or wide, are rules, not writing."""
    if crop.size == 0 or min(crop.shape) < 8:
        return crop
    height, width = crop.shape
    ink = cv2.adaptiveThreshold(crop, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 15, 8)
    upright = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(8, int(height * 0.7)))))
    across = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(8, int(width * 0.7)), 1)))
    rules = cv2.dilate(cv2.bitwise_or(upright, across), numpy.ones((3, 3), numpy.uint8))
    cleaned = crop.copy()
    cleaned[rules > 0] = 255
    # cut to the writing (specks left out) and stretch it to full black on white
    writing = cv2.bitwise_and(ink, cv2.bitwise_not(rules))
    count, _, stats, _ = cv2.connectedComponentsWithStats(writing)
    marks = [stats[i] for i in range(1, count) if stats[i][cv2.CC_STAT_AREA] >= 6 and stats[i][cv2.CC_STAT_HEIGHT] >= 3]
    if marks:
        left = max(0, min(m[0] for m in marks) - 6)
        top = max(0, min(m[1] for m in marks) - 6)
        right = min(width, max(m[0] + m[2] for m in marks) + 6)
        bottom = min(height, max(m[1] + m[3] for m in marks) + 6)
        if right - left >= 6 and bottom - top >= 6:
            cleaned = cleaned[top:bottom, left:right]
    low, high = int(cleaned.min()), int(numpy.percentile(cleaned, 90))
    if high - low >= 20:
        cleaned = numpy.clip((cleaned.astype("float32") - low) * 255.0 / (high - low), 0, 255).astype("uint8")
    return cleaned


def _part_run_together(cv2, numpy, gray, boxes):
    """A rule that did not close in the photo runs two rows into one: when every cell across such a band is about
    twice as tall as a row and holds as many lines of text as rows it covers, it is cut back into those rows."""
    heights = sorted(b[3] - b[1] for b in boxes)
    row = heights[len(heights) // 2]
    if row <= 0:
        return boxes
    bands = {}
    for box in boxes:
        bands.setdefault((round(box[1] / max(4, row / 4)), round(box[3] / max(4, row / 4))), []).append(box)
    result = []
    for band in bands.values():
        tall = round((band[0][3] - band[0][1]) / row)
        if tall >= 2 and len(band) >= 2 and all(
                _ink_lines(cv2, numpy, gray[int(b[1]) + 4:int(b[3]) - 4, int(b[0]) + 4:int(b[2]) - 4]) == tall for b in band):
            for box in band:
                step = (box[3] - box[1]) / tall
                result += [(box[0], box[1] + n * step, box[2], box[1] + (n + 1) * step) for n in range(tall)]
        else:
            result += band
    return result


_EDGE_MARKS = re.compile(r"^[|\[\]{}‘’'`_~:;\s]+(?=\S)|(?<=\S)[\s|\[\]{}‘’'`_~]+$")  # what is left of a rule
_NUMBER_LIKE = re.compile(r"^[\dOoIlSB|][\dOoIlSB|/.,-]{2,}$")


def _page_lines(pytesseract, image):
    """Every line of text on the page. A number read without confidence (blurred, small print) is read again on its
    own, enlarged, the way an unclear table cell is."""
    import cv2
    import numpy
    from concurrent.futures import ThreadPoolExecutor
    import os
    gray = numpy.array(image.convert("L"))

    def sure(found):
        return sum(1 for w, c in zip(found["text"], found["conf"]) if str(w).strip() and float(c) >= 60)
    data = pytesseract.image_to_data(gray, config="--psm 4", output_type=pytesseract.Output.DICT)
    if sure(data) < 60:  # the page's layout was not made out (a shadow, a dark edge): read it as one block
        block = pytesseract.image_to_data(gray, config="--psm 6", output_type=pytesseract.Output.DICT)
        if sure(block) > sure(data):
            data = block
    lines, unsure = {}, []
    for i, word in enumerate(data["text"]):
        word = str(word).strip()
        if not word:
            continue
        line = lines.setdefault((data["block_num"][i], data["par_num"][i], data["line_num"][i]), [])
        line.append(word)
        if float(data["conf"][i]) < 85 and len(re.findall(r"\d", word)) >= 3:
            h = data["height"][i]
            box = (data["left"][i] - 0.4 * h - 4, data["top"][i] - 0.25 * h - 4,
                   data["left"][i] + data["width"][i] + 0.4 * h + 4, data["top"][i] + 1.25 * h + 4)
            unsure.append((line, len(line) - 1, box))
    if unsure:
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
            again = list(pool.map(lambda entry: _read_cell(cv2, numpy, pytesseract, gray, entry[2], one_line=True), unsure))
        for (line, index, _), text in zip(unsure, again):
            if text and " " not in text and len(re.findall(r"\d", text)) >= 3:
                line[index] = text
    return [" ".join(words) for _, words in sorted(lines.items())]


def _read_cell(cv2, numpy, pytesseract, gray, box, one_line=False, digits_only=False):
    """The text of one cell. A clear cell is read once; an unclear one is read again, larger and cleaned up in
    other ways, and the reading most of them agree on (weighted by confidence) is kept. A number is also read
    with digits only."""
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    pad = 4
    crop = gray[max(0, y0 + pad):max(0, y1 - pad), max(0, x0 + pad):max(0, x1 - pad)]
    if crop.size == 0 or int(crop.max()) - int(crop.min()) < 40 or crop.min() > 200:  # nothing written
        return ""
    # Writing often starts right at the rule: the cell is cut close, and only what is left of its rules removed.
    crop = _without_rules(cv2, numpy, gray[max(0, y0 + 1):max(0, y1 - 1), max(0, x0 + 1):max(0, x1 - 1)])
    psm = "7" if one_line or digits_only or _ink_lines(cv2, numpy, crop) <= 1 else "6"
    height = _text_height(cv2, numpy, crop)
    # Tesseract reads best with letters about 30 px tall: small or blurred text is enlarged to that
    big = min(5.0, max(3.0, 32 / height)) if height else 3.0
    small = min(big, max(2.0, 24 / height)) if height else 2.0

    def read(scale, way, digits=False):
        image = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        if way == "otsu":
            image = cv2.threshold(image, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        elif way == "sharp":
            image = cv2.addWeighted(image, 1.6, cv2.GaussianBlur(image, (0, 0), 3), -0.6, 0)
        elif way == "adapt":  # a blurred, unevenly lit cell: black and white decided area by area
            image = cv2.adaptiveThreshold(image, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY,
                                          int(10 * scale) | 1, 15)
        elif way == "sharp-otsu":  # blurred edges sharpened before black and white
            image = cv2.addWeighted(image, 2.0, cv2.GaussianBlur(image, (0, 0), 2 * scale), -1.0, 0)
            image = cv2.threshold(image, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        image = cv2.copyMakeBorder(image, 14, 14, 14, 14, cv2.BORDER_CONSTANT, value=255)
        config = f"--psm {psm}" + (" -c tessedit_char_whitelist=0123456789-/" if digits else "")
        if digits_only:
            config = "--psm 7 -c tessedit_char_whitelist=0123456789,"
        data = pytesseract.image_to_data(image, config=config, output_type=pytesseract.Output.DICT)
        lines = {}
        confidences = []
        for i, word in enumerate(data["text"]):
            if str(word).strip() and float(data["conf"][i]) >= 0:
                lines.setdefault((data["block_num"][i], data["par_num"][i], data["line_num"][i]), []).append(str(word))
                confidences.append(float(data["conf"][i]))
        text = " ".join(" ".join(words) for words in lines.values())
        return _EDGE_MARKS.sub("", " ".join(text.split())), (sum(confidences) / len(confidences) if confidences else 0.0)

    if digits_only:  # a quantity or number: the reading most ways agree on
        votes = {}
        for text, confidence in (read(small, "otsu"), read(big, "otsu"), read(big, "gray"), read(big, "sharp"),
                                 read(small, "adapt"), read(small, "sharp-otsu"), read(big, "sharp-otsu")):
            if whole_number(text) is not None:
                votes[text] = votes.get(text, 0.0) + max(confidence, 1.0)
        return max(votes, key=votes.get) if votes else ""
    first = read(small, "otsu")
    if first[1] >= 88:
        return first[0]
    readings = [first, read(big, "otsu"), read(big, "gray"), read(big, "sharp"), read(small, "adapt"),
                read(big, "adapt"), read(small, "sharp-otsu"), read(big, "sharp-otsu")]
    if sum(bool(_NUMBER_LIKE.match(t.replace(" ", "")) or t.strip().isdigit()) for t, _ in readings) >= 2:
        readings += [read(big, "gray", digits=True), read(big, "sharp", digits=True)]
    # a lone mark is noise, but a lone digit is a quantity ("2", "5")
    readings = [(t, c) for t, c in readings if len(re.sub(r"[^A-Za-z0-9]", "", t)) >= 2 or t.strip().isdigit()]
    numbers = [(t, c) for t, c in readings if _NUMBER_LIKE.match(t.replace(" ", "")) or t.strip().isdigit()]
    if numbers and len(numbers) * 2 >= len(readings):  # a number: what was read as one
        readings = numbers
    if not readings:
        return first[0]
    # each reading is backed by the readings like it (a blurred cell is seldom read the same twice, but its
    # readings differ in a letter or two): the one the others agree with most is kept
    def backing(text):
        return sum(max(c, 1.0) * SequenceMatcher(None, text, other).ratio() for other, c in readings)
    return max({t for t, _ in readings}, key=backing)


def _clean_cell(text):
    """A check mark or tick read beside a number ("12 /", "12 v") is not part of it."""
    words = text.split()
    if words and whole_number(words[0]) is not None and all(len(w) == 1 and not w.isdigit() for w in words[1:]):
        return words[0]
    return text


def _parts_header(parts):
    """{column: key} from the heading lines of each column put together, when they make an items table's headings."""
    mapping = {}
    for misread in (False, True):  # headings as written first; one misread only for what is still missing
        for column, column_parts in enumerate(parts):
            for part in ([] if column in mapping else reversed(column_parts)):
                key = _heading_key(part, misread)
                if key and key not in mapping.values():
                    mapping[column] = key
                    break
    keys = set(mapping.values())
    return mapping if "description" in keys and keys & {"quantity", "unit"} else None


def _cell(value):
    return " ".join(str(value or "").split()) if isinstance(value, str) or value is None else ""


def _tidy_rows(rows):
    """Cells as text: a cell covered by a merged cell above takes its value; one covered from the left is empty."""
    tidy = []
    for row in rows:
        cells = []
        for index, value in enumerate(row):
            if value is reader.UP:
                cells.append(tidy[-1][index] if tidy and index < len(tidy[-1]) else "")
            elif value is reader.LEFT:
                cells.append("")
            else:
                cells.append(_cell(value))
        tidy.append(cells)
    return tidy


def _split_tables(rows):
    """OCR gives the rows of every table in one stream: a change in the number of columns starts another table."""
    tables = []
    for row in _tidy_rows(rows):
        if not tables or len(tables[-1][0]) != len(row):
            tables.append([])
        tables[-1].append(row)
    return tables


# ------------------------------------------------------------------ comparing words
def plain(text):
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _close(a, b, cutoff):
    return a == b or (len(a) > 3 and len(b) > 3 and SequenceMatcher(None, a, b).ratio() >= cutoff)


# ------------------------------------------------------------------ the Notice of Delivery
# key, label shown, the label as written (without spaces and punctuation). Shown always: the first eight.
NOTICE_LABELS = (
    ("control_no", "Control No.", ("controlno", "controlnumber", "ctrlno", "referenceno", "refno")),
    ("date", "Date", ("date", "dated", "noticedate", "dateissued")),
    ("pr_no", "P.R. No.", ("prno", "prnumber", "purchaserequestno", "purchaserequestnumber", "pr")),
    ("cafoa_no", "C.A.F.O.A. No.", ("cafoano", "cafoanumber", "cafoa")),
    ("po_no", "Contract/P.O. No.", ("contractpono", "pono", "ponumber", "purchaseorderno", "purchaseordernumber",
                                    "contractno", "contractnumber", "contractpo", "po")),
    ("dr_si_no", "Delivery Receipt/Sales Invoice", ("deliveryreceiptsalesinvoice", "deliveryreceiptsalesinvoiceno",
                                                    "deliveryreceipt", "deliveryreceiptno", "salesinvoice",
                                                    "salesinvoiceno", "drno", "sino", "invoiceno", "drsino", "drsi")),
    ("air_no", "A.I.R. No.", ("airno", "airnumber", "iarno", "iarnumber", "inspectionandacceptancereportno",
                              "acceptanceandinspectionreportno")),
    ("supplier", "Supplier", ("supplier", "suppliername", "nameofsupplier", "vendor", "contractor", "dealer")),  # dropped
    ("delivery_date", "Delivery Date", ("deliverydate", "dateofdelivery", "expecteddeliverydate", "expecteddelivery",
                                        "scheduleofdelivery", "deliveryschedule")),
    ("to", "To", ("to", "addressedto")),
    ("from", "From", ("from",)),
    ("subject", "Subject", ("subject", "re")),
    ("ris_no", "R.I.S. No.", ("risno", "requisitionandissueslipno")),
    ("fund", "Fund", ("fund", "fundcluster", "fundsource")),
)
DROPPED = ("supplier",)  # recognised so it is not taken for an unknown detail, but not kept (no supplier is recorded)
SHOWN_ALWAYS = tuple(key for key, _, _ in NOTICE_LABELS[:8] if key not in DROPPED)  # shown even when not found
TABLE_KEYS = ("pr_no", "cafoa_no", "po_no", "dr_si_no", "air_no")  # the table of the CGSO slip
PLACES = ("slip", "table")  # where a detail is shown: the slip's heading, or its table
_LABEL_OF = {key: label for key, label, _ in NOTICE_LABELS}
_INLINE = re.compile(r"(?:^|(?<=\s))([A-Za-z][A-Za-z.&/'()-]*(?: [A-Za-z.&/'()-]+){0,5}?)\s*[:;]\s*")
_NUMBER_KEYS = ("control_no", "pr_no", "cafoa_no", "po_no", "dr_si_no", "air_no", "ris_no")


_LABEL_OCR = str.maketrans("0156", "oiss")  # digits OCR reads in place of letters in a label (C.A.F.0.A., P0)


def _fold(text):
    """A label as OCR may have read it, made comparable: "No." read as "Ne", "Na" or "Nc" at the end is "No", and
    letters it confuses are made the same (l and i)."""
    text = re.sub(r"(?<=.)n[eacu]$", "no", plain(text).translate(_LABEL_OCR))
    return text.replace("l", "i")


_FOLDED = [(key, {_fold(w) for w in written}) for key, _, written in NOTICE_LABELS]


def notice_key(label):
    """The known detail a label names, or None."""
    text = plain(label).translate(_LABEL_OCR)
    if not text or len(text) > 45:
        return None
    for key, _, written in NOTICE_LABELS:
        if text in written:
            return key
    for key, _, written in NOTICE_LABELS:
        if any(_close(text, w, 0.86) for w in written if len(w) >= 5):
            return key
    folded = _fold(label)
    for key, forms in _FOLDED:
        if folded in forms:
            return key
    closest = {}  # each known detail's closest form
    for key, forms in _FOLDED:
        for w in forms:
            if len(w) >= 5 and len(folded) > 3 and abs(len(folded) - len(w)) <= 0.25 * len(w):
                ratio = SequenceMatcher(None, folded, w).ratio()
                one_letter = len(w) == len(folded) and sum(a != b for a, b in zip(w, folded)) == 1
                if ratio >= (0.86 if len(w) < 12 else 0.78) or one_letter:
                    if ratio > closest.get(key, (0, False))[0]:
                        closest[key] = (ratio, ratio >= (0.86 if len(w) < 12 else 0.78))
    if not closest:
        return None
    ranked = sorted(closest.items(), key=lambda item: -item[1][0])
    key, (ratio, close_enough) = ranked[0]
    runner_up = ranked[1][1][0] if len(ranked) > 1 else 0.0
    # one letter off a short label ("A.A.R." for A.I.R.) only when no other detail is as near
    return key if close_enough or ratio - runner_up >= 0.15 else None


def _cell_key(text):
    """The known detail the label cell of a table names, also when OCR added marks after it ("A.I.R. No. |")."""
    words = str(text or "").split()
    for size in range(len(words), 0, -1):
        key = notice_key(" ".join(words[:size]))
        if key:
            return key
    return None


def _starts_with_label(line):
    """(key, label, value) when the line begins with a known label ("P.R. No. 2026-09-01480"), else None."""
    words = line.split()
    for size in range(min(6, len(words) - 1), 0, -1):
        label = " ".join(words[:size])
        key = notice_key(label)
        if key and key not in ("to", "from", "date", "fund") and re.search(r"\d", " ".join(words[size:])):
            return key, label, " ".join(words[size:])
    return None


def notice_fields(reading):
    """[{key, label, value, review, note}] in the order found, the known details first; one per known detail."""
    found = []

    def add(key, label, value, source, place="slip"):
        value = " ".join(str(value or "").split()).strip(" :;|")[:MAX_VALUE]
        label = " ".join(str(label or "").split()).strip(" :;|")[:80]
        if not value or not label or key in DROPPED:
            return
        if key and any(f["key"] == key for f in found):
            return
        if not key and any(plain(f["label"]) == plain(label) for f in found):
            return
        review, note = False, ""
        if not key:
            review, note = True, "Not a standard detail: check that it was read correctly."
        elif key in _NUMBER_KEYS and re.search(r"\d", value) and re.search(r"[OoIl|]", value) and source == "ocr":
            review, note = True, "May have been misread (letters among the digits)."
        elif source == "ocr" and key in _NUMBER_KEYS and not re.search(r"\d", value):
            review, note = True, "No number was read."
        found.append({"key": key, "label": _LABEL_OF.get(key, label), "value": value, "review": review, "note": note,
                      "place": place})

    source = "ocr" if reading.get("ocr") else "text"
    for table in reading.get("tables", ()):
        across = set()  # rows read as the values of a heading row above them
        for number, row in enumerate(table):
            if number in across:
                continue
            headings = _heading_row(row)
            if headings is not None:  # labels across, values below (the CGSO slip)
                below = [r for r in table[number + 1:number + 4] if any(r) and _heading_row(r) is None]
                for offset, values in enumerate(below[:1]):
                    across.add(table.index(values, number + 1))
                    for index, (key, label) in headings.items():
                        if index < len(values):
                            add(key, label, values[index], source, "table")
                continue
            cells = [c for c in row if c]
            if len(cells) >= 2 and len(cells[0]) <= 50 and re.search(r"[A-Za-z]", cells[0]):
                key = notice_key(cells[0]) or (_cell_key(cells[0]) if source == "ocr" else None)
                if key or len(cells) == 2:
                    add(key, cells[0], " ".join(cells[1:]), source, "table")
    for line in reading.get("lines", ()):
        line = " ".join(line.split())
        matches = list(_INLINE.finditer(line))
        if matches:
            for index, match in enumerate(matches):
                end = matches[index + 1].start() if index + 1 < len(matches) else len(line)
                label = match.group(1)
                key = notice_key(label)
                if key or len(label.split()) <= 4:
                    add(key, label, line[match.end():end], source)
            continue
        starts = _starts_with_label(line)
        if starts:
            add(*starts, source)
    if source == "ocr":
        _fix_numbers(found)
        found = _readable_only(found)
    for key in SHOWN_ALWAYS:  # the usual details, even when they were not found: to be filled in if they are there
        if not any(f["key"] == key for f in found):
            found.append({"key": key, "label": _LABEL_OF[key], "value": "", "review": False,
                          "note": "Not found on the document.", "place": "table" if key in TABLE_KEYS else "slip"})
    order = {key: n for n, (key, _, _) in enumerate(NOTICE_LABELS)}
    return sorted(found, key=lambda f: (order.get(f["key"], len(order)),))


def readable(text, number=False):
    """Whether what OCR read in a cell is worth showing: a number with its digits, or words more than marks. What is
    not ("es", "——__", "DOD 12a? nec 3") is left blank to be typed in."""
    text = str(text or "").strip()
    marks = sum(not ch.isalnum() and not ch.isspace() for ch in text)
    letters, digits = sum(ch.isalpha() for ch in text), sum(ch.isdigit() for ch in text)
    if number:
        return digits >= 3 and digits >= 2 * letters and digits >= marks
    return (letters + digits) >= 3 and (letters + digits) >= 2 * marks and bool(re.search(r"[A-Za-z]{3}|\d", text))


def _readable_only(found):
    """A notice read from a photo: only the known details (a label OCR made up is left out), each value that cannot
    be read left blank."""
    kept = []
    for field in found:
        if not field["key"]:
            continue
        if field["key"] == "date":
            ok = parse_date(field["value"]) is not None
        else:
            ok = readable(field["value"], number=field["key"] in _NUMBER_KEYS)
        if not ok:
            field.update(value="", review=False, note="")
        kept.append(field)
    return kept


_DIGIT_LOOKALIKES = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "I": "1", "l": "1", "|": "1", "i": "1",
                                   "!": "1", "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2", "G": "6", "b": "6",
                                   "g": "9", "q": "9", "A": "4", ",": "-", ".": "-", "_": "-", "~": "-"})
# Where the year stands in the numbers of a notice: the first group (2026-09-01480), the third of a C.A.F.O.A. No.
_YEAR_GROUP = {"control_no": 0, "pr_no": 0, "po_no": 0, "air_no": 0, "ris_no": 0, "cafoa_no": 2}


def _fix_numbers(found):
    """Numbers read from a photo: letters OCR reads in place of digits are made digits, and a year off by a digit or
    two from the year of the notice's date is put right. Every change is flagged, with what was read."""
    when = next((parse_date(f["value"]) for f in found if f["key"] == "date" and f["value"]), None)
    for field in found:
        if field["key"] not in _NUMBER_KEYS or not field["value"]:
            continue
        read = field["value"]
        words = read.split()
        digits = [w for w in words if sum(ch.isdigit() for ch in w) * 2 >= len(w)]  # the number, not words around it
        value = "".join(digits or words[:1]).translate(_DIGIT_LOOKALIKES).strip("-/")
        value = re.sub(r"-{2,}", "-", value)
        groups = value.split("-")
        place = _YEAR_GROUP.get(field["key"])
        if when and place is not None and place < len(groups) and len(groups[place]) == 4 and groups[place].isdigit():
            year = str(when.year)
            off = sum(a != b for a, b in zip(groups[place], year))
            if 0 < off <= 2 and not 2000 <= int(groups[place]) <= when.year + 1:
                groups[place] = year
        value = "-".join(groups)
        if value != read and re.fullmatch(r"[\d/-]+", value):
            field["value"] = value[:MAX_VALUE]
            field["review"] = True
            field["note"] = f"Read from the photo as “{read}”: check it against the document."


def _heading_row(row):
    """{column: (key, label)} when the row is a row of labels (at least two known details, and no value with digits
    beside them), else None. A label that is not a known detail keeps key None."""
    filled = [(i, c) for i, c in enumerate(row) if c]
    known = [(i, c) for i, c in filled if notice_key(c)]
    if len(known) < 2 or len(known) * 2 < len(filled) or any(re.search(r"\d{3}", c) for _, c in filled):
        return None
    return {i: (notice_key(c), c) for i, c in filled}


def parse_date(text):
    text = " ".join(str(text or "").replace(",", ", ").split()).replace(" ,", ",")
    for pattern in ("%B %d, %Y", "%b %d, %Y", "%b. %d, %Y", "%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%d %B %Y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    return written.written_date(text)


# ------------------------------------------------------------------ item lists
COLUMN_LABELS = {"no": "No.", "description": "Description", "quantity": "Qty", "unit": "Unit"}
HEADINGS = {
    "no": ("no", "itemno", "itemnumber", "lineno", "sn", "sno", "srno", "nos", "number", "ctr", "count"),
    "quantity": ("qty", "quantity", "qnty", "qtydelivered", "quantitydelivered", "qtyissued", "quantityissued",
                 "qtyreceived", "quantityreceived", "qtyordered", "quantityordered", "noofunits", "qtyrequested"),
    "unit": ("unit", "uom", "um", "unitofmeasure", "unitofmeasurement", "units", "unitofissue", "measure", "uoi"),
    "description": ("description", "itemdescription", "particulars", "particular", "articles", "article", "item",
                    "items", "itemsdescription", "nameofitem", "itemname", "specifications", "specification",
                    "descriptionspecification", "descriptionspecifications", "itemspecification", "goods"),
}
UNITS = {
    "pc": ("pc", "pcs", "pcs.", "piece", "pieces", "pc(s)", "pcs(s)"), "box": ("box", "boxes", "bx", "box(es)"),
    "ream": ("ream", "reams", "rm", "rms", "ream(s)"), "pack": ("pack", "packs", "pk", "pck", "pack(s)"),
    "set": ("set", "sets", "set(s)"), "unit": ("unit", "units", "unit(s)"), "bottle": ("bottle", "bottles", "btl",
                                                                                         "btls", "btl(s)"),
    "roll": ("roll", "rolls", "roll(s)"), "dozen": ("doz", "dozen", "dozens"), "pair": ("pair", "pairs", "pr"),
    "can": ("can", "cans"), "gallon": ("gal", "gallon", "gallons"), "kilogram": ("kg", "kgs", "kilo", "kilos"),
    "liter": ("l", "liter", "liters", "litre", "ltr"), "meter": ("m", "meter", "meters", "mtr"),
    "pad": ("pad", "pads"), "tube": ("tube", "tubes"), "lot": ("lot", "lots"), "sheet": ("sheet", "sheets"),
    "bundle": ("bundle", "bundles", "bdl"), "case": ("case", "cases"), "tray": ("tray", "trays"),
    "cartridge": ("cartridge", "cartridges"), "jar": ("jar", "jars"), "sack": ("sack", "sacks"),
}
_UNIT_OF = {plain(written): unit for unit, forms in UNITS.items() for written in forms}
TOTAL = re.compile(r"^\s*(?:sub\s*-?\s*|grand\s+)?total\b|nothing\s+follows|x{3,}", re.I)
_WHOLE = re.compile(r"^\d{1,3}(?:,\d{3})+$|^\d+$")
_LINE_ITEM = (  # No. Qty Unit Description | Qty Unit Description | No. Description Qty Unit
    re.compile(r"^(?P<no>\d{1,3})[.)]?\s+(?P<quantity>\d[\d,]*)\s+(?P<unit>[A-Za-z][A-Za-z().]{0,9})\s+(?P<description>\S.{2,})$"),
    re.compile(r"^(?P<quantity>\d[\d,]*)\s+(?P<unit>[A-Za-z][A-Za-z().]{0,9})\s+(?P<description>[A-Za-z].{2,})$"),
    re.compile(r"^(?P<no>\d{1,3})[.)]?\s+(?P<description>[A-Za-z].{2,}?)\s+(?P<quantity>\d[\d,]*)\s+(?P<unit>[A-Za-z][A-Za-z().]{0,9})$"),
)


def unit_key(text):
    """The unit of measure, written any way (pc, pcs, pc(s), piece), as one word; None if it is not one."""
    return _UNIT_OF.get(plain(text))


def whole_number(text):
    """A whole number as written ("1,000", "85"), or None."""
    text = str(text or "").strip().replace(" ", "")
    return int(text.replace(",", "")) if _WHOLE.match(text) else None


def _heading_key(cell, misread=True):
    text = plain(cell)
    if not text or len(text) > 40:
        return None
    for key, written in HEADINGS.items():
        if text in written:
            return key
    for key, written in HEADINGS.items():
        if any(text.startswith(w) for w in written if len(w) >= 3) and key in ("quantity", "description"):
            return key
        if any(_close(text, w, 0.84) for w in written if len(w) >= 5):
            return key
    return _misread_heading(text) if misread else None


def _misread_heading(text):
    """A heading OCR got a letter or two wrong ("Unt", "Oty", "Osecripton"): the heading it is clearly closest to."""
    if len(text) < 3 or len(text) > 16:
        return None
    text = text.translate(str.maketrans("01", "oi"))
    closest = {}
    for key, written in HEADINGS.items():
        for w in written:
            if len(w) < 3 or abs(len(w) - len(text)) > max(1, len(w) // 4):
                continue
            ratio = SequenceMatcher(None, text, w).ratio()
            # a short heading with only its first letter misread ("Oty", "Cty" for Qty)
            if len(w) == len(text) == 3 and text[1:] == w[1:]:
                ratio = max(ratio, 0.8)
            closest[key] = max(closest.get(key, 0.0), ratio)
    ranked = sorted(closest.items(), key=lambda item: -item[1])
    if not ranked or ranked[0][1] < (0.74 if len(text) >= 8 else 0.78):
        return None
    if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < 0.12:
        return None
    return ranked[0][0]


def _header(row):
    """{column index: key} when the row holds the headings of an item table (at least two, one of them the quantity
    or the description), else None."""
    mapping = {}
    for misread in (False, True):  # headings as written first; one misread only for what is still missing
        for index, cell in enumerate(row):
            key = None if index in mapping else _heading_key(cell, misread)
            if key and key not in mapping.values():
                mapping[index] = key
    keys = set(mapping.values())
    if len(mapping) >= 2 and keys & {"quantity", "description"}:
        return mapping
    # one heading read (the others too blurred to know) in a row of three or more headings, none of them a number
    filled = [cell for cell in row if str(cell or "").strip()]
    if (len(mapping) == 1 and keys & {"quantity", "description"} and len(filled) >= 3
            and not any(re.search(r"\d", str(cell)) for cell in filled)):
        return mapping
    return None


def _items_header(table, ocr=False):
    """(row index, {column: key}) of the headings of an items table, else (None, None). In a scan or photo a heading
    row too blurred to read whole is taken when one heading is known, the row is all words and the columns under
    it show the rest: whole numbers for the quantity, units, the longest writing for the description."""
    for index, row in enumerate(table[:8]):
        mapping = _header(row)
        if not mapping and ocr:
            filled = [cell for cell in row if str(cell or "").strip()]
            if len(filled) >= 3 and not any(re.search(r"\d", str(cell)) for cell in filled):
                mapping = {}
                for misread in (False, True):
                    for i, cell in enumerate(row):
                        key = None if i in mapping else _heading_key(cell, misread)
                        if key and key not in mapping.values():
                            mapping[i] = key
        if mapping:
            mapping = _fill_by_content(mapping, table[index + 1:], len(row))
            if set(mapping.values()) >= {"quantity", "description"}:
                return index, mapping
    return None, None


def _fill_by_content(mapping, rows, width):
    """Headings OCR misread ("Unk" for Unit): a usual column still missing is the column whose cells are mostly
    units, or whole numbers for the quantity."""
    mapping = dict(mapping)
    for key, test in (("unit", lambda c: _looks_unit(c) or None), ("quantity", whole_number)):
        if key in mapping.values():
            continue
        best, chosen = 0.6, None
        for column in range(width):
            if column in mapping:
                continue
            cells = [r[column] for r in rows if column < len(r) and r[column]]
            if len(cells) >= 2:
                share = sum(test(c) is not None and test(c) is not False for c in cells) / len(cells)
                if share >= best:
                    best, chosen = share, column
        if chosen is not None:
            mapping[chosen] = key
    if "description" not in mapping.values():  # the column of the longest writing, words more than numbers
        def wordy(column):
            cells = [str(r[column]) for r in rows if column < len(r) and r[column]]
            letters = sum(ch.isalpha() for c in cells for ch in c)
            return letters / len(cells) if cells else 0.0
        free = [c for c in range(width) if c not in mapping]
        if free and len(rows) >= 2:
            column = max(free, key=wordy)
            if wordy(column) >= 8:
                mapping[column] = "description"
    return mapping


def _looks_unit(cell):
    """A unit, also one like "pc(s)" that OCR misread ("pets)")."""
    cell = str(cell or "")
    return unit_key(cell) is not None or (len(cell) <= 12 and bool(re.search(r"[()]", cell))
                                          and unit_key(_read_unit(cell.strip(" -,.«»|"))) is not None)


def _infer(rows):
    """{column index: key} of a table without headings, from what its cells hold."""
    width = max(len(r) for r in rows)
    stats = []
    for index in range(width):
        cells = [r[index] for r in rows if index < len(r) and r[index]]
        count = len(cells) or 1
        numbers = [whole_number(c) for c in cells]
        stats.append({
            "whole": sum(n is not None for n in numbers) / count,
            "unit": sum(_looks_unit(c) for c in cells) / count,
            "length": sum(len(c) for c in cells) / count,
            "letters": sum(bool(re.search(r"[A-Za-z]{3}", c)) for c in cells) / count,
            "numbers": [n for n in numbers if n is not None], "filled": len(cells) / max(1, len(rows)),
        })
    mapping = {}
    texts = [i for i, s in enumerate(stats) if s["letters"] >= 0.6 and s["unit"] < 0.5]
    if texts:
        mapping[max(texts, key=lambda i: stats[i]["length"])] = "description"
    units = [i for i, s in enumerate(stats) if s["unit"] >= 0.5 and i not in mapping]
    if units:
        mapping[max(units, key=lambda i: stats[i]["unit"])] = "unit"
    wholes = [i for i, s in enumerate(stats) if s["whole"] >= 0.6 and i not in mapping]

    def running(i):  # numbered 1, 2, 3 ...: each number above the ones below it, allowing a few misread
        values = stats[i]["numbers"]
        if len(values) <= 3:
            return len(values) >= 2 and all(b - a == 1 for a, b in zip(values, values[1:]))
        pairs = [(a, b) for n, a in enumerate(values) for b in values[n + 1:]]
        return sum(b > a for a, b in pairs) >= 0.75 * len(pairs)
    numbered = [i for i in wholes if running(i)]
    if numbered and len(wholes) >= 2:
        mapping[numbered[0]] = "no"
        wholes.remove(numbered[0])
    if wholes:
        mapping[wholes[0]] = "quantity"
    found = set(mapping.values())
    return mapping if "description" in found and found & {"quantity", "unit"} else None


DEFAULT_COLUMNS = ({"key": "no", "label": "No."}, {"key": "description", "label": "Description"},
                   {"key": "quantity", "label": "Quantity"}, {"key": "unit", "label": "Unit"})
STANDARD_KEYS = ("no", "description", "quantity", "unit")


_STANDARD_LABELS = {"no": "No.", "description": "Description", "quantity": "Quantity", "unit": "Unit"}


def _close_heading(cell):
    """The key a heading names as written (exactly, or by a longer form like "Item Description"), not misread."""
    text = plain(cell)
    for key, written in HEADINGS.items():
        if text in written or any(text.startswith(w) for w in written if len(w) >= 3):
            return key
    return None


def _labels(row, above, mapping, ocr=False):
    """{column: heading} of a table: each heading as written; a heading that repeats (two Quantity columns) takes the
    group heading above it ("Issuance Quantity"), else a number ("Quantity (2)")."""
    labels = {i: (row[i] or ("" if i in mapping else f"Column {i + 1}")) for i in range(len(row))}
    for i, key in (mapping.items() if ocr else ()):  # a heading read from a photo under its usual name ("Unt", "no")
        if i < len(row) and (row[i] == row[i].lower() or (plain(row[i]) not in HEADINGS.get(key, ())
                                                          and _close_heading(row[i]) != key)):
            labels[i] = _STANDARD_LABELS[key]
    seen = {}
    for i in sorted(labels):
        text = labels[i]
        if not text:
            continue
        if plain(text) in seen:
            group = next((above[j] for j in range(min(i, len(above) - 1), -1, -1) if above and above[j]), "") if above else ""
            labels[i] = f"{group} {text}" if group and plain(group) != plain(text) and plain(group) not in seen else f"{text} ({seen[plain(text)] + 1})"
        seen[plain(text)] = seen.get(plain(text), 0) + 1
    return labels


def item_rows(reading, review_all=False):
    """{"rows": [{no, description, quantity, unit, details {heading: value}, cells, review, note}],
    "columns": [{key, label}], "headings": [...], "unused": [text]}: the items of every table of the document, in
    order. columns: the items table as on the document (key None: another column, its values in details); unused:
    rows that are not items."""
    items, unused, headings, last, columns = [], [], [], {}, []
    for table in reading.get("tables", ()):
        mapping, labels, start = None, {}, 0
        index, mapping = _items_header(table, ocr=bool(reading.get("ocr")))
        if mapping:
            start = index + 1
            labels = _labels(table[index], table[index - 1] if index else None, mapping, bool(reading.get("ocr")))
            unused += [" | ".join(c for c in r if c) for r in table[:index] if any(r)]
        width = max((len(r) for r in table), default=0)
        if mapping is None:  # a continuation: the headings of the last table this wide, or worked out from content
            mapping, labels = last.get(width, (None, {}))
            mapping = mapping or _infer(table)
        if mapping is None:
            unused += [" | ".join(c for c in r if c) for r in table if any(r)]
            continue
        last[width] = (mapping, labels)
        for row in table[start:]:
            if _header(row):  # the headings again, on the next page
                continue
            _add_row(items, unused, row, mapping, labels, review_all)
        headings += [labels[i] for i in sorted(labels) if i not in mapping and labels[i] not in headings]
        for i in range(width):
            key = mapping.get(i)
            label = (labels.get(i) or COLUMN_LABELS.get(key, "") if key else labels.get(i, "")).strip()
            if key and not any(c["key"] == key for c in columns):
                columns.append({"key": key, "label": label[:80] or COLUMN_LABELS[key]})
            elif not key and label and not any(c["label"] == label for c in columns):
                columns.append({"key": None, "label": label[:80]})
    if not items:  # no table: one item per line
        for line in reading.get("lines", ()):
            line = " ".join(line.split())
            for pattern in _LINE_ITEM:
                match = pattern.match(line)
                if match and (unit_key(match["unit"]) or len(match["unit"]) <= 5):
                    parts = match.groupdict()
                    _add_row(items, unused, [parts.get("no") or "", parts["description"], parts["quantity"],
                                             parts["unit"]], {0: "no", 1: "description", 2: "quantity", 3: "unit"},
                             {}, review_all or reading.get("ocr"))
                    break
    items = items[:MAX_ITEMS]
    if reading.get("ocr"):  # a unit misread in a scan or photo, as the unit it is closest to; what cannot be read blank
        for item in items:
            unit = _read_unit(item["unit"].strip(" -,.«»|"))
            item["unit"] = unit[:MAX_UNIT] if unit_key(unit) or re.fullmatch(r"[A-Za-z]{2,10}(\(s\))?\.?", unit) else ""
            if not readable(item["description"]):
                item["description"] = ""
            if item["no"] and not re.fullmatch(r"[\dA-Za-z][\w./-]{0,9}", item["no"]):
                item["no"] = ""
            item["details"] = {k: v for k, v in item["details"].items() if readable(v) or whole_number(v) is not None}
    used = {label for item in items for label, value in item["details"].items() if value}
    columns = [c for c in columns if c["key"] or c["label"] in used]  # another column left empty is not shown
    for standard in DEFAULT_COLUMNS:  # the columns every items table has, even when not on the document
        if not any(c["key"] == standard["key"] for c in columns):
            if standard["key"] != "no" or any(item["no"] for item in items):
                columns.append(dict(standard))
    if not columns or not any(c["key"] for c in columns):
        columns = [dict(c) for c in DEFAULT_COLUMNS]
    return {"rows": items, "columns": columns[:MAX_COLUMNS], "headings": headings,
            "unused": [u for u in unused if u][:50], "too_many": len(items) > MAX_ITEMS}


def _add_row(items, unused, row, mapping, labels, review_all):
    values = {key: (row[index] if index < len(row) else "") for index, key in mapping.items()}
    description = values.get("description", "")
    no_text, quantity_text, unit = values.get("no", ""), values.get("quantity", ""), values.get("unit", "")
    if not any(row) or TOTAL.search(" ".join(row)):
        return
    if description and not quantity_text and not unit and not no_text and items:  # wrapped text of the item above
        items[-1]["description"] = f"{items[-1]['description']} {description}"[:MAX_DESCRIPTION]
        items[-1]["cells"].append(list(row))
        return
    if not description and not quantity_text:
        unused.append(" | ".join(c for c in row if c))
        return
    quantity = whole_number(quantity_text)
    notes = []
    if quantity_text and quantity is None:
        notes.append(f"Quantity “{quantity_text}” is not a whole number.")
    elif not quantity_text:
        notes.append("No quantity was read.")
    if not description:
        notes.append("No description was read.")
    elif len(plain(description)) < 3:
        notes.append("The description is very short.")
    if unit and not unit_key(unit):
        notes.append(f"“{unit}” is not a usual unit.") if len(unit) > 12 else None
    details = {labels[i]: row[i] for i in labels if i not in mapping and i < len(row) and row[i]}
    items.append({
        "no": no_text[:MAX_NO], "description": description[:MAX_DESCRIPTION], "quantity": quantity,
        "unit": unit[:MAX_UNIT], "details": details, "cells": [list(row)],
        "review": bool(notes) or bool(review_all), "note": " ".join(notes) or ("Read from a photo: check it." if review_all else ""),
    })


def describe(reading):
    """What was read, kept with the document: the method, its lines and its tables."""
    return {"method": reading.get("method"), "lines": [l for l in reading.get("lines", ()) if l.strip()][:2000],
            "tables": reading.get("tables", [])[:50], "ocr": bool(reading.get("ocr"))}


def today_iso():
    return date.today().isoformat()
