"""Laboratories of the Laboratory Custodian: the computer laboratories, their stations and the IT assets at each one.

A laboratory has stations (PC-01, PC-02, ...) and its own equipment columns (columns_of): the usual System Unit,
Monitor, Keyboard, Mouse and UPS, or those of the file it was imported from (Headset, Webcam, ...). Each station has up
to one asset of the IT Asset inventory in each column (its slot). The laboratory never changes an asset's own
fields (Location, Assigned To, ...): they stay as imported. Every change is written to the Activity Logs.
A station's condition follows the conditions of its items (station_condition): the worst one counts.
"""
import re
from datetime import datetime

from flask import g, has_app_context
from sqlalchemy import and_, false, func, or_
from sqlalchemy.orm import selectinload

from database.connection import db
from database.models import ItAsset, Laboratory, LabStation
from services.lab_custodian import it_assets as assets
from services.lab_custodian import printers
from services.shared.filtering import count, equals, found, listed
from services.shared.neat_text import neat
from services.shared.search import matches

SLOTS = (
    ("system_unit", "System Unit"),
    ("monitor", "Monitor"),
    ("keyboard", "Keyboard"),
    ("mouse", "Mouse"),
    ("ups", "UPS"),
)
SLOT_LABEL = dict(SLOTS)      # the usual columns: the kinds of computer equipment read from a description
COLUMN_LONGEST, MOST_COLUMNS = 40, 20
NAME_LONGEST, ROOM_LONGEST, STATION_LONGEST = 150, 255, 50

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
VALUE_LONGEST = 300  # a value of a text column


def now():
    return datetime.now(assets.MANILA)


def version(row):
    return row.updated_at.isoformat() if row.updated_at else ""


def touch(row, user):
    row.updated_at, row.updated_by = now(), user.id


# ------------------------------------------------------------------ the list of laboratories
def list_filters(args):
    state = args.get("state", "")
    return {
        "q": args.get("q", "").strip()[:100],
        "building": args.get("building", "").strip()[:255],
        "state": state if state in STATES else "",
    }


# ------------------------------------------------------------------ the condition of a station
# A station's condition is worked out from the conditions its items have in IT Equipment Management (never typed in):
# any item Unserviceable -> Unserviceable; else any For Repair -> For Repair; else Serviceable. No items: none.
STATE_LABEL = {1: "Serviceable", 2: "For Repair", 3: "Unserviceable"}


def item_state(condition):
    """3 unserviceable, 2 for repair, 1 serviceable (Serviceable, GC, Good, New, ...), 0 not known (blank)."""
    return assets.condition_state(condition)


def station_condition(station):
    """The condition of a station, from its items: "Serviceable", "For Repair", "Unserviceable", or None."""
    return STATE_LABEL.get(max([item_state(a.condition) for a in station.assets] or [0]))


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
    labs = Laboratory.query.options(selectinload(Laboratory.stations).selectinload(LabStation.assets)).all()
    serials = {lab.lab_id: serial_columns(lab) for lab in labs}
    matched = match_serials(v for lab in labs for s in lab.stations for key in serials[lab.lab_id] if (v := detail_of(s, key)))
    items = assets_by_number(matched.values())
    states = {name: set() for name in STATES}
    for lab in labs:
        columns = [(key, label) for key, label in shown_columns(lab) if key not in serials[lab.lab_id]]
        pcs = set()
        for station in lab.stations:
            mine = station.assets + [items[n] for key in serials[lab.lab_id]
                                     if (n := matched.get(plain_serial(detail_of(station, key)))) in items]
            pcs.add(max([value_state(label, detail_of(station, key)) for key, label in columns]
                        + [item_state(asset.condition) for asset in mine] or [0]))
        for name, here in (("broken", 3 in pcs), ("issue", bool(pcs & {2, 3})), ("clear", pcs == {1}),
                           ("unknown", 0 in pcs), ("empty", not pcs)):
            if here:
                states[name].add(lab.lab_id)
    if has_app_context():
        g._lab_states = states
    return states


