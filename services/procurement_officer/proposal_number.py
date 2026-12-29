"""Read the official Proposal No. written on a proposal document (Event page uploads).

The number is taken only from text labelled "Proposal No." (also "Proposal Number", "Proposal #"), usually in the page
header as "PROPOSAL NO. : 2027-CCSFP-03". It is kept exactly as written: letters, digits, hyphens, slashes, periods and
leading zeros. The search never looks at other labels, so an AIP Reference No., project number or any other reference
on the page cannot be taken for it.

  DOCX           headers first, then the body (paragraphs and table rows), then footers
  DOC            converted to DOCX with LibreOffice (services/proposal_import.convert_to_docx)
  PDF            the text of the first pages; a scanned PDF is read with Tesseract OCR
  PNG / JPG      Tesseract OCR
  XLSX           the cells of every sheet

Result: {"number": "...", "status": "found" | "check" | "missing", "message": "..."}. "check" means the number should
be looked at before it is used (read by OCR, or the document gives more than one). The Procurement Officer confirms or
types every number before the upload is finished; the server checks it again (format and duplicates).
"""

import io
import re
import zipfile
from xml.etree import ElementTree

from services.shared import pdf_password, proposal_import

MAX_LENGTH = 50
PAGES = 3  # PDF pages and scans read: the number is on the first page
# As stored (migration 25): letters and digits, with - / . between them, at least one digit.
FORMAT = re.compile(r"^[A-Za-z0-9]+(?:[./-][A-Za-z0-9]+)*$")
LABEL = re.compile(r"\bproposal\s*(?:no\b\.?|number\b|num\b\.?|#)\s*", re.I)
# After the label: separators such as ":" or "|" (table cells), then the value up to the next space.
VALUE = re.compile(r"^[\s:|.#=\-–—]*([A-Za-z0-9](?:[A-Za-z0-9./\-–—]|\s[-–—/]\s|\s?[-–—/]\s?(?=[A-Za-z0-9]))*)")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class NumberError(Exception):
    pass


def valid(number):
    """The problem with a Proposal No. as typed or read, or None."""
    if not number:
        return "Enter the Proposal No."
    if len(number) > MAX_LENGTH:
        return f"The Proposal No. can have at most {MAX_LENGTH} characters."
    if len(number) < 3 or not FORMAT.match(number) or not re.search(r"[0-9]", number):
        return "Use letters and digits, with - / or . between them (e.g. 2027-CCSFP-03)."
    return None


def read_number(name, data, password=None):
    """The Proposal No. of one document. Never raises: problems become a "missing" result with the reason, and a
    password-protected PDF without its password (or with a wrong one) a "locked" result."""
    extension = proposal_import.extension_of(name)
    try:
        if extension == "doc":
            extension, data = "docx", proposal_import.convert_to_docx(name, data)
        if extension == "docx":
            return _pick(_docx_lines(data), scanned=False)
        if extension == "pdf":
            data = pdf_password.unlock(data, password)
            lines = _pdf_lines(data)
            if any(line.strip() for line in lines):
                return _pick(lines, scanned=False)
            return _pick(_ocr_lines(proposal_import._render_pdf(data, range(_pdf_pages(data)))), scanned=True)
        if extension in ("png", "jpg", "jpeg"):
            from PIL import Image
            return _pick(_ocr_lines([Image.open(io.BytesIO(data))]), scanned=True)
        if extension == "xlsx":
            return _pick(_xlsx_lines(data), scanned=False)
        return _missing(f"{extension.upper()} files are not read automatically. Type the Proposal No.")
    except pdf_password.PasswordRequired as locked:
        return {"number": "", "status": "locked", "message": str(locked), "wrong_password": locked.wrong}
    except proposal_import.ProposalError as error:
        return _missing(f"It could not be read automatically ({error}). Type the Proposal No.")
    except Exception:  # noqa: BLE001 - a damaged or unusual file
        return _missing("It could not be read automatically. Type the Proposal No.")


def _missing(message):
    return {"number": "", "status": "missing", "message": message}


