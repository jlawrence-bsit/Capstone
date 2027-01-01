"""The PCs of the imported IT asset files, put into the laboratories (Laboratory Custodian).

An import places nothing: its PCs that are in no laboratory wait (waiting), are highlighted in the inventory, and a pop-up
asks whether to assign them now or later. Only on Yes (assign) do the waiting PCs get a place, oldest acquisition date first:
the laboratories with fewer than CAPACITY PCs are filled first (Laboratory 1, 2, ...), then new ones are added
(Laboratory 5, 6, ...), each only when there are at least ENOUGH PCs for it. The PCs left over, the newest, go on waiting.
Macs are apart: they only go to a Mac laboratory (Mac Laboratory, Mac Laboratory 2, ...) and the other PCs never do. The first
one is made for any number of Macs; it is filled, and the next ones are made, as above. A PC that already is in a laboratory never moves, and a laboratory that already has more than
CAPACITY keeps all of them. Add Laboratory is the other way: a person chooses which of the PCs in no laboratory (unassigned) go in the new
one (create). A laboratory with only Macs in it is one for Macs too, whatever its name. A PC is an asset whose description starts as a system unit's (laboratories.slot_for).

A station filled here remembers its PC in details[MARK]. When a laboratory restored from the Archive names that PC,
the laboratory is followed: the PC leaves the place it was given here (settle), and a PC that loses its place that way
gets another one. Places given by a person are never touched.
"""
import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from itertools import islice

from sqlalchemy import text
from sqlalchemy.orm import selectinload

from database.connection import db
from database.models import AdminActivityLog as Log
from database.models import ItAsset, ItAssetImport, Laboratory, LabStation
from services.lab_custodian import asset_imports, equipment_disposal
from services.lab_custodian import it_assets as assets
from services.lab_custodian import laboratories as labs
from services.shared import audit, page_cache
from services.shared.neat_text import neat

CAPACITY = 40
ENOUGH = 37  # PCs for a new laboratory: it is not made for fewer
SHOWN = 25  # laboratories listed in the pop-up after PCs were assigned
MARK = "_placed"  # not a column's key: those start with a letter
SYSTEM_UNIT = "system_unit"
STORAGE = "Storage Room"  # the Location of a PC in no laboratory
HEADING = "PC #"
_TAKEN = re.compile(r"\bproperty (\S.*?)(?: \(.*?\))? removed from ")  # laboratories.take_asset
_NUMBERED = re.compile(r"(?:computer\s+)?lab(?:oratory)?\.?\s*(?:no\.?\s*)?#?\s*(\d{1,3})", re.I)