def _all_labs():
    """(every laboratory with how many PCs it has, that number)."""
    counts = db.session.query(LabStation.lab_id.label("lab_id"), func.count().label("stations")).group_by(LabStation.lab_id).subquery()
    stations = func.coalesce(counts.c.stations, 0)
    return db.session.query(Laboratory, stations).select_from(Laboratory).outerjoin(
        counts, counts.c.lab_id == Laboratory.lab_id), stations


def _conditions(filters):
    """The filters in use: {name: query condition}."""
    used = {}
    if filters["q"]:
        used["q"] = matches(filters["q"], Laboratory.name, Laboratory.room, Laboratory.building)
    if filters["building"]:
        used["building"] = equals(Laboratory.building, filters["building"])
    if filters["state"]:
        used["state"] = Laboratory.lab_id.in_(lab_states()[filters["state"]])
    return used


def filter_options(filters):
    """The choices of the list's dropdowns, with the laboratories each one has. A PC condition that no laboratory has is
    not offered."""
    states = {name: Laboratory.lab_id.in_(ids) for name, ids in lab_states().items() if ids or name == filters["state"]}
    n = count(_all_labs()[0], _conditions(filters), {"building": Laboratory.building, "state": states})
    return {"building": found("All Buildings", n["building"], filters["building"], "No Building", text=neat),
            "state": listed("All PC Conditions", {name: STATES[name] for name in STATES if name in states}, n["state"])}


def _natural(column):
    """The order people expect: Lab 2 before Lab 10 (each number is compared by its value)."""
    text = func.regexp_replace(func.lower(func.btrim(column)), r"(\d+)", r"0000000\1", "g")
    return func.regexp_replace(text, r"\d*(\d{8})", r"\1", "g")


def labs_query(filters):
    """(Laboratory, how many PCs it has) rows of the list."""
    query, _ = _all_labs()
    return query.filter(*_conditions(filters).values()).order_by(_natural(Laboratory.name), Laboratory.lab_id)


# ------------------------------------------------------------------ laboratories
def lab_values(form):
    return {"name": assets.clean_text(form.get("name", "")), "room": assets.clean_text(form.get("room", "")),
            "building": assets.clean_text(form.get("building", "")),
            "columns": str(form.get("columns", ""))[:2000]}


def lab_problems(values, lab=None):
    problems = []
    if not values["name"]:
        problems.append("Enter the laboratory's name.")
    elif len(values["name"]) > NAME_LONGEST:
        problems.append(f"The name can have at most {NAME_LONGEST} characters.")
    elif name_taken(values["name"], lab):
        problems.append(f"There is already a laboratory named “{values['name']}”.")
    if len(values["room"]) > ROOM_LONGEST:
        problems.append(f"Room can have at most {ROOM_LONGEST} characters.")
    if len(values.get("building", "")) > ROOM_LONGEST:
        problems.append(f"Building can have at most {ROOM_LONGEST} characters.")
    return problems


def name_taken(name, lab=None):
    query = Laboratory.query.filter(func.lower(Laboratory.name) == name.lower())
    if lab is not None:
        query = query.filter(Laboratory.lab_id != lab.lab_id)
    return db.session.query(query.exists()).scalar()


def place_text(lab):
    """Where a laboratory is: "Room 301 · Main Building", either one, or ""."""
    return " · ".join(part for part in (getattr(lab, "room", None), getattr(lab, "building", None)) if part)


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
    return dict(columns_of(lab)).get(key) or SLOT_LABEL.get(key) or key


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
    fields = []
    for key, label in shown_columns(lab):
        value = here[key].property_number if key in here else detail_of(station, key)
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


def asset_numbers_in_labs():
    """Property Numbers of the IT assets in a laboratory: put at a station, or named by a station's serial number (the
    two links of Laboratories). The serviceable life of the PCs is counted for those among them only (dashboards, Serviceable Life,
    serviceable life reminders). Kept for the rest of the request."""
    cached = getattr(g, "_lab_asset_numbers", None) if has_app_context() else None
    if cached is not None:
        return cached
    numbers = {n for (n,) in db.session.query(ItAsset.property_number).filter(ItAsset.station_id.isnot(None))}
    serials = []
    # The stations and their assets in one go each: asked at every Laboratory Custodian sign-in, before the pop-ups.
    everything = selectinload(Laboratory.stations).selectinload(LabStation.assets)
    for lab in Laboratory.query.options(everything).all():
        keys = serial_columns(lab)
        if keys:
            serials += [detail_of(station, key) for station in lab.stations for key in keys]
    numbers |= set(match_serials(s for s in serials if s).values())
    if has_app_context():
        g._lab_asset_numbers = numbers
    return numbers


