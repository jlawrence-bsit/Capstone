"""Laboratories of the Laboratory Custodian: the computer laboratories, their stations and the IT assets at each one.

A laboratory has stations (PC-01, PC-02, ...). Each station has up
to one asset of the IT Asset inventory in each slot: System Unit, Monitor, Keyboard, Mouse and UPS. Putting an asset at
a station sets its Location to the laboratory's name. Every change is written to the Activity Logs.
A station's condition follows the conditions of its items (station_condition): the worst one counts.
"""
import re
from datetime import datetime

from sqlalchemy import case, func, or_

from database.connection import db
from database.models import ItAsset, Laboratory, LabStation
from services import it_assets as assets
from services import listing

SLOTS = (
    ("system_unit", "System Unit"),
    ("monitor", "Monitor"),
    ("keyboard", "Keyboard"),
    ("mouse", "Mouse"),
    ("ups", "UPS"),
)
SLOT_LABEL = dict(SLOTS)
NAME_LONGEST, ROOM_LONGEST, STATION_LONGEST = 150, 255, 50
MOST_STATIONS = 100          # stations added at one time
STATION_PREFIX = "PC-"

SORTS = {"name": "Laboratory", "room": "Room / Building", "stations": "Most Stations"}

# Activity Log actions
LAB_CREATED = "LAB_CREATED"
LAB_UPDATED = "LAB_UPDATED"
LAB_DELETED = "LAB_DELETED"
STATIONS_ADDED = "LAB_STATIONS_ADDED"
STATION_REMOVED = "LAB_STATION_REMOVED"
STATION_RENAMED = "LAB_STATION_RENAMED"
STATION_CONDITION = "LAB_STATION_CONDITION_UPDATED"
ASSET_PLACED = "LAB_STATION_ASSET_ASSIGNED"
ASSET_TAKEN = "LAB_STATION_ASSET_REMOVED"
STATION_ACTIONS = (STATION_RENAMED, STATION_CONDITION, ASSET_PLACED, ASSET_TAKEN)


def now():
    return datetime.now(assets.MANILA)


def version(row):
    return row.updated_at.isoformat() if row.updated_at else ""


def touch(row, user):
    row.updated_at, row.updated_by = now(), user.id


# ------------------------------------------------------------------ the list of laboratories
def list_filters(args):
    sort = args.get("sort", "name")
    return {
        "q": args.get("q", "").strip()[:100],
        "sort": sort if sort in SORTS else "name",
        "per_page": listing.page_size(args, default=25),
    }


# ------------------------------------------------------------------ the condition of a station
# A station's condition is worked out from the conditions its items have in IT Asset Management (never typed in):
# any item Unserviceable -> Unserviceable; else any For Repair -> For Repair; else Serviceable. No items: none.
STATE_LABEL = {1: "Serviceable", 2: "For Repair", 3: "Unserviceable"}
_UNSERVICEABLE = assets._UNSERVICEABLE_WORDS  # the same words in SQL (_state_sql)


def item_state(condition):
    """3 unserviceable, 2 for repair, 1 serviceable (Serviceable, GC, Good, New, ...), 0 not known (blank)."""
    return assets.condition_state(condition)


def station_condition(station):
    """The condition of a station, from its items: "Serviceable", "For Repair", "Unserviceable", or None."""
    return STATE_LABEL.get(max([item_state(a.condition) for a in station.assets] or [0]))


def _state_sql():
    """item_state() of ItAsset.condition, in SQL."""
    text = func.lower(func.btrim(func.coalesce(ItAsset.condition, "")))
    return case(
        (or_(*[text.like(f"%{word}%") for word in _UNSERVICEABLE]), 3),
        (text.like("%repair%"), 2),
        (text == "", 0),
        else_=1,
    )