# ------------------------------------------------------------------ the rules, without the database
def share_out(count, taken, capacity=CAPACITY, enough=ENOUGH):
    """How many of `count` PCs each laboratory gets: ([for each of `taken`, the PCs a laboratory has now], [for each new one]).
    A new laboratory has `enough` to `capacity` PCs: those left over that are fewer get no place."""
    given = []
    for have in taken:
        given.append(min(count, max(capacity - have, 0)))
        count -= given[-1]
    rest = count % capacity
    return given, [capacity] * (count // capacity) + ([rest] if rest >= enough else [])


def new_lab_names(taken, count):
    """The next `count` names: Laboratory 5, 6, ... after the highest number in use (Lab 4 and Computer Laboratory 4 count)."""
    number = max([int(m[1]) for name in taken if (m := _NUMBERED.fullmatch(name.strip()))] or [0])
    return [f"Laboratory {number + n}" for n in range(1, count + 1)]


def is_mac_lab(name):
    """Whether a laboratory is for Macs, by its name: Mac Laboratory, iMac Lab 2."""
    return bool(re.search(r"\bi?mac(?:intosh)?s?\b", name, re.I))


def new_mac_lab_names(taken, count):
    """The next `count` names of laboratories for Macs: Mac Laboratory, then Mac Laboratory 2, 3, ..."""
    last = max([int(m[1]) if (m := re.search(r"(\d{1,3})\s*$", name)) else 1 for name in taken if is_mac_lab(name)] or [0])
    return ["Mac Laboratory" + (f" {last + n}" if last + n > 1 else "") for n in range(1, count + 1)]


def share_out_macs(count, taken):
    """share_out for Macs: without a laboratory of their own yet, the first is made however few they are."""
    given, new = share_out(count, taken)
    return given, new or ([count] if count and not taken else [])


def next_pc_names(names, count):
    """The next PC numbers of a laboratory, written as its own are: 36 after 35, PC-08 after PC-07."""
    numbered = [m for name in names if (m := re.fullmatch(r"(.*?)(\d{1,6})", name.strip()))]
    last = max(numbered, key=lambda m: int(m[2]), default=None)
    prefix, digits, number = (last[1], len(last[2]), int(last[2])) if last else ("", 1, 0)
    return [f"{prefix}{number + n:0{digits}d}" for n in range(1, count + 1)]


def age_key(asset, dates=None):
    """Oldest first. Only the year known: before the dated ones of that year; nothing known: last."""
    day = (dates or {}).get(asset.asset_id)
    when = (day.year, day.month, day.day) if day else (asset.acquisition_year, 0, 0) if asset.acquisition_year else (9999, 0, 0)
    return when, [(int(part), "") if part.isdigit() else (-1, part)
                  for part in re.findall(r"\d+|\D+", asset.property_number.lower())]


# ------------------------------------------------------------------ placing
def _seat(asset, station, serial_key):
    """Put a PC at a station: named in the laboratory's serial number column when it has one (its file's way), else as its
    System Unit. Not logged one by one."""
    details = {key: value for key, value in (station.details or {}).items() if key != MARK}
    station.details = {**details, MARK: str(asset.asset_id)}
    if serial_key:
        for name in (labs.serial_in(asset.description), asset.property_number):
            if name and labs.match_serials([name]).get(labs.plain_serial(name)) == asset.property_number:
                station.details = {**station.details, serial_key: name}
                return
    asset.station, asset.station_slot = station, SYSTEM_UNIT


def _serial_key(lab):
    return next(iter(labs.serial_columns(lab)), None)


def every_lab():
    return (Laboratory.query.options(selectinload(Laboratory.stations).selectinload(LabStation.assets))
            .populate_existing().order_by(labs._natural(Laboratory.name), Laboratory.lab_id).all())


def lock():
    """Two imports at once take turns, so no laboratory is filled twice."""
    db.session.flush()
    db.session.execute(text("SELECT pg_advisory_xact_lock(hashtext('pc_distribution'))"))


_named_macs = {}  # {the stored file of an import: the ids of the assets that its Brand, Model, ... columns call a Mac}; a saved import never changes


def _macs(found):
    """The ids of the PCs of `found` that are Macs: by their description, else by the other columns of the files that list them."""
    macs = {a.asset_id for a in found if labs.is_mac(a.description)}
    unsure = [a for a in found if a.asset_id not in macs]
    came = {n for a in unsure for n in (a.first_import_id, a.last_import_id) if n}
    files = page_cache.once(("files", frozenset(came)), lambda: db.session.query(ItAssetImport.import_id, ItAssetImport.stored_name).filter(
        ItAssetImport.import_id.in_(came)).all()) if came else []
    for import_id, stored in files:
        if stored not in _named_macs:
            shown = asset_imports.display(db.session.get(ItAssetImport, import_id)) or {"headers": [], "rows": []}
            _named_macs[stored] = {row["asset"] for row in shown["rows"]
                                   if row["asset"] and labs.is_mac(asset_imports.names_in(shown["headers"], row["cells"]))}
    named = set().union(*(_named_macs[stored] for _, stored in files))
    return macs | {a.asset_id for a in unsure if a.asset_id in named}


def _units(every):
    return {lab: [a for s in lab.stations for a in s.assets if a.station_slot == SYSTEM_UNIT] for lab in every}


def _mac_labs(units, macs):
    """The laboratories for Macs: named so, or with only Macs in them."""
    return {lab for lab, found in units.items() if is_mac_lab(lab.name) or (found and all(a.asset_id in macs for a in found))}


def room_for(pcs, every):
    """({laboratory: (its PCs, whether `pcs` are of its kind)}, whether all of `pcs` are Macs). Macs and Windows PCs do not share a
    laboratory; one without a PC takes either, unless it is named for Macs."""
    units = _units(every)
    macs = _macs([*pcs, *(a for found in units.values() for a in found)])
    for_macs, kinds = _mac_labs(units, macs), {a.asset_id in macs for a in pcs}
    fits = lambda lab: kinds <= {lab in for_macs} if lab in for_macs or labs.pc_count(lab) else len(kinds) < 2
    return {lab: (labs.pc_count(lab), fits(lab)) for lab in every}, kinds == {True}


def seat(pcs, lab, user):
    """Put PCs a person chose in a laboratory: at its free PC numbers first, then at new ones. Returns their stations."""
    stations = _fill(lab, pcs, user, _serial_key(lab)) if pcs else []
    for station in stations:  # a place given by a person: settle leaves it
        station.details = {key: value for key, value in station.details.items() if key != MARK}
    return stations


def _plan(pcs, every):
    """Where the waiting PCs `pcs` go, given in the order they are placed, with the laboratories `every`:
    ([(laboratory or None, its name, its PCs)], [the PCs that go on waiting])."""
    units = _units(every)
    macs, places, left = _macs([*pcs, *(a for found in units.values() for a in found)]), [], []
    for_macs = _mac_labs(units, macs)
    for mac, share, names in ((False, share_out, new_lab_names), (True, share_out_macs, new_mac_lab_names)):
        queue = [a for a in pcs if (a.asset_id in macs) == mac]
        here = [lab for lab in every if (lab in for_macs) == mac]
        given, new = share(len(queue), [labs.pc_count(lab) for lab in here])
        new_names = names([lab.name for lab in every], len(new))
        queue = iter(queue)
        for lab, name, count in [*((lab, lab.name, n) for lab, n in zip(here, given)), *((None, name, n) for name, n in zip(new_names, new))]:
            if count:
                places.append((lab, name, list(islice(queue, count))))
        left += queue
    return places, left


def _new_lab(name, user):
    lab = Laboratory(name=name, updated_by=user.id, station_columns=labs.saved_columns(labs.SLOTS, station=HEADING))
    db.session.add(lab)
    db.session.flush()
    return lab


def _fill(lab, pcs, user, serial_key=None):
    """Put these PCs in a laboratory: at its free stations first, then at new ones. Returns the stations."""
    stations = [s for s in lab.stations if labs.vacant(s)][:len(pcs)]
    last = max([s.position for s in lab.stations] or [0])
    for n, name in enumerate(next_pc_names([s.name for s in lab.stations], len(pcs) - len(stations)), 1):
        station = LabStation(lab=lab, name=name, position=last + n, updated_by=user.id, details={})
        db.session.add(station)
        stations.append(station)
    for asset, station in zip(pcs, stations):
        station.details = labs.without_status(station.details)  # of the PC that had this number before
        _seat(asset, station, serial_key)
    labs.touch(lab, user)
    return stations


def distribute(found, user, dates=None, source=None):
    """Give the PCs of `found` that are in no laboratory a place, as far as share_out has one. Returns [(laboratory, how many, whether it is new)].
    `dates`: {asset id: full acquisition date}; `source`: the file's name, for the Activity Logs. The caller commits."""
    found = [asset for asset in found if labs.slot_for(asset) == SYSTEM_UNIT and asset.station_id is None]
    if not found:
        return []
    lock()
    labs.forget_records()
    inside = labs.asset_numbers_in_labs()
    waiting = sorted((a for a in found if a.property_number not in inside), key=lambda a: age_key(a, dates))
    if not waiting:
        return []
    places, note = [], f"; from the import of “{source}”" if source else ""
    for lab, lab_name, pcs in _plan(waiting, every_lab())[0]:
        count, is_new = len(pcs), lab is None
        lab = lab or _new_lab(lab_name, user)
        stations = _fill(lab, pcs, user, None if is_new else _serial_key(lab))
        if is_new:
            audit.log_event(labs.LAB_CREATED, category="USER",
                            remarks=f"Laboratory {lab.name} added with {count} station{'s' if count != 1 else ''}{note}")
        else:
            audit.log_event(labs.STATIONS_ADDED, category="USER", remarks=labs.lab_remark(
                lab, f"{count} station{'s' if count != 1 else ''} added ({labs.range_text(stations)}){note}"))
        places.append((lab, count, is_new))
    db.session.flush()
    labs.forget_records()
    return places


def import_dates(record):
    """{asset id: the full acquisition date its row has} of a saved import."""
    try:
        report, name = json.loads(record.report or "{}"), json.loads(record.column_map or "{}").get("acquisition_year")
    except ValueError:  # not readable: the acquisition year of the asset is used
        return {}
    if not name or name not in report.get("headers", ()):
        return {}
    at = report["headers"].index(name)
    read = ((row["asset"], assets.parse_date(row["cells"][at])[0]) for row in report["rows"] if row["asset"])
    return {asset: day for asset, day in read if day}


def waiting():
    """The imported PCs in no laboratory: {asset id}. They wait until the custodian assigns them (assign), whatever import
    they came with; nothing is saved about it. A PC that a person took out of its laboratory does not wait, until a file
    lists it again."""
    A, R = ItAsset, ItAssetImport
    found = [a for a in db.session.query(A.asset_id, A.property_number, A.description, R.imported_at)
             .outerjoin(R, R.import_id == A.last_import_id).filter(A.station_id.is_(None), equipment_disposal.in_use()) if labs.slot_for(a) == SYSTEM_UNIT]
    inside = labs.asset_numbers_in_labs() if found else ()
    found = [a for a in found if a.property_number not in inside]
    taken = _taken_out() if found else {}
    return {a.asset_id for a in found if not (a.property_number in taken and
                                              (a.imported_at is None or taken[a.property_number] > a.imported_at))}


def _taken_out():
    """{Property Number: when it was last taken out of a laboratory by a person}, from the Activity Logs."""
    out = {}
    for remarks, when in db.session.query(Log.remarks, Log.created_at).filter(Log.action == labs.ASSET_TAKEN).order_by(Log.created_at):
        if m := _TAKEN.search(remarks or ""):
            out[m[1]] = when
    return out


@dataclass
class Unassigned:
    asset: ItAsset
    mac: bool
    day: date | None  # its full acquisition date, when a file has it


def unassigned():
    """Every PC in no laboratory, oldest first, for Add Laboratory: those waiting, and those a person took out of one."""
    found = [a for a in ItAsset.query.filter(ItAsset.station_id.is_(None), equipment_disposal.in_use()).populate_existing() if labs.slot_for(a) == SYSTEM_UNIT]
    inside = labs.asset_numbers_in_labs() if found else ()
    found = [a for a in found if a.property_number not in inside]
    if not found:
        return []
    dates, macs = _imports_of(found)[1], _macs(found)
    return [Unassigned(a, a.asset_id in macs, dates.get(a.asset_id)) for a in sorted(found, key=lambda a: age_key(a, dates))]


def create(name, ids, user):
    """Add a laboratory with the PCs `ids` a person chose, oldest first, and make it their Location. Returns it, or None when one of them is
    not unassigned any more. The caller has checked the name and how many (CAPACITY), and commits."""
    lock()
    labs.forget_records()
    pcs = [pc.asset for pc in unassigned() if pc.asset.asset_id in ids] if ids else []
    if len(pcs) != len(ids):
        return None
    lab = _new_lab(name, user)
    if pcs:
        _fill(lab, pcs, user)
    else:
        lab.station_columns = []  # no PC yet: the usual ones
    count = len(pcs)
    audit.log_event(labs.LAB_CREATED, category="USER", remarks=f"Laboratory {lab.name} added with {count} station{'s' if count != 1 else ''}")
    _move(lab.name, [a for a in pcs if a.location != lab.name], user, "assigned to the new laboratory")
    db.session.flush()
    labs.forget_records()
    return lab


def _move(name, moved, user, why):
    """Make `name` the Location of these assets: one Activity Log entry, with what it was."""
    if not moved:
        return
    was = Counter(asset.location or "blank" for asset in moved).most_common()
    before = ", ".join(f"{old} ({count})" for old, count in was[:5]) + (f" and {len(was) - 5} more" if len(was) > 5 else "")
    for asset in moved:
        asset.location, asset.updated_at, asset.updated_by = name, labs.now(), user.id
    audit.log_event(assets.EDIT_ACTIONS["location"], category="USER", remarks=(
        f"Location of {len(moved)} equipment item{'s' if len(moved) != 1 else ''} changed to “{name}”; {why}; before: {before}"))


def assets_of(record):
    """The ids of the assets an import lists."""
    return {row["asset"] for row in json.loads(record.report or "{}").get("rows", ()) if row["asset"]}


def assign(user):
    """Give the waiting PCs a place (distribute), then their Location (locate). Returns the
    places. The caller commits."""
    lock()
    labs.forget_records()
    ids = waiting()
    found = ItAsset.query.filter(ItAsset.asset_id.in_(ids)).populate_existing().all() if ids else []
    if not found:
        return []
    records, dates = _imports_of(found)
    latest = {a.last_import_id for a in found}
    names = list(dict.fromkeys(r.file_name for r in records if r.import_id in latest))
    source = "”, “".join(names[:3]) + (f"”, “{len(names) - 3} more" if len(names) > 3 else "")
    places = distribute(found, user, dates, source)
    for record in records:
        if record.import_id in latest:
            locate(record, user)
    return places


def _imports_of(found):
    """The imports that these assets came with, the oldest first, and {asset id: its full acquisition date}."""
    came = {n for a in found for n in (a.first_import_id, a.last_import_id) if n}
    records = ItAssetImport.query.filter(ItAssetImport.import_id.in_(came)).order_by(
        ItAssetImport.imported_at, ItAssetImport.import_id).all()
    dates = {}
    for record in records:
        dates.update(import_dates(record))
    # the saved year decides (a later file never replaces it): a full date of another year is not used
    dates = {a.asset_id: dates[a.asset_id] for a in found
             if a.asset_id in dates and a.acquisition_year in (None, dates[a.asset_id].year)}
    return records, dates


def locate(record, user):
    """The Location of each PC of an import becomes the name of its laboratory, or STORAGE when it is in none; that of its other assets
    becomes their laboratory's too, when the file has a Location column (one Activity Log entry a place, with what it was). Returns the
    ids of the assets changed. Called after an import and after assign; an asset in two laboratories (two files name it) keeps its own."""
    column = "location" in json.loads(record.column_map or "{}")
    ids = assets_of(record)
    found = {a.property_number: a for a in ItAsset.query.filter(ItAsset.asset_id.in_(ids))} if ids else {}
    changed = {}
    places = labs.places(found) if found else {}
    for number, asset in found.items():
        names, pc = {lab.name for lab, *_ in places.get(number, ())}, labs.slot_for(asset) == SYSTEM_UNIT
        if not names and pc:
            names = {STORAGE}
        if len(names) == 1 and (pc or column) and asset.location != (name := names.pop()):
            changed.setdefault(name, []).append(asset)
    for name in sorted(changed):
        _move(name, changed[name], user, f"from the import of “{record.file_name}”")
    db.session.flush()
    return {asset.asset_id for group in changed.values() for asset in group}


def _listed(places, left):
    """[[laboratory id or None, name, how many PCs, whether it is new]] as the pop-ups show them: the new ones are never left out
    for being the last. left: the PCs that get no place."""
    places = sorted(places, key=lambda place: not place[3]) if len(places) > SHOWN else places
    return {"total": sum(place[2] for place in places), "new": sum(place[3] for place in places), "labs": places[:SHOWN],
            "more": len(places[SHOWN:]), "left": left}


def expected(ids):
    """For the pop-up that asks, where the waiting PCs `ids` would go now, by the rules of distribute(): {total, new: laboratories to create,
    labs: [[id, name, PCs, is new]], more: left out, left: PCs that go on waiting}. Nothing is saved."""
    places, left = _plan(_waiting_pcs(ids), labs.with_stations())
    return _listed([[lab and lab.lab_id, name[:60], len(pcs), lab is None] for lab, name, pcs in places], len(left))


def _waiting_pcs(ids):
    return ItAsset.query.filter(ItAsset.asset_id.in_(ids)).all() if ids else []


def expected_pcs():
    """{laboratory's name: [[Property Number, description]]}: which PCs each one of expected() would get, in the order of distribute();
    under "" those that go on waiting. Nothing is saved."""
    found = _waiting_pcs(waiting())
    dates = _imports_of(found)[1] if found else {}
    places, left = _plan(sorted(found, key=lambda a: age_key(a, dates)), every_lab())
    say = lambda pcs: [[a.property_number, neat(a.description or "")] for a in pcs]
    return {**{name[:60]: say(pcs) for _, name, pcs in places}, "": say(left)}


# ------------------------------------------------------------------ when a restored laboratory says where its PCs are
def given_places():
    """{station: (its PC, whether it is there as its System Unit)} of the places given here that still hold, before a
    laboratory is restored."""
    marked = [(lab, s) for lab in every_lab() for s in lab.stations if (s.details or {}).get(MARK)]
    if not marked:
        return {}
    found = {str(a.asset_id): a for a in ItAsset.query.filter(ItAsset.asset_id.in_({int(s.details[MARK]) for _, s in marked}))}
    keys = {lab: _serial_key(lab) for lab, _ in marked}
    names = labs.match_serials(labs.detail_of(s, keys[lab]) for lab, s in marked if keys[lab])
    held = {}
    for lab, station in marked:
        asset = found.get(station.details[MARK])
        if asset is None:
            continue
        if asset.station_id == station.station_id:
            held[station] = (asset, True)
        elif keys[lab] and names.get(labs.plain_serial(labs.detail_of(station, keys[lab]))) == asset.property_number:
            held[station] = (asset, False)
    return held


def settle(given, told, user):
    """After a laboratory was restored. `given`: given_places from before it; `told`: the stations whose serial number
    it gave. A PC they name leaves the place it was given here, and one whose place now has another PC gets a new
    place, or waits when there is none. Returns how many PCs changed place."""
    if not given:
        return 0
    lock()
    labs.forget_records()
    told, moved = set(told), {}
    changed = {station.lab: labs.serial_columns(station.lab) for station in told}
    named = set(labs.match_serials(labs.detail_of(s, key) for s in told for key in changed[s.lab]).values())
    for station, (asset, as_unit) in given.items():
        here = asset.station_id == station.station_id
        if not (station in told or asset.property_number in named or (as_unit and not here)):
            continue
        details = {key: value for key, value in station.details.items() if key != MARK}
        if station not in told:
            details = labs.without_status(details)
        if here:
            asset.station, asset.station_slot = None, None
        if not as_unit and station not in told:
            details.pop(_serial_key(station.lab), None)
        station.details = details
        labs.touch(station.lab, user)
        moved[station] = asset
    db.session.flush()
    for station in moved:
        db.session.expire(station, ["assets"])
        if station not in told and labs.vacant(station):
            station.lab.stations.remove(station)  # it was made for that PC only
    # The other PCs given a place in these laboratories are written in the file's way too (its serial number column).
    for station, (asset, as_unit) in given.items():
        if as_unit and station not in moved and station.lab in changed and (key := _serial_key(station.lab)):
            asset.station, asset.station_slot = None, None
            _seat(asset, station, key)
    db.session.flush()
    distribute(moved.values(), user)
    return len(moved)