def forget_numbers():
    """After a change in this request: asset_numbers_in_labs is worked out again."""
    if has_app_context():
        g.pop("_lab_asset_numbers", None)
        g.pop("_serviceable_life_members", None)


def forget_records():
    """After IT assets were added in this request: what names them, and which are in a laboratory, is read again."""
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


def columns_text(columns):
    return ", ".join(label for _, label in columns)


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


def free_assets(station=None):
    """The choices of each slot of a station: {slot: [asset, ...]}, only computer equipment of that kind (read from the
    description) that is at no station, plus what is in that slot now, by Property Number."""
    query = ItAsset.query.filter(or_(ItAsset.station_id.is_(None),
                                     ItAsset.station_id == (station.station_id if station else -1)))
    found = query.order_by(func.lower(ItAsset.property_number)).limit(5000).all()
    choices = {key: [] for key, _ in (item_columns(station.lab) if station else SLOTS)}
    for asset in found:
        for key in choices:
            if (_kept(asset, station, key) or (asset.station_id is None and fits(asset, key))) \
                    and len(choices[key]) < 1000:
                choices[key].append(asset)
    return choices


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
    from services.shared import audit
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


# ------------------------------------------------------------------ export and import (one row per station)
# The file has one row per station: Laboratory, Room / Building, Station, then the equipment columns (any headings,
# in any order: the usual System Unit, Monitor, ... and any other, which becomes a column of its laboratory), Condition.
# An exported file can be imported again. Importing adds laboratories and stations that are not there yet and updates
# those that are (matched by name, whatever the capitals); a blank cell keeps the saved value; nothing is deleted.
# Imported from a laboratory's own page, the file needs no Laboratory column: its rows are that laboratory's stations.
# The laboratory's columns follow the file: a column with a Property Number of the IT Asset inventory holds those items;
# any other column (CLEAN, PERIPHERALS, ISSUES, ...) is a text column and its cells are kept on each station as written.
# A laboratory still on the usual five columns with no items at its stations takes the file's columns instead.
FILE_LABEL = {"lab": "Laboratory", "room": "Room", "building": "Building", "station": "PC", "condition": "Condition",
              **SLOT_LABEL}
PLACES = ("room", "building")  # where a laboratory is, each in its own column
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
IMPORT_ACTION = "LAB_IMPORTED"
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
    Serial Number), then the serviceable life of the matched IT asset. One row per station."""
    return [(lab, *export_lab(lab)) for lab, *_ in labs_query(filters).limit(EXPORT_ROWS_MOST).all()]


def export_lab(lab):
    """One laboratory's sheet: ([(key, heading)], rows), as export_labs describes."""
    columns, serials = shown_columns(lab), serial_columns(lab)
    headings = [(f"pn:{key}", shown_heading(label, "Property Number")) for key, label in columns if key in serials]
    headings.append(("station", station_label(lab)))
    headings += [(f"c:{key}", shown_heading(label, "Serial Number") if key in serials else label) for key, label in columns]
    headings += [(f"life:{key}", shown_heading(label, "Serviceable Life")) for key, label in columns if key in serials]
    matched = match_serials(detail_of(s, key) for s in lab.stations for key in serials) if serials else {}
    found = assets_by_number(matched.values())
    rows = []
    for station in lab.stations:
        here, row = slots_of(station), {"station": station.name}
        for key, _label in columns:
            value = here[key].property_number if key in here else detail_of(station, key)
            row[f"c:{key}"] = value or ""
            if key in serials and value:
                number = matched.get(plain_serial(value))
                row[f"pn:{key}"] = number or UNMATCHED
                if number in found:
                    row[f"life:{key}"] = life_text(assets.serviceable_life(found[number]))
        rows.append(row)
    return headings, rows


