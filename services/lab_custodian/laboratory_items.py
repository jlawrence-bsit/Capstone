"""Assigning one item to a laboratory from its page, and the equipment of a laboratory that is at no PC: an air conditioner, a printer, or any other
item that is not a PC (Laboratory Custodian). A PC that is assigned this way gets a PC number of the laboratory (pc_distribution.seat).

Nothing is put here by the system: a person assigns an item from its page (assign). From then on its Location is its laboratory, and
Transfer (equipment_transfers.py) moves it. PCs, and what is put at a PC number, are in laboratories.py and pc_distribution.py.
Until migrations/manual/46_laboratory_items.sql is run nothing can be assigned, and every function finds nothing.
"""
from flask import has_app_context
from sqlalchemy import func, text

from database.connection import db
from database.models import ItAsset, Laboratory, LaboratoryItem, utcnow
from services.lab_custodian import laboratories as labs
from services.shared import audit

ASSIGNED = "LAB_ITEM_ASSIGNED"
_READY = []


class AssignError(Exception):
    """What stops an assignment, in words for the form."""


def ready():
    """Whether migrations/manual/46_laboratory_items.sql was run."""
    if not _READY and db.session.execute(text("SELECT to_regclass('laboratory_items')")).scalar() is not None:
        _READY.append(True)
    return bool(_READY)


def lab_of(asset):
    """The laboratory an item was assigned to, or None."""
    return labs_of([asset.asset_id]).get(asset.asset_id)


def labs_of(asset_ids):
    """{asset id: its laboratory} of those of these items that were assigned to one."""
    ids = list(asset_ids)
    if not ids or not ready():
        return {}
    return dict(db.session.query(LaboratoryItem.asset_id, Laboratory).join(Laboratory, Laboratory.lab_id == LaboratoryItem.lab_id)
                .filter(LaboratoryItem.asset_id.in_(ids)).all())


def items_in(lab):
    """The items assigned to a laboratory, by property number."""
    return ItAsset.query.join(LaboratoryItem, LaboratoryItem.asset_id == ItAsset.asset_id).filter(LaboratoryItem.lab_id == lab.lab_id).order_by(
        func.lower(ItAsset.property_number)).all() if ready() else []


def numbers():
    """{laboratory id: the Property Numbers of the items assigned to it}."""
    found = {}
    if ready():
        for lab_id, number in db.session.query(LaboratoryItem.lab_id, ItAsset.property_number).join(ItAsset, ItAsset.asset_id == LaboratoryItem.asset_id):
            found.setdefault(lab_id, set()).add(number)
    return found


def every_number():
    return set().union(*numbers().values())


def can_assign(asset, record):
    """Whether an item can be assigned from its page: it is in no laboratory yet.
    record: its laboratories.station_record."""
    return record is None and (ready() or labs.is_pc(asset)) and lab_of(asset) is None


def choices(asset):
    """[(laboratory, a note beside its name, whether the item can go there)], in the order of Laboratory Management. A PC goes to one of its kind
    that has room (pc_distribution: Macs and Windows PCs apart, CAPACITY PCs)."""
    if not labs.is_pc(asset):
        return [(lab, "", True) for lab in Laboratory.query.order_by(labs._natural(Laboratory.name), Laboratory.lab_id)]
    from services.lab_custodian import pc_distribution
    room, mac = pc_distribution.room_for([asset], pc_distribution.every_lab())
    found = []
    for lab, (have, its_kind) in room.items():
        full = have >= pc_distribution.CAPACITY
        why = "full" if full and its_kind else f"for {'Windows' if mac else 'Mac'} PCs only" if not its_kind else f"{have} PC{'s' if have != 1 else ''}"
        found.append((lab, why, its_kind and not full))
    return found


def put(asset, lab, user):
    """Put an item that is in no laboratory in one. Its Location is set by the caller."""
    db.session.add(LaboratoryItem(asset_id=asset.asset_id, lab_id=lab.lab_id, assigned_at=utcnow(), assigned_by=user.id))
    db.session.flush()


def take(asset):
    """Take an item out of the laboratory it was assigned to, if any."""
    if has_app_context() and ready():
        LaboratoryItem.query.filter_by(asset_id=asset.asset_id).delete(synchronize_session="fetch")


def assign(asset_id, lab_id, user):
    """Assign an item to a laboratory: (the item, the laboratory, the station of a PC or None). Raises AssignError when something changed since the form was opened.
    The caller commits."""
    from services.lab_custodian import equipment_disposal, pc_distribution
    pc_distribution.lock()
    labs.forget_records()
    asset = ItAsset.query.filter_by(asset_id=asset_id).with_for_update().populate_existing().first()
    lab = Laboratory.query.filter_by(lab_id=lab_id).with_for_update().first()
    if lab is None:
        raise AssignError("That laboratory is no longer in the list. Choose another one.")
    if asset is None or equipment_disposal.of(asset) or not can_assign(asset, labs.station_record(asset)):
        raise AssignError("This item can no longer be assigned. Open it again to see where it is.")
    station = None
    if labs.is_pc(asset):
        if not next((fits for one, _, fits in choices(asset) if one is lab), False):
            raise AssignError(f"{lab.name} cannot receive this PC. Choose another laboratory.")
        station = pc_distribution.seat([asset], lab, user)[0]
    else:
        put(asset, lab, user)
    was = asset.location
    asset.location, asset.updated_at, asset.updated_by = lab.name, utcnow(), user.id
    audit.log_event(ASSIGNED, category="USER", remarks=(
        f"Property {asset.property_number} was assigned to {f'{labs.pc_name(station.name)} of ' if station else ''}{lab.name}." + (f" Previous location: {was}." if was and was != lab.name else "")))
    db.session.flush()
    labs.forget_records()
    return asset, lab, station
