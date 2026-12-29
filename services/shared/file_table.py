"""The whole contents of a kept Excel, CSV or PDF file as tables, one for each sheet, to show in a page."""
from functools import lru_cache
from pathlib import Path

from flask import current_app

from services.lab_custodian import asset_imports, it_assets
from services.lab_custodian.it_assets import ImportError_


def read(path):
    """([{"name", "lines", "headers", "rows"}], None), or ([], why it cannot be shown). lines: what the sheet says above
    its headings. The kept files never change, so each is read once."""
    try:
        return _read(str(path)), None
    except ImportError_ as error:
        return [], str(error)
    except Exception:  # noqa: BLE001 - the page still shows its details and the download
        current_app.logger.exception("A kept file could not be shown as a table.")
        return [], "This file cannot be shown here. Download it to open it."


@lru_cache(maxsize=8)
def _read(path):
    path, name, source = Path(path), "The file", ""
    body, kind = path.read_bytes(), path.suffix.lower()
    if kind == ".pdf":
        grids, source = asset_imports._pdf_grids(name, body, scans=False)
    elif kind == ".csv":
        grids = [it_assets._csv_grid(body, name)]
    elif body.startswith(b"PK"):
        grids = list(it_assets._xlsx_grids(body, name))
    else:
        grids = asset_imports._xls_grids(name, body)
    found = [table for table in (table_of(sheet, grid) for sheet, grid in grids) if table]
    if not found:
        raise ImportError_("This file has no records to show.")
    if "scan" in source:
        found[0]["lines"].append("Pages without text are not shown. Download the file to see them.")
    return found


def table_of(sheet, grid):
    """One sheet: every row that has something in it, without the columns that are empty all the way down."""
    grid = [[asset_imports.cell_text(cell) for cell in row] for row in grid]
    if not any(any(row) for row in grid):
        return None
    # The headings: the first of the top rows with the most cells that have letters (numbers are records).
    scores = [sum(any(ch.isalpha() for ch in cell) for cell in row) for row in grid[:it_assets.HEADER_SEARCH_ROWS]]
    head = scores.index(max(scores)) if max(scores) else -1
    width = max(len(row) for row in grid)
    rows = [row + [""] * (width - len(row)) for row in grid[head + 1:] if any(row)]
    named = (grid[head] if head >= 0 else []) + [""] * width
    used = [at for at in range(width) if named[at] or any(row[at] for row in rows)]
    # Titles start at the first column; a lone word over another column is not one.
    lines = [" ".join(cell for cell in row if cell) for row in grid[:max(head, 0)] if any(row[:used[0] + 1])]
    return {"name": sheet, "lines": [line for line in lines if line.lower() != sheet.lower()],
            "headers": [named[at] or f"Column {it_assets._letter(at)}" for at in used], "rows": [[row[at] for at in used] for row in rows]}
