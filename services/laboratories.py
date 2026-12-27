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
from sqlalchemy import case, false, func, or_
from sqlalchemy.orm import selectinload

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
SLOT_LABEL = dict(SLOTS)      # the usual columns: the kinds of computer equipment read from a description
COLUMN_LONGEST, MOST_COLUMNS = 40, 20
NAME_LONGEST, ROOM_LONGEST, STATION_LONGEST = 150, 255, 50

SORTS = {"name": "Laboratory", "room": "Room", "building": "Building", "stations": "Most PCs",
         "updated": "Recently Updated"}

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
        query = query.filter(or_(Laboratory.name.ilike(like, escape="\\"), Laboratory.room.ilike(like, escape="\\"),
                                 Laboratory.building.ilike(like, escape="\\")))
    order = {
        "name": (func.lower(Laboratory.name),),
        "room": (func.lower(func.coalesce(Laboratory.room, "")), func.lower(Laboratory.name)),
        "building": (func.lower(func.coalesce(Laboratory.building, "")), func.lower(Laboratory.name)),
        "stations": (zero(counts.c.stations).desc(), func.lower(Laboratory.name)),
        "updated": (Laboratory.updated_at.desc(), func.lower(Laboratory.name)),
    }[filters["sort"]]
    return query.order_by(*order, Laboratory.lab_id)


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
STATION_LABEL = "Station"


def _saved(lab):
    """The saved equipment columns of a laboratory (not its station heading)."""
    return [c for c in (getattr(lab, "station_columns", None) or [])
            if isinstance(c, dict) and c.get("key") and c.get("label") and c.get("kind") != "station"]


def station_label(lab):
    """The heading of a laboratory's station column: its file's own ("PC #"), or Station."""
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


def station_record(asset):
    """The laboratory record of an IT asset, matched by the serial number in its description (the other way round
    from match_serials): {lab, station, rows: [(heading, value)]} with its laboratory's columns in order (the serial
    number column as Serial Number), or None when no station, or more than one, has that serial number."""
    serial = serial_in(getattr(asset, "description", None))
    if not serial:
        return None
    found = []
    for lab in Laboratory.query.all():
        keys = serial_columns(lab)
        if not keys:
            continue
        for station in lab.stations:
            if any(plain_serial(detail_of(station, key)) == serial for key in keys):
                found.append((lab, station, keys))
    if len(found) != 1:
        return None
    lab, station, keys = found[0]
    here = slots_of(station)
    rows = []
    for key, label in columns_of(lab):
        value = here[key].property_number if key in here else detail_of(station, key)
        rows.append((tidy_heading("Serial Number" if key in keys else label), value))
    # What a station is called before its name: "PC #" -> "PC", so the place reads "PC 1".
    pc = re.sub(r"\s*(#|no\.?|number|num)$", "", station_label(lab), flags=re.I) if station_label(lab) != STATION_LABEL else "PC"
    return {"lab": lab, "station": station, "pc": tidy_heading(pc) or "PC", "rows": rows}


def tidy_heading(text):
    """A heading written in capitals, as a page shows it: "SERIAL NUMBER" -> "Serial Number" ("PC #" stays)."""
    if not text.isupper():
        return text
    return " ".join(word if len(word) <= 2 or not word.isalpha() else word.capitalize() for word in text.split())


def assets_by_number(numbers):
    """{Property Number: IT asset} of these (matched) Property Numbers."""
    numbers = {n for n in numbers if n}
    return {a.property_number: a for a in ItAsset.query.filter(ItAsset.property_number.in_(numbers)).all()} if numbers else {}


def life_text(life):
    """A laboratory item's shelf life (it_assets.shelf_life) in words, as on the Laboratories pages and exports:
    "4 years left", "Ends this year", or Beyond Shelf Life once its shelf life has passed. (IT Asset Management's own
    list keeps its words.)"""
    if not life:
        return ""
    if life.get("passed"):
        return assets.SHELF_LIFE["beyond"]
    if not life["remaining"]:
        return life["label"]
    return life["remaining"] + (" left" if life["status"] in ("within", "ending") else "")


