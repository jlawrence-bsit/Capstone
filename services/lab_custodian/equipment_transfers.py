"""Transfer Report (Laboratory Custodian): equipment moved from a laboratory to another one, to the Storage Room, or to a place that is typed.

The items of one or more PCs of a laboratory (items_at), or one item (items_of), go to one destination with one form: the date, who released and
who received them, who approved it and the reason. A PC takes the first free PC number of the new laboratory, or a new one after its last, and its
other items go with it; an item on its own goes to the first PC there without one. Macs and Windows PCs do not
share a laboratory (pc_distribution.room_for). A person decides here: a laboratory can have more than CAPACITY PCs, which is the limit of the
automatic assignment only. A typed place that is no laboratory (a faculty room, ...) works as the Storage Room does. The PC number that was left stays, free for another PC. The Location of an item becomes its new place; its
Accountable Person, which is that of its file, stays as it is.

Each transfer is kept as a report (equipment_transfers) with the items as they were on that day, so a later change of an item never changes
it. Every function changes the session only: the caller commits. Until migrations/manual/45_equipment_transfers.sql is run nothing can be
transferred. Not to be confused with services/shared/transfer_history.py, the history of imported and exported files.
"""
import re
from collections import Counter, namedtuple

from sqlalchemy import func, or_, text

from database.connection import db
from database.models import EquipmentTransfer, EquipmentTransferItem, ItAsset, LabStation, utcnow
from services.lab_custodian import equipment_disposal, it_assets, laboratory_items, pc_distribution
from services.lab_custodian import laboratories as labs
from services.shared import audit, listing, page_cache
from services.shared.archive import actor_name
from services.shared.filtering import any_of, count, listed, picked, picks
from services.shared.neat_text import neat
from services.shared.search import best_first, matches_any

PANEL = "Transfer Report"
TRANSFERRED = "EQUIPMENT_TRANSFERRED"
STORAGE = pc_distribution.STORAGE
MOST = 200  # PCs or items transferred at once
NAME_LONGEST, REASON_LONGEST, PLACE_LONGEST = 150, 1000, 150
TEXTS = (("released_by", "Released By", NAME_LONGEST, True), ("received_by", "Received By", NAME_LONGEST, True),
         ("approved_by", "Approved By", NAME_LONGEST, False), ("reason", "Reason for Transfer", REASON_LONGEST, True))
Item = namedtuple("Item", "asset station")  # station: None for an item of the laboratory that is at no PC (laboratory_items)
Place = namedtuple("Place", "name note fits lab")  # a choice of Transfer To; note: its PCs; fits: whether the items can go there; lab: None for none
_READY = []


class TransferError(Exception):
    """What stops a transfer, in words for the form."""


def ready():
    """Whether migrations/manual/45_equipment_transfers.sql was run."""
    if not _READY and db.session.execute(text("SELECT to_regclass('equipment_transfer_items')")).scalar() is not None:
        _READY.append(True)
    return bool(_READY)


# ------------------------------------------------------------------ what is transferred
def _at(stations):
    """{station: its items}: those put there, and the one its serial number names."""
    keys = {lab: labs.serial_columns(lab) for lab in {station.lab for station in stations}}
    matched = labs.match_serials(labs.detail_of(s, key) for s in stations for key in keys[s.lab])
    named, gone, found = labs.assets_by_number(matched.values()), equipment_disposal.ids(), {}
    for station in stations:
        here = {a.asset_id: a for a in station.assets}
        for key in keys[station.lab]:
            if asset := named.get(matched.get(labs.plain_serial(labs.detail_of(station, key)))):
                here.setdefault(asset.asset_id, asset)
        found[station] = [asset for id_, asset in here.items() if id_ not in gone]
    return found


def transferable(lab):
    """The ids of the stations of a laboratory that have an item to transfer."""
    return {station.station_id for station, items in _at(lab.stations).items() if items} if ready() else set()


def can_transfer(station):
    return ready() and bool(_at([station])[station])


