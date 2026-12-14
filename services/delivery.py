"""Delivery Monitoring rules: statuses, quantities, validation, the delivery workflow and its history.

Workflow (every step is validated here, whatever the browser sends):
  * An item is created In Transit (or Delayed, with a reason). `quantity` is the Ordered Quantity.
  * Deliveries are received in one or more transactions (Record delivery). A receipt for less than the remaining
    quantity makes the item Partially Delivered.
  * The receipt that brings the delivered quantity up to the ordered quantity finalizes the item: it must be
    confirmed (Confirm Delivery dialog), needs the actual delivery date and who received it, and makes the item
    Delivered. A Delivered item is locked.
  * Mistakes are fixed with a correction. Correcting a finalized item needs the officer's password and a reason;
    lowering its delivered quantity reopens it.
Every step adds a DeliveryTransaction (the item's history) and an Activity Log entry.

The table keeps its `stage` column (and the old Bidding statuses in its check constraint); every item is saved
with stage ON_DELIVERY.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_

from database.connection import db
from database.models import DeliveryItem, DeliveryTransaction, ProcurementProposal
from services import audit

ITEM_TYPES = {"SUPPLY": "Supply", "PROPERTY": "Property"}

# Unit of measure per item type. Supplies are consumables counted in their own unit (bond paper per ream,
# ink per bottle); properties are equipment counted per unit, piece or set. "Other" lets the officer type one.
UNITS = {
    "SUPPLY": [
        "Ream", "Box", "Pack", "Piece", "Bottle", "Cartridge", "Roll", "Pad", "Set", "Dozen",
        "Gallon", "Liter", "Can", "Tube", "Kilogram", "Meter", "Bundle",
    ],
    "PROPERTY": ["Unit", "Piece", "Set", "Lot"],
}
OTHER_UNIT = "__OTHER__"

STAGE = "ON_DELIVERY"
MAX_QUANTITY = 1_000_000

# Delivery statuses in display order (a subset of ck_delivery_item_stage_status).
STATUSES = {
    "IN_TRANSIT": "In Transit",
    "DELAYED": "Delayed",
    "PARTIAL": "Partially Delivered",
    "DELIVERED": "Delivered",
}
# Statuses the edit form may set. Delivered only comes from a confirmed final receipt.
FORM_STATUSES = ("IN_TRANSIT", "PARTIAL", "DELAYED")

# Badge class per status: In Transit blue, Delayed red, Partially Delivered orange, Delivered green.
STATUS_CLASSES = {
    "IN_TRANSIT": "dstatus-transit", "DELAYED": "dstatus-delayed",
    "PARTIAL": "dstatus-partial", "DELIVERED": "dstatus-delivered",
}

HISTORY_LABELS = {
    "CREATED": "Record created",
    "UPDATED": "Details updated",
    "RECEIVED": "Delivery received",
    "CONFIRMED": "Delivery confirmed",
    "CORRECTED": "Correction",
}

SORTS = {"recent": "Recently updated", "expected": "Expected delivery", "name": "Item name (A–Z)"}
PER_PAGE_CHOICES = (10, 25, 50)

MANILA = ZoneInfo("Asia/Manila")


class DeliveryError(Exception):
    """A rule was broken; the message is shown to the user as is."""


def today():
    return datetime.now(MANILA).date()


def status_label(item_or_key):
    key = item_or_key if isinstance(item_or_key, str) else item_or_key.status
    return STATUSES.get(key, key or "—")


def status_class(item_or_key):
    key = item_or_key if isinstance(item_or_key, str) else item_or_key.status
    return STATUS_CLASSES.get(key, "dstatus-transit")


def _due_expr():
    return func.coalesce(DeliveryItem.revised_expected_date, DeliveryItem.expected_date)


def is_expected_today(item, on=None):
    """Due to arrive today (Manila time) and not delivered yet: marked red in the list and counted in the sidebar."""
    return item.due_date is not None and not item.is_final and item.due_date == (on or today())


def is_overdue(item, on=None):
    """The expected (or revised) delivery date has passed and the item is not delivered yet."""
    return item.due_date is not None and not item.is_final and item.due_date < (on or today())


def expected_today_count():
    D = DeliveryItem
    return D.query.filter(D.stage == STAGE, D.status != "DELIVERED", _due_expr() == today()).count()


def attention_counts():
    """Not delivered yet and due today or already past due, in one query: {"today": n, "overdue": n, "total": n}.
    Drives the red badge on Delivery Monitoring / Delivery Status in the sidebar."""
    D, due, on = DeliveryItem, _due_expr(), today()
    due_today, overdue = (db.session.query(func.count().filter(due == on), func.count().filter(due < on))
                          .filter(D.stage == STAGE, D.status != "DELIVERED", due <= on).one())
    return {"today": due_today, "overdue": overdue, "total": due_today + overdue}


# ------------------------------------------------------------------ list, filters and summary
def _date(value):
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def list_filters(args):
    """Search, filters, sort and page size from the query string; unknown values fall back to the defaults."""
    item_type, status, sort = args.get("type", ""), args.get("status", ""), args.get("sort", "recent")
    per_page = args.get("per_page", 10, type=int)
    start, end = _date(args.get("from")), _date(args.get("to"))
    if start and end and start > end:
        start, end = end, start
    return {
        "q": args.get("q", "").strip()[:100],
        "type": item_type if item_type in ITEM_TYPES else "",
        "status": status if status in STATUSES or status == "OVERDUE" else "",
        "supplier": args.get("supplier", "").strip()[:200],
        "date_from": start,
        "date_to": end,
        "sort": sort if sort in SORTS else "recent",
        "per_page": per_page if per_page in PER_PAGE_CHOICES else 10,
    }


def has_filters(filters):
    return bool(filters["q"] or filters["type"] or filters["status"] or filters["supplier"]
                or filters["date_from"] or filters["date_to"] or filters["sort"] != "recent")


def items_query(filters):
    D = DeliveryItem
    query = D.query.filter(D.stage == STAGE)
    if filters["q"]:
        like = f"%{filters['q']}%"
        query = query.outerjoin(ProcurementProposal, ProcurementProposal.proposal_id == D.proposal_id).filter(or_(
            D.item_name.ilike(like), D.supplier.ilike(like), D.remarks.ilike(like), D.unit.ilike(like),
            D.reference_no.ilike(like), D.received_by.ilike(like), ProcurementProposal.po_code.ilike(like),
        ))
    if filters["type"]:
        query = query.filter(D.item_type == filters["type"])
    if filters["status"] == "OVERDUE":
        query = query.filter(D.status != "DELIVERED", _due_expr() < today())
    elif filters["status"]:
        query = query.filter(D.status == filters["status"])
    if filters["supplier"]:
        query = query.filter(func.lower(D.supplier) == filters["supplier"].lower())
    if filters["date_from"]:
        query = query.filter(_due_expr() >= filters["date_from"])
    if filters["date_to"]:
        query = query.filter(_due_expr() <= filters["date_to"])
    if filters["sort"] == "expected":
        return query.order_by(_due_expr().asc().nulls_last(), D.item_id.desc())
    if filters["sort"] == "name":
        return query.order_by(D.item_name.asc(), D.item_id.desc())
    return query.order_by(D.updated_at.desc(), D.item_id.desc())


def summary():
    """Counts for the summary cards: every record, each status, and overdue."""
    D = DeliveryItem
    rows = dict(db.session.query(D.status, func.count(D.item_id)).filter(D.stage == STAGE).group_by(D.status).all())
    overdue = D.query.filter(D.stage == STAGE, D.status != "DELIVERED", _due_expr() < today()).count()
    return {"total": sum(rows.values()), "overdue": overdue, **{key: rows.get(key, 0) for key in STATUSES}}


def suppliers():
    D = DeliveryItem
    rows = (db.session.query(func.min(D.supplier)).filter(D.stage == STAGE, D.supplier.isnot(None), D.supplier != "")
            .group_by(func.lower(D.supplier)).order_by(func.lower(D.supplier)).all())
    return [r[0] for r in rows]


def date_presets(on=None):
    """Quick choices for the Expected Delivery filter (fixed dates, looking ahead)."""
    start = on or today()
    iso = lambda d: d.isoformat()  # noqa: E731
    return [
        ("today", "Today", 0, iso(start), iso(start)),
        ("7d", "Next 7 days", 0, iso(start), iso(start + timedelta(days=6))),
        ("30d", "Next 30 days", 0, iso(start), iso(start + timedelta(days=29))),
    ]


def list_context(args):
    """Everything the shared delivery list needs, for the Procurement Officer and the Property Officer alike."""
    filters = list_filters(args)
    pagination = items_query(filters).paginate(
        page=args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False)
    on = today()
    return dict(
        pagination=pagination, filters=filters, has_filters=has_filters(filters), counts=summary(),
        expected_today=expected_today_count(), supplier_choices=suppliers(), date_presets=date_presets(on),
        item_types=ITEM_TYPES, statuses=STATUSES, sorts=SORTS, per_page_choices=PER_PAGE_CHOICES,
        status_label=status_label, status_class=status_class,
        is_expected_today=lambda item: is_expected_today(item, on), is_overdue=lambda item: is_overdue(item, on),
    )


# ------------------------------------------------------------------ item form
def proposal_choices():
    """Proposals an item can be linked to (its original procurement record), newest first."""
    return (ProcurementProposal.query.filter(ProcurementProposal.is_deleted.is_(False))
            .order_by(ProcurementProposal.proposal_id.desc()).limit(500).all())


def blank_values():
    return {
        "item_name": "", "item_type": "SUPPLY", "quantity": "1", "unit": UNITS["SUPPLY"][0], "unit_other": "",
        "supplier": "", "proposal_id": "", "receiving_office": "", "status": "IN_TRANSIT", "expected_date": "",
        "delay_reason": "", "revised_expected_date": "", "remarks": "",
    }


def values_from_item(item):
    unit = item.unit or ""
    custom = bool(unit) and unit not in UNITS.get(item.item_type, [])
    return {
        "item_name": item.item_name, "item_type": item.item_type, "quantity": str(item.quantity),
        "unit": OTHER_UNIT if custom else unit, "unit_other": unit if custom else "",
        "supplier": item.supplier or "", "proposal_id": str(item.proposal_id or ""),
        "receiving_office": item.receiving_office or "",
        "status": item.status if item.status in FORM_STATUSES else ("PARTIAL" if item.delivered_quantity else "IN_TRANSIT"),
        "expected_date": item.expected_date.isoformat() if item.expected_date else "",
        "delay_reason": item.delay_reason or "",
        "revised_expected_date": item.revised_expected_date.isoformat() if item.revised_expected_date else "",
        "remarks": item.remarks or "",
    }


def _clean_unit(values, errors):
    if values["unit"] == OTHER_UNIT:
        unit = " ".join(values["unit_other"].split()).title()
        if not unit:
            errors.append("Type the unit of measure, or choose one from the list.")
        elif len(unit) > 30:
            errors.append("The unit of measure can be at most 30 characters.")
        return unit or None
    if values["item_type"] in UNITS and values["unit"] not in UNITS[values["item_type"]]:
        errors.append(f"Choose a unit of measure for a {ITEM_TYPES[values['item_type']].lower()} item.")
        return None
    return values["unit"] or None


def _int(value):
    try:
        return int(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def parse_form(form, item=None):
    """Return (values, cleaned, errors). `values` refills the form; `cleaned` is set only when there are no errors.
    `item` is the record being edited (None when adding one)."""
    values = {key: (form.get(key) or "").strip() for key in blank_values()}
    errors = []
    delivered = item.delivered_quantity if item is not None else 0

    if not values["item_name"]:
        errors.append("Enter the item name.")
    elif len(values["item_name"]) > 200:
        errors.append("The item name can be at most 200 characters.")

    if values["item_type"] not in ITEM_TYPES:
        errors.append("Choose whether the item is Property or Supply.")

    ordered = _int(values["quantity"])
    if ordered is None or ordered < 1 or ordered > MAX_QUANTITY:
        ordered = None
        errors.append(f"Enter an ordered quantity from 1 to {MAX_QUANTITY:,}.")
    elif delivered and ordered <= delivered:
        errors.append(f"{delivered:,} have already been delivered, so the ordered quantity must be more than "
                      f"{delivered:,}. Record the remaining delivery instead to complete the order.")

    unit = _clean_unit(values, errors) if values["item_type"] in ITEM_TYPES else None
    for key, label, limit in (("supplier", "The supplier", 200), ("receiving_office", "The receiving office", 150),
                              ("remarks", "Remarks", 2000), ("delay_reason", "The delay reason", 2000)):
        if len(values[key]) > limit:
            errors.append(f"{label} can be at most {limit:,} characters.")

    proposal_id = None
    if values["proposal_id"]:
        proposal = db.session.get(ProcurementProposal, _int(values["proposal_id"]) or 0)
        if proposal is None or proposal.is_deleted:
            errors.append("Choose a purchase order from the list, or leave it empty.")
        else:
            proposal_id = proposal.proposal_id

    expected = _date(values["expected_date"]) if values["expected_date"] else None
    if values["expected_date"] and expected is None:
        errors.append("Enter a valid expected delivery date.")
    revised = _date(values["revised_expected_date"]) if values["revised_expected_date"] else None
    if values["revised_expected_date"] and revised is None:
        errors.append("Enter a valid revised expected delivery date.")

    status = values["status"]
    if status == "DELIVERED":
        errors.append("An item becomes Delivered only by recording its final delivery and confirming it.")
    elif status not in FORM_STATUSES:
        errors.append("Choose the delivery status.")
    elif status == "IN_TRANSIT" and delivered:
        errors.append(f"{delivered:,} have already been delivered: choose Partially Delivered or Delayed.")
    elif status == "PARTIAL" and not delivered:
        errors.append("Partially Delivered needs a delivered quantity above zero. Record a delivery first.")
    elif status == "DELAYED":
        if not values["delay_reason"]:
            errors.append("Enter the reason for the delay.")
        if revised and expected and revised <= expected:
            errors.append("The revised expected delivery date must be after the original expected date.")

    if errors:
        return values, None, errors

    cleaned = {
        "item_name": values["item_name"], "item_type": values["item_type"], "quantity": ordered, "unit": unit,
        "supplier": values["supplier"] or None, "proposal_id": proposal_id,
        "receiving_office": values["receiving_office"] or None, "stage": STAGE, "status": status,
        "expected_date": expected, "remarks": values["remarks"] or None,
        "delay_reason": values["delay_reason"] if status == "DELAYED" else None,
        "revised_expected_date": revised,
    }
    return values, cleaned, []


# ------------------------------------------------------------------ history and Activity Log
def _amount(item, quantity):
    return f"{quantity:,} {item.unit or ''}".strip()


def _transaction(item, user, action, previous_status, **fields):
    tx = DeliveryTransaction(
        item_id=item.item_id, action=action, previous_status=previous_status, new_status=item.status,
        delivered_total=item.delivered_quantity or 0, created_by=user.id,
        created_by_name=getattr(user, "full_name", None), **fields,
    )
    db.session.add(tx)
    return tx


def _changes(item, cleaned):
    labels = {
        "item_name": "item name", "item_type": "type", "quantity": "ordered quantity", "unit": "unit",
        "supplier": "supplier", "proposal_id": "purchase order", "receiving_office": "receiving office",
        "status": "status", "expected_date": "expected date", "delay_reason": "delay reason",
        "revised_expected_date": "revised expected date", "remarks": "remarks",
    }
    return [label for key, label in labels.items() if getattr(item, key) != cleaned[key]]


def create_item(cleaned, user):
    item = DeliveryItem(created_by=user.id, updated_by=user.id, delivered_quantity=0, **cleaned)
    db.session.add(item)
    db.session.flush()
    note = f"Delayed: {item.delay_reason}" if item.status == "DELAYED" else None
    _transaction(item, user, "CREATED", None, remarks=note)
    audit.log_event("PROCUREMENT_DELIVERY_ITEM_CREATED", category="USER",
                    remarks=f"Added the {ITEM_TYPES[item.item_type].lower()} item \"{item.item_name}\" "
                            f"({_amount(item, item.quantity)} ordered), {status_label(item)}")
    return item


def update_item(item, cleaned, user):
    if item.is_final:
        raise DeliveryError("This delivery is confirmed and locked. Use Correct to change it.")
    changed = _changes(item, cleaned)
    if not changed:
        return []
    previous = item.status
    for key, value in cleaned.items():
        setattr(item, key, value)
    item.updated_by = user.id
    item.updated_at = func.now()
    db.session.flush()
    note = "Changed: " + ", ".join(changed)
    if item.status == "DELAYED" and ("delay reason" in changed or previous != "DELAYED"):
        note += f". Delay reason: {item.delay_reason}"
        if item.revised_expected_date:
            note += f" (now expected {item.revised_expected_date.strftime('%b %d, %Y')})"
    _transaction(item, user, "UPDATED", previous, remarks=note)
    audit.log_event("PROCUREMENT_DELIVERY_ITEM_UPDATED", category="USER",
                    remarks=f"Updated \"{item.item_name}\" ({', '.join(changed)}); status {status_label(item)}")
    return changed


def parse_receipt(form, item):
    """Validate a Record delivery submission. Returns (values, cleaned, errors)."""
    keys = ("quantity", "delivery_date", "received_by", "reference_no", "remarks", "confirm", "version")
    values = {key: (form.get(key) or "").strip() for key in keys}
    errors = []
    if item.is_final:
        return values, None, ["This delivery is already confirmed. Use Correct to change it."]
    if values["version"] and values["version"] != version_of(item):
        return values, None, ["This record changed after you opened it. Check the latest quantities and try again."]

    remaining = item.remaining_quantity
    quantity = _int(values["quantity"])
    if quantity is None or quantity < 1:
        errors.append("Enter the quantity received (at least 1).")
    elif quantity > remaining:
        errors.append(f"The quantity received cannot exceed the remaining {_amount(item, remaining)}.")

    received_on = _date(values["delivery_date"])
    if received_on is None:
        errors.append("Enter the actual delivery date.")
    elif received_on > today():
        errors.append("The actual delivery date cannot be in the future.")

    if not values["received_by"]:
        errors.append("Enter who received the delivery.")
    elif len(values["received_by"]) > 150:
        errors.append("Received by can be at most 150 characters.")
    if len(values["reference_no"]) > 100:
        errors.append("The delivery reference number can be at most 100 characters.")
    elif values["reference_no"] and DeliveryTransaction.query.filter(
            DeliveryTransaction.item_id == item.item_id,
            DeliveryTransaction.action.in_(("RECEIVED", "CONFIRMED")),
            func.upper(DeliveryTransaction.reference_no) == values["reference_no"].upper()).first():
        errors.append(f"A delivery with reference number {values['reference_no']} is already recorded for this item.")
    if len(values["remarks"]) > 2000:
        errors.append("Remarks can be at most 2,000 characters.")

    completes = quantity is not None and quantity == remaining
    if not errors and completes and values["confirm"] != "1":
        errors.append("This delivery completes the order. Confirm the delivery to finalize it.")
    if errors:
        return values, None, errors
    return values, {
        "quantity": quantity, "delivery_date": received_on, "received_by": values["received_by"],
        "reference_no": values["reference_no"] or None, "remarks": values["remarks"] or None, "final": completes,
    }, []


def record_receipt(item, cleaned, user, proof=None):
    """Add a delivery transaction. The receipt that completes the order finalizes the item as Delivered."""
    previous = item.status
    item.delivered_quantity = (item.delivered_quantity or 0) + cleaned["quantity"]
    if item.delivered_quantity > item.quantity:
        raise DeliveryError("The delivered quantity cannot exceed the ordered quantity.")
    item.actual_delivery_date = cleaned["delivery_date"]
    item.received_by = cleaned["received_by"]
    if cleaned["reference_no"]:
        item.reference_no = cleaned["reference_no"]
    final = cleaned["final"]
    if final:
        item.status = "DELIVERED"
        item.delay_reason = None
        item.confirmed_at = func.now()
        item.confirmed_by = user.id
    else:
        item.status = "PARTIAL"
        item.delay_reason = None
    item.updated_by = user.id
    item.updated_at = func.now()
    db.session.flush()
    proof = proof or {}
    _transaction(
        item, user, "CONFIRMED" if final else "RECEIVED", previous, quantity=cleaned["quantity"],
        delivery_date=cleaned["delivery_date"], received_by=cleaned["received_by"],
        receiving_office=item.receiving_office, reference_no=cleaned["reference_no"], remarks=cleaned["remarks"],
        proof_file_name=proof.get("name"), proof_stored_name=proof.get("stored"), proof_file_size=proof.get("size"),
    )
    text = (f"\"{item.item_name}\": received {_amount(item, cleaned['quantity'])} on "
            f"{cleaned['delivery_date'].strftime('%b %d, %Y')} (received by {cleaned['received_by']}); "
            f"{item.delivered_quantity:,} of {item.quantity:,} delivered")
    if final:
        audit.log_event("PROCUREMENT_DELIVERY_CONFIRMED", category="USER", remarks=text + "; delivery confirmed")
    else:
        audit.log_event("PROCUREMENT_DELIVERY_RECEIVED", category="USER", remarks=text)
    return final


def parse_correction(form, item, password_ok):
    """Validate a correction. `password_ok(password)` checks the officer's password (needed for a finalized item)."""
    keys = ("delivered_quantity", "delivery_date", "received_by", "reference_no", "reason", "current_password", "version")
    values = {key: (form.get(key) or "").strip() for key in keys}
    values["current_password"] = form.get("current_password") or ""
    errors = []
    if values["version"] and values["version"] != version_of(item):
        return values, None, ["This record changed after you opened it. Check the latest values and try again."]

    delivered = _int(values["delivered_quantity"])
    if delivered is None or delivered < 0 or delivered > item.quantity:
        errors.append(f"The delivered quantity must be from 0 to the ordered {_amount(item, item.quantity)}.")
    elif delivered == item.quantity and not item.is_final:
        errors.append("To complete the order, record the remaining delivery and confirm it instead.")

    received_on = _date(values["delivery_date"]) if values["delivery_date"] else None
    if values["delivery_date"] and received_on is None:
        errors.append("Enter a valid actual delivery date.")
    elif received_on and received_on > today():
        errors.append("The actual delivery date cannot be in the future.")
    stays_final = item.is_final and delivered == item.quantity
    if stays_final and received_on is None:
        errors.append("A confirmed delivery needs its actual delivery date.")
    if stays_final and not values["received_by"]:
        errors.append("A confirmed delivery needs the name of who received it.")
    if len(values["received_by"]) > 150:
        errors.append("Received by can be at most 150 characters.")
    if len(values["reference_no"]) > 100:
        errors.append("The delivery reference number can be at most 100 characters.")
    if not values["reason"]:
        errors.append("Enter the reason for the correction.")
    elif len(values["reason"]) > 2000:
        errors.append("The reason can be at most 2,000 characters.")
    if item.is_final and not password_ok(values["current_password"]):
        errors.append("Your current password is incorrect. Corrections to a confirmed delivery need it.")

    if errors:
        return values, None, errors
    cleaned = {"delivered_quantity": delivered, "delivery_date": received_on, "received_by": values["received_by"] or None,
               "reference_no": values["reference_no"] or None, "reason": values["reason"]}
    changed = []
    if delivered != item.delivered_quantity:
        changed.append("delivered quantity")
    if received_on != item.actual_delivery_date:
        changed.append("actual delivery date")
    if cleaned["received_by"] != item.received_by:
        changed.append("received by")
    if cleaned["reference_no"] != item.reference_no:
        changed.append("reference number")
    if not changed:
        return values, None, ["Nothing was changed. Edit at least one value to record a correction."]
    cleaned["changed"] = changed
    return values, cleaned, []


