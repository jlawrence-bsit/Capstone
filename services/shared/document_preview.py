"""A read-only preview of a Word (DOCX), Excel (XLSX) or CSV file, as a plain HTML page for the file viewer.

Browsers cannot show these types, so the text and tables are shown instead: paragraphs, headings and tables with their
merged cells (DOCX); every sheet as a table (XLSX); the rows (CSV). Pictures, colours and page layout are left out; the
Download button keeps the original. Everything from the file is escaped, and the page carries no script.
"""

import csv
import datetime
import html
import io
import zipfile
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree

from flask import abort, make_response

PREVIEW_EXTENSIONS = ("docx", "xlsx", "csv")
MAX_ROWS = 2000      # rows shown from one table or sheet
MAX_COLUMNS = 60     # columns shown from one sheet
EMPTY_LINE = "<p>&nbsp;</p>"
MAX_BLOCKS = 5000    # paragraphs and tables shown from one document

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  html {{ background: #eef2f7; }}
  body {{ max-width: 980px; margin: 18px auto; padding: 36px 44px; background: #fff; color: #1f2937;
         font: 14px/1.5 "Segoe UI", Arial, sans-serif; box-shadow: 0 2px 12px rgba(15, 35, 65, .08); border-radius: 6px; }}
  p {{ margin: 0 0 8px; white-space: pre-wrap; overflow-wrap: anywhere; }}
  h1, h2, h3 {{ margin: 16px 0 8px; line-height: 1.3; }}
  h1 {{ font-size: 20px; }} h2 {{ font-size: 17px; }} h3 {{ font-size: 15px; }}
  .center {{ text-align: center; }} .right {{ text-align: right; }}
  .wrap {{ overflow-x: auto; margin: 10px 0 16px; }}
  table {{ border-collapse: collapse; min-width: 50%; font-size: 13px; }}
  td, th {{ border: 1px solid #cbd5e1; padding: 5px 8px; vertical-align: top; text-align: left; }}
  td p {{ margin: 0; }}
  header {{ margin: 0 0 20px; padding-bottom: 12px; border-bottom: 1px solid #cbd5e1; }}
  .sheet {{ margin: 22px 0 6px; font-size: 15px; }}
  .sheet:first-child {{ margin-top: 0; }}
  th.col {{ background: #f1f5f9; color: #64748b; font-weight: 600; text-align: center; }}
  td.num {{ text-align: right; white-space: nowrap; }}
  .note {{ margin: 0 0 18px; padding: 8px 12px; border-radius: 6px; background: #f8fafc; color: #64748b; font-size: 12.5px; }}
  .more {{ color: #b54708; }}
</style></head>
<body>
<p class="note">Preview of the text and tables only. Download the file to see it as it was made.</p>
{content}
</body></html>"""


class PreviewError(Exception):
    """The file cannot be previewed; the message is shown as is."""


def render(data, extension, title):
    """The preview page of `data` (the file's bytes) as HTML text. Raises PreviewError."""
    extension = (extension or "").lower()
    try:
        if extension == "docx":
            content = _docx(data)
        elif extension == "xlsx":
            content = _xlsx(data)
        elif extension == "csv":
            content = _csv(data)
        else:
            raise PreviewError("This file type has no preview.")
    except PreviewError:
        raise
    except Exception as error:  # noqa: BLE001 - a damaged file
        raise PreviewError("The file could not be read for a preview. Download it to open it.") from error
    return PAGE.format(title=html.escape(title or "Preview"), content=content or "<p>(The file has no text.)</p>")


def can_preview(name):
    return "." in (name or "") and name.rsplit(".", 1)[-1].lower() in PREVIEW_EXTENSIONS


def respond(path, shown_name):
    """The answer to ?preview=1 of every route that serves a file: the stored file at `path` as a read-only page for the
    file viewer (m.file_attrs asks for it). 404 when the file is gone or its type has no preview."""
    path = Path(path)
    if not can_preview(path.name) or not path.is_file():
        abort(404)
    try:
        page, status = render(path.read_bytes(), path.suffix[1:], shown_name), 200
    except PreviewError as error:
        page, status = PAGE.format(title="Preview", content=f"<p>{_e(str(error))}</p>"), 422
    response = make_response(page, status)
    response.headers["Content-Type"] = "text/html; charset=utf-8"
    # Nothing from the file can run: no script, no outside requests; shown only inside this site's file viewer.
    response.headers["Content-Security-Policy"] = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
                                                   "frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Cache-Control"] = "no-store"
    return response


def _e(value):
    return html.escape(value, quote=True)


# ------------------------------------------------------------------ Word
def _docx(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
        headers = [ElementTree.fromstring(archive.read(name)) for name in sorted(archive.namelist())
                   if name.startswith("word/header") and name.endswith(".xml")]
    body = root.find(f"{W}body")
    if body is None:
        return ""
    # The page header once, above the text: the title and the office of a proposal are often only there.
    top = []
    for header in headers:
        shown = "\n".join(p for p in _blocks(header) if p and p != EMPTY_LINE)
        if shown and shown not in top:
            top.append(shown)
    return "\n".join(([f'<header>{"".join(top)}</header>'] if top else []) + [p for p in _blocks(body) if p])


def _blocks(container):
    """The paragraphs and tables of a document or of its page header, as HTML."""
    parts, count = [], 0
    for block in container:
        if count >= MAX_BLOCKS:
            parts.append('<p class="more">The rest of the document is not shown.</p>')
            break
        if block.tag == f"{W}p":
            parts.append(_paragraph(block))
        elif block.tag == f"{W}tbl":
            parts.append(f'<div class="wrap">{_table(block)}</div>')
        count += 1
    return parts


def _text(paragraph):
    out = []
    for node in paragraph.iter():
        if node.tag == f"{W}t" and node.text:
            out.append(_e(node.text))
        elif node.tag == f"{W}tab":
            out.append("\t")
        elif node.tag in (f"{W}br", f"{W}cr"):
            out.append("<br>")
    return "".join(out)


def _paragraph(paragraph, inside_table=False):
    text = _text(paragraph)
    props = paragraph.find(f"{W}pPr")
    style = align = ""
    if props is not None:
        found = props.find(f"{W}pStyle")
        style = (found.get(f"{W}val") or "").lower() if found is not None else ""
        found = props.find(f"{W}jc")
        align = (found.get(f"{W}val") or "") if found is not None else ""
    css = ' class="center"' if align == "center" else (' class="right"' if align in ("right", "end") else "")
    if not text:
        return "" if inside_table else EMPTY_LINE
    if not inside_table and (style.startswith("heading") or style == "title"):
        level = "1" if style == "title" else (style[-1] if style[-1:] in "123" else "3")
        return f"<h{level}{css}>{text}</h{level}>"
    bold = paragraph.find(f".//{W}rPr/{W}b") is not None and all(
        run.find(f"{W}rPr/{W}b") is not None for run in paragraph.iter(f"{W}r") if run.find(f"{W}t") is not None)
    return f"<p{css}>{'<strong>' + text + '</strong>' if bold else text}</p>"


def _cell(cell):
    out = []
    for block in cell:
        if block.tag == f"{W}p":
            out.append(_paragraph(block, inside_table=True))
        elif block.tag == f"{W}tbl":
            out.append(_table(block))
    return "".join(p for p in out if p)


def _table(table):
    """A Word table with its merged cells: gridSpan across, vMerge down (as rowspan)."""
    rows, open_cells = [], {}  # column -> the cell a vertical merge started in
    for index, row in enumerate(table.findall(f"{W}tr")):
        if index >= MAX_ROWS:
            rows.append(None)
            break
        cells, column = [], 0
        for cell in row.findall(f"{W}tc"):
            props = cell.find(f"{W}tcPr")
            span, merge = 1, None
            if props is not None:
                found = props.find(f"{W}gridSpan")
                span = max(1, int(found.get(f"{W}val") or 1)) if found is not None else 1
                found = props.find(f"{W}vMerge")
                if found is not None:
                    merge = found.get(f"{W}val") or "continue"
            if merge == "continue" and column in open_cells:
                open_cells[column]["rowspan"] += 1
            else:
                entry = {"html": _cell(cell), "colspan": span, "rowspan": 1}
                cells.append(entry)
                if merge == "restart":
                    open_cells[column] = entry
                else:
                    open_cells.pop(column, None)
            column += span
        rows.append(cells)
    out = ["<table>"]
    for cells in rows:
        if cells is None:
            out.append('<tr><td class="more">More rows are not shown.</td></tr>')
            continue
        out.append("<tr>" + "".join(
            "<td"
            + (f' colspan="{c["colspan"]}"' if c["colspan"] > 1 else "")
            + (f' rowspan="{c["rowspan"]}"' if c["rowspan"] > 1 else "")
            + f'>{c["html"]}</td>' for c in cells) + "</tr>")
    out.append("</table>")
    return "".join(out)


# ------------------------------------------------------------------ Excel
def _value(value, number_format="General"):
    if value is None:
        return "", False
    if isinstance(value, bool):
        return ("TRUE" if value else "FALSE"), False
    if isinstance(value, (int, float, Decimal)):
        decimals = number_format.split(";")[0].split(".")[1] if "." in number_format.split(";")[0] else ""
        places = len(decimals) - len(decimals.lstrip("0#"))
        if places:
            return f"{value:,.{min(places, 6)}f}", True
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return (f"{value:,}" if isinstance(value, int) else f"{value:,.2f}"), True
    if isinstance(value, datetime.datetime):
        return (value.date().isoformat() if value.time() == datetime.time() else value.isoformat(" ", "minutes")), False
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat(), False
    return str(value), False


def _xlsx(data):
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(data), data_only=True)
    parts = []
    for sheet in book.worksheets:
        last_row, last_column = 0, 0
        for row in sheet.iter_rows():
            for cell in row:
                if cell.value not in (None, ""):
                    last_row, last_column = max(last_row, cell.row), max(last_column, cell.column)
        parts.append(f'<h2 class="sheet">{_e(sheet.title)}</h2>')
        if not last_row:
            parts.append("<p>(This sheet is empty.)</p>")
            continue
        rows, columns = min(last_row, MAX_ROWS), min(last_column, MAX_COLUMNS)
        covered, spans = set(), {}
        for merged in sheet.merged_cells.ranges:
            spans[(merged.min_row, merged.min_col)] = (merged.max_row - merged.min_row + 1, merged.max_col - merged.min_col + 1)
            covered.update((r, c) for r in range(merged.min_row, merged.max_row + 1)
                           for c in range(merged.min_col, merged.max_col + 1) if (r, c) != (merged.min_row, merged.min_col))
        out = ["<table>"]
        for r in range(1, rows + 1):
            cells = []
            for c in range(1, columns + 1):
                if (r, c) in covered:
                    continue
                cell = sheet.cell(row=r, column=c)
                text, number = _value(cell.value, cell.number_format or "General")
                text = _e(text)
                if text and cell.font is not None and cell.font.b:
                    text = f"<strong>{text}</strong>"
                rowspan, colspan = spans.get((r, c), (1, 1))
                rowspan, colspan = min(rowspan, rows - r + 1), min(colspan, columns - c + 1)
                cells.append("<td" + (' class="num"' if number else "")
                             + (f' rowspan="{rowspan}"' if rowspan > 1 else "")
                             + (f' colspan="{colspan}"' if colspan > 1 else "") + f">{text}</td>")
            out.append("<tr>" + "".join(cells) + "</tr>")
        out.append("</table>")
        parts.append(f'<div class="wrap">{"".join(out)}</div>')
        if last_row > rows or last_column > columns:
            parts.append('<p class="more">Some rows or columns of this sheet are not shown.</p>')
    return "\n".join(parts)


# ------------------------------------------------------------------ CSV
def _csv(data):
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    out, more = ["<table>"], False
    for index, row in enumerate(csv.reader(io.StringIO(text), dialect)):
        if index >= MAX_ROWS:
            more = True
            break
        out.append("<tr>" + "".join(f"<td>{_e(value)}</td>" for value in row[:MAX_COLUMNS]) + "</tr>")
    out.append("</table>")
    return f'<div class="wrap">{"".join(out)}</div>' + ('<p class="more">More rows are not shown.</p>' if more else "")
