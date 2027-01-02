"""The components of the PCs in Record Maintenance (Laboratory Custodian): they are assessed with the maintenance, and their statuses saved with it.

One PC shows what each of its components is now; several that share one form show No Change, and only what is chosen is given to all of them. The
condition of the PC is the one entered with the maintenance (laboratories.apply_statuses given), which cannot be a good one while the form says that an
internal part is not. The fields are those of the other pages about components (_status_mark.html component_fields).
"""
from collections import namedtuple

from sqlalchemy.orm import joinedload, selectinload

from database.models import LabStation
from services.lab_custodian import laboratories as labs

Assessment = namedtuple("Assessment", "stations statuses issues")  # {component: status}, {component: issue}
CHANGED = "The components of this PC were changed by someone else. Check them and save again."
MOVED = "Some of these PCs are no longer in a laboratory. Select them again."


def stations_of(assets):
    """The places of these items in their laboratories when every one of them is a PC there with components (not a Mac); else []."""
    found = [asset.station for asset in assets]
    fits = all(station is not None and labs.slots_of(station).get(labs.UNIT) is asset and labs.components_of(station.lab) and not labs.whole_set(station) for asset, station in zip(assets, found))
    return found if fits else []


def pc_statuses(assets):
    """{asset id: (its PC Status, its state, [(component, what is wrong)])} of the PCs among these items that are in a laboratory, as on the page of
    their laboratory. A Mac is a complete set and has none."""
    ids = {asset.station_id for asset in assets if asset.station_id}
    if not ids:
        return {}
    parts, found = {}, {}
    for station in LabStation.query.options(selectinload(LabStation.assets), joinedload(LabStation.lab)).filter(LabStation.station_id.in_(ids)):
        unit = labs.slots_of(station).get(labs.UNIT)
        if unit is None:
            continue
        if station.lab_id not in parts:
            parts[station.lab_id] = labs.components_of(station.lab)
        if status := labs.pc_status(station, parts[station.lab_id]):
            found[unit.asset_id] = status, labs.PC_STATUS_STATE[status], labs.part_issues(station, [part for part in parts[station.lab_id] if part[0] != labs.UNIT])
    return found


def _version(station):
    return f"{station.station_id}:{labs.version(station)}"


def context(stations, sent=None, suffix=""):
    """What component_fields and its page need. sent: the Assessment that was not saved."""
    if not stations:
        return None
    one = len(stations) == 1
    if one:
        parts = labs.parts_of(stations[0])
    else:
        every = dict(pair for station in stations for pair in labs.components_of(station.lab))
        parts = [{"key": key, "label": label, "choices": labs.status_choices(key, stations)} for key, label in labs.open_components(stations, every.items())]
    return {"groups": labs.part_groups(parts), "chosen": sent.statuses if sent else {}, "issues": sent.issues if sent else {}, "tidy_heading": labs.tidy_heading,
            "blank": "" if one else "No Change", "suffix": suffix, "issue_known": labs.issue_known if one else None, "version": _version(stations[0]) if one else ""}


def lock(ids):
    """Lock the places of these items, before the items themselves, as the Edit page of a PC does."""
    LabStation.query.filter(LabStation.assets.any(labs.ItAsset.asset_id.in_(ids))).order_by(LabStation.station_id).with_for_update().populate_existing().all()


def read(form, stations, condition, suffix=""):
    """(the Assessment a form sends or None, what is wrong with it)."""
    fields = {name[:len(name) - len(suffix)] if suffix else name: value for name, value in form.items() if name.endswith(suffix)}
    if not any(name.startswith("status_") and value.strip() for name, value in fields.items()):
        return None, []
    if not stations:
        return None, [MOVED]
    if len(stations) == 1:
        if fields.get("pc_version") != _version(stations[0]):
            return None, [CHANGED]
        statuses = labs.status_values(fields, stations[0])
        problems = [labs.condition_problem(stations[0], statuses, condition)]
    else:
        every = dict(pair for station in stations for pair in labs.components_of(station.lab))
        statuses = {key: value for key, _ in labs.open_components(stations, every.items()) if (value := fields.get(f"status_{key}", "").strip())}
        problems = list(dict.fromkeys(labs.condition_problem(station, statuses, condition) for station in stations))[:1]
    issues = labs.status_issues(fields, statuses)
    return Assessment(stations, statuses, issues), labs.status_problems(statuses, stations, issues) + [problem for problem in problems if problem]


def save(assessment, condition, user):
    """Give the PCs their statuses and the condition entered with them. The caller commits."""
    stations, statuses, issues = assessment
    if len(stations) == 1:
        labs.apply_statuses(stations[0], statuses, user, issues=issues, given=condition)
    else:
        for lab in dict.fromkeys(station.lab for station in stations):
            labs.apply_statuses_to([station for station in stations if station.lab is lab], statuses, user, issues, given=condition)
    labs.forget_records()