def correct(item, cleaned, user):
    previous_status, previous_total = item.status, item.delivered_quantity
    item.delivered_quantity = cleaned["delivered_quantity"]
    item.actual_delivery_date = cleaned["delivery_date"]
    item.received_by = cleaned["received_by"]
    item.reference_no = cleaned["reference_no"]
    reopened = item.is_final and item.delivered_quantity < item.quantity
    if item.delivered_quantity < item.quantity:
        if item.status in ("DELIVERED", "PARTIAL", "IN_TRANSIT"):
            item.status = "PARTIAL" if item.delivered_quantity else "IN_TRANSIT"
        item.confirmed_at = None
        item.confirmed_by = None
    item.updated_by = user.id
    item.updated_at = func.now()
    db.session.flush()
    note = f"Reason: {cleaned['reason']}. Changed: {', '.join(cleaned['changed'])}"
    if "delivered quantity" in cleaned["changed"]:
        note += f" ({previous_total:,} → {item.delivered_quantity:,})"
    if reopened:
        note += ". The confirmed delivery was reopened"
    _transaction(item, user, "CORRECTED", previous_status, quantity=item.delivered_quantity - previous_total,
                 delivery_date=cleaned["delivery_date"], received_by=cleaned["received_by"],
                 reference_no=None, remarks=note)
    audit.log_event("PROCUREMENT_DELIVERY_CORRECTED", category="USER",
                    remarks=f"Corrected \"{item.item_name}\": {note}")
    return reopened


def version_of(item):
    """A token for optimistic locking: changes whenever the record is saved."""
    stamp = item.updated_at.isoformat() if isinstance(item.updated_at, datetime) else str(item.updated_at or "")
    return f"{item.delivered_quantity}:{item.status}:{stamp}"
