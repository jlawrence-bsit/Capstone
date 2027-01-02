"""Transferring components of a PC on their own (the Transfer form, Laboratory Custodian): a mouse, a memory, a cable, ...

A component has a status, not a property number, so what moves is its status with its issue: it becomes Missing at the PC it leaves, and the PC
that receives it, in any laboratory, takes its status. That PC must be without a working one: its own is Missing, Not Applicable, for repair or
not working, and is replaced. Without a receiving PC the component goes to the Storage Room or to a typed place. The condition of both PCs
follows their internal parts (laboratories.apply_statuses). A component that is an item of its own, with its own property number, is transferred as
that item. The report is one of equipment_transfers, each component a line with the property number of the PC it came from. The caller commits.
"""
import re
from collections import namedtuple

from database.connection import db
from database.models import EquipmentTransfer, EquipmentTransferItem, LabStation, utcnow
from services.lab_custodian import equipment_transfers as rules
from services.lab_custodian import laboratories as labs
from services.lab_custodian import pc_distribution
from services.shared import audit, listing
from services.shared.archive import actor_name

TransferError = rules.TransferError
Offer = namedtuple("Offer", "asset station parts")  # a PC, where it is, and [{key, label, status, state, issue}] that can be taken from it


def offer(items, lab):
    """The PC whose components can be transferred, when `items` (equipment_transfers.Item) are those of one PC; else None."""
    pc = [item for item in items if labs.is_pc(item.asset)]
    if len(pc) != 1 or pc[0].station is None or any(item.station is not pc[0].station for item in items):
        return None
    station, parts = pc[0].station, []
    for key, label in labs.components_of(lab):
        part = labs.component(station, key)
        if key != "system_unit" and not part["fixed"] and part["status"] not in ("", labs.MISSING, labs.NOT_APPLICABLE):
            parts.append({"key": key, "label": labs.tidy_heading(label), **{name: part[name] for name in ("status", "state", "issue")}})
    return Offer(pc[0].asset, station, parts) if parts else None


def destinations():
    """[Place] for components: every laboratory, also the one they are in, then the Storage Room."""
    found = []
    for lab in pc_distribution.every_lab():
        have = labs.pc_count(lab)
        found.append(rules.Place(lab.name, f"{have} PC{'s' if have != 1 else ''}", True, lab))
    return [*found, rules.Place(rules.STORAGE, "", True, None)]


def _needs(station, keys):
    """{component: its status} of those of `keys` that this PC can receive: it has no working one, nor one that is an item of its own."""
    found = {}
    for key in keys:
        part = labs.component(station, key)
        if not part["fixed"] and part["status"] not in ("", labs.WORKING):
            found[key] = part["status"]
    return found


def receivers(found):
    """{laboratory: [[PC number, {component: its status}]]} of the PCs that can receive at least one of the components of an offer."""
    keys, every = [part["key"] for part in found.parts], {}
    for lab in labs.with_stations():
        here = set(dict(labs.components_of(lab))) & set(keys)
        every[lab.name] = [[station.name, needed] for station in lab.stations
                           if station.station_id != found.station.station_id and not labs.vacant(station) and (needed := _needs(station, here))]
    return every


def form_values(form, found):
    """What the form says about components: {"parts": their keys, "to_pc": the number of the PC that receives them}."""
    sent = set(form.getlist("part"))
    return {"parts": [part["key"] for part in found.parts if part["key"] in sent], "to_pc": rules.it_assets.clean_text(form.get("to_pc"))[:50]}


def _number(name):
    """PC 3, pc-3 and 3 are one PC."""
    return re.sub(r"^pc[\s.#-]*(?=\w)", "", name.strip().lower())


