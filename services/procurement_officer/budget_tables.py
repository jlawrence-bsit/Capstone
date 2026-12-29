"""The DETAILED BUDGETARY REQUIREMENTS of a proposal's document, shown on the proposal's page as spreadsheets: its
PROCUREMENT and NON-PROCUREMENT tables.

The file is read with the readers of services/shared/proposal_import.py (PDF tables; scans with Tesseract). Unlike Import
from Proposal, which takes only the procurement items in fixed fields, this keeps the table as the file has it: its own
columns in its own order, its merged cells and its wording. Nothing is corrected; when the amounts do not add up to the
grand total written in the file, the page says so.

  * The table goes on over several pages: the form's heading, repeated on every page, is left out, and a row cut in two by
    the end of a page is put together again.
  * Reading takes seconds (minutes for a scan), so what was read is kept in instance/budget_tables, named after the
    contents of the file. It can be deleted at any time: the file is then read again. Nothing is saved in the database.
  * A password-protected PDF is read with its password (services/shared/pdf_password.py), asked for on the page. Neither the
    password nor what was read is kept, so the file stays protected and the password is asked for again next time.
"""
import hashlib
import json
import os
import re
import threading
from decimal import Decimal
from pathlib import Path

from flask import current_app

from services.shared import pdf_password
from services.shared import proposal_import as reader

VERSION = 1  # raise it when the reading changes: files are then read again
NAMES = {"PROCUREMENT": "Procurement", "NON-PROCUREMENT": "Non-Procurement"}
GRAND_TOTAL = re.compile(r"grand\s+total\b|total\s+budgetary\s+requirement", re.I)
NEXT_PART = re.compile(r"[A-Z]\s*\.\s+[A-Z][A-Z /&,-]{5,}")  # "F. PROJECT MANAGEMENT": the budget is over
_reading = threading.Lock()  # the same scan opened twice is read once


