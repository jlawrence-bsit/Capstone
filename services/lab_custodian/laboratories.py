"""Laboratories of the Laboratory Custodian: the computer laboratories, their stations and the IT assets at each one.

A laboratory has stations (PC-01, PC-02, ...) and its own equipment columns (columns_of): the usual System Unit,
Monitor, Keyboard, Mouse and UPS, or those of the file it was imported from (Headset, Webcam, ...). Each station has up
to one asset of the IT Asset inventory in each column (its slot). The laboratory never changes an asset's own
fields (Location, Assigned To, ...): they stay as imported. Every change is written to the Activity Logs.
What its parts are like is a status of each component (component) and, from these, one of the PC (pc_status).
"""
import re
from datetime import datetime

from flask import g, has_app_context
from sqlalchemy import and_, cast, false, func, or_
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import selectinload

from database.connection import db
from database.models import ItAsset, Laboratory, LabStation
from services.shared import page_cache
from services.lab_custodian import it_assets as assets
from services.lab_custodian import pc_components, printers
from services.shared.filtering import any_of, count, listed, picked, picks
from services.shared.neat_text import neat
from services.shared.search import best_first, matches_any

SLOTS = (
    ("system_unit", "System Unit"),
    ("monitor", "Monitor"),
    ("keyboard", "Keyboard"),
    ("mouse", "Mouse"),
    ("ups", "UPS"),
)
SLOT_LABEL = dict(SLOTS)      # the usual columns: the kinds of computer equipment read from a description
COLUMN_LONGEST, MOST_COLUMNS = 40, 20
NAME_LONGEST, STATION_LONGEST = 150, 50

STATES = {"broken": "With PCs Not Working", "issue": "With PC Issues", "clear": "No PC Issues",
          "unknown": "With PCs Not Checked", "empty": "No PCs"}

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
STATION_VALUE = "LAB_STATION_VALUE_UPDATED"  # a value of a text column (from its file: CLEAN, ISSUES, ...)
COMPONENTS_UPDATED = "LAB_COMPONENTS_UPDATED"  # the statuses of the components of several PCs at once
VALUE_LONGEST = 300  # a value of a text column


def now():
    return datetime.now(assets.MANILA)


def version(row):
    return row.updated_at.isoformat() if row.updated_at else ""


def touch(row, user):
    row.updated_at, row.updated_by = now(), user.id


# ------------------------------------------------------------------ the list of laboratories
def list_filters(args):
    return {
        "q": args.get("q", "").strip()[:100],
        "state": picked(args, "state", STATES),
    }


# ------------------------------------------------------------------ the condition of a station
# A station's condition is worked out from the conditions its items have in IT Equipment Management (never typed in):


def item_state(condition):
    """3 unserviceable, 2 for repair, 1 serviceable (Serviceable, GC, Good, New, ...), 0 not known (blank)."""
    return assets.condition_state(condition)


# The components of a PC (its Monitor, Keyboard, ...) have a status, not an item picked for each. It is kept with the station, in
# lab_stations.details, as {STATUS: {component: status}}; only what is not as usual (_usual_status) needs to be kept.
# The issue of one that is Not Working is beside it, as {component + ISSUE: text}.
# AUTO: the condition the PC was given because of its internal parts, and the one it had before (_follow_parts).
# UNIT_AT: the condition of the PC for which the status of its System Unit was chosen; with another condition since, that one tells it.
STATUS, ISSUE, ISSUE_LONGEST, AUTO, UNIT, UNIT_AT = "_status", ".issue", 200, ".condition", "system_unit", ".unit"
GOOD = "GC"  # as the imported files write it
WORKING, FOR_REPAIR, NOT_WORKING, MISSING = "Working", "For Repair", "Not Working", "Missing"
NOT_APPLICABLE = "Not Applicable"  # the PC is meant to be without it: no issue (only where _CHOICES has it)
STATUSES = (WORKING, FOR_REPAIR, NOT_WORKING, MISSING, NOT_APPLICABLE)
COMPLETE, WITH_ISSUES, INCOMPLETE = "Complete", "With Issues", "Incomplete"  # of the whole PC (pc_status)
_STATUS_STATE = {WORKING: 1, FOR_REPAIR: 2, NOT_WORKING: 3, MISSING: 3}


_CHOICES = {  # only what makes sense for each: one that is replaced, not repaired, is never For Repair
    "system_unit": (WORKING, FOR_REPAIR, NOT_WORKING),  # the PC itself: it is there
    **dict.fromkeys(("monitor", "part_motherboard", "part_power_supply"), STATUSES[:4]),
    **dict.fromkeys(("ups", "part_graphics"), STATUSES),  # not every PC has one
    **dict.fromkeys(("keyboard", "mouse", "part_processor", "part_memory", "part_storage", "part_fan", "cable_power", "cable_monitor", "cable_display"),
                    (WORKING, NOT_WORKING, MISSING)),
}


_NEEDED = {key for key, found in _CHOICES.items() if NOT_APPLICABLE not in found}  # what every PC has


def status_choices(key, stations=()):
    """The statuses a component can be given (_CHOICES; a column of a laboratory's own file: any). stations: the PCs it is chosen for;
    what one of them has now is a choice too."""
    usual = (*_CHOICES["cable_power"], NOT_APPLICABLE) if pc_components.group_of(key) == pc_components.CABLES else STATUSES  # of one that was added
    allowed = set(_CHOICES.get(key, usual))
    for station in stations:
        allowed.add(component(station, key)["status"])
    return tuple(status for status in STATUSES if status in allowed)


def status_text(status, issue=""):
    return f"{status} ({issue})" if issue else status


MAIN_PARTS, INTERNAL_PARTS = "Main Components", "Internal Parts"  # the internal ones decide the condition of the PC (_follow_parts)
# The usual parts that are not columns of a laboratory's list, {group: [(key, label)]}. The Laboratory Custodian can change the list (pc_components).
OTHER_PARTS = {
    INTERNAL_PARTS: (("part_motherboard", "Motherboard"), ("part_processor", "Processor"), ("part_memory", "Memory (RAM)"),
                       ("part_storage", "Storage Drive"), ("part_graphics", "Graphics Card"), ("part_power_supply", "Power Supply"), ("part_fan", "Cooling Fan")),
    "Cables": (("cable_power", "Power Cable"), ("cable_monitor", "Monitor Power Cable"), ("cable_display", "Display Cable")),
}
_PART_LABEL = {key: label for parts in OTHER_PARTS.values() for key, label in parts}
_ALL_IN_ONE = re.compile(r"\bi-?mac\b|\ball[- ]in[- ]one\b|\baio\b", re.I)  # the screen is part of the unit, so a PC like that does not have these:
_BUILT_IN = ("monitor", "cable_monitor", "cable_display")


def components_of(lab):
    """[(key, label)] of the components of a laboratory's PCs: the columns its pages show that are not text, then the others of pc_components.groups. None in
    a laboratory whose columns are all text (from its file)."""
    apart = text_columns(lab) | locked_columns(lab)
    gone = pc_components.removed()
    main = [(key, label) for key, label in shown_columns(lab) if key not in apart and key not in gone]
    named = {_plain(label) for _, label in main}
    others = [(key, label) for parts in pc_components.groups().values() for key, label in parts if key not in SLOT_LABEL]
    return main + [(key, label) for key, label in others if _plain(label) not in named] if main else []


def part_groups(parts):
    """[(group, its parts)] of parts ({"key": ...}) in the order of components_of: the main ones, the internal ones, the cables."""
    group = {key: name for name, found in pc_components.groups().items() for key, _ in found}
    return [(name, found) for name in (MAIN_PARTS, *OTHER_PARTS) if (found := [p for p in parts if group.get(p["key"], MAIN_PARTS) == name])]


def built_in(station, key):
    """Whether a PC has no such component of its own: the screen of an iMac, and its cables, are part of the unit."""
    here = slots_of(station)
    unit = here.get("system_unit")
    return key in _BUILT_IN and key not in here and unit is not None and bool(_ALL_IN_ONE.search(unit.description or ""))


def whole_set(station, lab=None):
    """Whether the PC at a station is a Mac: one complete set, so it has no components of its own, and only the whole of it is transferred. Statuses
    that were given to its components before are kept, but say nothing any more."""
    from services.lab_custodian import pc_distribution, serviceable_life_items
    unit = slots_of(station).get(UNIT)
    if unit is None:  # named only by its serial number, in the laboratory's file
        return pc_distribution.is_mac_lab((lab or station.lab).name)
    return is_mac(unit.description) or unit.asset_id in serviceable_life_items.macs()