def labs_query(filters):
    """(Laboratory, stations, serviceable, for repair, unserviceable) rows of the list."""
    S = LabStation
    worst = (db.session.query(ItAsset.station_id.label("station_id"), func.max(_state_sql()).label("state"))
             .filter(ItAsset.station_id.isnot(None)).group_by(ItAsset.station_id).subquery())
    counts = (
        db.session.query(
            S.lab_id.label("lab_id"),
            func.count(S.station_id).label("stations"),
            func.count(case((worst.c.state == 1, 1))).label("serviceable"),
            func.count(case((worst.c.state == 2, 1))).label("repair"),
            func.count(case((worst.c.state == 3, 1))).label("unserviceable"),
        ).outerjoin(worst, worst.c.station_id == S.station_id).group_by(S.lab_id).subquery()
    )
    zero = lambda column: func.coalesce(column, 0)  # noqa: E731
    query = (
        db.session.query(Laboratory, zero(counts.c.stations), zero(counts.c.serviceable), zero(counts.c.repair),
                         zero(counts.c.unserviceable))
        .outerjoin(counts, counts.c.lab_id == Laboratory.lab_id)
    )
    if filters["q"]:
        like = "%" + filters["q"].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.filter(or_(Laboratory.name.ilike(like, escape="\\"), Laboratory.room.ilike(like, escape="\\")))
    order = {
        "name": (func.lower(Laboratory.name),),
        "room": (func.lower(func.coalesce(Laboratory.room, "")), func.lower(Laboratory.name)),
        "stations": (zero(counts.c.stations).desc(), func.lower(Laboratory.name)),
    }[filters["sort"]]
    return query.order_by(*order, Laboratory.lab_id)


# ------------------------------------------------------------------ laboratories
def lab_values(form):
    return {"name": assets.clean_text(form.get("name", "")), "room": assets.clean_text(form.get("room", ""))}


def lab_problems(values, lab=None):
    problems = []
    if not values["name"]:
        problems.append("Enter the laboratory's name.")
    elif len(values["name"]) > NAME_LONGEST:
        problems.append(f"The name can have at most {NAME_LONGEST} characters.")
    elif name_taken(values["name"], lab):
        problems.append(f"There is already a laboratory named “{values['name']}”.")
    if len(values["room"]) > ROOM_LONGEST:
        problems.append(f"Room / Building can have at most {ROOM_LONGEST} characters.")
    return problems


def name_taken(name, lab=None):
    query = Laboratory.query.filter(func.lower(Laboratory.name) == name.lower())
    if lab is not None:
        query = query.filter(Laboratory.lab_id != lab.lab_id)
    return db.session.query(query.exists()).scalar()


def station_count(text):
    """The number of stations to add, from the form: (number, problem)."""
    text = (text or "").strip()
    if not text:
        return 0, None
    if not text.isdigit():
        return 0, "Enter the number of stations as a whole number."
    number = int(text)
    if number > MOST_STATIONS:
        return 0, f"Add at most {MOST_STATIONS} stations at a time."
    return number, None


def next_station_name(lab):
    """The name the next station of a laboratory gets: PC-NN after the highest one in use."""
    used = {s.name.lower() for s in lab.stations}
    taken = [int(m[1]) for s in lab.stations if (m := re.fullmatch(re.escape(STATION_PREFIX) + r"(\d+)", s.name, re.I))]
    counter = max(taken or [0]) + 1
    while f"{STATION_PREFIX}{counter:02d}".lower() in used:
        counter += 1
    return f"{STATION_PREFIX}{counter:02d}"


def add_stations(lab, number, user):
    """Add `number` stations after the last one, named PC-01, PC-02, ... (skipping names in use). Returns them."""
    used = {s.name.lower() for s in lab.stations}
    position = max([s.position for s in lab.stations] or [0])
    taken = [int(m[1]) for s in lab.stations if (m := re.fullmatch(re.escape(STATION_PREFIX) + r"(\d+)", s.name, re.I))]
    counter = max(taken or [0])
    added = []
    for _ in range(number):
        counter += 1
        while f"{STATION_PREFIX}{counter:02d}".lower() in used:
            counter += 1
        name = f"{STATION_PREFIX}{counter:02d}"
        used.add(name.lower())
        position += 1
        station = LabStation(lab=lab, name=name, position=position, updated_by=user.id)
        db.session.add(station)
        added.append(station)
    return added


def lab_remark(lab, text):
    return f"Laboratory {lab.name}: {text}"


def range_text(stations):
    names = [s.name for s in stations]
    return names[0] if len(names) == 1 else f"{names[0]} to {names[-1]}"


# ------------------------------------------------------------------ stations
def station_remark(station, text):
    """`Laboratory Computer Lab 1, station PC-01 (#12): …` – the number finds the station's history after renames."""
    return f"Laboratory {station.lab.name}, station {station.name} (#{station.station_id}): {text}"


