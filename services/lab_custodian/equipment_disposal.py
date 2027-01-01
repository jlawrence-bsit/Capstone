"""Equipment Disposal (Laboratory Custodian): the equipment that was condemned.

An item can be condemned when its condition is For Repair or Unserviceable, or when it is a PC that reached the end of its serviceable
life (reasons). It is then in this panel only: it leaves the list of IT Equipment Management, its PC in a laboratory (the PC number stays, free
for another PC) and its maintenance schedule, and it has no serviceable life reminder any more. Its record, its history and its
condition stay as they are, also when another file lists it again. Condemning is final: a condemned item cannot be restored.

The reason, the place and the assessment form (form_values) are kept in condemned_equipment. Every function changes the session only: the caller commits. Until
migrations/manual/44_condemned_equipment.sql is run nothing can be condemned.
"""
from flask import g, has_app_context
from sqlalchemy import func, text

from database.connection import db
from database.models import AssetMaintenance, CondemnedEquipment, ItAsset, utcnow
from services.shared import audit, listing
from services.shared.archive import actor_name
from services.shared.filtering import any_of, count, listed, picked
from services.shared.search import best_first, matches_any

PANEL = "Equipment Disposal"
CONDEMNED = "EQUIPMENT_CONDEMNED"
REPAIR, UNSERVICEABLE, LIFE_ENDED = REASONS = ("For Repair", "Unserviceable", "End of Serviceable Life")
MOST = 500  # items condemned at once
METHODS = ("Public Auction", "Donation", "Transfer to Another Agency", "Reuse of Parts", "Destruction")  # Recommended Disposal
NAME_LONGEST, FINDINGS_LONGEST = 150, 1000
_READY = []


def ready():
    """Whether migrations/manual/44_condemned_equipment.sql was run."""
    if not _READY and db.session.execute(text("SELECT to_regclass('condemned_equipment')")).scalar() is not None:
        _READY.append(True)
    return bool(_READY)


def ids():
    """The ids of the condemned items, kept for the rest of the request."""
    if not has_app_context():
        return frozenset()
    if "_condemned_ids" not in g:
        g._condemned_ids = frozenset(i for (i,) in db.session.query(CondemnedEquipment.asset_id)) if ready() else frozenset()
    return g._condemned_ids


def forget():
    if has_app_context():
        g.pop("_condemned_ids", None)


def in_use():
    """Query condition: the item was not condemned."""
    return ItAsset.asset_id.notin_(ids())


def of(asset):
    """The record of a condemned item, or None."""
    return db.session.get(CondemnedEquipment, asset.asset_id) if asset.asset_id in ids() else None


# ------------------------------------------------------------------ what can be condemned
def reason_of(asset, on=None):
    """Why an item can be condemned ("For Repair", "For Repair, End of Serviceable Life", ...), or "" when it cannot."""
    from services.lab_custodian import it_assets, laboratories
    on = on or it_assets.today()
    found = {2: [REPAIR], 3: [UNSERVICEABLE]}.get(it_assets.condition_state(asset.condition), [])
    if laboratories.is_pc(asset):
        life = it_assets.serviceable_life(asset, on)
        if life and life["ends"] and life["ends"] <= on.year:
            found = [*found, LIFE_ENDED]
    return ", ".join(found)


def reasons(assets):
    """{asset id: reason_of} of the items of a page that can be condemned."""
    if not ready():
        return {}
    gone = ids()
    return {a.asset_id: reason for a in assets if a.asset_id not in gone and (reason := reason_of(a))}


# ------------------------------------------------------------------ the assessment form
def to_assess(asset_ids):
    """[(item, its reason)] of these items that can be condemned, by property number."""
    from services.lab_custodian import laboratories as labs
    wanted = set(list(asset_ids)[:MOST])
    found = ItAsset.query.filter(ItAsset.asset_id.in_(wanted)).order_by(func.lower(ItAsset.property_number)).all() if wanted else []
    why, places = reasons(found), labs.places([a.property_number for a in found]) if found else {}
    return [(a, why[a.asset_id], next((f"{lab.name}, {labs.pc_name(station.name)}" for lab, station, _ in places.get(a.property_number, ())), a.location))
            for a in found if a.asset_id in why]


def form_values(form):
    from services.lab_custodian import it_assets
    clean = it_assets.clean_text
    return {"assessed_on": form.get("assessed_on", "").strip(), "assessed_by": clean(form.get("assessed_by")), "findings": it_assets.clean_long(form.get("findings")),
            "method": form.get("method", "").strip(), "approved_by": clean(form.get("approved_by"))}


def form_problems(values):
    from services.lab_custodian import it_assets
    problems, day = [], listing.iso_date(values["assessed_on"])
    if day is None:
        problems.append("Choose the date of assessment.")
    elif day > it_assets.today():
        problems.append("The date of assessment cannot be in the future.")
    elif day.year < 1990:
        problems.append("Check the year of the date of assessment.")
    for key, label, longest, needed in (("assessed_by", "Assessed By", NAME_LONGEST, True), ("findings", "Findings", FINDINGS_LONGEST, True),
                                        ("approved_by", "Approved By", NAME_LONGEST, False)):
        if needed and not values[key]:
            problems.append(f"Enter {label}.")
        elif len(values[key]) > longest:
            problems.append(f"{label} can have at most {longest:,} characters.")
    if values["method"] not in METHODS:
        problems.append("Choose the recommended disposal.")
    return problems