def for_macs(lab):
    """Whether a laboratory has only Macs; one without a PC yet: whether it is named for them."""
    from services.lab_custodian import pc_distribution
    here = [station for station in lab.stations if not vacant(station)]
    return all(whole_set(station, lab) for station in here) if here else pc_distribution.is_mac_lab(lab.name)


def components_in(lab):
    """components_of for what a page shows of a whole laboratory: none when it has only Macs (whole_set)."""
    return [] if for_macs(lab) else components_of(lab)


def components_at(station):
    """components_of for one PC. Of a Mac only what was put there as an item of its own."""
    here = slots_of(station)
    return [(key, label) for key, label in components_of(station.lab) if key != UNIT and key in here] if whole_set(station) else components_of(station.lab)


def _usual_status(station, key):
    """The status of a component nobody gave one: Working. "": the laboratory's file said something else about it, which is shown instead."""
    return "" if detail_of(station, key) else WORKING


def _unit_chosen(kept, item):
    """Whether the status kept for the System Unit still counts: the PC has the condition it was chosen for."""
    return UNIT in kept and (kept[UNIT_AT] if UNIT_AT in kept else (kept.get(AUTO) or [None])[0]) == (item.condition or "")


def component(station, key):
    """What one component of a PC is like: {item: the IT asset recorded there or None, status, state: as item_state, fixed: whether the
    status cannot be chosen, issue: what is wrong when it is Not Working}. The condition of a recorded item, once it has one, is its status; that
    of the System Unit is so too, until another one is chosen for it. "" at a number without a PC, of what is built in (built_in), and of a Mac (whole_set)."""
    here = slots_of(station)
    item = here.get(key)
    kept = (station.details or {}).get(STATUS) or {}
    if whole_set(station) and (item is None or not item_state(item.condition) or key == UNIT):
        state = item_state(item.condition) if item is not None else 0
        return {"item": item, "status": STATUSES[state - 1] if state else "", "state": state, "fixed": True, "issue": ""}
    if item is not None and not (key == UNIT and _unit_chosen(kept, item)) and (state := item_state(item.condition)):
        return {"item": item, "status": STATUSES[state - 1], "state": state, "fixed": key != UNIT, "issue": ""}
    if vacant(station) or built_in(station, key):
        return {"item": None, "status": "", "state": 0, "fixed": True, "issue": ""}
    status = kept[key] if kept.get(key) in STATUSES[:4] or kept.get(key) == NOT_APPLICABLE and key not in _NEEDED else _usual_status(station, key)
    return {"item": item, "status": status, "state": _STATUS_STATE.get(status, 0), "fixed": False,
            "issue": kept.get(key + ISSUE, "") if status == NOT_WORKING else ""}


def pc_status(station, components=None):
    """The status of a whole PC, from its components (components_of): Incomplete when one is missing, With Issues when one is for
    repair or not working, else Complete. None: no PC, or no components (a Mac)."""
    components = components_of(station.lab) if components is None else components
    if not components or vacant(station) or whole_set(station):
        return None
    found = {component(station, key)["status"] for key, _ in components}
    return INCOMPLETE if MISSING in found else WITH_ISSUES if found & {FOR_REPAIR, NOT_WORKING} else COMPLETE


def part_issues(station, components):
    """[(label, status, with the issue when it is known)] of the components of a PC that are missing, for repair or not working."""
    return [(label, status_text(part["status"], part["issue"])) for key, label in components
            if (part := component(station, key))["status"] in (FOR_REPAIR, NOT_WORKING, MISSING)]


PC_STATUS_STATE = {COMPLETE: 1, WITH_ISSUES: 2, INCOMPLETE: 3}


def without_status(details):
    """The details of a station without the statuses of its components: they go with the PC that leaves it."""
    return {key: value for key, value in (details or {}).items() if key != STATUS}


# What a station's record says about its PC, for the PC Conditions filter. Nothing is taken for granted: a PC that no column and no
# item says anything about is "not checked", not "no issue".
_VERDICT = re.compile(r"\b(issues?|problems?|defects?|remarks?|conditions?|status|working|functional)\b")  # the headings that tell it
_FINE = re.compile(r"(no|none|nil|without|w/o|zero|0)( (known|other|found))?( (issues?|problems?|defects?|errors?|damages?))?( found)?"
                   r"|n/?a|yes|ok(ay)?|good|gc|new|fine|working|functional|functioning|serviceable|complete|active|normal|passed|connected|updated|installed|done|checked"
                   r"|(in )?good( working)? condition")
_BROKEN = re.compile(r"\b(not|isn'?t|non)[ -]?(working|functional|functioning|serviceable)\b|\bunserviceable\b|\bbeyond repair\b|\bcondemn")
_FAULT = re.compile(r"\b(defective|damaged|broken|for repair|needs? repair)\b")


def value_state(label, text):
    """What one value of a station says: 3 the PC is not working, 2 it has an issue, 1 it is fine, 0 nothing about it.
    A heading such as Working, Issue or Remarks tells the state of the PC; another one (Monitor, Peripherals, ...) only
    counts when it names a fault."""
    text, label = " ".join(str(text or "").lower().split()).strip(" .-\u2014"), _plain(label)
    if not text:
        return 0
    if not _VERDICT.search(label):
        return 2 if _BROKEN.search(text) or _FAULT.search(text) else 0
    if _BROKEN.search(text) or text in ("no", "none") and re.search(r"\b(working|functional)\b", label):
        return 3
    if text == "yes" and re.search(r"\b(issues?|problems?|defects?)\b", label):
        return 2
    return 1 if _FINE.fullmatch(text) else 2


def lab_states():
    """{state (STATES): ids of the laboratories}. A PC is judged by the columns its laboratory shows and by the IT assets it
    has or is matched with; the worst counts. A PC that is not working has an issue too. Kept for the rest of the request."""
    cached = getattr(g, "_lab_states", None) if has_app_context() else None
    if cached is not None:
        return cached
    labs = with_stations()
    serials = {lab.lab_id: serial_columns(lab) for lab in labs}
    matched = match_serials(v for lab in labs for s in lab.stations for key in serials[lab.lab_id] if (v := detail_of(s, key)))
    items = assets_by_number(matched.values())
    states = {name: set() for name in STATES}
    for lab in labs:
        columns = [(key, label) for key, label in shown_columns(lab) if key not in serials[lab.lab_id]]
        parts = [key for key, _ in components_of(lab)]
        pcs = set()
        for station in lab.stations:
            if parts and vacant(station):  # no PC to judge
                continue
            mine = station.assets + [items[n] for key in serials[lab.lab_id]
                                     if (n := matched.get(plain_serial(detail_of(station, key)))) in items]
            pcs.add(max([value_state(label, detail_of(station, key)) for key, label in columns]
                        + [item_state(asset.condition) for asset in mine]
                        # a part that is missing or not working is an issue of the PC; its unit not working is the PC itself
                        + [state if key == "system_unit" else min(state, 2) for key in parts if (state := component(station, key)["state"])] or [0]))
        for name, here in (("broken", 3 in pcs), ("issue", bool(pcs & {2, 3})), ("clear", pcs == {1}),
                           ("unknown", 0 in pcs), ("empty", not pcs)):
            if here:
                states[name].add(lab.lab_id)
    if has_app_context():
        g._lab_states = states
    return states


def vacant(station):
    """A PC number without a PC: nothing is at it and nothing is recorded (a key with _ is not a column: pc_distribution.MARK)."""
    return not station.assets and not any(value for key, value in (station.details or {}).items() if not key.startswith("_"))


def occupied():
    """Query condition of a LabStation: not vacant()."""
    return or_(LabStation.assets.any(), LabStation.details.op("-")("_placed").op("-")(STATUS) != cast({}, JSONB))


def pc_count(lab):
    """How many PCs a laboratory has, without its vacant PC numbers."""
    return sum(not vacant(station) for station in lab.stations)


def _all_labs():
    """(every laboratory with how many PCs it has, that number)."""
    counts = db.session.query(LabStation.lab_id.label("lab_id"), func.count().label("stations")).filter(occupied()).group_by(LabStation.lab_id).subquery()
    stations = func.coalesce(counts.c.stations, 0)
    return db.session.query(Laboratory, stations).select_from(Laboratory).outerjoin(
        counts, counts.c.lab_id == Laboratory.lab_id), stations