# ------------------------------------------------------------------ what the page asks for
def saved(path):
    """What was read from the file before, or None when it is not read yet."""
    try:
        return json.loads(_store(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read(path, name, password=None):
    """{"sections": [...], "grand_total", "notes", "message"}: read once, then kept. `message` says why there is no table;
    "locked" is there when the PDF needs its password ("wrong": the one given is incorrect)."""
    with _reading:
        known = saved(path)
        if known is not None:
            return known
        protected = False
        try:
            data = Path(path).read_bytes()
            if reader.extension_of(name) == "pdf":
                opened = pdf_password.unlock(data, password)
                protected, data = opened is not data, opened
            method, stream = reader.read_rows([(name, data)])
            result = tables(stream)
            if "OCR" in method and result["sections"]:
                result["notes"].insert(0, "Read from a scanned copy. Check it against the document.")
        except pdf_password.PasswordRequired as locked:
            return {**_nothing("This document is password-protected. Enter its password to see its tables."),
                    "locked": True, "wrong": locked.wrong}
        except reader.MissingDependency as error:
            return _nothing(f"The tables cannot be read on this computer: {error}")
        except reader.ProposalError as error:
            result = _nothing(f"The tables cannot be read: {error}")
        except Exception:  # noqa: BLE001 - a damaged file must not break the page
            current_app.logger.exception("Unable to read the budget tables of a proposal document.")
            return _nothing("The tables of this document cannot be read.")
        if not protected:
            _keep(path, result)
        return result


def _nothing(message):
    return {"sections": [], "grand_total": None, "notes": [], "message": message}


def _store(path):
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return Path(current_app.instance_path) / "budget_tables" / f"{digest}-{VERSION}.json"


def _keep(path, result):
    try:
        target = _store(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        unfinished = target.with_suffix(".tmp")
        unfinished.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        os.replace(unfinished, target)
    except OSError:
        current_app.logger.warning("The budget tables that were read could not be kept.", exc_info=True)


# ------------------------------------------------------------------ from the rows of the file to the tables
def tables(stream):
    """stream: [(row, meta)] in reading order (services/shared/proposal_import.py)."""
    labels, keys, sections, current = None, {}, [], None
    before, grand_total, gap = set(), None, False
    for row, meta in stream:
        texts = [reader._text(cell) for cell in row]
        if not any(texts) and not any(cell is reader.UP for cell in row):
            continue
        paragraph = meta.get("kind") == "paragraph"
        if labels is None or paragraph:
            found = None if paragraph else reader._header(row)
            if found:
                labels, keys = texts, found
            elif labels is None:
                before.add(tuple(texts))  # the form's heading, which later pages repeat
            else:
                if current and tuple(texts) not in before and NEXT_PART.match(" ".join(texts)):
                    break
                gap = True
            continue
        if tuple(texts) in before:
            gap = True
            continue
        if reader._header(row):  # repeated on the next page
            continue
        heading = reader._section(row)
        if heading:
            current = next((s for s in sections if s["name"] == NAMES[heading]), None)
            if current is None:
                current = {"name": NAMES[heading], "raw": []}
                sections.append(current)
            gap = False
            continue
        if GRAND_TOTAL.match(next((t for t in texts if t), "")):
            grand_total = next((t for t in reversed(texts) if reader._amount(t) is not None), None)
            break
        if len(row) != len(labels):  # another table
            gap = True
            continue
        if current is None:  # a budget without the two headings
            current = {"name": "Items", "raw": []}
            sections.append(current)
        cells = [cell if cell is reader.UP or cell is reader.LEFT else _lines(cell, i in _numeric(keys))
                 for i, cell in enumerate(row)]
        if gap and current["raw"] and _rest_of_a_row(cells, keys):
            _join(current["raw"][-1], cells, _numeric(keys))
        else:
            current["raw"].append(cells)
        gap = False
    if labels is None:
        return _nothing("No Procurement or Non-Procurement table was found in this document.")
    shown = [_section(s, labels, keys) for s in sections if s["raw"]]
    if not shown:
        return _nothing("The Procurement and Non-Procurement tables of this document have no items.")
    notes, written, sums = [], reader._amount(grand_total), [s.pop("sum") for s in shown]
    if written is not None and None not in sums and sum(map(Decimal, sums)) != written:
        notes.append(f"The items add up to {reader._show(sum(map(Decimal, sums)))}, but the grand total in the document is "
                     f"{reader._show(written)}.")
    return {"sections": shown, "grand_total": grand_total, "notes": notes, "message": ""}


def _numeric(keys):
    return [keys[key] for key in reader.NUMERIC if key in keys]


def _lines(cell, numeric):
    """The text without the line breaks of a narrow column. In a number column that holds words ("1st Place - 5,000.00"),
    each line that says something of its own stays a line."""
    text = ""
    for line in (" ".join(part.split()) for part in str(cell or "").splitlines()):
        if not line:
            continue
        if not text:
            text = line
        elif re.search(r"\d-$|\w-$", text) and not numeric:  # "3000-2-3-06-" + "026-006"
            text += line
        else:
            text += ("\n" if numeric and not re.search(r"[-\u2013\u2014:]$", text) else " ") + line
    return text


def _rest_of_a_row(cells, keys):
    """After a new page: the row has no item, quantity or total of its own, so it is the rest of the last row, or it has
    only the rest of the item's name."""
    filled = {i for i, cell in enumerate(cells) if isinstance(cell, str) and cell}
    own = {keys[key] for key in ("qty", "unit", "total") if key in keys}
    first = keys["particulars"]
    if not filled or filled & own or reader.TOTAL_ROW.match(cells[first] if first in filled else ""):
        return False
    if first in filled:
        return filled == {first} and not reader.CATEGORY_HEADING.fullmatch(cells[first])
    return not (keys.get("category", -1) in filled or 0 in filled)


def _join(row, rest, numeric):
    for i, cell in enumerate(rest):
        if isinstance(cell, str) and cell:
            row[i] = f"{row[i]}{chr(10) if i in numeric else ' '}{cell}" if isinstance(row[i], str) and row[i] else cell


def _section(section, labels, keys):
    """The rows as cells to show: {text, rows, columns, number}; columns without a heading or any text are left out."""
    raw = section["raw"]
    kept = [i for i, label in enumerate(labels) if label or any(isinstance(r[i], str) and r[i] for r in raw)]
    first_item = keys["particulars"]
    columns = [{"label": labels[i] or ("Category" if i < first_item else ""), "number": i in _numeric(keys),
                "key": next((k for k, at in keys.items() if at == i), "")} for i in kept]
    rows, owners, amounts, subtotal = [], {}, [], False
    for r in raw:
        cells, filled = [], [i for i, c in enumerate(r) if isinstance(c, str) and c]
        total_row = bool(filled) and bool(reader.TOTAL_ROW.match(r[filled[0]]))
        heading = len(filled) == 1 and (filled[0] < first_item or reader.CATEGORY_HEADING.fullmatch(r[filled[0]])) \
            and not any(c is reader.UP for c in r)
        if heading:  # "A. MOOE" on a row of its own
            rows.append({"kind": "heading", "cells": [{"text": r[filled[0]], "rows": 1, "columns": len(kept), "number": False}]})
            owners = {}
            continue
        for i in kept:
            if r[i] is reader.UP and i in owners:
                if owners[i] is not None:
                    owners[i]["rows"] += 1
                continue
            if r[i] is reader.LEFT and cells and cells[-1]["rows"] == 1 and cells[-1]["at"] + cells[-1]["columns"] == kept.index(i):
                cells[-1]["columns"] += 1
                owners.pop(i, None)
                continue
            cell = {"text": r[i] if isinstance(r[i], str) else "", "rows": 1, "columns": 1, "number": i in _numeric(keys),
                    "at": kept.index(i)}
            cells.append(cell)
            owners[i] = cell
        rows.append({"kind": "total" if total_row else "item", "cells": cells})
        if total_row:
            subtotal = True
        elif "total" in keys and isinstance(r[keys["total"]], str) and r[keys["total"]]:
            amounts.append(reader._amount(r[keys["total"]]))
    for row in rows:
        for cell in row["cells"]:
            cell.pop("at", None)
    added = str(sum(amounts, Decimal(0))) if amounts and None not in amounts else None
    items = sum(1 for row in rows if row["kind"] == "item")
    return {"name": section["name"], "columns": columns, "rows": rows, "items": items, "sum": added,
            "total": f"{Decimal(added):,.2f}" if added is not None and not subtotal else None}