def _receiver(values, place, found):
    """The PC that receives the components, None when they go to no laboratory. Raises TransferError when it cannot."""
    if place.lab is None:
        return None
    if not values["to_pc"]:
        raise TransferError("Select the PC that receives the components.")
    station = next((s for s in place.lab.stations if _number(s.name) == _number(values["to_pc"]) and not labs.vacant(s)), None)
    if station is None:
        raise TransferError(f"There is no PC {_number(values['to_pc']).upper()} in {place.name}.")
    if station.station_id == found.station.station_id:
        raise TransferError(f"The components are already at {labs.pc_name(station.name)}.")
    needed = _needs(station, set(values["parts"]) & set(dict(labs.components_of(place.lab))))
    if has := [part["label"] for part in found.parts if part["key"] in values["parts"] and part["key"] not in needed]:
        raise TransferError(f"{labs.pc_name(station.name)} of {place.name} cannot receive: {', '.join(has)}. It already has a working one.")
    return station


def form_problems(values, found, lab):
    choices = destinations()
    problems = [] if values["parts"] else ["Select at least one component."]
    problems += rules.form_problems(values, choices, lab)
    if values["parts"] and values["to"]:
        try:
            _receiver(values, rules.place_of(values["to"], choices), found)
        except TransferError as error:
            problems.append(str(error))
    return problems


def transfer(station_id, lab_id, values, user):
    """Transfer components of a PC (form_problems has none). Returns (the report, the PC that received them or None)."""
    pc_distribution.lock()
    labs.forget_records()
    place = rules.place_of(values["to"], destinations())
    ids = {station_id} | {s.station_id for s in place.lab.stations if _number(s.name) == _number(values["to_pc"])} if place.lab else {station_id}
    LabStation.query.filter(LabStation.station_id.in_(ids)).order_by(LabStation.station_id).with_for_update().populate_existing().all()
    lab, items = rules.items_at([station_id])
    found = offer(items, lab) if lab is not None and lab.lab_id == lab_id else None
    chosen = [part for part in found.parts if part["key"] in values["parts"]] if found else []
    if not chosen or len(chosen) != len(values["parts"]):
        raise TransferError("Some of these components are no longer at this PC. Open the PC and choose them again.")
    receiver = _receiver(values, place, found)
    replaced = _needs(receiver, values["parts"]) if receiver is not None else {}
    asset, source = found.asset, found.station
    report = EquipmentTransfer(report_number=rules._next_number(), transferred_on=listing.iso_date(values["transferred_on"]), from_place=lab.name, to_place=place.name,
                               created_at=utcnow(), created_by=user.id, created_by_name=actor_name(user),
                               **{key: values[key] or None for key, *_ in rules.TEXTS})
    report.items = [EquipmentTransferItem(
        asset_id=asset.asset_id, property_number=asset.property_number, description=f"{part['label']} (component of {labs.pc_name(source.name)})",
        condition=labs.status_text(part["status"], part["issue"])[:255], accountable_person=asset.accountable_person, from_pc=source.name,
        to_pc=receiver.name if receiver is not None else None) for part in chosen]
    db.session.add(report)
    labs.apply_statuses(source, {part["key"]: labs.MISSING for part in chosen}, user, log=False)
    if receiver is not None:
        labs.apply_statuses(receiver, {part["key"]: part["status"] for part in chosen}, user, log=False,
                            issues={part["key"]: part["issue"] for part in chosen})
    gone = [f"{part['label']} ({old})" for part in chosen if (old := replaced.get(part["key"])) in (labs.FOR_REPAIR, labs.NOT_WORKING)]
    audit.log_event(rules.TRANSFERRED, category="USER", remarks=(
        f"{len(chosen)} component{'s were' if len(chosen) != 1 else ' was'} transferred from {labs.pc_name(source.name)} of {lab.name} to "
        f"{f'{labs.pc_name(receiver.name)} of ' if receiver is not None else ''}{place.name} ({report.report_number}): "
        f"{', '.join(part['label'] for part in chosen)}.{f' Replaced there: ' + ', '.join(gone) + '.' if gone else ''} Received by {report.received_by}."))
    db.session.flush()
    labs.forget_records()
    return report, receiver