def _conditions(filters):
    """The filters in use: {name: query condition}."""
    used = {}
    if filters["q"]:
        used["q"] = matches_any(filters["q"], Laboratory.name, Laboratory.room, Laboratory.building, among=Laboratory.query)
    if filters["state"]:
        used["state"] = any_of(lambda state: Laboratory.lab_id.in_(lab_states()[state]), filters["state"])
    return used


def filter_options(filters):
    """The choices of the list's dropdowns, with the laboratories each one has. A PC condition that no laboratory has is
    not offered."""
    states = {name: Laboratory.lab_id.in_(ids) for name, ids in lab_states().items() if ids or name in picks(filters["state"])}
    n = count(_all_labs()[0], _conditions(filters), {"state": states})
    return {"state": listed("All PC Conditions", {name: STATES[name] for name in STATES if name in states}, n["state"])}


def _natural(column):
    """The order people expect: Lab 2 before Lab 10 (each number is compared by its value)."""
    text = func.regexp_replace(func.lower(func.btrim(column)), r"(\d+)", r"0000000\1", "g")
    return func.regexp_replace(text, r"\d*(\d{8})", r"\1", "g")


def labs_query(filters):
    """(Laboratory, how many PCs it has) rows of the list."""
    (query, _), used = _all_labs(), _conditions(filters)
    return query.filter(*used.values()).order_by(*best_first(used), _natural(Laboratory.name), Laboratory.lab_id)


# ------------------------------------------------------------------ laboratories
def lab_values(form):
    return {"name": assets.clean_text(form.get("name", ""))}


def lab_problems(values, lab=None):
    problems = []
    if not values["name"]:
        problems.append("Enter the laboratory's name.")
    elif len(values["name"]) > NAME_LONGEST:
        problems.append(f"The name can have at most {NAME_LONGEST} characters.")
    elif name_taken(values["name"], lab):
        problems.append(f"There is already a laboratory named “{values['name']}”.")
    return problems


def name_taken(name, lab=None):
    query = Laboratory.query.filter(func.lower(Laboratory.name) == name.lower())
    if lab is not None:
        query = query.filter(Laboratory.lab_id != lab.lab_id)
    return db.session.query(query.exists()).scalar()


def pc_name(name):
    """How a PC is called in a sentence: PC-01 as it is, "PC 7" for the 7 of a file."""
    return name if str(name).lower().startswith("pc") else f"PC {name}"


def lab_remark(lab, text):
    return f"Laboratory {lab.name}: {text}"


def range_text(stations):
    names = [s.name for s in stations]
    return names[0] if len(names) == 1 else f"{names[0]} to {names[-1]}"


# ------------------------------------------------------------------ stations
def station_remark(station, text):
    """`Laboratory Computer Lab 1, station PC-01 (#12): …` – the number finds the station's history after renames."""
    return f"Laboratory {station.lab.name}, station {station.name} (#{station.station_id}): {text}"


# ------------------------------------------------------------------ the equipment columns of a laboratory
# Saved in laboratories.station_columns as [{"key", "label"[, "kind": "text"]}] ([] = the usual five). A usual kind keeps
# its key (system_unit, ...) whatever its heading ("CPU", "UPS / AVR"); another column gets "c_<name>". An item column
# holds an IT asset at each station (by Property Number); a text column ("kind": "text", from an imported file whose
# column has no Property Number of the inventory: CLEAN, ISSUES, ...) holds what the file says, in lab_stations.details.
# The heading of its file's station column ("PC #") is kept there too, as {"key": "station", "label", "kind": "station"}.
STATION_LABEL = "PC"


def _saved(lab):
    """The saved equipment columns of a laboratory (not its station heading)."""
    return [c for c in (getattr(lab, "station_columns", None) or [])
            if isinstance(c, dict) and c.get("key") and c.get("label") and c.get("kind") != "station"]


def station_label(lab):
    """The heading of a laboratory's station column: its file's own ("PC #"), or PC."""
    return next((c["label"] for c in (getattr(lab, "station_columns", None) or [])
                 if isinstance(c, dict) and c.get("kind") == "station" and c.get("label")), STATION_LABEL)


def columns_of(lab):
    """[(key, label)] of a laboratory's station columns, in order. A slot an item is in that the list does not have
    (it cannot happen through the pages) is added at the end, so nothing at a station is hidden."""
    found = [(c["key"], c["label"]) for c in _saved(lab)] or list(SLOTS)
    keys = {key for key, _ in found}
    for station in getattr(lab, "stations", None) or []:
        for asset in station.assets:
            if asset.station_slot and asset.station_slot not in keys:
                keys.add(asset.station_slot)
                found.append((asset.station_slot, SLOT_LABEL.get(asset.station_slot)
                              or asset.station_slot.removeprefix("c_").replace("_", " ").title()))
    return found


def shown_columns(lab):
    """[(key, label)] of the columns its pages show and edit: those of the file it was last imported from (another file may
    have other columns; what stations hold in the columns that it does not have is kept, but not shown), its item columns
    with an item, and its serial numbers. Without a kept file, all of them. Kept for the rest of the request."""
    lab_id, columns = getattr(lab, "lab_id", None), columns_of(lab)
    if lab_id is None or not has_app_context():
        return columns
    cache = g.__dict__.setdefault("_lab_file_headings", {})
    if lab_id not in cache:
        cache[lab_id] = _file_headings(lab_id)
    if not cache[lab_id]:
        return columns
    here = {match_column(columns, heading) for heading in cache[lab_id]} - {None}
    if not here:
        return columns
    here |= {asset.station_slot for station in lab.stations for asset in station.assets} | set(serial_columns(lab))
    return [(key, label) for key, label in columns if key in here]


def _file_headings(lab_id):
    """The headings of a laboratory's kept file (lab_file), or [] when there is none or it cannot be read."""
    from flask import current_app
    path = lab_file(lab_id)
    if path is None:
        return []
    try:
        headers = assets.read_file(path.name, path.read_bytes())["headers"]
    except Exception:  # noqa: BLE001
        current_app.logger.exception("The kept file of laboratory %s could not be read.", lab_id)
        return []
    return [heading for _, heading in file_mapping(headers)["equipment"]]


def label_of(lab, key):
    return dict(columns_of(lab)).get(key) or SLOT_LABEL.get(key) or _PART_LABEL.get(key) or pc_components.label_of(key) or key


def text_columns(lab):
    """The keys of a laboratory's text columns."""
    return {c["key"] for c in _saved(lab) if c.get("kind") == "text"}


def item_columns(lab):
    """[(key, label)] of a laboratory's item columns (those that hold IT assets)."""
    text = text_columns(lab)
    return [(key, label) for key, label in columns_of(lab) if key not in text]


_LOCKED_HEADINGS = {"property number", "property no", "property", "prop no", "property num"}


def locked_columns(lab):
    """The keys of the columns that cannot be edited on a station's page: its Property Number (from its file)."""
    return {key for key, label in columns_of(lab) if _plain(label) in _LOCKED_HEADINGS}


# ------------------------------------------------------------------ serial numbers -> official Property Numbers
# A laboratory's file calls its serial numbers "Property Number" (MB520KGNNS001232200250). They are read as Serial
# Numbers and matched, on their own, with the serial numbers written in the descriptions of the IT Asset records
# ("CPU (...) MODEL ... SERIAL NO. TD500V2KGNNS001233202454"); the matching asset's Property Number is shown beside
# them. Nothing links or changes either record: the match is worked out each time it is shown.
_SERIAL_HEADINGS = {"serial number", "serial no", "serial", "s/n", "sn", "serial num"}
_SERIAL_IN_TEXT = re.compile(r"(?:\bserial\s*(?:no\.?|number|num\.?|#)?|\bs/n)\s*[:.#-]?\s*([A-Z0-9][A-Z0-9\-/]{3,})", re.I)
UNMATCHED = "Unmatched"


def place_is_fixed(asset, record):
    """Whether the Location of an item is not typed on its Edit page: it is in a laboratory (record: its station_record, or assigned to one:
    laboratory_items), or it is a PC. Transfer, or the assignment of the PCs, changes it. Any other item (an air conditioner of an office)
    has no other way to change it."""
    from services.lab_custodian import laboratory_items
    return record is not None or slot_for(asset) == "system_unit" or laboratory_items.lab_of(asset) is not None