def _order(item):
    if item.station is None:  # after those at a PC
        return float("inf"), 0, True, item.asset.property_number.lower()
    return item.station.position, item.station.station_id, not labs.is_pc(item.asset), item.asset.station_slot or ""


def items_at(station_ids):
    """(laboratory, [Item]) of these stations of one laboratory: each item at each of them. (None, []) without any."""
    stations = LabStation.query.filter(LabStation.station_id.in_(set(station_ids))).all() if station_ids else []
    stations = [s for s in stations if s.lab_id == stations[0].lab_id][:MOST]
    found = sorted((Item(a, s) for s, items in _at(stations).items() for a in items), key=_order)
    return (stations[0].lab, found) if found else (None, [])


def items_of(asset_ids, lab_id=None):
    """(laboratory, [Item]) of these items that are in one laboratory: lab_id, or the one they are in."""
    asset_ids = list(dict.fromkeys(asset_ids))[:MOST * 5]
    gone = equipment_disposal.ids()
    assets = [a for a in ItAsset.query.filter(ItAsset.asset_id.in_(asset_ids)) if a.asset_id not in gone] if asset_ids else []
    places, found, lab = labs.places([a.property_number for a in assets]) if assets else {}, [], None
    assigned = laboratory_items.labs_of([a.asset_id for a in assets])
    for asset in assets:
        every = [(place, station) for place, station, _ in places.get(asset.property_number, ())]
        if not every and asset.asset_id in assigned:
            every = [(assigned[asset.asset_id], None)]
        here = [(place, station) for place, station in every if (lab is None or place is lab) and lab_id in (None, place.lab_id)]
        if here:
            here.sort(key=lambda pair: pair[1] and pair[1].station_id != asset.station_id)  # where it was put comes first
            lab = here[0][0]
            found.append(Item(asset, here[0][1]))
    return lab, sorted(found, key=_order)


def statuses(items, lab):
    """{asset id: (its status, as item_state, [(component, what is wrong)])} of the items at a PC: of a PC that of the whole PC, as on the
    page of its laboratory; of another item its own as a component."""
    parts, found = labs.components_of(lab), {}
    for asset, station in items:
        if station is None or not parts:
            continue
        if labs.is_pc(asset):
            if status := labs.pc_status(station, parts):
                found[asset.asset_id] = status, labs.PC_STATUS_STATE[status], labs.part_issues(station, [part for part in parts if part[0] != "system_unit"])
        elif asset.station_slot and (part := labs.component(station, asset.station_slot))["item"] is asset and part["status"]:
            found[asset.asset_id] = part["status"], part["state"], []
    return found


# ------------------------------------------------------------------ where to
def destinations(items, lab):
    """[Place] the form offers: the other laboratories, each with its PCs, then the Storage Room."""
    pcs = [item.asset for item in items if labs.is_pc(item.asset)]
    every, found = pc_distribution.every_lab(), []
    room, macs = pc_distribution.room_for(pcs, every)
    for other in every:
        if other.lab_id == lab.lab_id:
            continue
        have, fits = room[other]
        why = "" if fits else ", for Windows PCs only" if macs else ", for Mac PCs only"
        found.append(Place(other.name, f"{have} PC{'s' if have != 1 else ''}{why}", fits, other))
    return [*found, Place(STORAGE, "", True, None)]


def _plain(name):
    """Laboratory 2, LABORATORY 2, Lab 2 and lab2 are one place."""
    return re.sub(r"[\W_]+", "", name.lower().replace("laboratory", "lab"))


def place_of(name, choices):
    """The Place of what was picked or typed in Transfer To: one of the choices, or else a place of its own."""
    same = [c for c in choices if c.name.lower() == name.lower()] or [c for c in choices if _plain(c.name) == _plain(name)]
    return same[0] if same else Place(neat(name), "", True, None)