# ------------------------------------------------------------------ condemning
def _locked(asset_ids):
    return (ItAsset.query.filter(ItAsset.asset_id.in_(asset_ids)).order_by(ItAsset.asset_id)
            .with_for_update().populate_existing().all())


def _forget_all():
    from services.lab_custodian import laboratories
    forget()
    laboratories.forget_records()


def take_out(asset, station, user):
    """Take a PC or another item off its place in a laboratory. Returns where it was."""
    from services.lab_custodian import laboratories as labs
    from services.lab_custodian.pc_distribution import MARK
    place = {"station": station.station_id}
    kept = (station.details or {}).get(labs.STATUS) if labs.is_pc(asset) else None
    if asset.station_id == station.station_id:
        place["slot"] = asset.station_slot
        labs.take_asset(asset, user, log=False)
    details = dict(station.details or {})
    mark = details.pop(MARK, None)
    if mark not in (None, str(asset.asset_id)):
        details[MARK] = mark  # another PC was put here
    for key in labs.serial_columns(station.lab):  # named by its serial number instead
        name = labs.detail_of(station, key)
        if name and labs.match_serials([name]).get(labs.plain_serial(name)) == asset.property_number:
            place.setdefault("serials", {})[key] = details.pop(key)
    if kept:  # the statuses of its components go with the PC
        place["status"], details = kept, labs.without_status(details)
    station.details = details
    labs.touch(station.lab, user)
    return place


def condemn(asset_ids, user, assessment=None):
    """Condemn these items with their assessment (form_values; form_problems has none); one that cannot be (reason_of), or already is, is left out. Returns the items condemned."""
    from services.lab_custodian import laboratories as labs
    from services.lab_custodian import laboratory_items
    from services.lab_custodian.pc_distribution import STORAGE
    if not ready():
        return []
    _forget_all()
    found = _locked(list(asset_ids)[:MOST])
    why = reasons(found)
    found = [asset for asset in found if asset.asset_id in why]
    if not found:
        return []
    places, records = labs.places([a.property_number for a in found]), []
    assigned = laboratory_items.labs_of([a.asset_id for a in found])
    for asset in found:
        here = [(lab, station) for lab, station, _ in places.get(asset.property_number, ())]
        here.sort(key=lambda pair: pair[1].station_id != asset.station_id)  # where it was put comes first
        where = f"{here[0][0].name}, {labs.pc_name(here[0][1].name)}" if here else assigned[asset.asset_id].name if asset.asset_id in assigned else asset.location
        kept = {"places": [take_out(asset, station, user) for _, station in here]} if here else {}
        if asset.asset_id in assigned:
            laboratory_items.take(asset)
        if (here and labs.is_pc(asset) or asset.asset_id in assigned) and asset.location != STORAGE:  # in no laboratory any more
            kept["location"], asset.location = asset.location, STORAGE
        if assessment:
            kept["assessment"] = {key: value for key, value in assessment.items() if value}
        asset.updated_at, asset.updated_by = utcnow(), user.id
        records.append(CondemnedEquipment(asset_id=asset.asset_id, reason=why[asset.asset_id], previous_location=(where or "")[:255] or None,
                                          place=kept, condemned_at=utcnow(), condemned_by=user.id, condemned_by_name=actor_name(user)))
        audit.log_event(CONDEMNED, category="USER", remarks=(
            f"Property {asset.property_number} was condemned. Reason: {why[asset.asset_id]}." + (f" Previous location: {where}." if where else "")
            + (f" Assessed by {assessment['assessed_by']}. Recommended disposal: {assessment['method']}." if assessment else "")))
    AssetMaintenance.query.filter(AssetMaintenance.asset_id.in_([a.asset_id for a in found])).delete(synchronize_session="fetch")
    db.session.add_all(records)
    db.session.flush()
    _forget_all()
    return found


# ------------------------------------------------------------------ the list
def list_filters(args):
    return {"q": args.get("q", "").strip()[:100], "reason": picked(args, "reason", REASONS)}


def _all():
    return db.session.query(CondemnedEquipment, ItAsset).select_from(CondemnedEquipment).join(ItAsset, ItAsset.asset_id == CondemnedEquipment.asset_id)


def _has(reason):
    return CondemnedEquipment.reason.contains(reason, autoescape=True)


def _conditions(filters):
    A, C, used = ItAsset, CondemnedEquipment, {}
    if filters["q"]:
        used["q"] = matches_any(filters["q"], A.property_number, A.old_property_code, A.new_property_code, A.description, A.accountable_person,
                                C.previous_location, C.reason, C.condemned_by_name, among=_all())
    if filters["reason"]:
        used["reason"] = any_of(_has, filters["reason"])
    return used


def filter_options(filters):
    n = count(_all(), _conditions(filters), {"reason": {reason: _has(reason) for reason in REASONS}})
    return {"reason": listed("All Reasons", REASONS, n["reason"])}


def condemned_query(filters):
    """(record, item) of the condemned items, the latest first."""
    used = _conditions(filters)
    return _all().filter(*used.values()).order_by(*best_first(used), CondemnedEquipment.condemned_at.desc(), func.lower(ItAsset.property_number))
