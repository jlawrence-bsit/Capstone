"""Delivery and Acquisition rules (Supply and Property Officer): delivery records, their items, delivery transactions and the automatic status.

A record is one delivery with many items. One delivery can bring any number of those items and
there can be as many deliveries as it takes (partial deliveries, several batches). It is stored as one transaction per
item, all with the same date, office, remarks and proof; history() puts them together again:
  * An item's delivered quantity is the total of its transactions and can never pass its ordered quantity
    (checked here, and by ck_delivery_item_delivered in the database).
  * The status is never stored or chosen. It follows from the items (DeliveryRecord.status, and _status_filter for
    the list): Pending, Partially Delivered, or Delivered once every item is fully delivered.
  * Transactions are never edited or deleted. One entered by mistake is reversed by a second transaction.
  * Deleting a record moves it to the Archive (is_deleted): it is hidden everywhere else until it is restored, or
    permanently deleted from the Archive (purge_record).
  * A record holds any number of purchase order files (delivery_po_files), at least one once it has any.
Changes lock the record first, so two people cannot record the same remaining quantity at once.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from itertools import zip_longest
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func
from sqlalchemy.orm import selectinload

from services.filtering import count, listed
from services.search import matches
from database.connection import db
from database.models import DeliveryItem, DeliveryPoFile, DeliveryRecord, DeliveryTransaction, utcnow
from services import audit, listing

STATUSES = {"PENDING": "Pending", "PARTIAL": "Partially Delivered", "DELIVERED": "Delivered"}
# Pending neutral, Partially Delivered warning, Delivered success.
STATUS_FILTERS = {"TODAY": "Expected Today", "OVERDUE": "Overdue", **STATUSES}
STATUS_CLASSES = {"PENDING": "dstatus-pending", "PARTIAL": "dstatus-partial", "DELIVERED": "dstatus-delivered"}

# Only suggestions: any unit of measurement can be typed.
UNIT_SUGGESTIONS = ("Piece", "Unit", "Set", "Box", "Pack", "Ream", "Bottle", "Cartridge", "Roll", "Pad", "Dozen",
                    "Bundle", "Gallon", "Liter", "Can", "Kilogram", "Bag", "Meter", "Lot")

HISTORY_LABELS = {"RECEIVED": "Delivery", "CONFIRMED": "Delivery", "CORRECTED": "Correction", "REVERSED": "Reversal"}
REVERSIBLE = ("RECEIVED", "CONFIRMED")

SORTS = {"recent": "Recently updated", "expected": "Expected delivery: soonest", "id": "Delivery ID: newest"}
MAX_QUANTITY = 1_000_000
MAX_UNIT_COST = Decimal("999999999.99")  # delivery_items.unit_cost is NUMERIC(14, 2)
MAX_ROWS = 100
MAX_PO_FILES = 10  # purchase order files of one record

MANILA = ZoneInfo("Asia/Manila")


class DeliveryError(Exception):
    """A rule was broken; the message is shown to the user as is."""


def today():
    return datetime.now(MANILA).date()


def status_label(status):
    return STATUSES.get(status, status)


def status_class(status):
    return STATUS_CLASSES.get(status, "dstatus-pending")


# ------------------------------------------------------------------ automatic status, in SQL
def _has_delivery():
    return exists().where(DeliveryItem.record_id == DeliveryRecord.record_id, DeliveryItem.delivered_quantity > 0)


def _has_outstanding():
    return exists().where(DeliveryItem.record_id == DeliveryRecord.record_id,
                          DeliveryItem.delivered_quantity < DeliveryItem.quantity)


def _status_filter(status):
    """The same rule as DeliveryRecord.status."""
    return {
        "PENDING": ~_has_delivery(),
        "PARTIAL": _has_delivery() & _has_outstanding(),
        "DELIVERED": _has_delivery() & ~_has_outstanding(),
    }[status]


def _not_delivered():
    return ~_status_filter("DELIVERED")


def active():
    """Records that are not in the Archive."""
    return DeliveryRecord.is_deleted.is_(False)


def is_expected_today(record, on=None):
    """Expected today (Manila time) and not fully delivered yet."""
    return record.expected_date == (on or today()) and record.status != "DELIVERED"


def is_overdue(record, on=None):
    """The expected delivery date has passed and the record is not fully delivered yet."""
    return record.expected_date is not None and record.expected_date < (on or today()) and record.status != "DELIVERED"


def attention_counts():
    """Not fully delivered and expected today or already overdue: {"today": n, "overdue": n, "total": n}.
    Drives the red badge on Delivery and Acquisition in the sidebar."""
    due, on = DeliveryRecord.expected_date, today()
    due_today, overdue = (db.session.query(func.count().filter(due == on), func.count().filter(due < on))
                          .select_from(DeliveryRecord).filter(due <= on, active(), _not_delivered()).one())
    return {"today": due_today, "overdue": overdue, "total": due_today + overdue}


# ------------------------------------------------------------------ list
def list_filters(args):
    """Search, filters, sort and page size from the query string; unknown values fall back to the defaults."""
    status, sort = args.get("status", ""), args.get("sort", "recent")
    start, end = listing.date_span(args)
    return {
        "q": args.get("q", "").strip()[:100],
        "status": status if status in STATUS_FILTERS else "",
        "date_from": start,
        "date_to": end,
        "sort": sort if sort in SORTS else "recent",
        "per_page": listing.page_size(args),
    }


def has_filters(filters):
    return bool(filters["q"] or filters["status"] or filters["date_from"] or filters["date_to"])


def _status_conditions():
    """Every choice of the Status filter: the statuses, and the records that need attention."""
    due, on = DeliveryRecord.expected_date, today()
    return {"TODAY": (due == on) & _not_delivered(), "OVERDUE": (due < on) & _not_delivered(),
            **{status: _status_filter(status) for status in STATUSES}}


def _with_item(like, _word):
    return exists().where(DeliveryItem.record_id == DeliveryRecord.record_id, DeliveryItem.item_name.ilike(like))


def _conditions(filters):
    """The filters in use: {name: query condition}."""
    R, used = DeliveryRecord, {}
    if filters["q"]:
        used["q"] = matches(filters["q"], R.delivery_code, R.po_reference_no, R.category,
                            func.cast(R.notice_fields, db.Text), _with_item)
    if filters["status"]:
        used["status"] = _status_conditions()[filters["status"]]
    if filters["date_from"]:
        used["from"] = R.expected_date >= filters["date_from"]
    if filters["date_to"]:
        used["to"] = R.expected_date <= filters["date_to"]
    return used


def filter_options(filters):
    """The choices of the list's dropdowns, with the records each one has."""
    base = DeliveryRecord.query.select_from(DeliveryRecord).filter(active())
    n = count(base, _conditions(filters), {"status": _status_conditions()})
    return {"status": listed("All Statuses", STATUS_FILTERS, n["status"])}