def station_rows(table):
    """How many stations a file has (its rows with a station name, each name once), or None without a Station column."""
    position = file_mapping(table["headers"]).get("station")
    if position is None:
        return None
    names = {assets.clean_text(assets.shown_cell(row[position + 1])).lower()
             for row in table["rows"] if position + 1 < len(row)}
    names.discard("")
    return len(names)


def _start_columns(lab):
    """The columns a saved laboratory's import starts from: its own, or none when it still has the usual five and no
    items at its stations but the PCs an inventory import put there (the file's columns then take their place)."""
    from services.lab_custodian.pc_distribution import MARK
    if not _saved(lab) and not any(str(asset.asset_id) != detail_of(station, MARK)
                                   for station in lab.stations for asset in station.assets):
        return [], set()
    return list(columns_of(lab)), text_columns(lab)


def lab_file(lab_id):
    """The copy kept of the file a laboratory's records were last imported from (uploads/laboratory_files/<id>.xlsx,
    .xls or .csv), or None."""
    from flask import current_app
    from pathlib import Path
    folder = Path(current_app.root_path) / "uploads" / "laboratory_files"
    return next((path for path in (folder / f"{lab_id}{ext}" for ext in (".xlsx", ".xls", ".csv")) if path.is_file()), None)


def keep_lab_file(lab_id, name, body):
    """Keep a copy of the file just imported into a laboratory, in place of the one before. Never raises: the import
    is saved by then, and the laboratory's page then shows its records instead."""
    from flask import current_app
    from pathlib import Path
    try:
        folder = Path(current_app.root_path) / "uploads" / "laboratory_files"
        folder.mkdir(parents=True, exist_ok=True)
        ext = ".csv" if name.lower().endswith(".csv") else ".xlsx" if body.startswith(b"PK") else ".xls"
        for old in (".xlsx", ".xls", ".csv"):
            (folder / f"{lab_id}{old}").unlink(missing_ok=True)
        (folder / f"{lab_id}{ext}").write_bytes(body)
    except OSError:
        current_app.logger.exception("The imported file of laboratory %s could not be kept.", lab_id)


def imported_file(lab):
    """The name of the last file imported into a laboratory (from its import's log entry), or None."""
    from database.models import AdminActivityLog
    entry = (AdminActivityLog.query.filter(AdminActivityLog.action == IMPORT_ACTION,
                                           or_(AdminActivityLog.remarks.like(f"%” into {lab.name}: %"),
                                               AdminActivityLog.remarks.like(f"%” as the new laboratory {lab.name}: %")))
             .order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc()).first())
    found = entry and re.match(r"Imported “(.+?)” (?:into|as the new laboratory) ", entry.remarks or "")
    return found[1] if found else None