def station_history(station):
    from database.models import AdminActivityLog, User
    return (
        db.session.query(AdminActivityLog, User)
        .outerjoin(User, User.id == AdminActivityLog.administrator_id)
        .filter(AdminActivityLog.action.in_(STATION_ACTIONS),
                AdminActivityLog.remarks.like(f"%(#{station.station_id}): %"))
        .order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc())
        .limit(100).all()
    )


def slots_of(station):
    """{slot: asset} of the assets at a station."""
    return {asset.station_slot: asset for asset in station.assets}


def asset_label(asset):
    name = assets.clean_text(asset.description or "", 120) or "no description"
    return f"property {asset.property_number} ({name})"


def find_asset(number):
    return ItAsset.query.filter(func.lower(ItAsset.property_number) == number.lower()).first()


# The kind of a piece of equipment, read from the start of its description ("CPU (COOLER MASTER) MODEL ..."): the slot
# it takes at a station, or None for room equipment (air conditioner, printer, table, ...). A keyboard and mouse set
# takes the Keyboard slot and covers the Mouse.
_SLOT_WORDS = (
    ("system_unit", r"\bcpu\b|system unit|desktop|\bpc\b|computer unit|tower"),
    ("monitor", r"monitor|\blcd\b|\bled\b display"),
    ("keyboard", r"keyboard"),
    ("mouse", r"\bmouse\b"),
    ("ups", r"\bups\b|\bavr\b|uninterruptible|voltage regulator"),
)


def _head(description):
    """The name part of a description: before its brand in brackets, MODEL or SERIAL."""
    text = (description or "").lower()
    return re.split(r"\(|\bmodel\b|\bserial\b|,", text, maxsplit=1)[0]


def slot_for(asset):
    head = _head(asset.description)
    for slot, pattern in _SLOT_WORDS:
        if re.search(pattern, head):
            return slot
    return None


def fits(asset, slot):
    """Whether an asset is the kind of computer equipment that goes in a slot (a keyboard and mouse set: Keyboard)."""
    return slot_for(asset) == slot


def _kept(asset, station, slot):
    """An asset already in this slot of this station stays allowed, whatever its description says."""
    return station is not None and asset.station_id == station.station_id and asset.station_slot == slot


def is_set(asset):
    """A keyboard and mouse set: one asset in the Keyboard slot that also covers the Mouse."""
    head = _head(asset.description)
    return "keyboard" in head and "mouse" in head


def lab_equipment(lab):
    """The assets whose Location is this laboratory and that are at no station: (for a station, other equipment)."""
    found = (ItAsset.query
             .filter(func.lower(func.btrim(ItAsset.location)) == lab.name.strip().lower(), ItAsset.station_id.is_(None))
             .order_by(func.lower(ItAsset.property_number)).limit(1000).all())
    waiting = [(asset, slot) for asset in found if (slot := slot_for(asset))]
    other = [asset for asset in found if not slot_for(asset)]
    return waiting, other


def assign_problem(asset, station, slot):
    """Why an asset cannot go into a slot of a station, or None."""
    if slot not in SLOT_LABEL:
        return "Choose the slot."
    if not fits(asset, slot):
        return f"Property {asset.property_number} is not a {SLOT_LABEL[slot]}. Only computer equipment can be put at a station."
    if asset.station_id is not None:
        return f"Property {asset.property_number} is already at {asset.station.lab.name} {asset.station.name}."
    taken = slots_of(station).get(slot)
    if taken is not None:
        return (f"{station.name} already has a {SLOT_LABEL[slot]} (property {taken.property_number}). "
                f"Edit the station to replace it.")
    return None


def free_assets(station=None):
    """The choices of each slot of a station: {slot: [asset, ...]}, only computer equipment of that kind (read from the
    description) that is at no station, plus what is in that slot now. This laboratory's own assets come first."""
    query = ItAsset.query.filter(or_(ItAsset.station_id.is_(None),
                                     ItAsset.station_id == (station.station_id if station else -1)))
    here = func.lower(func.btrim(func.coalesce(ItAsset.location, ""))) == (station.lab.name.strip().lower() if station else "")
    found = query.order_by(case((here, 0), else_=1), func.lower(ItAsset.property_number)).limit(5000).all()
    choices = {key: [] for key, _ in SLOTS}
    for asset in found:
        for key in choices:
            if (_kept(asset, station, key) or (asset.station_id is None and fits(asset, key))) \
                    and len(choices[key]) < 1000:
                choices[key].append(asset)
    return choices


