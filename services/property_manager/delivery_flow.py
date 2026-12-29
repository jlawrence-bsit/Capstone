"""Delivery and Acquisition: the steps from the uploaded documents to a verified delivery.

Delivery stage
  1. The Notice of Delivery and the Expected Items List are uploaded (PDF, Excel, JPG or PNG; a document may have several
     pages). They are kept, unchanged, in uploads/delivery_pending/<token> until the record is saved (hold()).
  2. They are read (services/delivery_reading) and the officer reviews and corrects what was read (parse_record()).
  3. Saving creates the Delivery Record (create_record()): its notice details (notice_fields, JSONB: any label the
     notice uses), its expected items (with every other column of their row in details, JSONB, and the cells as read),
     and the original files (delivery_documents, with what was read and what the officer corrected).

Acquisition stage
  4. The Delivered Items List is uploaded for an existing record, read and reviewed the same way.
  5. It is compared with the items still expected (services/delivery_compare) and shown side by side.
  6. Confirming saves the acquisition (confirm_acquisition()): the findings, the comparison as it was confirmed, each
     delivered row and the expected item it matched, the officer's remarks, reason and follow-up, the original files,
     and a RECEIVED delivery transaction for what was received, so the delivery status and progress follow on their
     own (services/property_manager/delivery.py). An item is never received beyond its quantity: anything more is recorded as excess.

Nothing here commits: the caller does.
"""

import json
import re
import shutil
import time
import uuid
from datetime import date
from pathlib import Path

from flask import current_app
from sqlalchemy import func

from database.connection import db
from database.models import (DeliveryAcquisition, DeliveryDocument, DeliveryItem, DeliveryReceivedRow, DeliveryRecord,
                             DeliveryTransaction)
from services.shared import audit, listing
from services.property_manager import delivery as rules
from services.property_manager import delivery_compare as compare_lists
from services.property_manager import delivery_reading as reading

PENDING_SECONDS = 3 * 60 * 60  # an upload left on the review page is removed after this
MAX_ITEMS = reading.MAX_ITEMS
MAX_FIELDS = 40
KINDS = {"NOTICE": "Notice of Delivery", "EXPECTED_LIST": "Expected Items List", "DELIVERED_LIST": "Delivered Items List"}
ACQUISITION_STATUSES = {"AWAITING": "Awaiting Acquisition", "VERIFIED": "Verified", "DISCREPANCY": "With Discrepancy"}
ACQUISITION_CLASSES = {"AWAITING": "dstatus-pending", "VERIFIED": "dstatus-delivered", "DISCREPANCY": "dstatus-discrepancy"}
MATCH_LABELS = {"MATCH": "Complete", "SHORT": "Incomplete", "OVER": "Excess", "DIFFERENT": "Item discrepancy",
                "EXCESS": "Not expected", "MISSING": "Not delivered"}
_TOKEN = re.compile(r"^[0-9a-f]{32}$")


def acquisition_label(status):
    return ACQUISITION_STATUSES.get(status, "")


def acquisition_class(status):
    return ACQUISITION_CLASSES.get(status, "dstatus-pending")


# ------------------------------------------------------------------ uploads kept until the record is saved
def _pending_root():
    return Path(current_app.root_path) / "uploads" / "delivery_pending"


def documents_directory():
    return Path(current_app.root_path) / "uploads" / "delivery_documents"


def _clean_up():
    root = _pending_root()
    if not root.is_dir():
        return
    for folder in root.iterdir():
        try:
            if folder.is_dir() and time.time() - folder.stat().st_mtime > PENDING_SECONDS:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            continue


def hold(user_id, kind, groups, record_id=None):
    """Keep checked uploads until they are saved: groups is {document kind: [(name, bytes), ...]}. Returns the token."""
    _clean_up()
    token = uuid.uuid4().hex
    folder = _pending_root() / token
    folder.mkdir(parents=True)
    files = []
    for group, uploads in groups.items():
        for name, data in uploads:
            stored = f"{len(files) + 1}.{reading.extension_of(name)}"
            (folder / stored).write_bytes(data)
            files.append({"group": group, "name": name[-255:], "stored": stored, "size": len(data)})
    _write(folder, {"user": user_id, "kind": kind, "record": record_id, "files": files, "readings": {}})
    return token