def plan_import(table, mapping, lab=None, new=None):
    """What a file will add and change, without saving anything: an it_assets.Plan whose entries also carry the values
    to save ({lab, room, building, station, slots: {column key: asset id}, details: {column key: text},
    columns: [new columns]}). `lab`: imported from that laboratory's page (no Laboratory column needed; rows of another
    laboratory are skipped). `new`: {name, room, building} of a laboratory added with its stations file (Add
    Laboratory): the same, and it is created on Confirm."""
    plan = assets.Plan(total=len(table["rows"]))
    fixed = lab.name if lab is not None else (new or {}).get("name")
    if "station" not in mapping and fixed:
        plan.errors.append("The file needs a PC Number column (PC #, PC No., ...), with the details of each PC "
                           "in the other columns.")
        return plan
    if "lab" not in mapping and not fixed:
        records = assets.auto_map(table["headers"])
        if "property_number" in records and ("description" in records or "location" in records):
            plan.errors.append(
                "This is a property records file. Import it in IT Equipment Management instead.")
        else:
            plan.errors.append("The file needs a Laboratory column (one row per PC: Laboratory, PC, then the "
                               "equipment columns). Export the laboratories to get a file in this layout, or import a "
                               "laboratory's PCs from its own page.")
        return plan
    if new is not None:
        labs = {}
        if name_taken(new["name"]):
            plan.errors.append(f"There is already a laboratory named “{new['name']}”. Import its PCs from its own page.")
            return plan
    elif lab is not None:
        labs = {lab.name.lower(): lab}
    else:
        labs = {x.name.lower(): x for x in Laboratory.query.all()}
    stock = {a.property_number.lower(): a for a in ItAsset.query.all()}
    planned_rooms, seen_stations, used_assets = {}, {}, {}
    planned_columns, planned_text = {}, {}  # lab name (lower) -> [(key, label)] and {text column keys}, as they will be
    heading = (assets.clean_text(str(table["headers"][mapping["station"]] or ""))[:COLUMN_LONGEST]
               if "station" in mapping else "") or STATION_LABEL
    if heading.lower() == "station":  # as the exports headed it before
        heading = STATION_LABEL

    def cell(row, position):
        if position is None or position + 1 >= len(row):
            return ""
        return assets.clean_text(assets.shown_cell(row[position + 1]))

    # The limit is on the file's own columns (its empty ones are left out): those a laboratory keeps from its earlier
    # files are not shown any more, so they never stop another file.
    filled = sum(1 for position, _ in mapping["equipment"] if any(cell(row, position) for row in table["rows"]))
    if filled > MOST_COLUMNS:
        plan.errors.append(f"The file has {filled} columns with details besides the PC Number. A laboratory can show at "
                           f"most {MOST_COLUMNS}. Remove the columns that are not needed, then import it again.")
        return plan

    # A column of the file holds items when one of its cells is a Property Number of the inventory (at least half of them,
    # when its heading is not a usual kind of equipment); else text. The column that says which asset each PC is
    # (Property Number, Serial Number, ASSET TAG with CPUs, ...) is text too: it names them (serial_columns).
    item_positions = set()
    for position, title in mapping["equipment"]:
        cells = [value for value in (cell(row, position) for row in table["rows"]) if value]
        held = [stock[value.lower()] for value in cells if value.lower() in stock]
        if held and not serial_heading(title) and (known_key(title) or (
                2 * len(held) >= len(cells) and all(slot_for(asset) is None for asset in held))):
            item_positions.add(position)

    for row in table["rows"]:
        number = row[0]
        named = cell(row, mapping.get("lab"))
        station_name = cell(row, mapping.get("station"))
        if fixed:
            if named and named.lower() != fixed.lower():
                plan.skipped.append({"row": number, "number": f"{named} {station_name}".strip(),
                                     "reason": f"Another laboratory ({named})."})
                continue
            # the room and building: those typed in Add Laboratory; a saved laboratory's are changed in Edit Laboratory
            lab_name, where = fixed, {key: (new or {}).get(key, "") for key in PLACES}
        else:
            lab_name, where = named, {key: cell(row, mapping.get(key)) for key in PLACES}
        if not lab_name:
            plan.skipped.append({"row": number, "number": station_name, "reason": "No laboratory name."})
            continue
        if fixed and not station_name:
            if any(cell(row, position) for position, _ in mapping["equipment"]):
                plan.errors.append(f"Row {number}: a row with details needs a PC Number.")
            else:
                plan.skipped.append({"row": number, "number": "", "reason": "No PC Number."})
            continue
        problems = []
        if len(lab_name) > NAME_LONGEST:
            problems.append(f"Row {number}: the laboratory name has more than {NAME_LONGEST} characters.")
        for key in PLACES:
            if len(where[key]) > ROOM_LONGEST:
                problems.append(f"Row {number}: {FILE_LABEL[key]} has more than {ROOM_LONGEST} characters.")
        if len(station_name) > STATION_LONGEST:
            problems.append(f"Row {number}: the PC Number has more than {STATION_LONGEST} characters.")
        saved_lab = labs.get(lab_name.lower())
        lines, notes, kind = [], [], None
        if saved_lab is None and lab_name.lower() not in planned_rooms:
            kind = "add"
            notes.append("New laboratory")
        known = lab_name.lower() in planned_rooms
        planned = planned_rooms.setdefault(lab_name.lower(), {
            key: (getattr(saved_lab, key) or "") if saved_lab else "" for key in PLACES})
        for key in PLACES:
            if where[key] and where[key] != planned[key]:
                if saved_lab is not None or known:
                    lines.append({"key": key, "label": FILE_LABEL[key], "old": planned[key], "new": where[key],
                                  "position": mapping.get(key)})
                planned[key] = where[key]
        if lab_name.lower() not in planned_columns:
            start, text = _start_columns(saved_lab) if saved_lab is not None else ([], set())
            planned_columns[lab_name.lower()], planned_text[lab_name.lower()] = start, set(text)
            if saved_lab is not None and station_label(saved_lab) != heading:  # the file's own station heading
                lines.append({"key": "station_label", "label": "PC column", "old": station_label(saved_lab),
                              "new": heading, "position": mapping.get("station")})
        columns, text_keys = planned_columns[lab_name.lower()], planned_text[lab_name.lower()]
        entry = {"row": number, "number": f"{lab_name} {station_name}".strip(), "lab": lab_name, **where,
                 "station": station_name, "condition": "", "slots": {}, "details": {}, "columns": [],
                 "station_label": heading}

        if station_name:
            key = (lab_name.lower(), station_name.lower())
            if key in seen_stations:
                problems.append(f"Row {number}: PC Number {station_name} is also on row {seen_stations[key]}.")
            seen_stations[key] = number
            station = next((s for s in (saved_lab.stations if saved_lab else []) if s.name.lower() == station_name.lower()), None)
            here = slots_of(station) if station else {}
            if station is None and kind is None:
                kind = "add"
                notes.append("New PC")
            for position, heading in mapping["equipment"]:
                wanted = cell(row, position)
                if not wanted:
                    continue
                slot = match_column(columns, heading)
                if slot is None:  # a new column of this laboratory
                    holds_items = position in item_positions
                    slot = new_key(heading, {k for k, _ in columns}, usual=holds_items)
                    columns.append((slot, heading))
                    if not holds_items:
                        text_keys.add(slot)
                    entry["columns"].append({"key": slot, "label": heading, **({} if holds_items else {"kind": "text"})})
                label = dict(columns)[slot]
                if slot in entry["slots"] or slot in entry["details"]:
                    problems.append(f"Row {number}: two columns are the {label} of PC Number {station_name}.")
                    continue
                asset = None if slot in text_keys else stock.get(wanted.lower())
                if asset is None:  # kept as the file writes it
                    value = wanted[:VALUE_LONGEST]
                    entry["details"][slot] = value
                    old = detail_of(station, slot) if station else ""
                    if old != value and station is not None:
                        lines.append({"key": slot, "label": label, "old": old, "new": value, "position": position})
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
                                  "new": asset.property_number, "position": position})
                    if asset.station_id is not None and (station is None or asset.station_id != station.station_id):
                        notes.append(f"{asset.property_number} moves from {asset.station.lab.name} {asset.station.name}")
            if entry["columns"]:
                notes.append("New column" + ("s " if len(entry["columns"]) != 1 else " ")
                             + ", ".join(c["label"] for c in entry["columns"]))
        elif any(cell(row, position) for position, _ in mapping["equipment"]):
            problems.append(f"Row {number}: a row with details needs a PC Number.")

        if problems:
            plan.errors.extend(problems)
            continue
        kind = kind or ("update" if lines or entry["columns"] else None)
        if kind is None:
            plan.unchanged += 1
            continue
        entry.update(kind=kind, lines=lines, notes=notes)
        plan.entries.append(entry)
    if new is not None and not plan.errors and not plan.entries:
        plan.errors.append("No PCs were read from the file. It needs a PC Number column (PC #, PC No., ...) with "
                           "one row per PC.")
    return plan