# ------------------------------------------------------------------ finding the number in lines of text
def candidates(lines):
    """Every value written after a Proposal No. label, in reading order. A label with no value on its line takes the
    first word of the next line (a label and its value in separate paragraphs)."""
    found = []
    for index, line in enumerate(lines):
        for label in LABEL.finditer(line):
            rest = line[label.end():]
            match = VALUE.match(rest)
            if not match and not rest.strip(" \t:|.#=-") and index + 1 < len(lines):
                match = VALUE.match(lines[index + 1])
            if match:
                value = _clean(match.group(1))
                if value:
                    found.append(value)
    return found


def _clean(value):
    """The value as stored: dashes made plain, spaces around separators taken out. None when it is not a number
    (a placeholder such as "____" or "N/A", or a word)."""
    value = re.sub(r"[–—]", "-", value).strip(" .-/")
    value = re.sub(r"\s*([-/.])\s*", r"\1", value)
    return value if not valid(value) else None


def _pick(lines, scanned):
    found = candidates(lines)
    if not found:
        return _missing("No Proposal No. was found in the document. Manual entry is required.")
    distinct = list(dict.fromkeys(found))
    first = distinct[0]
    if len({v.upper() for v in distinct}) > 1:
        others = ", ".join(distinct[1:4])
        return {"number": first, "status": "check",
                "message": f"The document shows more than one Proposal No. (also {others}). Check it."}
    if scanned:
        return {"number": first, "status": "check",
                "message": "Read from a scan. Similar characters may be misread (O and 0, I and 1, S and 5)."}
    return {"number": first, "status": "found", "message": "Read from the document."}


# ------------------------------------------------------------------ readers: lines of text
def _w_line(element):
    out = []
    for node in element.iter():
        if node.tag == f"{W}t" and node.text:
            out.append(node.text)
        elif node.tag in (f"{W}tab", f"{W}br", f"{W}cr"):
            out.append(" ")
    return "".join(out)


def _w_lines(root):
    """Paragraphs as lines; a table row as one line with its cells joined by " | "."""
    lines = []

    def walk(element):
        for child in element:
            if child.tag == f"{W}p":
                lines.append(_w_line(child))
            elif child.tag == f"{W}tbl":
                for row in child.iter(f"{W}tr"):
                    lines.append(" | ".join(_w_line(cell) for cell in row.findall(f"{W}tc")))
            elif child.tag in (f"{W}sdt", f"{W}sdtContent", f"{W}body", f"{W}hdr", f"{W}ftr", f"{W}txbxContent"):
                walk(child)
    walk(root)
    return lines


def _docx_lines(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        order = (sorted(n for n in names if re.fullmatch(r"word/header\d*\.xml", n)) + ["word/document.xml"]
                 + sorted(n for n in names if re.fullmatch(r"word/footer\d*\.xml", n)))
        lines = []
        for name in order:
            if name in names:
                root = ElementTree.fromstring(archive.read(name))
                body = root.find(f"{W}body")
                lines += _w_lines(body if body is not None else root)
    return lines


def _pdf_pages(data):
    import pdfplumber
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return min(len(pdf.pages), PAGES)


def _pdf_lines(data):
    import pdfplumber
    lines = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages[:PAGES]:
            lines += (page.extract_text() or "").splitlines()
    return lines


def _ocr_lines(images):
    try:
        import pytesseract
    except ImportError:
        raise proposal_import.MissingDependency("scans need the pytesseract package, which is not installed") from None
    command = proposal_import.find_tesseract()
    if not command:
        raise proposal_import.MissingDependency("scans need Tesseract OCR, which is not installed")
    pytesseract.pytesseract.tesseract_cmd = command
    lines = []
    for image in images[:PAGES]:
        lines += pytesseract.image_to_string(image.convert("L")).splitlines()
    return lines


def _xlsx_lines(data):
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        return [" | ".join("" if v is None else str(v) for v in row)
                for sheet in book.worksheets for row in sheet.iter_rows(max_row=200, values_only=True)]
    finally:
        book.close()