def station_record(asset, station_id=None, lab_id=None):
    """The laboratory record of an IT asset: {lab, station, others, fields}, or None when no station has it. A station has
    it when the asset is put there, or when its serial number column (serial_columns) names the asset, by its serial
    number or its property number. The same asset can be in more than one laboratory (another file with the same serial
    numbers was imported): then it is the station `station_id`, or the one in the laboratory `lab_id` (where the page was
    opened from), or the last updated; `others`: the rest, [(laboratory, station)].
    `fields`: the laboratory's columns (shown_columns) as (column key, heading, value, whether it can be edited on the
    asset's page): its text columns, but not the serial number that connects the two records. `rows`: their (heading,
    value)."""
    number, serial = getattr(asset, "property_number", None), serial_in(getattr(asset, "description", None))
    placed = getattr(asset, "station_id", None)
    if not number and not serial:
        return None
    held = []  # (laboratory, station, its serial numbers)
    for lab in Laboratory.query.options(selectinload(Laboratory.stations).selectinload(LabStation.assets)).all():
        keys = serial_columns(lab)
        held += [(lab, station, {plain_serial(detail_of(station, key)) for key in keys} - {""}) for station in lab.stations]
    matched = match_serials({s for _, _, serials in held for s in serials})
    mine = {s for s, found in matched.items() if found == number} | ({serial} if serial else set())
    found = [(lab, station) for lab, station, serials in held
             if serials & mine or (placed is not None and station.station_id == placed)]
    if not found:
        return None
    found.sort(key=lambda pair: (pair[1].station_id == station_id, pair[0].lab_id == lab_id,
                                 version(pair[1]), pair[1].station_id), reverse=True)
    lab, station = found[0]
    here, keys = slots_of(station), set(serial_columns(lab))
    editable = text_columns(lab) - locked_columns(lab) - keys
    fields, parts = [], dict(components_of(lab))  # a text column has no status
    alone = {key for key in parts if key != UNIT and key not in here and not detail_of(station, key)} if whole_set(station) else ()
    for key, label in shown_columns(lab):
        if key in alone:
            continue
        value = here[key].property_number if key in here else (component(station, key)["status"] if key in parts else "") or detail_of(station, key)
        fields.append((key, tidy_heading(shown_heading(label, "Serial Number") if key in keys else label), value, key in editable))
    return {"lab": lab, "station": station, "others": found[1:], "fields": fields,
            "rows": [(heading, value) for _, heading, value, _ in fields]}


tidy_heading = assets.tidy_heading


def record_assets(lab, matched, asset_ids):
    """{station id: IT asset id} of the stations that are the record of one IT asset: named by its serial number, and
    with no column that holds items. They are viewed and edited on that asset's pages, as in IT Equipment Management; the
    others (no match, or several items) on the station's own. `matched`: match_serials; `asset_ids`: by Property Number."""
    if any(key not in text_columns(lab) for key, _ in shown_columns(lab)):
        return {}
    found, serials = {}, serial_columns(lab)
    for station in lab.stations:
        numbers = {matched.get(plain_serial(detail_of(station, key))) for key in serials} - {None}
        if len(numbers) == 1 and not station.assets and (asset_id := asset_ids.get(*numbers)):
            found[station.station_id] = asset_id
    return found


def assets_by_number(numbers):
    """{Property Number: IT asset} of these (matched) Property Numbers."""
    numbers = {n for n in numbers if n}
    return {a.property_number: a for a in ItAsset.query.filter(ItAsset.property_number.in_(numbers)).all()} if numbers else {}


def life_text(life):
    """A laboratory item's serviceable life in words, as on the Laboratories pages and exports."""
    return assets.life_text(life)


def serial_heading(label):
    """Whether a column holds serial numbers: one named Property Number in a laboratory's file, or Serial Number."""
    return _plain(label) in _LOCKED_HEADINGS | _SERIAL_HEADINGS


def serial_columns(lab):
    """The keys of the columns whose values name IT assets: those headed Property Number or Serial Number; else the first
    with "serial" in its heading (CPU SERIAL NO.); else the one whose values are those of IT assets, whatever its
    heading is (ASSET TAG, UNIT ID, ...)."""
    columns = columns_of(lab)
    found = [key for key, label in columns if serial_heading(label)]
    if found:
        return found
    text = text_columns(lab)
    at = _serial_place([(label, [detail_of(s, key) for s in getattr(lab, "stations", None) or []])
                        for key, label in columns if key in text])
    return [] if at is None else [[key for key, _ in columns if key in text][at]]


def _serial_place(columns):
    """The position of the serial number column of [(heading, values)] without one headed so, or None."""
    for at, (label, _) in enumerate(columns):
        if re.search(r"\bserial\b|\bs/n\b|\bservice tag\b", _plain(label)):
            return at
    if not has_app_context():
        return None
    cells = [{plain_serial(v) for v in values} - {""} for _, values in columns]
    matched = match_serials({v for found in cells for v in found if len(v) >= CODE_SHORTEST and re.search(r"\d", v)})
    best = max(range(len(cells)), key=lambda at: len(cells[at] & set(matched)), default=None)
    # at least half of its values are known assets: a remark that names one is not a serial number column
    return best if best is not None and matched and 2 * len(cells[best] & set(matched)) >= len(cells[best]) else None


def shown_heading(label, text):
    """`text` written as the file writes its headings (PROPERTY NUMBER -> SERIAL NUMBER). A serial number column with a
    heading of its own (CPU SERIAL NO., ASSET TAG) keeps it."""
    if text == "Serial Number" and not serial_heading(label):
        return label
    return text.upper() if label.isupper() else text


def plain_serial(text):
    """A serial number compared without its case, spaces, dashes and slashes."""
    return re.sub(r"[\s\-/]+", "", str(text or "")).upper()


def serial_in(description):
    """The serial number written in an IT asset's description, or None."""
    found = _SERIAL_IN_TEXT.search(description or "")
    return plain_serial(found[1]) if found else None


CODE_SHORTEST = 5  # a shorter code ("12", "N/A") names no asset


def _known_codes():
    """What names each IT asset: [{plain serial number: {Property Numbers}} of the descriptions, the same of the property
    numbers and codes]. Kept for the rest of the request."""
    cached = getattr(g, "_asset_codes", None) if has_app_context() else None
    if cached is not None:
        return cached
    serials, codes = {}, {}
    for number, old, new, description in db.session.query(
            ItAsset.property_number, ItAsset.old_property_code, ItAsset.new_property_code, ItAsset.description).all():
        serial = serial_in(description)
        if serial:
            serials.setdefault(serial, set()).add(number)
        for code in {plain_serial(c) for c in (number, old, new)}:
            if len(code) >= CODE_SHORTEST:
                codes.setdefault(code, set()).add(number)
    if has_app_context():
        g._asset_codes = [serials, codes]
    return [serials, codes]


def _imported_serials():
    """The same of the Serial Number columns of the IT asset imports, for assets whose description has none."""
    cached = getattr(g, "_imported_serials", None) if has_app_context() else None
    if cached is not None:
        return cached
    from services.lab_custodian import asset_imports
    names, found = dict(db.session.query(ItAsset.asset_id, ItAsset.property_number).all()), {}
    for asset_id, serial in asset_imports.report_serials():
        if asset_id in names:
            found.setdefault(plain_serial(serial), set()).add(names[asset_id])
    if has_app_context():
        g._imported_serials = found
    return found


def match_serials(serials):
    """{plain serial: Property Number} of the serials found in the IT Asset records: in a description, as a property number
    or code, or in the Serial Number column of an imported file. A serial of no asset, or of more than one, is not in it
    (its Property Number stays blank: Unmatched)."""
    wanted, found = {plain_serial(s) for s in serials} - {""}, {}
    for known in (*(_known_codes() if wanted else ()), None):
        left = wanted - set(found)
        if not left:
            break
        known = _imported_serials() if known is None else known
        found.update({serial: known[serial] for serial in left if serial in known})
    return {serial: next(iter(numbers)) for serial, numbers in found.items() if len(numbers) == 1}


def with_stations():
    """Every laboratory with its stations and their assets, in the order of Laboratory Management; read once for a page."""
    return page_cache.once("labs", lambda: Laboratory.query.options(selectinload(Laboratory.stations).selectinload(LabStation.assets)).order_by(
        _natural(Laboratory.name), Laboratory.lab_id).all())