def form_values(form):
    clean = it_assets.clean_text
    return {"transferred_on": form.get("transferred_on", "").strip(), "to": clean(form.get("to")),
            "released_by": clean(form.get("released_by")), "received_by": clean(form.get("received_by")),
            "approved_by": clean(form.get("approved_by")), "reason": it_assets.clean_long(form.get("reason"))}


def form_problems(values, choices, lab):
    problems, day = [], listing.iso_date(values["transferred_on"])
    if day is None:
        problems.append("Choose the date of transfer.")
    elif day > it_assets.today():
        problems.append("The date of transfer cannot be in the future.")
    elif day.year < 1990:
        problems.append("Check the year of the date of transfer.")
    to = place_of(values["to"], choices)
    if not _plain(values["to"]):
        problems.append("Select or enter where the equipment is transferred to.")
    elif len(values["to"]) > PLACE_LONGEST:
        problems.append(f"Transfer To can have at most {PLACE_LONGEST} characters.")
    elif not to.fits:
        problems.append(f"The equipment cannot go to {to.name} ({to.note}).")
    elif to not in choices and _plain(to.name) == _plain(lab.name):
        problems.append(f"The equipment is already in {lab.name}.")
    for key, label, longest, needed in TEXTS:
        if needed and not values[key]:
            problems.append(f"Enter {label}.")
        elif len(values[key]) > longest:
            problems.append(f"{label} can have at most {longest:,} characters.")
    return problems


SUGGESTED = 8  # names offered for each signatory


def signatories(user):
    """{field: [[name, its note, False]]} offered for who released, received and approved a transfer; another name can be typed. Released By: the
    Laboratory Custodian only, who is the user; the others: the names of the latest reports."""
    T, found = EquipmentTransfer, {"released_by": [[user.full_name, user.position or "", False]]}
    for key in ("received_by", "approved_by"):
        column = getattr(T, key)
        names = db.session.query(column).filter(column.isnot(None)).group_by(column).order_by(func.max(T.transfer_id).desc()).limit(SUGGESTED)
        once = {}
        for (name,) in names:
            once.setdefault(name.lower(), [name, "", False])
        found[key] = list(once.values())
    return found


# ------------------------------------------------------------------ the transfer
def _next_number():
    """PTR-2027-01, 02, ... of this year (100 after 99). Called with pc_distribution's lock."""
    start = f"PTR-{it_assets.today().year}-"
    used = [int(number.removeprefix(start)) for (number,) in db.session.query(EquipmentTransfer.report_number).filter(
        EquipmentTransfer.report_number.startswith(start, autoescape=True))]
    return f"{start}{max(used, default=0) + 1:02d}"


def _put(items, lab, user):
    """Put items that were taken out of their laboratory in another one. Returns {asset id: its new station, None for one at no PC}."""
    pcs = [item for item in items if labs.is_pc(item.asset)]
    stations = pc_distribution.seat([item.asset for item in pcs], lab, user)
    placed = {item.asset.asset_id: station for item, station in zip(pcs, stations)}
    together = {item.station.station_id: station for item, station in zip(pcs, stations)}  # its old PC: its new one
    for item in items:
        asset = item.asset
        if asset.asset_id in placed:
            continue
        if item.station is None:
            laboratory_items.put(asset, lab, user)
            placed[asset.asset_id] = None
            continue
        slot = item.slot or labs.slot_in(asset, labs.item_columns(lab))
        label = labs.SLOT_LABEL.get(slot, slot and labs.label_of(lab, slot))
        if slot is None:
            raise TransferError(f"{lab.name} has no column for property {asset.property_number}.")
        db.session.flush()
        station = together.get(item.station.station_id)
        if station is None:  # on its own: the first PC without one
            station = next((s for s in lab.stations if (s.assets or any(labs.detail_of(s, key) for key in labs.serial_columns(lab)))
                            and slot not in labs.slots_of(s)), None)
            if station is None:
                raise TransferError(f"Every PC of {lab.name} already has a {label}." if lab.stations else f"{lab.name} has no PC yet.")
        labs.place_asset(asset, station, slot, user, log=False)
        placed[asset.asset_id] = station
    return placed