def station_values(form):
    values = {"name": assets.clean_text(form.get("name", ""))}
    for key, _ in SLOTS:
        values[key] = assets.clean_text(form.get(key, ""))
    return values


def station_problems(values, station):
    """What is wrong with the station form, and the asset of each slot: (problems, {slot: asset or None})."""
    problems, chosen = [], {}
    if not values["name"]:
        problems.append("Enter the station's name.")
    elif len(values["name"]) > STATION_LONGEST:
        problems.append(f"The station name can have at most {STATION_LONGEST} characters.")
    elif any(s.name.lower() == values["name"].lower() and s.station_id != station.station_id for s in station.lab.stations):
        problems.append(f"{station.lab.name} already has a station named “{values['name']}”.")
    seen = {}
    for key, label in SLOTS:
        number = values[key]
        if not number:
            chosen[key] = None
            continue
        asset = find_asset(number)
        if asset is None:
            problems.append(f"{label}: there is no asset with Property Number “{number}” in the inventory.")
        elif asset.asset_id in seen:
            problems.append(f"{label}: property {asset.property_number} is already the {seen[asset.asset_id]} of this station.")
        elif not fits(asset, key) and not _kept(asset, station, key):
            problems.append(f"{label}: property {asset.property_number} is not a {label}. "
                            f"Only computer equipment of that kind can be put here.")
        else:
            seen[asset.asset_id] = label
        chosen[key] = asset
    return problems, chosen


def take_asset(asset, user, note=""):
    """Take an asset off its station (logged on that station)."""
    from services import audit
    station, slot = asset.station, asset.station_slot
    audit.log_event(ASSET_TAKEN, category="USER",
                    remarks=station_remark(station, f"{asset_label(asset)} removed from {SLOT_LABEL[slot]}{note}"))
    asset.station_id, asset.station_slot = None, None
    asset.station = None
    touch(station, user)


def place_asset(asset, station, slot, user):
    """Put an asset at a station (it is free by now) and set its Location to the laboratory's name; both logged."""
    from services import audit
    asset.station, asset.station_slot = station, slot
    audit.log_event(ASSET_PLACED, category="USER",
                    remarks=station_remark(station, f"{SLOT_LABEL[slot]} set to {asset_label(asset)}"))
    location = assets.FIELD_BY_KEY["location"]
    if (asset.location or "") != station.lab.name:
        old = asset.location or ""
        asset.location = station.lab.name
        audit.log_event(assets.EDIT_ACTIONS["location"], category="USER",
                        remarks=assets.edit_remark(asset, location, old, station.lab.name))
    asset.updated_at, asset.updated_by = now(), user.id
    touch(station, user)


def apply_station(station, values, chosen, user):
    """Save the station form. Returns the number of changes. The caller commits."""
    from services import audit
    changes = 0
    if station.name != values["name"]:
        old = station.name
        station.name = values["name"]
        audit.log_event(STATION_RENAMED, category="USER",
                        remarks=station_remark(station, f"Name changed from “{old}” to “{values['name']}”"))
        touch(station, user)
        changes += 1

    current = slots_of(station)
    # First take off what leaves this station or moves to another slot, so that no slot is ever held twice.
    for key, _ in SLOTS:
        old, new = current.get(key), chosen.get(key)
        if old is not None and (new is None or new.asset_id != old.asset_id):
            take_asset(old, user)
            changes += 1
    db.session.flush()
    for key, _ in SLOTS:
        old, new = current.get(key), chosen.get(key)
        if new is None or (old is not None and old.asset_id == new.asset_id):
            continue
        if new.station_id is not None:  # at another station: it moves here
            take_asset(new, user, note=f"; moved to {station.lab.name} {station.name}")
            db.session.flush()
        place_asset(new, station, key, user)
        changes += 1
    return changes