def records_query(filters):
    R = DeliveryRecord
    return R.query.filter(active(), *_conditions(filters).values()).order_by(*{
        "recent": (R.updated_at.desc(), R.record_id.desc()),
        "expected": (R.expected_date.asc().nulls_last(), R.record_id.desc()),
        "id": (R.delivery_code.desc(),),
    }[filters["sort"]])


def date_presets(on):
    """Quick choices for the Expected Delivery filter (fixed dates, looking ahead)."""
    def ahead(days):
        return on.isoformat(), (on + timedelta(days=days)).isoformat()
    first = on.replace(day=1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return [("today", "Today", None, *ahead(0)), ("7d", "Next 7 days", None, *ahead(6)), ("30d", "Next 30 days", None, *ahead(29)),
            ("this_month", "This month", None, first.isoformat(), last.isoformat())]


def list_context(args):
    """Everything the shared delivery list needs, for the Procurement Officer and the Property Officer alike."""
    filters = list_filters(args)
    on = today()
    return dict(
        pagination=records_query(filters).options(selectinload(DeliveryRecord.items)).paginate(
            page=args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False),
        filters=filters, has_filters=has_filters(filters),
        attention=attention_counts(), date_presets=date_presets(on), options=filter_options(filters), sorts=SORTS,
        status_label=status_label, status_class=status_class,
        is_expected_today=lambda record: is_expected_today(record, on), is_overdue=lambda record: is_overdue(record, on),
    )


def _same_delivery(a, b):
    """Saved together: one save gives all of its transactions the same created_at."""
    return a.action == b.action == "RECEIVED" and all(getattr(a, name) == getattr(b, name) for name in (
        "created_at", "created_by", "delivery_date", "receiving_office", "remarks", "proof_stored_name"))


def history(record):
    """The deliveries of the record, newest first, each as the list of its transactions (one per item), and the ids of
    the transactions already reversed."""
    rows = (
        DeliveryTransaction.query.join(DeliveryItem, DeliveryItem.item_id == DeliveryTransaction.item_id)
        .filter(DeliveryItem.record_id == record.record_id, DeliveryTransaction.action.in_(HISTORY_LABELS))
        .order_by(DeliveryTransaction.transaction_id).all()
    )
    deliveries = []
    for tx in rows:
        if deliveries and _same_delivery(deliveries[-1][0], tx):
            deliveries[-1].append(tx)
        else:
            deliveries.append([tx])
    return deliveries[::-1], {tx.reverses_id for tx in rows if tx.reverses_id}


# ------------------------------------------------------------------ form values
FIELDS = {  # name: (label, longest, required)
    "category": ("Category Name", 150, True),
    "expected_date": ("Expected Delivery Date", 10, True),
    "remarks": ("Remarks", 2000, False),
}


def _item_row(key="", name="", quantity="", unit="", delivered=0, has_history=False, saved=False, unit_cost="",
              aip_reference_number="", expense_class=""):
    return {"key": key, "name": name, "quantity": quantity, "unit": unit, "unit_cost": unit_cost,
            "aip_reference_number": aip_reference_number, "expense_class": expense_class, "delivered": delivered,
            "has_history": has_history, "saved": saved}


def blank_values():
    return {**{key: "" for key in FIELDS}, "items": []}  # items come only from Import from Proposal


def _items_with_history(record):
    return {row[0] for row in db.session.query(DeliveryTransaction.item_id).join(
        DeliveryItem, DeliveryItem.item_id == DeliveryTransaction.item_id).filter(
        DeliveryItem.record_id == record.record_id, DeliveryTransaction.action.in_(HISTORY_LABELS))}


def values_from_record(record):
    used = _items_with_history(record)
    return {
        **{key: getattr(record, key) or "" for key in FIELDS},
        "expected_date": record.expected_date.isoformat() if record.expected_date else "",
        "items": [_item_row(f"i{i.item_id}", i.item_name, str(i.quantity), i.unit or "", i.delivered_quantity,
                            i.item_id in used, saved=True, unit_cost=cost_text(i.unit_cost),
                            aip_reference_number=i.aip_reference_number or "",
                            expense_class=i.expense_class or "") for i in record.items],
    }


def _int(value):
    try:
        return int(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _cost(value):
    """A typed peso amount (commas and a ₱ sign allowed) as a Decimal of two places, or None when it is not one."""
    text = str(value or "").replace(",", "").replace("₱", "").strip()
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    if not amount.is_finite():
        return None
    cents = amount.quantize(Decimal("0.01"))
    # More than two decimals is refused, except the float noise of an Excel cell (12.350000000000001).
    return cents if abs(amount - cents) < Decimal("0.000001") else None


def cost_text(amount):
    """A saved unit cost as the form shows it: 1250.50, or "" when there is none."""
    return "" if amount is None else f"{amount:.2f}"


def peso(amount):
    return "" if amount is None else f"₱{amount:,.2f}"


def _squash(value):
    return " ".join((value or "").split())


def _rows(form, *names):
    """Parallel lists of posted row fields -> one dict per row."""
    columns = [form.getlist(name) for name in names]
    return [dict(zip(names, (value.strip() for value in row))) for row in zip_longest(*columns, fillvalue="")]


def _amount(quantity, unit):
    return f"{quantity:,} {unit or ''}".strip()


def version_of(record):
    """Changes whenever the record is saved, so a page opened earlier cannot overwrite or repeat newer work."""
    return record.updated_at.isoformat()


STALE = "This record changed after you opened it. Check the latest information and try again."


# ------------------------------------------------------------------ validation
def parse_form(form, record=None):
    """Validate Add / Edit Record. Returns (values, cleaned, errors): `values` refills the form, `cleaned` is None when
    there are errors."""
    values = {key: (form.get(key) or "").strip() for key in FIELDS}
    errors, cleaned = [], {}
    for key, (label, longest, required) in FIELDS.items():
        value = values[key] if key == "remarks" else _squash(values[key])
        if required and not value:
            errors.append(f"Enter the {label}.")
        elif len(value) > longest and key != "expected_date":
            errors.append(f"{label} can be at most {longest:,} characters.")
        cleaned[key] = value or None
    if values["expected_date"]:
        cleaned["expected_date"] = listing.iso_date(values["expected_date"])
        if cleaned["expected_date"] is None:
            errors.append("Enter a valid Expected Delivery Date.")

    if record is not None:
        form = _with_saved_items(form, record)
    items, shown = _parse_items(form, record, errors)
    values["items"] = shown
    if errors:
        return values, None, errors
    return values, {"fields": cleaned, "items": items}, []


def _with_saved_items(form, record):
    """Items cannot be changed once imported: Edit keeps the saved items, whatever the form sends for them."""
    from werkzeug.datastructures import MultiDict
    kept = MultiDict(form)
    rows = values_from_record(record)["items"]
    for field, key in (("item_key", "key"), ("item_name", "name"), ("item_quantity", "quantity"), ("item_unit", "unit"),
                       ("item_unit_cost", "unit_cost"), ("item_aip_reference_number", "aip_reference_number"),
                       ("item_expense_class", "expense_class")):
        kept.setlist(field, [row[key] for row in rows])
    return kept


def _parse_items(form, record, errors):
    """Returns (items, rows to show again). An item is {key, item, name, quantity, unit, delivered}; `item` is the
    saved DeliveryItem, or None for a new one."""
    saved = {f"i{item.item_id}": item for item in record.items} if record is not None else {}
    used = _items_with_history(record) if record is not None else set()
    items, shown, names = [], [], set()
    # The expense class comes with items imported from a proposal (a hidden field of the row). A form without the field
    # (the Excel import) keeps what each saved item has.
    keep_class = "item_expense_class" not in form
    for row in _rows(form, "item_key", "item_name", "item_quantity", "item_unit", "item_unit_cost",
                     "item_aip_reference_number", "item_expense_class"):
        key, name, unit = row["item_key"][:30], _squash(row["item_name"]), _squash(row["item_unit"])
        aip = _squash(row["item_aip_reference_number"])
        item = saved.get(key)
        if item is None and not (name or unit or row["item_quantity"] or row["item_unit_cost"] or aip):
            continue  # a row that was added but left empty
        delivered = item.delivered_quantity if item is not None else 0
        shown.append(_item_row(key, row["item_name"], row["item_quantity"], row["item_unit"], delivered,
                               item is not None and item.item_id in used, unit_cost=row["item_unit_cost"],
                               aip_reference_number=row["item_aip_reference_number"],
                               expense_class=row["item_expense_class"]))
        title = f"“{name}”" if name else f"Item {len(shown)}"
        if not name:
            errors.append(f"{title}: enter the Item Name.")
        elif len(name) > 200:
            errors.append(f"{title}: the Item Name can be at most 200 characters.")
        if not unit:
            errors.append(f"{title}: enter the Unit of Measurement.")
        elif len(unit) > 30:
            errors.append(f"{title}: the Unit of Measurement can be at most 30 characters.")
        quantity = _int(row["item_quantity"])
        if quantity is None or not 1 <= quantity <= MAX_QUANTITY:
            errors.append(f"{title}: enter a Quantity from 1 to {MAX_QUANTITY:,}.")
            quantity = None
        elif quantity < delivered:
            errors.append(f"{title}: {_amount(delivered, unit)} already delivered, so the Quantity cannot be lower.")
        unit_cost = None
        if row["item_unit_cost"]:
            unit_cost = _cost(row["item_unit_cost"])
            if unit_cost is None or not 0 <= unit_cost <= MAX_UNIT_COST:
                errors.append(f"{title}: enter a Unit Cost from 0.00 to {MAX_UNIT_COST:,}, with at most two decimals.")
                unit_cost = None
        if len(aip) > 50:
            errors.append(f"{title}: the AIP Ref. No. can be at most 50 characters.")
        expense_class = (item.expense_class if item is not None else None) if keep_class else \
            _squash(row["item_expense_class"]) or None
        if expense_class and len(expense_class) > 50:
            errors.append(f"{title}: the Category can be at most 50 characters.")
        same = (name.casefold(), unit.casefold())
        if name and same in names:
            errors.append(f"{title} is listed more than once. Use one row per item.")
        names.add(same)
        items.append({"key": key, "item": item, "name": name, "quantity": quantity, "unit": unit,
                      "unit_cost": unit_cost, "aip_reference_number": aip or None, "expense_class": expense_class,
                      "delivered": delivered})

    if not shown:
        errors.append("Import a proposal to add its items." if record is None else "A record needs at least one item.")
    if len(shown) > MAX_ROWS:
        errors.append(f"A record can have at most {MAX_ROWS} items.")
    kept = {i["key"] for i in items}
    if len(kept) != len(items):
        errors.append("The item list could not be read. Reload the page and try again.")
    for key, item in saved.items():
        if key not in kept and item.item_id in used:
            errors.append(f"“{item.item_name}” has recorded deliveries, so it cannot be removed.")
    return items, shown


def open_items(record):
    """The items that can still be delivered, for the Update page."""
    return [i for i in record.items if i.remaining_quantity]


def blank_delivery():
    return {"date": today().isoformat(), "office": "", "remarks": "", "quantities": {}}


def parse_delivery(form, record):
    """Validate Update: one delivery. For each item still to be delivered the form sends the new total delivered
    (tx_delivered_<key>, typed in the Delivered column); what is above the saved total is this delivery. An item left
    as it is (or empty) is not part of it. Returns (values, delivery, errors): `values` refills the form."""
    values = {"date": (form.get("tx_date") or "").strip(), "office": _squash(form.get("tx_office")),
              "remarks": (form.get("tx_remarks") or "").strip(), "quantities": {}}
    errors, items = [], []
    on = listing.iso_date(values["date"])
    if on is None:
        errors.append("Enter the Delivery Date.")
    elif on > today():
        errors.append("The Delivery Date cannot be in the future.")
    typed_any_problem = False
    for item in record.items:
        key = f"i{item.item_id}"
        typed = form.get(f"tx_delivered_{key}")
        if typed is None or item.is_delivered:
            continue  # fully delivered: no field
        typed = typed.strip()
        values["quantities"][key] = typed
        if not typed:
            continue
        before, total = item.delivered_quantity, _int(typed)
        problem = None
        if total is None:
            problem = f"“{item.item_name}”: enter the Delivered quantity as a whole number."
        elif total < before:
            problem = (f"“{item.item_name}”: {_amount(before, item.unit)} already delivered, so Delivered cannot be lower. "
                       "To correct a delivery, reverse it in the Transaction History.")
        elif total > item.quantity:
            problem = f"“{item.item_name}”: Delivered cannot be more than the {_amount(item.quantity, item.unit)} ordered."
        if problem:
            errors.append(problem)
            typed_any_problem = True
        elif total > before:
            items.append((item, total - before))
    if not items and not typed_any_problem:
        errors.append("Enter the new Delivered quantity of at least one item.")
    if not values["office"]:
        errors.append("Enter the Receiving Office / Department.")
    elif len(values["office"]) > 150:
        errors.append("The Receiving Office / Department can be at most 150 characters.")
    if len(values["remarks"]) > 2000:
        errors.append("Remarks can be at most 2,000 characters.")
    return values, {"date": on, "office": values["office"], "remarks": values["remarks"] or None, "items": items}, errors


# ------------------------------------------------------------------ saving (the caller commits)
def lock_record(record_id, archived=False):
    """The record with its latest items, locked until commit, or None. archived: one in the Archive instead of one
    in Delivery and Acquisition."""
    record = db.session.get(DeliveryRecord, record_id, with_for_update=True, populate_existing=True)
    if record is not None and bool(record.is_deleted) != archived:
        return None
    if record is not None:
        DeliveryItem.query.filter_by(record_id=record_id).populate_existing().all()
        db.session.expire(record, ["items"])
    return record


def _name(record):
    reference = record.reference
    return f"{record.delivery_code} ({reference})" if reference else record.delivery_code


def _touch(record, user):
    record.updated_by = user.id
    record.updated_at = func.clock_timestamp()
    db.session.flush()


def _add_item(record, row, user):
    item = DeliveryItem(item_name=row["name"], quantity=row["quantity"], unit=row["unit"], unit_cost=row["unit_cost"],
                        aip_reference_number=row["aip_reference_number"], expense_class=row["expense_class"], delivered_quantity=0,
                        created_by=user.id, updated_by=user.id)
    record.items.append(item)
    return item


def _add_po_files(record, po_files, user):
    for po_file in po_files:
        record.po_files.append(DeliveryPoFile(file_name=po_file["name"], stored_name=po_file["stored"],
                                              file_size=po_file["size"], uploaded_by=user.id))


def create_record(cleaned, user, po_files=()):
    """po_files: the stored purchase order documents, [{name, stored, size}]."""
    record = DeliveryRecord(created_by=user.id, updated_by=user.id, **cleaned["fields"])
    _add_po_files(record, po_files, user)
    db.session.add(record)
    for row in cleaned["items"]:
        _add_item(record, row, user)
        db.session.flush()  # one at a time, so the items keep the order they were typed in
    items_text = ", ".join(f"{i.item_name} ({_amount(i.quantity, i.unit)}{', ' + i.expense_class if i.expense_class else ''})"
                           for i in record.items)
    audit.log_event("PROCUREMENT_DELIVERY_RECORD_CREATED", category="USER",
                    remarks=f"Added the delivery record {_name(record)}, {record.category}: {items_text}")
    return record


def check_po_files(record, adding, removing):
    """The rule for the purchase order files of Add or Edit: at least one, and at most MAX_PO_FILES. A record saved
    before files were required may stay without one. Returns the problem, or None."""
    kept = [f for f in (record.po_files if record is not None else []) if f.file_id not in removing]
    total = len(kept) + adding
    if total > MAX_PO_FILES:
        return f"A delivery record can hold at most {MAX_PO_FILES} files."
    if not total and (record is None or record.po_files):
        return ("Import at least one project proposal: its file is saved with the record." if record is None
                else "Keep at least one file of this record.")
    return None


def update_record(record, cleaned, user, po_files=(), remove_ids=()):
    """Save Edit: po_files are added, the saved files in remove_ids are taken off. Returns (changed, the stored names
    of the files taken off, to delete once the change is committed)."""
    changes, removed = [], []
    for po_file in [f for f in record.po_files if f.file_id in set(remove_ids)]:
        changes.append(f"removed the purchase order file ({po_file.file_name})")
        removed.append(po_file.stored_name)
        record.po_files.remove(po_file)
    for po_file in po_files:
        changes.append(f"uploaded the purchase order file ({po_file['name']})")
    _add_po_files(record, po_files, user)
    for key, value in cleaned["fields"].items():
        if getattr(record, key) != value:
            changes.append(FIELDS[key][0])
            setattr(record, key, value)

    kept = set()
    for row in cleaned["items"]:
        item = row["item"]
        if item is None:
            item = _add_item(record, row, user)
            changes.append(f"added {row['name']} ({_amount(row['quantity'], row['unit'])})")
        before = len(changes)
        if row["item"] is not None and (item.item_name, item.quantity, item.unit) != (row["name"], row["quantity"], row["unit"]):
            changes.append(f"changed {item.item_name} ({_amount(item.quantity, item.unit)}) to {row['name']} "
                           f"({_amount(row['quantity'], row['unit'])})")
            item.item_name, item.quantity, item.unit = row["name"], row["quantity"], row["unit"]
        if item.unit_cost != row["unit_cost"]:
            changes.append(f"changed the Unit Cost of {row['name']} from {peso(item.unit_cost) or 'none'} to "
                           f"{peso(row['unit_cost']) or 'none'}")
            item.unit_cost = row["unit_cost"]
        if item.aip_reference_number != row["aip_reference_number"]:
            changes.append(f"changed the AIP Ref. No. of {row['name']} from {item.aip_reference_number or 'none'} to "
                           f"{row['aip_reference_number'] or 'none'}")
            item.aip_reference_number = row["aip_reference_number"]
        if item.expense_class != row["expense_class"]:
            changes.append(f"changed the Category of {row['name']} from {item.expense_class or 'none'} to "
                           f"{row['expense_class'] or 'none'}")
            item.expense_class = row["expense_class"]
        if row["item"] is not None and len(changes) > before:
            item.updated_by, item.updated_at = user.id, func.now()
        db.session.flush()
        kept.add(item.item_id)
    for item in [i for i in record.items if i.item_id not in kept]:
        changes.append(f"removed {item.item_name} ({_amount(item.quantity, item.unit)})")
        record.items.remove(item)

    if changes:
        _touch(record, user)
        audit.log_event("PROCUREMENT_DELIVERY_RECORD_UPDATED", category="USER",
                        remarks=f"Updated the delivery record {_name(record)}: {'; '.join(changes)}")
    return bool(changes), removed


def record_delivery(record, delivery, user, proof=None):
    """Save one delivery (see parse_delivery). proof: the stored proof of delivery, {name, stored, size}, or None."""
    proof = proof or {}
    for item, quantity in delivery["items"]:
        total = item.delivered_quantity + quantity
        if total > item.quantity:  # already checked; this is the last word before the database's own rule
            raise DeliveryError(f"“{item.item_name}” cannot be delivered beyond its quantity.")
        item.delivered_quantity = total
        db.session.add(DeliveryTransaction(
            item_id=item.item_id, action="RECEIVED", quantity=quantity, delivered_total=total,
            delivery_date=delivery["date"], remarks=delivery["remarks"], receiving_office=delivery["office"],
            proof_file_name=proof.get("name"), proof_stored_name=proof.get("stored"),
            proof_file_size=proof.get("size"), created_by=user.id, created_by_name=getattr(user, "full_name", None)))
        db.session.flush()  # one at a time, so the history keeps the order of the items
    items_text = ", ".join(f"{_amount(quantity, item.unit)} of {item.item_name} ({item.delivered_quantity:,} of "
                        f"{item.quantity:,} delivered)" for item, quantity in delivery["items"])
    audit.log_event("PROCUREMENT_DELIVERY_RECEIVED", category="USER",
                    remarks=f"{_name(record)}: {items_text} on {delivery['date'].strftime('%b %d, %Y')}; received by "
                            f"{delivery['office']}; status {status_label(record.status)}"
                            + (f"; proof of delivery: {proof['name']}" if proof else ""))
    _touch(record, user)


def reverse(record, transaction_id, user):
    """Take back a delivery entered by mistake. Both entries stay in the history. Returns the item."""
    tx = db.session.get(DeliveryTransaction, transaction_id)
    item = next((i for i in record.items if tx is not None and i.item_id == tx.item_id), None)
    if item is None or tx.action not in REVERSIBLE:
        raise DeliveryError("This delivery cannot be reversed.")
    if DeliveryTransaction.query.filter_by(reverses_id=tx.transaction_id).first():
        raise DeliveryError("This delivery was already reversed.")
    if tx.quantity > item.delivered_quantity:
        raise DeliveryError(f"Only {_amount(item.delivered_quantity, item.unit)} are recorded as delivered, so this "
                            "delivery cannot be reversed.")
    item.delivered_quantity -= tx.quantity
    on = tx.delivery_date.strftime("%b %d, %Y") if tx.delivery_date else "an unknown date"
    db.session.add(DeliveryTransaction(
        item_id=item.item_id, action="REVERSED", quantity=-tx.quantity, delivered_total=item.delivered_quantity,
        delivery_date=tx.delivery_date, receiving_office=tx.receiving_office,
        remarks=f"Reverses the delivery of {_amount(tx.quantity, item.unit)} on {on}.",
        reverses_id=tx.transaction_id, created_by=user.id, created_by_name=getattr(user, "full_name", None)))
    _touch(record, user)
    audit.log_event("PROCUREMENT_DELIVERY_REVERSED", category="USER",
                    remarks=f"Reversed the delivery of {_amount(tx.quantity, item.unit)} of {item.item_name} on {on} in "
                            f"{_name(record)}; {item.delivered_quantity:,} of {item.quantity:,} delivered; "
                            f"status {status_label(record.status)}")
    return item


def archive_label(record):
    """How the Archive and the Activity Logs name a record: DEL-2026-001 (P.O. No. 2026-11-02747)."""
    return _name(record)


def archive_record(record, user):
    """Move a record that is not fully delivered to the Archive. Nothing else changes, so restoring brings it back
    exactly as it was."""
    if record.status == "DELIVERED":
        raise DeliveryError("A completed delivery cannot be deleted. It is kept as a record of what was received.")
    record.is_deleted = True
    record.deleted_at = utcnow()
    record.deleted_by = user.id
    record.deleted_by_name = ((getattr(user, "full_name", None) or "").strip() or "Unknown user")[:255]


def restore_record(record):
    record.is_deleted = False
    record.deleted_at = record.deleted_by = record.deleted_by_name = None


def purge_record(record):
    """Permanently delete an archived record with its items and history. Returns (proof files, purchase order
    files): the stored names to delete once this is committed."""
    proofs = {tx.proof_stored_name for item in record.items for tx in item.transactions if tx.proof_stored_name}
    po_files = [f.stored_name for f in record.po_files] + ([record.po_stored_name] if record.po_stored_name else [])
    db.session.delete(record)
    return sorted(proofs), po_files