_Taken = namedtuple("_Taken", "asset station slot")


def transfer(asset_ids, lab_id, values, user, acquired_on=lambda asset: None):
    """Transfer these items of a laboratory (form_problems(values) has none). acquired_on(asset): its full acquisition date, for the
    report. Returns the report; raises TransferError when something changed since the form was opened."""
    pc_distribution.lock()
    labs.forget_records()
    asset_ids = set(asset_ids)
    ItAsset.query.filter(ItAsset.asset_id.in_(asset_ids)).order_by(ItAsset.asset_id).with_for_update().populate_existing().all()
    lab, items = items_of(asset_ids, lab_id)
    if lab is None or {item.asset.asset_id for item in items} != asset_ids:
        raise TransferError("Some of these items are no longer in this laboratory. Open the laboratory and choose them again.")
    place = place_of(values["to"], destinations(items, lab))
    if not place.fits:
        raise TransferError("The chosen laboratory has changed. Choose where the equipment is transferred to again.")
    to, source, destination = place.lab, lab.name, place.name
    report = EquipmentTransfer(report_number=_next_number(), transferred_on=listing.iso_date(values["transferred_on"]), from_place=source, to_place=destination,
                               created_at=utcnow(), created_by=user.id, created_by_name=actor_name(user),
                               **{key: values[key] or None for key, *_ in TEXTS})
    db.session.add(report)
    lines, taken, statuses = {}, [], {}  # statuses: of the components of each PC
    places = labs.places([item.asset.property_number for item in items])
    for asset, station in items:
        lines[asset.asset_id] = EquipmentTransferItem(
            asset_id=asset.asset_id, property_number=asset.property_number, description=asset.description,
            acquired=str(acquired_on(asset) or asset.acquisition_year or asset.acquisition_date_text or "")[:50] or None, acquisition_cost=asset.acquisition_cost,
            condition=asset.condition, accountable_person=asset.accountable_person, from_pc=station.name if station else None)
        taken.append(_Taken(asset, station, asset.station_slot))
        for _, place, _ in places.get(asset.property_number, ()):
            statuses[asset.asset_id] = equipment_disposal.take_out(asset, place, user).get("status") or statuses.get(asset.asset_id)
        laboratory_items.take(asset)
    db.session.flush()
    for _, station, _ in taken:
        if station is not None:
            db.session.expire(station, ["assets"])
    if to:
        for id_, station in _put(taken, to, user).items():
            lines[id_].to_pc = station.name if station else None
            if station is not None and statuses.get(id_):
                station.details = {**(station.details or {}), labs.STATUS: statuses[id_]}
    else:
        for asset, station, slot in (one for one in taken if one.station is not None):  # taken out by a person: it does not wait to be assigned (pc_distribution.waiting)
            audit.log_event(labs.ASSET_TAKEN, category="USER", remarks=labs.station_remark(
                station, f"{labs.asset_label(asset)} removed from {labs.label_of(lab, slot) if slot else labs.STATION_LABEL}; moved to {destination}"))
    for asset, _, _ in taken:
        asset.location, asset.updated_at, asset.updated_by = destination, utcnow(), user.id
    report.items = list(lines.values())
    numbers = [item.property_number for item in report.items]
    some = ", ".join(numbers[:10]) + (f" and {len(numbers) - 10} more" if len(numbers) > 10 else "")
    audit.log_event(TRANSFERRED, category="USER", remarks=(
        f"{len(numbers)} equipment item{'s were' if len(numbers) != 1 else ' was'} transferred from {source} to {destination} "
        f"({report.report_number}): {some}. Received by {report.received_by}."))
    db.session.flush()
    labs.forget_records()
    return report


# ------------------------------------------------------------------ what was transferred, in a word
OTHER = "Other Equipment"