def apply_import(plan, user):
    """Save a planned import. Its changes are not logged one by one: an import is one Activity Log entry, written by
    the caller, and this returns what to add to it ("" or "; columns added: ...; 2 items moved ..."). The caller commits."""
    from services.lab_custodian import pc_distribution
    labs = {lab.name.lower(): lab for lab in Laboratory.query.all()}
    given, texts = pc_distribution.given_places(), {}  # PCs placed by an inventory import; {station: the text columns this file sets}
    created_labs, notes = [], []
    was_at = {}  # {asset id: the station it was at before, or None} of the items this import may move
    built, before = {}, {}  # {lab id: (its columns so far, its text column keys)}; {lab id: its columns before}
    for entry in plan.entries:
        lab = labs.get(entry["lab"].lower())
        if lab is None:
            lab = Laboratory(name=entry["lab"], room=entry.get("room") or None, building=entry.get("building") or None,
                             updated_by=user.id, station_columns=[])
            db.session.add(lab)
            db.session.flush()
            labs[lab.name.lower()] = lab
            created_labs.append(lab)
        else:
            for key in PLACES:
                if entry.get(key) and (getattr(lab, key) or "") != entry[key]:
                    notes.append(f"{FILE_LABEL[key]} changed from “{getattr(lab, key) or ''}” to “{entry[key]}”")
                    setattr(lab, key, entry[key])
                    touch(lab, user)
        if lab.lab_id not in built:
            # A new laboratory starts with the file's columns only; a saved one keeps its own and adds these (unless
            # it still has the usual five and nothing at them: see _start_columns).
            before[lab.lab_id] = list(columns_of(lab))
            start, text = ([], set()) if lab in created_labs else _start_columns(lab)
            built[lab.lab_id] = (start, set(text))
            if entry.get("station_label") and station_label(lab) != entry["station_label"]:
                lab.station_columns = saved_columns(start if start or lab in created_labs else columns_of(lab), text,
                                                    entry["station_label"])
        if entry.get("columns"):
            columns, text = built[lab.lab_id]
            columns = columns + [(c["key"], c["label"]) for c in entry["columns"]]
            text = text | {c["key"] for c in entry["columns"] if c.get("kind") == "text"}
            built[lab.lab_id] = (columns, text)
            lab.station_columns = saved_columns(columns, text, entry.get("station_label") or station_label(lab))
            db.session.flush()
        if not entry["station"]:
            continue
        station = next((s for s in lab.stations if s.name.lower() == entry["station"].lower()), None)
        if station is None:
            position = max([s.position for s in lab.stations] or [0]) + 1
            station = LabStation(lab=lab, name=entry["station"], position=position, updated_by=user.id, details={})
            db.session.add(station)
            db.session.flush()
        chosen = dict(slots_of(station))
        for slot, asset_id in entry["slots"].items():
            asset = db.session.get(ItAsset, asset_id)
            for item in (chosen.get(slot), asset):
                if item is not None:
                    was_at.setdefault(item.asset_id, item.station_id)
            chosen[slot] = asset
        apply_station(station, {"name": station.name}, chosen, user, log=False)
        if entry.get("details"):
            texts[station] = {key for key, value in entry["details"].items() if station in given or detail_of(station, key) != value}
            apply_details(station, entry["details"], user, keys=entry["details"], log=False)
        db.session.flush()
    for lab_id, old in before.items():
        lab = db.session.get(Laboratory, lab_id)
        if lab in created_labs or columns_of(lab) == old:
            continue
        added = [column for column in columns_of(lab) if column not in old]
        if added:
            notes.append(f"columns added: {columns_text(added)}")
        touch(lab, user)
    now_at = {asset_id: db.session.get(ItAsset, asset_id).station_id for asset_id in was_at}
    moved = sum(1 for i, old in was_at.items() if old is not None and now_at[i] not in (None, old))
    taken = sum(1 for i, old in was_at.items() if old is not None and now_at[i] is None)
    for count, what in ((moved, "moved from another PC"), (taken, "taken off")):
        if count:
            notes.append(f"{count:,} item{'s' if count != 1 else ''} {what}")
    if given:
        db.session.flush()
        serials = {lab: set(serial_columns(lab)) for lab in {station.lab for station in texts}}
        count = pc_distribution.settle(given, [s for s, keys in texts.items() if keys & serials[s.lab]], user)
        if count:
            notes.append(f"{count:,} PC{'s' if count != 1 else ''} placed by an inventory import followed this file")
    return "".join(f"; {note}" for note in notes)


def import_summary(plan):
    added, updated = plan.count("add"), plan.count("update")
    parts = [f"{added:,} new" if added else "", f"{updated:,} updated" if updated else ""]
    return ", ".join(p for p in parts if p) or "no changes"