def add_group(meta, group, uploads):
    """Put (or replace) one document of a kept upload: its earlier pages and reading are removed, the new pages are
    kept unread. Saves the meta."""
    earlier = [f["name"] for f in meta["files"] if f["group"] == group]
    if earlier:  # what it replaces, for the record's history
        meta.setdefault("history", []).append({
            "group": group, "files": earlier, "replaced_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "properly_read": group in meta["readings"] and not meta.get("problems", {}).get(group)})
    drop_group(meta, group, save=False)
    folder = _pending_root() / meta["token"]
    for name, data in uploads:
        stored = f"{uuid.uuid4().hex[:12]}.{reading.extension_of(name)}"
        (folder / stored).write_bytes(data)
        meta["files"].append({"group": group, "name": name[-255:], "stored": stored, "size": len(data)})
    keep(meta)


def drop_group(meta, group, save=True):
    """Remove one document (its pages and reading) from a kept upload."""
    folder = _pending_root() / meta["token"]
    for f in [f for f in meta["files"] if f["group"] == group]:
        try:
            (folder / Path(f["stored"]).name).unlink(missing_ok=True)
        except OSError:
            pass
    meta["files"] = [f for f in meta["files"] if f["group"] != group]
    meta["readings"].pop(group, None)
    if save:
        keep(meta)


def keep_draft(meta, group, form):
    """What was typed on the review page (the expected date and the remarks), kept when a document is uploaded."""
    meta["draft"] = {"expected_date": form.get("expected_date", "")[:10], "remarks": form.get("remarks", "")[:2000]}


def drop_unread(meta):
    """Remove the documents not read (a locked PDF left locked, a file that could not be read)."""
    for group in {f["group"] for f in meta["files"]} - set(meta["readings"]):
        drop_group(meta, group, save=False)
    keep(meta)


def _write(folder, meta):
    (folder / "meta.json").write_text(json.dumps(meta, default=str), encoding="utf-8")


def load(user_id, kind, token, record_id=None):
    """The kept upload (its meta), or None when it is not this user's, has expired or does not exist."""
    if not _TOKEN.match(token or ""):
        return None
    folder = _pending_root() / token
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        if time.time() - folder.stat().st_mtime > PENDING_SECONDS:
            return None
    except (OSError, ValueError):
        return None
    if meta.get("user") != user_id or meta.get("kind") != kind or meta.get("record") != record_id:
        return None
    meta["token"] = token
    return meta


def keep(meta):
    folder = _pending_root() / meta["token"]
    _write(folder, {k: v for k, v in meta.items() if k != "token"})


def discard(token):
    if _TOKEN.match(token or ""):
        shutil.rmtree(_pending_root() / token, ignore_errors=True)


def pending_path(meta, number):
    """The path of the number-th kept file (from 1), or None."""
    files = meta.get("files", [])
    if not 1 <= number <= len(files):
        return None
    path = _pending_root() / meta["token"] / Path(files[number - 1]["stored"]).name
    return path if path.is_file() else None


def group_files(meta, group):
    folder = _pending_root() / meta["token"]
    return [(f["name"], (folder / f["stored"]).read_bytes()) for f in meta["files"] if f["group"] == group]


def read_groups(meta, password=None, passwords=None):
    """Read every document of the upload that is not read yet. passwords: {group: [password per file]}, as each locked
    file was unlocked when it was chosen; used only here, never kept. Raises pdf_password.PasswordRequired or
    delivery_reading.ReadError (with the document named)."""
    for group in dict.fromkeys(f["group"] for f in meta["files"]):
        if group in meta["readings"]:
            continue
        try:
            found = reading.read(group_files(meta, group), password, (passwords or {}).get(group))
        except reading.ReadError as error:
            if meta.get("kind") != "delivery":
                raise reading.ReadError(f"{KINDS[group]}: {error}") from None
            # kept, shown as not properly read, to be uploaded again
            found = {"method": "nothing read", "tables": [], "lines": [], "ocr": False, "error": str(error)}
        meta["readings"][group] = found
    return meta


# ------------------------------------------------------------------ review of the record (delivery stage)
def extracted_record(meta):
    """What was read for a new record: {fields, items, headings, unused, methods}."""
    readings = meta["readings"]
    notice = readings.get("NOTICE", {"tables": [], "lines": []})
    fields = reading.notice_fields(notice)
    listed = readings.get("EXPECTED_LIST")
    if listed:  # the list's own heading may carry details the notice did not show
        for extra in reading.notice_fields(listed):
            same = next((f for f in fields if f["key"] and f["key"] == extra["key"]), None)
            if extra["key"] and extra["value"] and same is not None and not same["value"]:
                same.update(extra)
    found = reading.item_rows(listed) if listed else {"rows": []}
    if not found["rows"]:
        found = reading.item_rows(notice)
    return {"fields": fields, "items": found["rows"], "headings": found.get("headings", []),
            "columns": found.get("columns") or [dict(c) for c in reading.DEFAULT_COLUMNS],
            "unused": found.get("unused", []), "too_many": found.get("too_many", False),
            "methods": {g: r.get("method") for g, r in readings.items()}}


def record_values(extracted):
    """The review form, filled with what was read."""
    delivery_date = next((reading.parse_date(f["value"]) for f in extracted["fields"]
                          if f["key"] == "delivery_date" and f["value"]), None)
    return {
        "fields": [{**f, "read": f["value"]} for f in extracted["fields"]],
        "expected_date": delivery_date.isoformat() if delivery_date else "", "remarks": "",
        "items": [_item_value(f"r{n}", row) for n, row in enumerate(extracted["items"])],
        "columns": [dict(c) for c in extracted.get("columns") or reading.DEFAULT_COLUMNS],
    }


def review_values(meta, extracted):
    """The review page of a kept upload: what was read (it cannot be changed), with the date and the remarks typed."""
    values = record_values(extracted)
    draft = meta.get("draft") or {}
    if draft.get("expected_date"):
        values["expected_date"] = draft["expected_date"]
    values["remarks"] = draft.get("remarks", values["remarks"])
    return values


def problems(meta, extracted):
    """{document: why it was not properly read} for the documents of a new delivery. What is read cannot be changed,
    so a document that was not properly read must be uploaded again."""
    found = {}
    readings = meta["readings"]
    notice = readings.get("NOTICE")
    if notice is not None:
        found["NOTICE"] = notice.get("error") or reading.notice_problem(extracted["fields"])
    listed = readings.get("EXPECTED_LIST")
    if listed is not None:
        found["EXPECTED_LIST"] = listed.get("error") or reading.items_problem(reading.item_rows(listed)["rows"])
    elif notice is not None and not notice.get("error") and extracted["items"]:
        problem = reading.items_problem(extracted["items"])  # the items on the notice itself
        if problem:
            found["NOTICE"] = found["NOTICE"] or problem
    return {group: problem for group, problem in found.items() if problem}


def imported_form(values, form):
    """The review form as saved: what was read (never what is posted: it cannot be changed). The remarks are added on
    the record's page."""
    from werkzeug.datastructures import MultiDict
    saved = MultiDict()
    for f in values["fields"]:
        for name in ("key", "label", "value", "read", "place"):
            saved.add(f"field_{name}", f.get(name) if f.get(name) is not None else "")
        saved.add("field_review", "1" if f.get("review") else "")
    for column in values["columns"]:
        saved.add("item_layout", column["key"] or "")
        saved.add("item_col", column["label"])
    for row in values["items"]:
        for name in ("key", "no", "description", "quantity", "unit"):
            saved.add(f"item_{name}", row[name] if row[name] is not None else "")
        saved.add("item_review", "1" if row.get("review") else "")
        for column in values["columns"]:
            if not column["key"]:
                saved.add("item_extra", (row.get("details") or {}).get(column["label"], ""))
    saved.add("expected_date", "")  # no longer asked for on the review page
    saved.add("remarks", "")  # added on the record's page, once saved
    saved.add("reviewed", form.get("reviewed", ""))
    return saved


def _item_value(key, row, review=None):
    return {"key": key, "no": row.get("no") or "", "description": row.get("description") or "",
            "quantity": "" if row.get("quantity") is None else str(row["quantity"]), "unit": row.get("unit") or "",
            "details": row.get("details") or {}, "review": row.get("review") if review is None else review,
            "note": row.get("note") or ""}


def values_from_record(record):
    """The review form of a saved record (Edit Details)."""
    return {
        "fields": [{"key": f.get("key"), "label": f.get("label"), "value": f.get("value") or "", "read": f.get("read"),
                    "review": False, "note": "", "place": place_of(f)} for f in record.notice_fields or []],
        "remarks": record.remarks or "", "columns": item_columns(record),
        "expected_date": record.expected_date.isoformat() if record.expected_date else "",
        "items": [{"key": f"i{i.item_id}", "no": i.item_no or "", "description": i.item_name,
                   "quantity": str(i.quantity), "unit": i.unit or "", "details": i.details or {}, "review": False,
                   "note": ""} for i in record.items],
    }


def item_columns(record):
    """The columns of a record's items table (or of an acquisition's Delivered Items List), as on its document; for
    those saved before columns were kept, the usual ones (No. only when a row has one) and the other columns of its
    rows."""
    if record.item_columns:
        return [dict(c) for c in record.item_columns]
    rows = record.items if isinstance(record, DeliveryRecord) else record.rows
    columns = [dict(c) for c in reading.DEFAULT_COLUMNS if c["key"] != "no" or any(r.item_no for r in rows)]
    for item in rows:
        for label in item.details or {}:
            if not any(c["label"] == label and not c["key"] for c in columns):
                columns.append({"key": None, "label": label})
    return columns


def column_value(item, column):
    """What a saved item has in a column of its table."""
    key = column.get("key")
    if key == "description":
        return item.item_name if isinstance(item, DeliveryItem) else item.description
    if key == "quantity":
        return "" if item.quantity is None else "{:,}".format(item.quantity)
    if key in ("no", "unit"):
        return getattr(item, "item_no" if key == "no" else "unit") or ""
    return (item.details or {}).get(column.get("label"), "")


def _parse_columns(form, errors, prefix="item"):
    """The columns of an items table as sent: [{key, label}], the usual ones kept even if missing."""
    layout, labels = form.getlist(f"{prefix}_layout"), form.getlist(f"{prefix}_col")
    if not layout:  # a form without the columns (sent before they were kept): the usual ones
        return [dict(c) for c in reading.DEFAULT_COLUMNS]
    columns, seen = [], set()
    for key, label in zip(layout, labels):
        key = key if key in reading.STANDARD_KEYS else None
        label = _squash(label, 80)
        if key and any(c["key"] == key for c in columns):
            continue
        if not key:
            if not label:
                errors.append("Give every column of the table a heading.")
                continue
            if reading.plain(label) in seen:
                errors.append(f"The table has two “{label}” columns. Give them different headings.")
                continue
        seen.add(reading.plain(label))
        columns.append({"key": key, "label": label or reading.COLUMN_LABELS[key]})
    for standard in reading.DEFAULT_COLUMNS:
        if standard["key"] != "no" and not any(c["key"] == standard["key"] for c in columns):
            columns.append(dict(standard))
    if len(columns) > reading.MAX_COLUMNS:
        errors.append(f"A table can have at most {reading.MAX_COLUMNS} columns.")
    return columns


def _row_extras(form, prefix, columns, errors):
    """{other column label: value} of each row as sent, in the order of the rows (empty values left out)."""
    extra = [c["label"] for c in columns if not c["key"]]
    count = len(form.getlist(f"{prefix}_key"))
    values = form.getlist(f"{prefix}_extra")
    if len(values) != count * len(extra):
        if extra:
            errors.append("The table could not be read. Reload the page and try again.")
        return [{} for _ in range(count)]
    rows = []
    for n in range(count):
        cells = values[n * len(extra):(n + 1) * len(extra)]
        rows.append({label: _squash(value, reading.MAX_VALUE) for label, value in zip(extra, cells) if value.strip()})
    return rows


def place_of(field):
    """Where a saved detail is shown: as it was read, else the table for the slip's table details."""
    place = field.get("place")
    return place if place in reading.PLACES else "table" if field.get("key") in reading.TABLE_KEYS else "slip"


def _squash(value, longest):
    return " ".join(str(value or "").split())[:longest + 1]


def parse_record(form, sources):
    """Validate the reviewed record. sources: {row key: what was read for it (r<n>) or the saved item (i<id>)}.
    Returns (values, cleaned, errors)."""
    errors = []
    known = {key for key, _, _ in reading.NOTICE_LABELS}
    fields, labels = [], set()
    places = form.getlist("field_place")
    places += ["slip"] * (len(form.getlist("field_key")) - len(places))
    for key, label, value, read, review, place in zip(form.getlist("field_key"), form.getlist("field_label"),
                                                      form.getlist("field_value"), form.getlist("field_read"),
                                                      form.getlist("field_review"), places):
        key = key if key in known else ""
        label, value = _squash(label, 80), _squash(value, reading.MAX_VALUE)
        place = place if place in reading.PLACES else "slip"
        shown = {"key": key, "label": label, "value": value, "read": read or None, "review": review == "1", "note": "",
                 "place": place}
        fields.append(shown)
        if not label and not value:
            continue
        if not label:
            errors.append(f"Enter the label of the detail “{value[:40]}”.")
        elif len(label) > 80:
            errors.append(f"The label “{label[:40]}…” can be at most 80 characters.")
        if len(value) > reading.MAX_VALUE:
            errors.append(f"{label}: at most {reading.MAX_VALUE} characters.")
        if label and reading.plain(label) in labels:
            errors.append(f"“{label}” is listed more than once.")
        labels.add(reading.plain(label))
    if len(fields) > MAX_FIELDS:
        errors.append(f"A notice can have at most {MAX_FIELDS} details.")

    values = {"fields": fields, "expected_date": (form.get("expected_date") or "").strip(),
              "remarks": (form.get("remarks") or "").strip()}
    expected = None
    if values["expected_date"]:
        expected = listing.iso_date(values["expected_date"])
        if expected is None:
            errors.append("Enter a valid Expected Delivery Date.")
    if len(values["remarks"]) > 2000:
        errors.append("Remarks can be at most 2,000 characters.")

    columns = _parse_columns(form, errors)
    values["columns"] = columns
    items, shown = _parse_rows(form, "item", sources, errors, minimum=1,
                               extras=_row_extras(form, "item", columns, errors))
    values["items"] = shown
    if not items:
        errors.append("The record needs at least one expected item. Add the items if none were read.")
    if any(f["review"] for f in fields) or any(i["review"] for i in shown):
        if form.get("reviewed") != "1":
            errors.append("Check the highlighted values against the documents, then tick the box below them.")
    if errors:
        return values, None, errors
    return values, {"fields": [f for f in fields if f["label"] and f["value"]], "columns": columns,
                    "expected_date": expected, "remarks": values["remarks"] or None, "items": items}, []


def _parse_rows(form, prefix, sources, errors, minimum, extras=None):
    """The rows of an items table of the review form: (cleaned rows, rows to show again). extras: the other columns
    of each row as typed (the expected items); otherwise the row keeps the other columns it was read with."""
    columns = [form.getlist(f"{prefix}_{name}") for name in ("key", "no", "description", "quantity", "unit", "review")]
    matches = form.getlist(f"{prefix}_match")
    matches += [""] * (len(columns[0]) - len(matches))
    rows, shown, seen = [], [], set()
    extras = extras if extras is not None else [None] * len(columns[0])
    for key, no, description, quantity_text, unit, review, match, typed in zip(*columns, matches, extras):
        key, no, description, unit = key[:20], _squash(no, 30), _squash(description, 500), _squash(unit, 30)
        quantity_text = quantity_text.strip()
        if not (no or description or quantity_text or unit or typed):
            continue  # a row that was added but left empty
        source = sources.get(key)
        source_details = (source.get("details") if isinstance(source, dict) else getattr(source, "details", None)) or {}
        if typed is not None:
            source_details = typed
        shown.append({"key": key, "no": no, "description": description, "quantity": quantity_text, "unit": unit,
                      "details": source_details, "review": review == "1", "note": "", "match": match})
        title = f"Row {len(shown)}" + (f" (“{description[:40]}”)" if description else "")
        if not description:
            errors.append(f"{title}: enter the description.")
        elif len(description) > 500:
            errors.append(f"{title}: the description can be at most 500 characters.")
        if len(no) > 30:
            errors.append(f"{title}: the No. can be at most 30 characters.")
        if len(unit) > 30:
            errors.append(f"{title}: the unit can be at most 30 characters.")
        quantity = reading.whole_number(quantity_text)
        if quantity is None or not minimum <= quantity <= rules.MAX_QUANTITY:
            errors.append(f"{title}: enter a quantity from {minimum} to {rules.MAX_QUANTITY:,}.")
            quantity = None
        if key and key in seen:  # rows added by hand have no key
            errors.append("The items table could not be read. Reload the page and try again.")
        seen.add(key)
        rows.append({"key": key, "no": no or None, "description": description, "quantity": quantity, "unit": unit or None,
                     "source": source, "review": review == "1", "details": source_details})
    if len(shown) > MAX_ITEMS:
        errors.append(f"A list can have at most {MAX_ITEMS} rows.")
    return rows, shown


def _corrections(fields, items):
    """What the officer changed from what was read: one line each."""
    changes = []
    for f in fields:
        if f.get("read") is not None and f.get("read") != f["value"]:
            changes.append(f"{f['label']}: “{f['read'] or '(not found)'}” → “{f['value']}”")
        elif f.get("read") is None:
            changes.append(f"{f['label']}: added “{f['value']}”")
    for row in items:
        source = row["source"]
        if not isinstance(source, dict):
            if source is None:
                changes.append(f"added the row “{row['description']}”")
            continue
        before = (source.get("no") or None, source.get("description"), source.get("quantity"), source.get("unit") or None)
        after = (row["no"], row["description"], row["quantity"], row["unit"])
        if before != after:
            changes.append(f"corrected “{source.get('description') or '(empty)'}” to “{row['description']}” "
                           f"({row['quantity']} {row['unit'] or ''})".strip())
    return changes


def _stored_fields(fields):
    return [{"key": f["key"] or None, "label": f["label"], "value": f["value"], "read": f.get("read"),
             "review": bool(f.get("review")), "place": f.get("place") or "slip"} for f in fields]


def _save_documents(record, meta, user, extractions, acquisition=None):
    """Move the kept files to uploads/delivery_documents and list them on the record. Returns the stored names."""
    directory = documents_directory()
    directory.mkdir(parents=True, exist_ok=True)
    folder, stored_names, first = _pending_root() / meta["token"], [], set()
    for f in meta["files"]:
        stored = f"{uuid.uuid4().hex}.{reading.extension_of(f['name'])}"
        shutil.copyfile(folder / f["stored"], directory / stored)
        stored_names.append(stored)
        group = f["group"]
        extraction = extractions.get(group, {}) if group not in first else {"see": "the first file of this document"}
        first.add(group)
        document = DeliveryDocument(kind=group, file_name=f["name"], stored_name=stored, file_size=f["size"],
                                    read_method=(meta["readings"].get(group) or {}).get("method", "")[:60] or None,
                                    extraction=extraction, uploaded_by=user.id)
        record.documents.append(document)
        if acquisition is not None:
            acquisition.documents.append(document)
    return stored_names


def create_record(cleaned, meta, user):
    """Save the reviewed record with its documents. Returns (record, stored file names)."""
    record = DeliveryRecord(
        expected_date=cleaned["expected_date"], remarks=cleaned["remarks"],
        notice_fields=_stored_fields(cleaned["fields"]), item_columns=cleaned["columns"], acquisition_status="AWAITING",
        notice_text="\n".join(l for l in meta["readings"].get("NOTICE", {}).get("lines", []) if l.strip())[:20000] or None,
        created_by=user.id, updated_by=user.id)
    db.session.add(record)
    for row in cleaned["items"]:
        _add_item(record, row, user)
        db.session.flush()  # one at a time, so the items keep their order
    corrections = _corrections(cleaned["fields"], cleaned["items"])
    extracted = extracted_record(meta)
    extractions = {
        group: {"read": reading.describe(found),
                "extracted": ({"fields": extracted["fields"]} if group == "NOTICE" else {"items": extracted["items"]}),
                "corrections": corrections, "reviewed_by": getattr(user, "full_name", None),
                "replaced": [h for h in meta.get("history", []) if h["group"] == group]}
        for group, found in meta["readings"].items()}
    stored = _save_documents(record, meta, user, extractions)
    audit.log_event("PROCUREMENT_DELIVERY_RECORD_CREATED", category="USER", remarks=(
        f"Added the delivery record {rules.archive_label(record)} from the "
        f"{' and '.join(KINDS[g] for g in meta['readings'])}: {len(record.items)} expected item"
        f"{'s' if len(record.items) != 1 else ''}; {len(corrections)} correction{'s' if len(corrections) != 1 else ''} "
        f"to what was read" + (f" ({'; '.join(corrections)})" if corrections else ""))[:4000])
    return record, stored


def _add_item(record, row, user):
    source = row["source"] if isinstance(row["source"], dict) else {}
    item = DeliveryItem(item_name=row["description"], quantity=row["quantity"], unit=row["unit"], item_no=row["no"],
                        details=row.get("details") or {}, source_cells=source.get("cells"),
                        needs_review=bool(row["review"]), delivered_quantity=0, created_by=user.id, updated_by=user.id)
    record.items.append(item)
    return item


def update_remarks(record, remarks, user):
    """The officer's remarks on a record (what was read from its documents cannot be changed). Returns True when
    they changed."""
    remarks = str(remarks or "").strip()[:2000] or None
    if remarks == record.remarks:
        return False
    record.remarks = remarks
    rules._touch(record, user)
    audit.log_event("PROCUREMENT_DELIVERY_RECORD_UPDATED", category="USER",
                    remarks=f"Updated the delivery record {rules.archive_label(record)}: Remarks")
    return True


def editable(record):
    """Notice details and expected items can be corrected until the first acquisition."""
    return record.from_documents and not record.acquisitions and not any(i.delivered_quantity for i in record.items)


def update_record(record, cleaned, user):
    """Save Edit Details. Returns whether anything changed."""
    changes = []
    fields = _stored_fields(cleaned["fields"])
    if fields != (record.notice_fields or []):
        changes.append("notice details")
        record.notice_fields = fields
    if cleaned["columns"] != item_columns(record):
        changes.append("items table columns")
        record.item_columns = cleaned["columns"]
    for key, label in (("expected_date", "Expected Delivery Date"), ("remarks", "Remarks")):
        if getattr(record, key) != cleaned[key]:
            changes.append(label)
            setattr(record, key, cleaned[key])
    kept = set()
    for row in cleaned["items"]:
        item = row["source"] if isinstance(row["source"], DeliveryItem) else None
        if item is None:
            item = _add_item(record, {**row, "source": None}, user)
            changes.append(f"added {row['description']}")
        elif ((item.item_no, item.item_name, item.quantity, item.unit, item.details or {})
              != (row["no"], row["description"], row["quantity"], row["unit"], row.get("details") or {})):
            changes.append(f"changed {item.item_name} to {row['description']} ({row['quantity']} {row['unit'] or ''})".strip())
            item.item_no, item.item_name, item.quantity, item.unit = row["no"], row["description"], row["quantity"], row["unit"]
            item.details = row.get("details") or {}
            item.updated_by, item.updated_at = user.id, func.now()
        db.session.flush()
        kept.add(item.item_id)
    for item in [i for i in record.items if i.item_id not in kept]:
        changes.append(f"removed {item.item_name}")
        record.items.remove(item)
    if changes:
        rules._touch(record, user)
        audit.log_event("PROCUREMENT_DELIVERY_RECORD_UPDATED", category="USER",
                        remarks=f"Updated the delivery record {rules.archive_label(record)}: {'; '.join(changes)}"[:4000])
    return bool(changes)


# ------------------------------------------------------------------ acquisition
def expected_items(record):
    return [{"id": i.item_id, "no": i.item_no or "", "description": i.item_name, "quantity": i.quantity,
             "unit": i.unit or "", "outstanding": i.remaining_quantity} for i in record.items]


def extracted_delivered(meta):
    return reading.item_rows(meta["readings"]["DELIVERED_LIST"])


def acquisition_values(found):
    return {"rows": [{**_item_value(f"r{n}", row), "match": ""} for n, row in enumerate(found["rows"])],
            "columns": [dict(c) for c in found.get("columns") or reading.DEFAULT_COLUMNS],
            "delivery_date": rules.today().isoformat(), "remarks": "", "discrepancy_reason": "", "follow_up": ""}


def parse_acquisition(form, record, sources):
    """Validate the reviewed Delivered Items List. Returns (values, rows, manual, errors): manual is {row index:
    expected item id, or 0 for "not on the expected list"}."""
    errors = []
    columns = _parse_columns(form, errors, "row")
    rows, shown = _parse_rows(form, "row", sources, errors, minimum=0, extras=_row_extras(form, "row", columns, errors))
    ids = {i.item_id for i in record.items}
    manual = {}
    for index, row in enumerate(shown):  # "Match to": "" automatic, "0" not on the expected list, or an item id
        chosen = row["match"]
        row["match"] = chosen if chosen in ("", "0") or (chosen.isdigit() and int(chosen) in ids) else ""
        if row["match"]:
            manual[index] = int(row["match"])
    if not rows:
        errors.append("The Delivered Items List needs at least one row. Add the rows if none were read.")
    values = {"rows": shown, "columns": columns, "delivery_date": (form.get("delivery_date") or "").strip(),
              "remarks": (form.get("remarks") or "").strip(), "discrepancy_reason": (form.get("discrepancy_reason") or "").strip(),
              "follow_up": (form.get("follow_up") or "").strip()}
    on = listing.iso_date(values["delivery_date"])
    if on is None:
        errors.append("Enter the Delivery Date.")
    elif on > rules.today():
        errors.append("The Delivery Date cannot be in the future.")
    for key, label in (("remarks", "Remarks"), ("discrepancy_reason", "Reason for the discrepancy"),
                       ("follow_up", "Follow-up actions")):
        if len(values[key]) > 2000:
            errors.append(f"{label} can be at most 2,000 characters.")
    if any(r["review"] for r in shown) and form.get("reviewed") != "1" and form.get("action") == "confirm":
        errors.append("Check the highlighted rows, then tick “I checked the highlighted rows”.")
    values["date"] = on
    return values, rows, manual, errors


def run_comparison(record, rows, manual):
    delivered = [{"no": r["no"] or "", "description": r["description"], "quantity": r["quantity"] or 0, "unit": r["unit"] or ""}
                 for r in rows]
    return compare_lists.compare(expected_items(record), delivered, manual)


def _snapshot(comparison):
    """The comparison as it was confirmed, kept with the acquisition."""
    return {"summary": comparison["summary"], "rows": [
        {"status": r["status"], "label": r["label"], "note": r["note"], "score": r["score"],
         "delivered": r["delivered"], "expected": r["expected"]} for r in comparison["rows"]]}


def confirm_acquisition(record, values, rows, comparison, meta, user):
    """Save the verified delivery. Returns (acquisition, stored file names)."""
    acquisition = DeliveryAcquisition(
        result=comparison["result"], findings=comparison["findings"], comparison=_snapshot(comparison),
        delivery_date=values["date"], remarks=values["remarks"] or None,
        discrepancy_reason=values["discrepancy_reason"] or None, follow_up=values["follow_up"] or None,
        confirmed_by=user.id, confirmed_by_name=getattr(user, "full_name", None),
        item_columns=values.get("columns") or [dict(c) for c in reading.DEFAULT_COLUMNS])
    record.acquisitions.append(acquisition)
    db.session.flush()
    by_index = {r["index"]: r for r in comparison["rows"] if r["index"] is not None}
    items = {i.item_id: i for i in record.items}
    received = []
    for position, row in enumerate(rows):
        result = by_index.get(position, {})
        expected = result.get("expected") or {}
        source = row["source"] if isinstance(row["source"], dict) else {}
        acquisition.rows.append(DeliveryReceivedRow(
            position=position + 1, item_no=row["no"], description=row["description"], quantity=row["quantity"],
            unit=row["unit"], details=row.get("details") or {}, source_cells=source.get("cells"),
            needs_review=bool(row["review"]), matched_item_id=expected.get("id"), match=result.get("status"),
            note=result.get("note") or None))
        item = items.get(expected.get("id"))
        if item is not None and result.get("status") in ("MATCH", "SHORT", "OVER"):
            quantity = min(row["quantity"] or 0, item.remaining_quantity)
            if quantity > 0:
                item.delivered_quantity += quantity
                db.session.add(DeliveryTransaction(
                    item_id=item.item_id, action="RECEIVED", quantity=quantity, delivered_total=item.delivered_quantity,
                    delivery_date=values["date"], remarks=values["remarks"] or None, acquisition_id=acquisition.acquisition_id,
                    receiving_office="Supply and Property Office", created_by=user.id,
                    created_by_name=getattr(user, "full_name", None)))
                db.session.flush()
                received.append(f"{quantity:,} {item.unit or ''} of {item.item_name}".replace("  ", " "))
    found = extracted_delivered(meta)
    corrections = _corrections([], rows)
    stored = _save_documents(record, meta, user, {"DELIVERED_LIST": {
        "read": reading.describe(meta["readings"]["DELIVERED_LIST"]), "extracted": {"items": found["rows"]},
        "corrections": corrections, "reviewed_by": getattr(user, "full_name", None)}}, acquisition)
    record.acquisition_status = "VERIFIED" if comparison["result"] == "COMPLETE" else "DISCREPANCY"
    rules._touch(record, user)
    summary = comparison["summary"]
    audit.log_event("PROCUREMENT_DELIVERY_RECEIVED", category="USER", remarks=(
        f"Acquisition of {rules.archive_label(record)} on {values['date'].strftime('%b %d, %Y')}: "
        f"{', '.join(comparison['finding_labels']) or 'complete'}; {summary['percent']}% of the expected quantity "
        f"accounted for" + (f"; received {', '.join(received)}" if received else "")
        + f"; delivery status {rules.status_label(record.status)}"
        + (f"; {len(corrections)} correction{'s' if len(corrections) != 1 else ''} to what was read" if corrections else ""))[:4000])
    return acquisition, stored


def document_files(record):
    return [d.stored_name for d in record.documents]


def today_iso():
    return date.today().isoformat()