def _find_names():
    from services.lab_custodian import asset_imports, serviceable_life_items
    I, A = EquipmentTransferItem, ItAsset
    rows = db.session.query(I.transfer_id, I.transfer_item_id, I.description, I.asset_id).order_by(I.transfer_item_id).all()
    whole = {row.asset_id for row in rows if row.asset_id and not _COMPONENT.fullmatch(row.description or "")}
    kinds = asset_imports.types_of(db.session.query(A.asset_id, A.description, A.first_import_id, A.last_import_id).filter(A.asset_id.in_(whole)).all()) if whole else {}
    found = {}
    for row in rows:
        part = _COMPONENT.fullmatch(row.description or "")
        kind = part[1] if part else kinds.get(row.asset_id) or labs.item_type(row.description)
        if kind == "PC":
            kind = labs.MAC_PC if row.asset_id in serviceable_life_items.macs() else labs.WINDOWS_PC
        found.setdefault(row.transfer_id, Counter())[OTHER if kind in ("", "Other") else kind] += 1
    return found


_COMPONENT = re.compile(r"(.+) \(component of .+\)", re.DOTALL)  # component_transfers._line


def item_names():
    """{transfer id: {what was transferred: how many}}: Windows PC, Mac PC, Printer, ..., or the component (Mouse, Keyboard, ...)."""
    return page_cache.once("_transfer_item_names", _find_names)


def _with_item(name):
    """The transfers of this kind of item."""
    return EquipmentTransfer.transfer_id.in_([id_ for id_, names in item_names().items() if name in names])


# ------------------------------------------------------------------ the list
def list_filters(args):
    start, end = listing.date_span(args)
    return {"q": args.get("q", "").strip()[:100], "item": picked(args, "item", longest=100), "location": picked(args, "location"), "from": start, "to": end}


def _all():
    return EquipmentTransfer.query.select_from(EquipmentTransfer)


def _at_place(name):
    T = EquipmentTransfer
    return or_(func.lower(T.from_place) == name.lower(), func.lower(T.to_place) == name.lower())


def _has_item(pattern, word):
    T, I = EquipmentTransfer, EquipmentTransferItem
    named = [id_ for id_, names in item_names().items() if any(word.lower() in name.lower() for name in names)]
    return T.transfer_id.in_(named) | T.transfer_id.in_(db.select(I.transfer_id).where(or_(*(c.ilike(pattern) for c in (I.property_number, I.description, I.accountable_person)))))


def _conditions(filters):
    T, used = EquipmentTransfer, {}
    if filters["q"]:
        used["q"] = matches_any(filters["q"], T.report_number, T.from_place, T.to_place, T.released_by, T.received_by, T.approved_by, T.reason,
                                _has_item, among=_all())
    if filters["item"]:
        used["item"] = any_of(_with_item, filters["item"])
    if filters["location"]:
        used["location"] = any_of(_at_place, filters["location"])
    if filters["from"]:
        used["from"] = T.transferred_on >= filters["from"]
    if filters["to"]:
        used["to"] = T.transferred_on <= filters["to"]
    return used


def filter_options(filters):
    from services.lab_custodian.asset_maintenance import kind_order
    T, items = EquipmentTransfer, sorted({name for names in item_names().values() for name in names} | set(picks(filters["item"])), key=kind_order)
    names = [name for (name,) in db.session.query(T.from_place).union(db.session.query(T.to_place))]
    names = sorted({name.lower(): name for name in names}.values(), key=lambda name: (name == STORAGE, _natural(name)))
    n = count(_all(), _conditions(filters), {"item": {name: _with_item(name) for name in items}, "location": {name: _at_place(name) for name in names}})
    return {"item": listed("All Items", items, n["item"]), "location": listed("All Locations", names, n["location"])}


def _natural(name):
    """Laboratory 2 before Laboratory 10."""
    return [(int(part), "") if part.isdigit() else (-1, part) for part in re.findall(r"\d+|\D+", name.lower())]


def transfers_query(filters):
    """The reports, the latest first."""
    T, used = EquipmentTransfer, _conditions(filters)
    return _all().filter(*used.values()).order_by(*best_first(used), T.transferred_on.desc(), T.transfer_id.desc())
