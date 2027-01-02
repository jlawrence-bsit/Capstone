"""The list of components every PC has (Laboratory Management > Components, Laboratory Custodian).

The usual ones are in laboratories.SLOTS and OTHER_PARTS; pc_components keeps only what the Laboratory Custodian changed: a component that was
added (key "added_<id>"), or one that was removed. A removed one keeps its row, and the PCs keep what was said of it, so that adding the
same name again brings both back. The System Unit is the PC itself and always stays. Each function that changes something leaves the commit
to the caller. Without migrations/manual/47_pc_components.sql the PCs have the usual components.
"""
import re

from flask import g, has_app_context
from sqlalchemy import text

from database.connection import db
from database.models import ItAsset, LabStation, PcComponent
from services.shared import audit
from services.shared.neat_text import neat

ACTION = "LAB_COMPONENT_LIST_UPDATED"
ALWAYS, CABLES = "system_unit", "Cables"
NAME_LONGEST, MOST = 40, 30  # the letters of a name, and how many can be added
_NAME = re.compile(r"[^\W_][\w .,&'()/+-]*")
_READY = []


class ComponentError(Exception):
    """Why the list cannot be changed so, in words for the page."""


def ready():
    if not _READY and db.session.execute(text("SELECT to_regclass('pc_components')")).scalar() is not None:
        _READY.append(True)
    return bool(_READY)


def _plain(name):
    return re.sub(r"[\W_]+", "", (name or "").lower())


def rows():
    """What was changed, the oldest first; read once a request."""
    if not has_app_context() or not ready():
        return []
    if "_pc_components" not in g:
        g._pc_components = PcComponent.query.order_by(PcComponent.component_id).all()
    return g._pc_components


def forget():
    if has_app_context():
        g.pop("_pc_components", None)


def key_of(row):
    return row.standard_key or f"added_{row.component_id}"


def removed():
    """The keys of the components the PCs do not have any more."""
    return {key_of(row) for row in rows() if row.removed}


def _standard():
    """{group: [(key, label)]} of the usual components."""
    from services.lab_custodian import laboratories as labs
    return {labs.MAIN_PARTS: labs.SLOTS, **labs.OTHER_PARTS}


def groups():
    """{group: [(key, label)]} of the components the PCs have: the usual ones, then those added."""
    gone = removed()
    found = {group: [part for part in parts if part[0] not in gone] for group, parts in _standard().items()}
    for row in rows():
        if not row.standard_key and not row.removed:
            found[row.component_group].append((key_of(row), row.name))
    return found


def group_of(key):
    """The group of a component; None for a column of a laboratory's own file."""
    usual = next((group for group, parts in _standard().items() if key in dict(parts)), None)
    return usual or next((row.component_group for row in rows() if key_of(row) == key), None)


def label_of(key):
    """The name of a component that was added, also once it is removed."""
    return next((row.name for row in rows() if key_of(row) == key), None)


def add(group, typed, user):
    """Add a component to a group, or bring back the one of that name. Returns its name and its group."""
    from services.lab_custodian import it_assets, laboratories as labs
    name = neat(it_assets.clean_text(typed))
    if group not in _standard():
        raise ComponentError("Choose one of the listed groups.")
    if not name:
        raise ComponentError("Enter the component.")
    if len(name) > NAME_LONGEST or not _NAME.fullmatch(name):
        raise ComponentError(f"Use letters and numbers, at most {NAME_LONGEST} characters.")
    if any(_plain(label) == _plain(name) for parts in groups().values() for _, label in parts):
        raise ComponentError(f"{name} is already in the list.")
    usual = next(((key, label, where) for where, parts in _standard().items() for key, label in parts if _plain(label) == _plain(name)), None)
    row = next((row for row in rows() if row.removed and (row.standard_key == usual[0] if usual else _plain(row.name) == _plain(name))), None)
    if row is None and sum(not row.standard_key and not row.removed for row in rows()) >= MOST:
        raise ComponentError(f"At most {MOST} components can be added.")
    if row is None:
        row = PcComponent(name=name, component_group=group)
        db.session.add(row)
    elif usual:
        name, group = usual[1:]
    else:
        row.name, row.component_group = name, group
    row.removed, row.updated_by = False, user.id
    _changed(row, f"{name} added to {group}", user, labs)
    return name, group


def remove(key, user):
    """Take a component off the list. Returns its name, or None when it is not in the list any more."""
    from services.lab_custodian import laboratories as labs
    group, name = next(((group, label) for group, parts in groups().items() for found, label in parts if found == key), (None, None))
    if name is None or key == ALWAYS:
        return None
    here = ItAsset.query.filter(ItAsset.station_id.isnot(None), ItAsset.station_slot == key).count()
    if here:  # its item would be at a PC without being shown there
        raise ComponentError(f"{name} cannot be deleted: {here} equipment item{'s are' if here != 1 else ' is'} recorded as the {name} of a PC.")
    row = next((row for row in rows() if key_of(row) == key), None)
    if row is None:
        row = PcComponent(name=name, component_group=group, standard_key=key)
        db.session.add(row)
    row.removed, row.updated_by = True, user.id
    _changed(row, f"{name} removed from {group}", user, labs)
    return name


def _changed(row, remarks, user, labs):
    db.session.flush()
    labs.forget_records()
    audit.log_event(ACTION, category="USER", remarks=remarks)
    key = key_of(row)
    if group_of(key) != labs.INTERNAL_PARTS:
        return
    # These decide the condition of a PC: the PCs where something was said of this one follow the new list.
    for station in LabStation.query.filter(LabStation.details[labs.STATUS].has_key(key)).order_by(LabStation.station_id).with_for_update().populate_existing():
        labs.follow_parts(station, user)
    db.session.flush()


def page_context(errors=None, typed=None):
    """errors, typed: {group: what is wrong with the name sent for it, that name}."""
    return {"groups": groups(), "always": ALWAYS, "errors": errors or {}, "typed": typed or {}, "name_longest": NAME_LONGEST}