def serial_heading(label):
    """Whether a column holds serial numbers: one named Property Number in a laboratory's file, or Serial Number."""
    return _plain(label) in _LOCKED_HEADINGS | _SERIAL_HEADINGS


def serial_columns(lab):
    return [key for key, label in columns_of(lab) if serial_heading(label)]


def shown_heading(label, text):
    """`text` written as the file writes its headings (PROPERTY NUMBER -> SERIAL NUMBER)."""
    return text.upper() if label.isupper() else text


def plain_serial(text):
    """A serial number compared without its case, spaces, dashes and slashes."""
    return re.sub(r"[\s\-/]+", "", str(text or "")).upper()


def serial_in(description):
    """The serial number written in an IT asset's description, or None."""
    found = _SERIAL_IN_TEXT.search(description or "")
    return plain_serial(found[1]) if found else None


def match_serials(serials):
    """{plain serial: Property Number} of the serials found in the IT Asset records. A serial in no description, or in
    more than one, is not in it (its Property Number stays blank: Unmatched)."""
    wanted = {plain_serial(s) for s in serials if plain_serial(s)}
    if not wanted:
        return {}
    found = {}
    for number, description in db.session.query(ItAsset.property_number, ItAsset.description).all():
        serial = serial_in(description)
        if serial in wanted:
            found.setdefault(serial, []).append(number)
    return {serial: numbers[0] for serial, numbers in found.items() if len(set(numbers)) == 1}


def asset_numbers_in_labs():
    """Property Numbers of the IT assets in a laboratory: put at a station, or named by a station's serial number (the
    two links of Laboratories). Shelf life is counted for these items only (dashboards, IT Asset Shelf Life settings,
    shelf life reminders). Kept for the rest of the request."""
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


def in_labs():
    """Query condition: the IT asset is in a laboratory (asset_numbers_in_labs)."""
    numbers = asset_numbers_in_labs()
    return ItAsset.property_number.in_(numbers) if numbers else false()


def with_property_numbers(view):
    """A table as the file shows it ({headers, rows, station_index, ...}) with its serial number column read as Serial
    Number and, as its first column, the Property Number matched from the IT Asset records ("" when unmatched). Adds
    "property_index" (0, or None without a serial number column)."""
    index = next((i for i, label in enumerate(view["headers"]) if serial_heading(label)), None)
    view = dict(view, property_index=None)
    if index is None:
        return view
    label = view["headers"][index]
    matched = match_serials(row[index] for row in view["rows"] if index < len(row))
    view["headers"] = ([shown_heading(label, "Property Number")] + view["headers"][:index]
                       + [shown_heading(label, "Serial Number")] + view["headers"][index + 1:])
    view["rows"] = [[matched.get(plain_serial(row[index]), "") if index < len(row) else ""] + row for row in view["rows"]]
    view["property_index"] = 0
    if view.get("station_index") is not None:
        view["station_index"] += 1
    return view


def detail_of(station, key):
    return str((getattr(station, "details", None) or {}).get(key) or "")


def saved_columns(columns, text=(), station=None):
    """What laboratories.station_columns keeps of [(key, label)] (`text`: the keys of its text columns; `station`: the
    heading of its station column, when not Station): [] for the usual five."""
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
        problems.append("Enter at least one station column.")
    if len(labels) > MOST_COLUMNS:
        problems.append(f"A laboratory can have at most {MOST_COLUMNS} station columns.")
    if any(len(label) > COLUMN_LONGEST for label in labels):
        problems.append(f"A station column can have at most {COLUMN_LONGEST} characters.")
    plain = [_plain(label) for label in labels]
    if len(set(plain)) != len(plain):
        problems.append("Each station column can be listed once.")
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
                problems.append(f"{label} has items at {count} station{'s' if count != 1 else ''}. "
                                f"Take them off before removing the column.")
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
                    remarks=station_remark(station, f"{asset_label(asset)} removed from {label_of(station.lab, slot)}{note}"))
    asset.station_id, asset.station_slot = None, None
    asset.station = None
    touch(station, user)


