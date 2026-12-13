"""Delivery Monitoring rules: item types, stages, statuses and form validation."""

from datetime import date

from database.models import DeliveryItem

ITEM_TYPES = {"SUPPLY": "Supply", "PROPERTY": "Property"}

# Plural headings used when the panels split items by type.
ITEM_TYPE_GROUPS = {"SUPPLY": "Supplies", "PROPERTY": "Properties"}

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

STAGES = {"BIDDING": "Bidding", "ON_DELIVERY": "On Delivery"}

# Status choices per stage, in display order. Keep in step with ck_delivery_item_stage_status.
STATUSES = {
    "BIDDING": {
        "OPEN": "Open for Bidding",
        "EVALUATION": "Under Evaluation",
        "AWARDED": "Awarded",
        "FAILED": "Failed Bidding",
    },
    "ON_DELIVERY": {
        "IN_TRANSIT": "In Transit",
        "DELAYED": "Delayed",
        "PARTIAL": "Partially Delivered",
        "DELIVERED": "Delivered",
    },
}

# Pill colour per status (classes from the shared stylesheet).
STATUS_TONES = {
    "OPEN": "info", "EVALUATION": "pending", "AWARDED": "approved", "FAILED": "rejected",
    "IN_TRANSIT": "info", "DELAYED": "rejected", "PARTIAL": "pending", "DELIVERED": "approved",
}

STAGE_SLUGS = {"bidding": "BIDDING", "on-delivery": "ON_DELIVERY"}


def status_label(item):
    return STATUSES.get(item.stage, {}).get(item.status, item.status)


def items_by_stage():
    """{stage: {item_type: [items]}}, newest change first."""
    items = DeliveryItem.query.order_by(DeliveryItem.updated_at.desc(), DeliveryItem.item_id.desc()).all()
    grouped = {stage: {item_type: [] for item_type in ITEM_TYPES} for stage in STAGES}
    for item in items:
        grouped.setdefault(item.stage, {}).setdefault(item.item_type, []).append(item)
    return grouped


def blank_values(stage="BIDDING"):
    return {
        "item_name": "", "item_type": "SUPPLY", "quantity": "1", "unit": UNITS["SUPPLY"][0], "unit_other": "",
        "supplier": "", "stage": stage, "status": next(iter(STATUSES[stage])), "expected_date": "", "remarks": "",
    }


def values_from_item(item):
    unit = item.unit or ""
    custom = bool(unit) and unit not in UNITS.get(item.item_type, [])
    return {
        "item_name": item.item_name, "item_type": item.item_type, "quantity": str(item.quantity),
        "unit": OTHER_UNIT if custom else unit, "unit_other": unit if custom else "",
        "supplier": item.supplier or "", "stage": item.stage, "status": item.status,
        "expected_date": item.expected_date.isoformat() if item.expected_date else "", "remarks": item.remarks or "",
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


def parse_form(form):
    """Return (values, cleaned, errors). `values` refills the form; `cleaned` is set only when there are no errors."""
    values = {key: (form.get(key) or "").strip() for key in blank_values()}
    errors = []

    if not values["item_name"]:
        errors.append("Enter the item name.")
    elif len(values["item_name"]) > 200:
        errors.append("The item name can be at most 200 characters.")

    if values["item_type"] not in ITEM_TYPES:
        errors.append("Choose whether the item is Property or Supply.")

    try:
        quantity = int(values["quantity"])
        if quantity < 1 or quantity > 1_000_000:
            raise ValueError
    except ValueError:
        quantity = None
        errors.append("Enter a quantity from 1 to 1,000,000.")

    unit = _clean_unit(values, errors) if values["item_type"] in ITEM_TYPES else None
    if len(values["supplier"]) > 200:
        errors.append("The supplier can be at most 200 characters.")
    if len(values["remarks"]) > 2000:
        errors.append("Remarks can be at most 2,000 characters.")

    if values["stage"] not in STAGES:
        errors.append("Choose Bidding or On Delivery.")
    elif values["status"] not in STATUSES[values["stage"]]:
        errors.append(f"Choose a status that belongs to {STAGES[values['stage']]}.")

    expected = None
    if values["expected_date"]:
        try:
            expected = date.fromisoformat(values["expected_date"])
        except ValueError:
            errors.append("Enter a valid expected date.")

    if errors:
        return values, None, errors

    cleaned = {
        "item_name": values["item_name"], "item_type": values["item_type"], "quantity": quantity,
        "unit": unit, "supplier": values["supplier"] or None, "stage": values["stage"],
        "status": values["status"], "expected_date": expected, "remarks": values["remarks"] or None,
    }
    return values, cleaned, []