def asset_numbers_in_labs():
    """Property Numbers of the IT assets in a laboratory: put at a station, or named by a station's serial number (the
    two links of Laboratories). The serviceable life of the PCs is counted for those among them only (dashboards, Serviceable Life,
    serviceable life reminders). Kept for the rest of the request."""
    cached = getattr(g, "_lab_asset_numbers", None) if has_app_context() else None
    if cached is not None:
        return cached
    from services.lab_custodian import equipment_disposal
    numbers = {n for (n,) in db.session.query(ItAsset.property_number).filter(ItAsset.station_id.isnot(None))}
    serials = []
    for lab in with_stations():
        keys = serial_columns(lab)
        if keys:
            serials += [detail_of(station, key) for station in lab.stations for key in keys]
    numbers |= set(match_serials(s for s in serials if s).values())
    if condemned := equipment_disposal.ids():  # one that a restored laboratory still names
        numbers -= {n for (n,) in db.session.query(ItAsset.property_number).filter(ItAsset.asset_id.in_(condemned))}
    if has_app_context():
        g._lab_asset_numbers = numbers
    return numbers


def forget_numbers():
    """After a change in this request: asset_numbers_in_labs is worked out again."""
    page_cache.forget()
    if has_app_context():
        g.pop("_lab_asset_numbers", None)
        g.pop("_serviceable_life_members", None)


def forget_records():
    """After IT assets were added in this request: what names them, and which are in a laboratory, is read again."""
    from services.lab_custodian import equipment_disposal, serviceable_life_items
    page_cache.forget()
    pc_components.forget()
    serviceable_life_items.forget()  # which PCs are Macs, too
    equipment_disposal.forget()
    if has_app_context():
        for kept in ("_asset_codes", "_imported_serials", "_lab_asset_numbers", "_lab_states", "_serviceable_life_members"):
            g.pop(kept, None)


def places(numbers):
    """{Property Number: [(laboratory, station, whether the station is the record of that one asset)]} of these IT assets, by
    the same two links as asset_numbers_in_labs."""
    labs = Laboratory.query.options(selectinload(Laboratory.stations).selectinload(LabStation.assets)).order_by(
        func.lower(Laboratory.name)).all()
    keys = {lab.lab_id: serial_columns(lab) for lab in labs}
    matched = match_serials({detail_of(s, key) for lab in labs for s in lab.stations for key in keys[lab.lab_id]} - {""})
    ids = {number: asset.asset_id for number, asset in assets_by_number(set(matched.values()) & set(numbers)).items()}
    found = {}
    for lab in labs:
        records = record_assets(lab, matched, ids)
        for station in lab.stations:
            here = {matched.get(plain_serial(detail_of(station, key))) for key in keys[lab.lab_id]} | {a.property_number for a in station.assets}
            for number in here & set(numbers):
                found.setdefault(number, []).append((lab, station, station.station_id in records))
    return found


def in_labs():
    """Query condition: the IT asset is in a laboratory (asset_numbers_in_labs)."""
    numbers = asset_numbers_in_labs()
    return ItAsset.property_number.in_(numbers) if numbers else false()


def pcs():
    """Query condition: the IT asset is a PC (is_pc)."""
    head = func.regexp_replace(func.lower(func.coalesce(ItAsset.description, "")), _HEAD_END.replace(r"\b", r"\y") + ".*$", "")
    return or_(head.op("~")(dict(_SLOT_WORDS)["system_unit"].replace(r"\b", r"\y")),
               func.coalesce(ItAsset.station_slot, "") == "system_unit")


def pcs_in_labs():
    """Query condition: a PC in a laboratory, what the PCs' serviceable life figures and reminders are about."""
    return and_(in_labs(), pcs())


def detail_of(station, key):
    return str((getattr(station, "details", None) or {}).get(key) or "")


def saved_columns(columns, text=(), station=None):
    """What laboratories.station_columns keeps of [(key, label)] (`text`: the keys of its text columns; `station`: the
    heading of its station column, when not PC): [] for the usual five."""
    head = [{"key": "station", "label": station, "kind": "station"}] if station and station != STATION_LABEL else []
    if list(columns) == list(SLOTS) and not set(text) & set(SLOT_LABEL):
        return head
    return head + [{"key": key, "label": label, **({"kind": "text"} if key in text else {})} for key, label in columns]


def known_key(label):
    """The usual column a heading names ("CPU" -> system_unit, "UPS / AVR" -> ups), or None."""
    name = _plain(label)
    return next((key for key, _ in SLOTS if name in {_plain(n) for n in _ALIASES[key]}), None)


def new_key(label, taken, usual=True):
    """The key of a new column: its usual kind's when free (`usual`: an item column), else c_<name> (at most 20
    characters, not taken)."""
    known = known_key(label) if usual else None
    if known and known not in taken:
        return known
    stem = "c_" + (re.sub(r"[^a-z0-9]+", "_", _plain(label)).strip("_") or "column")[:16]
    key, number = stem, 1
    while key in taken:
        number += 1
        key = f"{stem[:20 - len(str(number)) - 1]}_{number}"
    return key


def match_column(columns, label):
    """The key of the column of `columns` that a heading names (by its heading, or its usual kind), or None."""
    name, known = _plain(label), known_key(label)
    return next((key for key, text in columns if _plain(text) == name), None) or \
        (known if known in dict(columns) else None)


def columns_from_text(text, lab=None):
    """The columns typed in the laboratory form (separated by commas, in order): ([(key, label)], problems). A column
    keeps its key when its heading or its usual kind matches one saved; one with items at stations cannot be removed."""
    labels = [assets.clean_text(part) for part in re.split(r"[,\n]", text or "")]
    labels = [label for label in labels if label]
    problems = []
    if not labels:
        problems.append("Enter at least one PC column.")
    if len(labels) > MOST_COLUMNS:
        problems.append(f"A laboratory can have at most {MOST_COLUMNS} PC columns.")
    if any(len(label) > COLUMN_LONGEST for label in labels):
        problems.append(f"A PC column can have at most {COLUMN_LONGEST} characters.")
    plain = [_plain(label) for label in labels]
    if len(set(plain)) != len(plain):
        problems.append("Each PC column can be listed once.")
    saved = columns_of(lab) if lab is not None else list(SLOTS)
    columns, taken = [], set()
    for label in labels:
        key = match_column([c for c in saved if c[0] not in taken], label)
        key = key or new_key(label, taken | {k for k, _ in saved})
        taken.add(key)
        columns.append((key, label))
    if lab is not None:
        in_use = {}
        for station in lab.stations:
            for asset in station.assets:
                in_use.setdefault(asset.station_slot, set()).add(station.name)
        for key, label in saved:
            if key not in taken and key in in_use:
                count = len(in_use[key])
                problems.append(f"{label} has items at {count} PC{'s' if count != 1 else ''}. "
                                f"The column cannot be removed while in use.")
    return columns, problems


def slots_of(station):
    """{slot: asset} of the assets at a station."""
    return {asset.station_slot: asset for asset in station.assets}


def asset_label(asset):
    name = assets.clean_text(asset.description or "", 120) or "no description"
    return f"property {asset.property_number} ({name})"


def find_asset(number):
    from services.lab_custodian import equipment_disposal
    return ItAsset.query.filter(func.lower(ItAsset.property_number) == number.lower(), equipment_disposal.in_use()).first()


# The kind of a piece of equipment, read from the start of its description ("CPU (COOLER MASTER) MODEL ..."): the slot
# it takes at a station, or None for room equipment (air conditioner, printer, table, ...). A keyboard and mouse set
# takes the Keyboard slot and covers the Mouse.
_SLOT_WORDS = (
    ("system_unit", r"\bcpu\b|system unit|desktop(?! (?:laser |inkjet |photo )?(?:printer|copier|scanner))|\bpc\b|computer unit|tower"
                    r"|(?<!for )(?<!for an )(?:\bi-?mac\b|\bmac ?(?:mini|studio|pro)\b|\bmacintosh\b)"
                    r"(?!.*\b(?:keyboard|mouse|stand|cable|adapter|charger|cover|case|display)\b)"),
    ("monitor", r"monitor|\blcd\b|\bled\b display"),
    ("keyboard", r"keyboard"),
    ("mouse", r"\bmouse\b"),
    ("ups", r"\bups\b|\bavr\b|uninterruptible|voltage regulator"),
)


_HEAD_END = r"(?:\(|\bmodel\b|\bserial\b|,)"


def _head(description):
    """The name part of a description: before its brand in brackets, MODEL or SERIAL."""
    text = (description or "").lower()
    return re.split(_HEAD_END, text, maxsplit=1)[0]