def place_asset(asset, station, slot, user):
    """Put an asset at a station (it is free by now); logged. Its own fields (Location, Assigned To, ...) stay as
    imported in IT Asset Management: the laboratory never changes them."""
    from services import audit
    asset.station, asset.station_slot = station, slot
    audit.log_event(ASSET_PLACED, category="USER",
                    remarks=station_remark(station, f"{label_of(station.lab, slot)} set to {asset_label(asset)}"))
    asset.updated_at, asset.updated_by = now(), user.id
    touch(station, user)


def apply_details(station, values, user, keys=None):
    """Save the values of the laboratory's text columns that `values` has (a blank one clears it); `keys`: these
    columns instead (an import also keeps what an item column's cell says when it is not a Property Number). Returns
    the number of changes; each is logged."""
    from services import audit
    details, changes = dict(station.details or {}), 0
    keys = set(text_columns(station.lab) if keys is None else keys)
    for key, label in columns_of(station.lab):
        if key not in keys or key not in values:
            continue
        old, new = detail_of(station, key), values[key][:VALUE_LONGEST]
        if old == new:
            continue
        if new:
            details[key] = new
        else:
            details.pop(key, None)
        audit.log_event(STATION_VALUE, category="USER",
                        remarks=station_remark(station, f"{label} changed from “{old}” to “{new}”"))
        changes += 1
    if changes:
        station.details = details
        touch(station, user)
    return changes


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
    changes += apply_details(station, values, user)

    current = slots_of(station)
    keys = list(dict.fromkeys([key for key, _ in columns_of(station.lab)] + list(current) + list(chosen)))
    # First take off what leaves this station or moves to another slot, so that no slot is ever held twice.
    for key in keys:
        old, new = current.get(key), chosen.get(key)
        if old is not None and (new is None or new.asset_id != old.asset_id):
            take_asset(old, user)
            changes += 1
    db.session.flush()
    for key in keys:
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
# The file has one row per station: Laboratory, Room / Building, Station, then the equipment columns (any headings,
# in any order: the usual System Unit, Monitor, ... and any other, which becomes a column of its laboratory), Condition.
# An exported file can be imported again. Importing adds laboratories and stations that are not there yet and updates
# those that are (matched by name, whatever the capitals); a blank cell keeps the saved value; nothing is deleted.
# Imported from a laboratory's own page, the file needs no Laboratory column: its rows are that laboratory's stations.
# The laboratory's columns follow the file: a column with a Property Number of the IT Asset inventory holds those items;
# any other column (CLEAN, PERIPHERALS, ISSUES, ...) is a text column and its cells are kept on each station as written.
# A laboratory still on the usual five columns with no items at its stations takes the file's columns instead.
FILE_LABEL = {"lab": "Laboratory", "room": "Room", "building": "Building", "station": "Station", "condition": "Condition",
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
    places = set(found.values())
    found["equipment"] = [(position, assets.clean_text(str(header))[:COLUMN_LONGEST])
                          for position, header in enumerate(headers)
                          if position not in places and _plain(header) and _plain(header) not in _NOT_EQUIPMENT]
    return found


def export_labs(filters):
    """The export, one sheet per laboratory: [(laboratory, [(key, heading)], rows)]. Each sheet has the columns of its
    laboratory's stations table, in that order: the Property Number matched from the IT Asset records (by the serial
    number in its file's "Property Number" column; none: Unmatched), its PC column, its own columns (that one as
    Serial Number), then the shelf life of the matched IT asset. One row per station."""
    return [(lab, *export_lab(lab)) for lab, *_ in labs_query(filters).limit(EXPORT_ROWS_MOST).all()]


def export_lab(lab):
    """One laboratory's sheet: ([(key, heading)], rows), as export_labs describes."""
    columns, serials = columns_of(lab), serial_columns(lab)
    headings = [(f"pn:{key}", shown_heading(label, "Property Number")) for key, label in columns if key in serials]
    headings.append(("station", station_label(lab)))
    headings += [(f"c:{key}", shown_heading(label, "Serial Number") if key in serials else label) for key, label in columns]
    headings += [(f"life:{key}", shown_heading(label, "Shelf Life")) for key, label in columns if key in serials]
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
                    row[f"life:{key}"] = life_text(assets.shelf_life(found[number]))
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
    items at its stations (the file's columns then take their place)."""
    if not _saved(lab) and not any(station.assets for station in lab.stations):
        return [], set()
    return list(columns_of(lab)), text_columns(lab)


def lab_file(lab_id):
    """The copy kept of the file a laboratory's records were last imported from (uploads/laboratory_files/<id>.xlsx
    or .csv), or None."""
    from flask import current_app
    from pathlib import Path
    folder = Path(current_app.root_path) / "uploads" / "laboratory_files"
    return next((path for path in (folder / f"{lab_id}.xlsx", folder / f"{lab_id}.csv") if path.is_file()), None)


def keep_lab_file(lab_id, name, body):
    """Keep a copy of the file just imported into a laboratory, in place of the one before. Never raises: the import
    is saved by then, and the laboratory's page then shows its records instead."""
    from flask import current_app
    from pathlib import Path
    try:
        folder = Path(current_app.root_path) / "uploads" / "laboratory_files"
        folder.mkdir(parents=True, exist_ok=True)
        ext = ".csv" if name.lower().endswith(".csv") else ".xlsx"
        for old in (folder / f"{lab_id}.xlsx", folder / f"{lab_id}.csv"):
            old.unlink(missing_ok=True)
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
                "This is a property records file. Import it in IT Asset Management instead.")
        else:
            plan.errors.append("The file needs a Laboratory column (one row per station: Laboratory, Station, then the "
                               "equipment columns). Export the laboratories to get a file in this layout, or import a "
                               "laboratory's stations from its own page.")
        return plan
    if new is not None:
        labs = {}
        if name_taken(new["name"]):
            plan.errors.append(f"There is already a laboratory named “{new['name']}”. Import its stations from its own page.")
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

    def cell(row, position):
        if position is None or position + 1 >= len(row):
            return ""
        return assets.clean_text(assets.shown_cell(row[position + 1]))

    # A column of the file holds items when one of its cells is a Property Number of the inventory; else text.
    item_positions = {position for row in table["rows"] for position, _ in mapping["equipment"]
                      if cell(row, position).lower() in stock and cell(row, position)}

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
                lines.append({"key": "station_label", "label": "Station column", "old": station_label(saved_lab),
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
                notes.append("New station")
            for position, heading in mapping["equipment"]:
                wanted = cell(row, position)
                if not wanted:
                    continue
                slot = match_column(columns, heading)
                if slot is None:  # a new column of this laboratory
                    if len(columns) >= MOST_COLUMNS:
                        problems.append(f"Row {number}: {lab_name} would have more than {MOST_COLUMNS} station columns.")
                        continue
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
    """Save a planned import (the caller has checked its digest) and log every change. The caller commits."""
    from services import audit
    labs = {lab.name.lower(): lab for lab in Laboratory.query.all()}
    created_labs, new_stations = [], {}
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
                    audit.log_event(LAB_UPDATED, category="USER", remarks=lab_remark(
                        lab, f"{FILE_LABEL[key]} changed from “{getattr(lab, key) or ''}” to “{entry[key]}”"))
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
            new_stations.setdefault(lab.lab_id, []).append(station)
        chosen = dict(slots_of(station))
        for slot, asset_id in entry["slots"].items():
            chosen[slot] = db.session.get(ItAsset, asset_id)
        apply_station(station, {"name": station.name}, chosen, user)
        if entry.get("details"):
            apply_details(station, entry["details"], user, keys=entry["details"])
        db.session.flush()
    for lab_id, old in before.items():
        lab = db.session.get(Laboratory, lab_id)
        if lab in created_labs or columns_of(lab) == old:
            continue
        audit.log_event(LAB_UPDATED, category="USER", remarks=lab_remark(
            lab, f"Station columns changed from “{columns_text(old)}” to “{columns_text(columns_of(lab))}”"))
        touch(lab, user)
    for lab in created_labs:
        count = len(new_stations.pop(lab.lab_id, []))
        where = f" ({place_text(lab)})" if place_text(lab) else ""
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
