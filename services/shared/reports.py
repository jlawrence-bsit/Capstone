"""CSV and XLSX report downloads shared by every panel that exports records."""
import csv
import io
import re
from datetime import datetime

from flask import Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

MAX_ROWS = 50_000
FORMATS = ("csv", "xlsx")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value):
    """Neutralise spreadsheet formula injection and normalise values."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def _stem(name):
    return re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-").lower() or "report"


def build_report(fmt, *, title, stem, columns, rows, filters, generated_by, generated_at):
    """Return a download Response. `rows` is an iterable of sequences matching `columns`."""
    fmt = fmt if fmt in FORMATS else "csv"
    data = [[safe_cell(cell) for cell in row] for row in rows]
    stamp = generated_at.strftime("%Y%m%d-%H%M%S")
    filename = f"{_stem(stem)}-{stamp}.{fmt}"

    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(columns)
        writer.writerows(data)
        body = "\ufeff" + buffer.getvalue()  # BOM so Excel opens UTF-8 correctly
        response = Response(body, mimetype="text/csv; charset=utf-8")
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "Report"[:31]
        ws.append([title])
        ws["A1"].font = Font(bold=True, size=14)
        ws.append([f"Generated {generated_at.strftime('%Y-%m-%d %H:%M:%S')} by {generated_by}"])
        ws.append([f"Records: {len(data)}"])
        for label, value in filters:
            ws.append([f"{label}: {value}"])
        ws.append([])
        header_row = ws.max_row + 1
        ws.append(list(columns))
        for cell in ws[header_row]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="000034")
            cell.alignment = Alignment(vertical="center")
        for row in data:
            ws.append(row)
        ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
        if data:
            ws.auto_filter.ref = f"A{header_row}:{get_column_letter(len(columns))}{header_row + len(data)}"
        for index, name in enumerate(columns, start=1):
            longest = max([len(str(name))] + [len(str(r[index - 1])) for r in data[:500]])
            ws.column_dimensions[get_column_letter(index)].width = min(max(12, longest + 2), 60)
        out = io.BytesIO()
        wb.save(out)
        response = Response(out.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