def is_pc(asset):
    """Whether an IT asset is a PC: described as a system unit, or put at a station as its System Unit. pcs() is the same
    rule in a query."""
    return slot_for(asset) == "system_unit" or getattr(asset, "station_slot", None) == "system_unit"


def slot_for(asset):
    head = _head(asset.description)
    for slot, pattern in _SLOT_WORDS:
        if re.search(pattern, head):
            return slot
    return None


# A PC that is a Mac: named so, of the brand Apple, or with the model number of one (iMac, Mac mini, Mac Studio).
_MAC = re.compile(r"\bi-?mac\b|\bmacintosh\b|\bmac ?(?:mini|studio|pro|pc|desktop|computer|unit|cpu)\b|\bapple\b(?! (?:green|red))"
                  r"|\ba(?:1347|1418|1419|1993|2115|2116|2348|2438|2439|2615|2686|2816|2873|2874|2901|3137|3238|3239|3247)\b", re.I)


WINDOWS_PC, MAC_PC = "Windows PC", "Mac PC"  # the two kinds of PC, as the pages name them


def is_mac(words):
    """Whether what is said about a PC (its description, its Brand or Model column) names a Mac."""
    return bool(_MAC.search(words or "") or re.search(r"\bmac\b(?! address)", _head(words)))


# The kind of any IT asset, for the Type filter of the inventory: a PC and its equipment as above, then these.
_TYPE_WORDS = (
    ("Laptop", r"laptop|notebook|macbook"),
    ("Tablet", r"\btablet\b|\bipad\b"),
    ("Projector", r"projector"),
    # not what is for a printer: its ink, table, cable, ...
    ("Printer", r"(?<!for )(?<!for a )(?:printer|photocopier|copier)s?\b(?!\s+(?:ink|toner|cartridge|ribbon|drum|paper|table|stand|cabinet|rack|cable|cord|part|supplies|accessories)s?\b)"),
    ("Scanner", r"scanner"),
    ("TV", r"\btv\b|television"),
    ("Access Point", r"access point|\bwi-?fi\b|\brouter\b"),
    ("Network Switch", r"\bswitch\b"),
    ("Data Rack", r"\brack\b|\bdata cabinet\b"),
    ("Server", r"\bserver\b"),
    ("Camera", r"camera|cctv|webcam"),
    ("Speaker", r"speaker|headset|headphone|microphone|amplifier"),
    ("Air Conditioner", r"air-? ?con|floor[- ]mounted|split[- ]type|window[- ]type|\d ?hp\b"),
)


def _named(text):
    """The first kind of _TYPE_WORDS that a text names, or None."""
    return min(((found.start(), label) for label, pattern in _TYPE_WORDS if (found := re.search(pattern, text))), default=(0, None))[1]


def item_type(description, others=""):
    """What kind of item a description names ("CPU (ACER)" -> PC, "FLOOR MOUNTED (4.0HP)" -> Air Conditioner, "EPSON L3210" ->
    Printer), or Other; "" without a description. Its name part decides; the rest only when that says nothing. others: what the
    item's file says in its other columns that name it (asset_imports.names_in): Brand, Model, Item, Type, Category."""
    text, others = (description or "").lower(), (others or "").lower()
    if not text.strip():
        return ""
    head = _head(text)
    slot = next((slot for slot, pattern in _SLOT_WORDS if re.search(pattern, head)), None)
    if slot:
        return "PC" if slot == "system_unit" else SLOT_LABEL[slot]
    kind = _named(head)
    # A printer also scans, and has Wi-Fi.
    if kind and kind not in ("Scanner", "Access Point"):
        return kind
    if printers.is_model(text) or (others and not printers.is_supply(text) and printers.is_model(f"{others} {text}")):
        return "Printer"
    kind = kind or _named(text) or (None if printers.is_supply(text) else _named(others))
    if kind in (None, "Access Point") and printers.is_brand(text):
        return "Printer"
    return kind or "Other"


def fits(asset, slot):
    """Whether an asset is the kind of equipment that goes in a slot: one of the usual kinds in its own column only
    (a keyboard and mouse set: Keyboard); another column (Headset, Webcam, ...) takes anything but those."""
    if slot in SLOT_LABEL:
        return slot_for(asset) == slot
    return slot_for(asset) is None


def _words(label):
    return [w for w in re.findall(r"[a-z]{3,}", label.lower())]


def slot_in(asset, columns):
    """The column of a laboratory an asset of its room goes in (read from its description), or None (room
    equipment: air conditioner, printer, table, ...)."""
    keys = dict(columns)
    known = slot_for(asset)
    if known:
        return known if known in keys else None
    head = _head(asset.description)
    return next((key for key, label in columns if key not in SLOT_LABEL and _words(label)
                 and any(re.search(rf"\b{w}", head) for w in _words(label))), None)


def _kept(asset, station, slot):
    """An asset already in this slot of this station stays allowed, whatever its description says."""
    return station is not None and asset.station_id == station.station_id and asset.station_slot == slot


def is_set(asset):
    """A keyboard and mouse set: one asset in the Keyboard slot that also covers the Mouse."""
    head = _head(asset.description)
    return "keyboard" in head and "mouse" in head


def station_values(form, columns=SLOTS):
    values = {"name": assets.clean_text(form.get("name", ""))}
    for key, _ in columns:
        values[key] = assets.clean_text(form.get(key, ""), VALUE_LONGEST + 1)
    return values


def station_problems(values, station):
    """What is wrong with the station form, and the asset of each slot: (problems, {slot: asset or None})."""
    problems, chosen = [], {}
    if not values["name"]:
        problems.append("Enter the PC Number.")
    elif len(values["name"]) > STATION_LONGEST:
        problems.append(f"The PC Number can have at most {STATION_LONGEST} characters.")
    elif any(s.name.lower() == values["name"].lower() and s.station_id != station.station_id for s in station.lab.stations):
        problems.append(f"{station.lab.name} already has PC Number “{values['name']}”.")
    text = text_columns(station.lab)
    for key, label in columns_of(station.lab):
        if key in text and len(values.get(key, "")) > VALUE_LONGEST:
            problems.append(f"{label} can have at most {VALUE_LONGEST} characters.")
    seen = {}
    for key, label in item_columns(station.lab):
        number = values.get(key, "")
        if not number:
            chosen[key] = None
            continue
        asset = find_asset(number)
        if asset is None:
            problems.append(f"{label}: there is no equipment with Property Number “{number}” in the inventory.")
        elif asset.asset_id in seen:
            problems.append(f"{label}: property {asset.property_number} is already the {seen[asset.asset_id]} of this PC.")
        elif not fits(asset, key) and not _kept(asset, station, key):
            problems.append(f"{label}: property {asset.property_number} is not a {label}. "
                            f"Only computer equipment of that kind can be put here.")
        else:
            seen[asset.asset_id] = label
        chosen[key] = asset
    return problems, chosen


def take_asset(asset, user, note="", log=True):
    """Take an asset off its station (logged on that station; `log=False`: an import, which has its own one entry)."""
    from services.shared import audit
    station, slot = asset.station, asset.station_slot
    if log:
        audit.log_event(ASSET_TAKEN, category="USER", remarks=station_remark(
            station, f"{asset_label(asset)} removed from {label_of(station.lab, slot)}{note}"))
    asset.station_id, asset.station_slot = None, None
    asset.station = None
    touch(station, user)


def place_asset(asset, station, slot, user, log=True):
    """Put an asset at a station (it is free by now); logged unless imported. Its own fields (Location, Assigned To, ...) stay as
    imported in IT Equipment Management: the laboratory never changes them."""
    from services.lab_custodian import laboratory_items
    from services.shared import audit
    laboratory_items.take(asset)  # at a PC from now on
    asset.station, asset.station_slot = station, slot
    if log:
        audit.log_event(ASSET_PLACED, category="USER",
                        remarks=station_remark(station, f"{label_of(station.lab, slot)} set to {asset_label(asset)}"))
    asset.updated_at, asset.updated_by = now(), user.id
    touch(station, user)