# ------------------------------------------------------------------ export and import (one row per station)
# The file has the columns of the stations table: Laboratory, Room / Building, Station, the five slots, Condition.
# An exported file can be imported again. Importing adds laboratories and stations that are not there yet and updates
# those that are (matched by name, whatever the capitals); a blank cell keeps the saved value; nothing is deleted.
FILE_COLUMNS = (("lab", "Laboratory"), ("room", "Room / Building"), ("station", "Station"), *SLOTS, ("condition", "Condition"))
FILE_LABEL = dict(FILE_COLUMNS)
_ALIASES = {
    "lab": ("laboratory", "laboratory name", "lab", "lab name", "computer laboratory"),
    "room": ("room / building", "room/building", "room", "building", "room building"),
    "station": ("station", "station name", "pc", "pc no", "pc number", "unit", "workstation"),
    "system_unit": ("system unit", "cpu", "system", "system unit property number"),
    "monitor": ("monitor",),
    "keyboard": ("keyboard",),
    "mouse": ("mouse",),
    "ups": ("ups", "avr", "ups / avr", "ups/avr"),
    "condition": ("condition", "status", "station condition"),
}
IMPORT_ACTION = "LAB_IMPORTED"
EXPORT_ROWS_MOST = 5000


def _plain(name):
    return " ".join(re.sub(r"[^a-z0-9/]+", " ", str(name or "").lower()).split())


def file_mapping(headers):
    """{column key: position} of the file's columns, matched by name."""
    found = {}
    for position, header in enumerate(headers):
        name = _plain(header)
        for key, names in _ALIASES.items():
            if key not in found and name in {_plain(n) for n in names}:
                found[key] = position
                break
    return found


def export_rows(filters):
    """The rows of the export: one per station, and one for a laboratory without stations."""
    labs = [lab for lab, *_ in labs_query(filters).limit(EXPORT_ROWS_MOST).all()]
    rows = []
    for lab in labs:
        if not lab.stations:
            rows.append({"lab": lab.name, "room": lab.room or ""})
        for station in lab.stations:
            here = slots_of(station)
            rows.append({"lab": lab.name, "room": lab.room or "", "station": station.name,
                         "condition": station_condition(station) or "",
                         **{key: here[key].property_number for key, _ in SLOTS if key in here}})
    return rows


def plan_import(table, mapping):
    """What a file will add and change, without saving anything: an it_assets.Plan whose entries also carry the values
    to save ({lab, room, station, condition, slots: {slot: asset id}})."""
    plan = assets.Plan(total=len(table["rows"]))
    if "lab" not in mapping:
        records = assets.auto_map(table["headers"])
        if "property_number" in records and ("description" in records or "location" in records):
            plan.errors.append(
                "This is a property records file. Import it in IT Asset Management instead: each asset's Location "
                "then puts its computer equipment under its laboratory here, in Waiting for a Station.")
        else:
            plan.errors.append("The file needs a Laboratory column (one row per station: Laboratory, Station, "
                               "System Unit, Monitor, Keyboard, Mouse, UPS, Condition). Export the laboratories to get "
                               "a file in this layout.")
        return plan
    labs = {lab.name.lower(): lab for lab in Laboratory.query.all()}
    stock = {a.property_number.lower(): a for a in ItAsset.query.all()}
    planned_rooms, seen_stations, used_assets = {}, {}, {}

    def cell(row, key):
        position = mapping.get(key)
        return assets.clean_text(assets.shown_cell(row[position + 1])) if position is not None else ""

    for row in table["rows"]:
        number = row[0]
        lab_name, room, station_name = cell(row, "lab"), cell(row, "room"), cell(row, "station")
        if not lab_name:
            plan.skipped.append({"row": number, "number": station_name, "reason": "No laboratory name."})
            continue
        problems = []
        if len(lab_name) > NAME_LONGEST:
            problems.append(f"Row {number}: the laboratory name has more than {NAME_LONGEST} characters.")
        if len(room) > ROOM_LONGEST:
            problems.append(f"Row {number}: Room / Building has more than {ROOM_LONGEST} characters.")
        if len(station_name) > STATION_LONGEST:
            problems.append(f"Row {number}: the station name has more than {STATION_LONGEST} characters.")
        lab = labs.get(lab_name.lower())
        lines, notes, kind = [], [], None
        if lab is None and lab_name.lower() not in planned_rooms:
            kind = "add"
            notes.append("New laboratory")
        saved_room = planned_rooms.get(lab_name.lower(), lab.room or "" if lab else "")
        if room and room != saved_room:
            if lab is not None or lab_name.lower() in planned_rooms:
                lines.append({"key": "room", "label": FILE_LABEL["room"], "old": saved_room, "new": room})
            planned_rooms[lab_name.lower()] = room
        else:
            planned_rooms.setdefault(lab_name.lower(), saved_room)
        entry = {"row": number, "number": f"{lab_name} {station_name}".strip(), "lab": lab_name, "room": room,
                 "station": station_name, "condition": "", "slots": {}}

        if station_name:
            key = (lab_name.lower(), station_name.lower())
            if key in seen_stations:
                problems.append(f"Row {number}: {lab_name} {station_name} is also on row {seen_stations[key]}.")
            seen_stations[key] = number
            station = next((s for s in (lab.stations if lab else []) if s.name.lower() == station_name.lower()), None)
            here = slots_of(station) if station else {}
            if station is None and kind is None:
                kind = "add"
                notes.append("New station")
            for slot, label in SLOTS:
                wanted = cell(row, slot)
                if not wanted:
                    continue
                asset = stock.get(wanted.lower())
                if asset is None:
                    problems.append(f"Row {number}: {label} “{wanted}” is not in the IT Asset inventory.")
                    continue
                if asset.asset_id in used_assets:
                    problems.append(f"Row {number}: property {asset.property_number} is also on row {used_assets[asset.asset_id]}.")
                    continue
                if not fits(asset, slot) and not _kept(asset, station, slot):
                    problems.append(f"Row {number}: property {asset.property_number} is not a {label}.")
                    continue
                used_assets[asset.asset_id] = number
                entry["slots"][slot] = asset.asset_id
                current = here.get(slot)
                if current is None or current.asset_id != asset.asset_id:
                    lines.append({"key": slot, "label": label, "old": current.property_number if current else "",
                                  "new": asset.property_number})
                    if asset.station_id is not None and (station is None or asset.station_id != station.station_id):
                        notes.append(f"{asset.property_number} moves from {asset.station.lab.name} {asset.station.name}")
        elif any(cell(row, slot) for slot, _ in SLOTS):
            problems.append(f"Row {number}: equipment needs a Station name.")

        if problems:
            plan.errors.extend(problems)
            continue
        kind = kind or ("update" if lines else None)
        if kind is None:
            plan.unchanged += 1
            continue
        entry.update(kind=kind, lines=lines, notes=notes)
        plan.entries.append(entry)
    return plan


def apply_import(plan, user):
    """Save a planned import (the caller has checked its digest) and log every change. The caller commits."""
    from services import audit
    labs = {lab.name.lower(): lab for lab in Laboratory.query.all()}
    created_labs, new_stations = [], {}
    for entry in plan.entries:
        lab = labs.get(entry["lab"].lower())
        if lab is None:
            lab = Laboratory(name=entry["lab"], room=entry["room"] or None, updated_by=user.id)
            db.session.add(lab)
            db.session.flush()
            labs[lab.name.lower()] = lab
            created_labs.append(lab)
        elif entry["room"] and (lab.room or "") != entry["room"]:
            audit.log_event(LAB_UPDATED, category="USER",
                            remarks=lab_remark(lab, f"Room / Building changed from “{lab.room or ''}” to “{entry['room']}”"))
            lab.room = entry["room"]
            touch(lab, user)
        if not entry["station"]:
            continue
        station = next((s for s in lab.stations if s.name.lower() == entry["station"].lower()), None)
        if station is None:
            position = max([s.position for s in lab.stations] or [0]) + 1
            station = LabStation(lab=lab, name=entry["station"], position=position, updated_by=user.id)
            db.session.add(station)
            db.session.flush()
            new_stations.setdefault(lab.lab_id, []).append(station)
        chosen = dict(slots_of(station))
        for slot, asset_id in entry["slots"].items():
            chosen[slot] = db.session.get(ItAsset, asset_id)
        values = {"name": station.name}
        apply_station(station, values, chosen, user)
        db.session.flush()
    for lab in created_labs:
        count = len(new_stations.pop(lab.lab_id, []))
        where = f" ({lab.room})" if lab.room else ""
        audit.log_event(LAB_CREATED, category="USER",
                        remarks=f"Laboratory {lab.name}{where} added with {count} station{'s' if count != 1 else ''}")
    for lab_id, added in new_stations.items():
        lab = db.session.get(Laboratory, lab_id)
        audit.log_event(STATIONS_ADDED, category="USER",
                        remarks=lab_remark(lab, f"{len(added)} station{'s' if len(added) != 1 else ''} added ({range_text(added)})"))


def import_summary(plan):
    added, updated = plan.count("add"), plan.count("update")
    parts = [f"{added:,} new" if added else "", f"{updated:,} updated" if updated else ""]
    return ", ".join(p for p in parts if p) or "no changes"