# ------------------------------------------------------------------ the values of a station (typed in, any text)
def apply_details(station, values, user, keys=None, log=True):
    """Save the values of the laboratory's text columns that `values` has (a blank one clears it); `keys`: these
    columns instead (an import also keeps what an item column's cell says when it is not a Property Number). Returns
    the number of changes; each is logged unless `log` is False (an import has its own one entry)."""
    from services.shared import audit
    details, changes = dict(station.details or {}), 0
    keys = set(text_columns(station.lab) if keys is None else keys)
    for key, label in columns_of(station.lab):
        if key not in keys or key not in values:
            continue
        old, new = detail_of(station, key), values[key][:VALUE_LONGEST]
        if old == new or log and new == neat(old, label):  # as the form showed it: not a change
            continue
        if new:
            details[key] = new
        else:
            details.pop(key, None)
        if log:
            audit.log_event(STATION_VALUE, category="USER",
                            remarks=station_remark(station, f"{label} changed from “{old}” to “{new}”"))
        changes += 1
    if changes:
        station.details = details
        touch(station, user)
    return changes


def status_values(form, station):
    """{component: status} the Edit page of a PC sends, of the components whose status is chosen there; one not sent stays."""
    return {key: assets.clean_text(form[f"status_{key}"]) for key, _ in components_of(station.lab)
            if f"status_{key}" in form and not component(station, key)["fixed"]}


def status_issues(form, statuses):
    """{component: issue} a form sends, of the components it says are Not Working."""
    return {key: assets.clean_text(form.get(f"issue_{key}", ""), ISSUE_LONGEST + 1) for key, status in statuses.items() if status == NOT_WORKING}


def status_problems(statuses, stations, issues):
    """What is wrong with the statuses chosen for these PCs. "" is only for a component whose laboratory's file said something else
    about it (_usual_status). One that is Not Working needs its issue, but for the unit of a PC whose condition already says so (issue_known)."""
    lab, problems = stations[0].lab, []
    for key, status in statuses.items():
        if status not in status_choices(key, stations) and (status or component(stations[0], key)["status"]):
            problems.append(f"Choose one of the listed statuses for {label_of(lab, key)}.")
        elif status == NOT_WORKING and not issues.get(key) and not (len(stations) == 1 and issue_known(key, component(stations[0], key))):
            problems.append(f"State the issue of the {label_of(lab, key)}.")
        elif len(issues.get(key, "")) > ISSUE_LONGEST:
            problems.append(f"The issue of the {label_of(lab, key)} can have at most {ISSUE_LONGEST} characters.")
    return problems


def issue_known(key, part):
    """Whether a component is Not Working only because the condition of its PC says so: no issue was asked for then."""
    return key == UNIT and part["status"] == NOT_WORKING and not part["issue"]


def parts_of(station):
    """The components of a PC for a form, as component() with {key, label, choices}; those built in are left out."""
    return [{**component(station, key), "key": key, "label": label, "choices": status_choices(key, [station])}
            for key, label in components_at(station) if not built_in(station, key)]


def condition_problem(station, statuses, condition):
    """Why a PC cannot be given this condition, when it is a good one while `statuses`, chosen with it, say that an internal part or the unit is
    for repair, not working or missing. "": it can. The unit counts only when its status is changed: else it follows the condition."""
    if item_state(condition) != 1:
        return ""
    deciding = {key for key, _ in pc_components.groups()[INTERNAL_PARTS]} - {"part_graphics"}
    bad = [(key, status) for key, status in statuses.items() if status in (FOR_REPAIR, NOT_WORKING) and (
        key in deciding or key == "part_graphics" or key == UNIT and status != component(station, key)["status"]) or status == MISSING and key in deciding]
    return bad and f"The condition cannot be {condition} while " + " and ".join(f"the {label_of(station.lab, key)} is {status}" for key, status in bad) + "." or ""


def parts_condition(station):
    """The condition the internal parts of a PC ask for: For Condemn when its motherboard is not working, For Repair when another
    part, or the unit as a whole, has an issue, "" when all are fine. What can just be replaced (mouse, monitor, a cable) does not count, nor a PC
    without a graphics card of its own."""
    found = {key: component(station, key)["status"] for key, _ in pc_components.groups()[INTERNAL_PARTS]}
    if found.get("part_motherboard") == NOT_WORKING:
        return "For Condemn"
    unit, kept = slots_of(station).get(UNIT), (station.details or {}).get(STATUS) or {}
    if kept.get(UNIT) in (FOR_REPAIR, NOT_WORKING) and (unit is None or _unit_chosen(kept, unit) or not item_state(unit.condition)):
        return FOR_REPAIR
    return FOR_REPAIR if any(status in (FOR_REPAIR, NOT_WORKING) or status == MISSING and key != "part_graphics" for key, status in found.items()) else ""


def _follow_parts(station, kept, user, unit_status="", given=""):
    """Give the PC the condition its internal parts ask for, unless the one it has is as bad already. What was set here is
    remembered in `kept` (AUTO: [the condition set, the one before]), so that the one before comes back once the parts are fine; a condition
    given by a person since then stays. Logged as on the PC's own Edit page.
    unit_status: the status just chosen for its System Unit, which a condition that says otherwise gives way to. given: the condition a
    person gives the PC together with the statuses (Record Maintenance): that one it gets."""
    from services.lab_custodian import asset_maintenance
    unit, auto = slots_of(station).get("system_unit"), kept.pop(AUTO, None)
    if unit is None:
        return
    db.session.flush()
    db.session.refresh(unit, ["condition"], with_for_update=True)
    now = unit.condition or ""
    chosen = _unit_chosen(kept, unit) or not item_state(now)
    before = auto[1] if auto and auto[0] == now else now
    if unit_status == WORKING and item_state(before) > 1:
        before = GOOD
    elif unit_status == FOR_REPAIR and item_state(before) == 3:
        before = FOR_REPAIR
    asked = parts_condition(station)
    worse = bool(asked) and item_state(asked) > item_state(before)
    if given:
        new = now if given.lower() == now.lower() else given
        worse = worse and new.lower() == asked.lower()
    else:
        new = asked if worse else before
    if worse:
        kept[AUTO] = [new, before]
    if UNIT in kept:
        # Nothing to keep once the condition says the same, or says something else now.
        if not chosen or kept[UNIT] == WORKING and item_state(new) < 2 or given and not unit_status and item_state(new) != item_state(now):
            for name in (UNIT, UNIT + ISSUE, UNIT_AT):
                kept.pop(name, None)
        else:
            kept[UNIT_AT] = new
    if new != now:
        asset_maintenance.set_condition(unit, new, user)


def apply_statuses(station, statuses, user, log=True, issues=None, given=""):
    """Save the statuses of a PC's components (status_values) and their issues (status_issues). Returns the number of changes, each logged unless `log` is False.
    The condition of the PC follows its internal parts when one of them changes, or is the one `given` with the statuses (_follow_parts)."""
    from services.shared import audit
    kept, changes, internal, unit_status = dict((station.details or {}).get(STATUS) or {}), 0, False, ""
    unit = slots_of(station).get(UNIT)
    deciding = {UNIT, *(key for key, _ in pc_components.groups()[INTERNAL_PARTS])}
    for key, new in statuses.items():
        part = component(station, key)
        old, was = part["status"], part["issue"]
        issue = (issues or {}).get(key, was) if new == NOT_WORKING else ""
        if key == UNIT and (old, was) == (new, issue):  # as the condition of the PC says: it goes on following it
            continue
        for name in (key, key + ISSUE):
            kept.pop(name, None)
        if issue:
            kept[key + ISSUE] = issue
        if new and (new != _usual_status(station, key) or key == UNIT and unit is not None):
            kept[key] = new
        if key == UNIT and unit is not None:
            kept[UNIT_AT], unit_status = unit.condition or "", new if new != old else ""
        if (old, was) != (new, issue):
            if log:
                audit.log_event(STATION_VALUE, category="USER", remarks=station_remark(
                    station, f"{label_of(station.lab, key)} changed from “{status_text(old, was) or detail_of(station, key)}” "
                             f"to “{status_text(new, issue) or detail_of(station, key)}”"))
            changes += 1
            internal = internal or (key in deciding and old != new)
    if changes:
        keep = lambda: {**without_status(station.details), **({STATUS: dict(kept)} if kept else {})}
        station.details = keep()
        if internal or given:
            _follow_parts(station, kept, user, unit_status, given)
            station.details = keep()
        touch(station, user)
    return changes


def follow_parts(station, user):
    """The condition of a PC again, after the list of internal parts changed (pc_components)."""
    kept = dict((station.details or {}).get(STATUS) or {})
    _follow_parts(station, kept, user)
    station.details = {**without_status(station.details), **({STATUS: kept} if kept else {})}
    touch(station, user)


def open_components(stations, components):
    """The components whose status can be chosen at one of these PCs at least: [(key, label)]."""
    return [(key, label) for key, label in components if any(not component(station, key)["fixed"] for station in stations)]


def apply_statuses_to(stations, statuses, user, issues=None, given=""):
    """Give the components of several PCs of one laboratory the same statuses ({component: status}); a
    component not in `statuses`, or that follows its item or cannot have that status at a PC, stays. Returns the PCs that changed; one entry in the Activity Logs."""
    from services.shared import audit
    changed = [station for station in stations if apply_statuses(station, {
        key: status for key, status in statuses.items()
        if not component(station, key)["fixed"] and status in status_choices(key, [station])}, user, log=False, issues=issues, given=given)]
    if changed:
        lab, names = changed[0].lab, [station.name for station in changed]
        audit.log_event(COMPONENTS_UPDATED, category="USER", remarks=(
            f"The components of {len(names)} PC{'s' if len(names) != 1 else ''} of {lab.name} were updated: "
            + ", ".join(f"{label_of(lab, key)} to {status_text(status, (issues or {}).get(key))}" for key, status in statuses.items()) + f". PC Number: {', '.join(names)}."))
    return changed


def apply_station(station, values, chosen, user, log=True):
    """Save the station form. Returns the number of changes, each logged unless `log` is False. The caller commits."""
    from services.shared import audit
    changes = 0
    if station.name != values["name"]:
        old = station.name
        station.name = values["name"]
        if log:
            audit.log_event(STATION_RENAMED, category="USER",
                            remarks=station_remark(station, f"Name changed from “{old}” to “{values['name']}”"))
        touch(station, user)
        changes += 1
    changes += apply_details(station, values, user, log=log)

    current = slots_of(station)
    keys = list(dict.fromkeys([key for key, _ in columns_of(station.lab)] + list(current) + list(chosen)))
    # First take off what leaves this station or moves to another slot, so that no slot is ever held twice.
    for key in keys:
        old, new = current.get(key), chosen.get(key)
        if old is not None and (new is None or new.asset_id != old.asset_id):
            take_asset(old, user, log=log)
            changes += 1
    db.session.flush()
    for key in keys:
        old, new = current.get(key), chosen.get(key)
        if new is None or (old is not None and old.asset_id == new.asset_id):
            continue
        if new.station_id is not None:  # at another station: it moves here
            take_asset(new, user, note=f"; moved to {station.lab.name} {station.name}", log=log)
            db.session.flush()
        place_asset(new, station, key, user, log=log)
        changes += 1
    return changes


# ------------------------------------------------------------------ export, and the headings of a laboratory's file
# A laboratory filled from a file before keeps its columns: one that holds items, or a text column (CLEAN, ISSUES, ...) whose
# cells are kept on each station as written. Files are not imported into a laboratory any more.
_ALIASES = {
    "lab": ("laboratory", "laboratory name", "lab", "lab name", "computer laboratory"),
    "room": ("room", "room no", "room number", "room / building", "room/building", "room building"),
    "building": ("building", "building name", "bldg"),
    "station": ("station", "station name", "station no", "pc", "pc no", "pc number", "pc name", "unit", "workstation"),
    "system_unit": ("system unit", "cpu", "system", "system unit property number"),
    "monitor": ("monitor",),
    "keyboard": ("keyboard",),
    "mouse": ("mouse",),
    "ups": ("ups", "avr", "ups / avr", "ups/avr"),
    "condition": ("condition", "station condition"),  # worked out from the items (exported, not imported)
}
_PLACE_KEYS = ("lab", "room", "building", "station", "condition")
_STATION_HEADING = re.compile(  # other ways to head it: COMPUTER NO., PC ID, UNIT NUMBER, SEAT, TERMINAL NAME
    r"(pc|computer|computer unit|work ?station|station|unit|terminal|seat|desktop|client)( (no|num|number|name|id|code))?")
_NOT_EQUIPMENT = {"no", "no.", "#", "item no", "count"}  # a row number, not a column of the laboratory
IMPORT_ACTION = "LAB_IMPORTED"  # of the Activity Logs: files imported into a laboratory before
EXPORT_ROWS_MOST = 5000


def _plain(name):
    return " ".join(re.sub(r"[^a-z0-9/]+", " ", str(name or "").lower()).split())


def file_mapping(headers):
    """{place key: position} of the Laboratory, Room, Building, Station and Condition columns, matched by name,
    and "equipment": [(position, heading)] of every other column."""
    found = {}
    for position, header in enumerate(headers):
        name = _plain(header)
        for key in _PLACE_KEYS:
            if key not in found and name in {_plain(n) for n in _ALIASES[key]}:
                found[key] = position
                break
    if "station" not in found:  # headed in another way, or only numbered (NO.)
        names = {position: _plain(header) for position, header in enumerate(headers) if position not in found.values()}
        found["station"] = next((p for p, name in names.items() if _STATION_HEADING.fullmatch(name)),
                                next((p for p, name in names.items() if name in ("no", "item no")), None))
        if found["station"] is None:
            del found["station"]
    places = set(found.values())
    found["equipment"] = [(position, assets.clean_text(str(header))[:COLUMN_LONGEST])
                          for position, header in enumerate(headers)
                          if position not in places and _plain(header) and _plain(header) not in _NOT_EQUIPMENT]
    return found


def export_labs(filters):
    """The export, one sheet per laboratory: [(laboratory, [(key, heading)], rows)]. Each sheet has the columns of its
    laboratory's stations table (shown_columns), in that order: the Property Number matched from the IT Asset records (by the serial
    number in its file's "Property Number" column; none: Unmatched), its PC column, its own columns (that one as
    Serial Number; a component: its item, else its status), the PC Status with the components that have an issue, then the serviceable life of the matched IT asset. One row per station."""
    return [(lab, *export_lab(lab)) for lab, *_ in labs_query(filters).limit(EXPORT_ROWS_MOST).all()]


def export_lab(lab):
    """One laboratory's sheet: ([(key, heading)], rows), as export_labs describes."""
    columns, serials, macs = shown_columns(lab), serial_columns(lab), for_macs(lab)
    if macs:  # no components: only the columns with something in them
        own = dict(components_of(lab))
        columns = [(key, label) for key, label in columns if key not in own or key == UNIT or any(key in slots_of(s) or detail_of(s, key) for s in lab.stations)]
    headings = [(f"pn:{key}", shown_heading(label, "Property Number")) for key, label in columns if key in serials]
    headings.append(("station", station_label(lab)))
    headings += [(f"c:{key}", shown_heading(label, "Serial Number") if key in serials else label) for key, label in columns]
    parts = components_in(lab)
    headings += [("pc_condition", "Condition")] if (parts or macs) and "condition" not in {_plain(label) for _, label in columns} else []
    headings += [("pc_status", "PC Status"), ("pc_issues", "Components With Issues")] if parts else []
    headings += [(f"life:{key}", shown_heading(label, "Serviceable Life")) for key, label in columns if key in serials]
    matched = match_serials(detail_of(s, key) for s in lab.stations for key in serials) if serials else {}
    found = assets_by_number(matched.values())
    rows = []
    for station in lab.stations:
        here, row = slots_of(station), {"station": station.name}
        for key, _label in columns:
            value = here[key].property_number if key in here else (component(station, key)["status"] if key in dict(parts) else "") or detail_of(station, key)
            row[f"c:{key}"] = value or ""
            if key in serials and value:
                number = matched.get(plain_serial(value))
                row[f"pn:{key}"] = number or UNMATCHED
                if number in found:
                    row[f"life:{key}"] = life_text(assets.serviceable_life(found[number]))
        if parts or macs:
            row["pc_condition"] = unit.condition or "" if (unit := here.get("system_unit")) else ""
        if parts:
            row["pc_status"] = pc_status(station, parts) or ""
            row["pc_issues"] = "; ".join(f"{label}: {status}" for label, status in part_issues(station, parts))
        rows.append(row)
    return headings, rows


def lab_file(lab_id):
    """The copy kept of the file a laboratory's records were last imported from (uploads/laboratory_files/<id>.xlsx,
    .xls or .csv), or None."""
    from flask import current_app
    from pathlib import Path
    folder = Path(current_app.root_path) / "uploads" / "laboratory_files"
    return next((path for path in (folder / f"{lab_id}{ext}" for ext in (".xlsx", ".xls", ".csv")) if path.is_file()), None)
