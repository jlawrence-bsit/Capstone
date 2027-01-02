"""Which items have a serviceable life (Laboratory Management > Serviceable Life): the Windows PCs and the Mac PCs always, and the items the Laboratory
Custodian added (serviceable_life_items), each with its own years. The years of the Windows PCs are system settings; those of the Mac PCs are
a row of the same table, and the same as the Windows PCs' until they are saved. The PCs count once they are in a laboratory; the added items wherever they are.

An added item is a kind the system knows (laboratories.item_type: Printer, Air Conditioner, Monitor, ...), or any other word, which is
looked for in the name part of a description ("Chair" -> CHAIR, MONOBLOC). One asset has one serviceable life: a PC is a PC, then the longest
added word it has, then its kind.

A reminder is about one item and one acquisition year, in one number (ref): 2023 for the Windows PCs, 900002023 for the Mac PCs, 32023 for the item with id 3.
"""
import re
from collections import namedtuple

from flask import g, has_app_context
from sqlalchemy import func, text

from database.connection import db
from database.models import ItAsset, ServiceableLifeItem

PC = "PC"
WINDOWS_ID, MAC_ID = 0, 90000  # the item ids of the PCs: fixed, whatever the table has
Rule = namedtuple("Rule", "item_id name life remind")
_STEP = 10000
_KEPT = ("_serviceable_life_rows", "_serviceable_life_members", "_serviceable_life_macs", "_serviceable_life_days", "_serviceable_life_groups")
_READY = []


def ready():
    """Whether migrations/manual/43_serviceable_life_items.sql was run: until then only the PCs have a serviceable life."""
    if not _READY and db.session.execute(text("SELECT to_regclass('serviceable_life_items')")).scalar() is not None:
        _READY.append(True)
    return bool(_READY)


def _once(name, find, empty):
    """The same answer for the rest of the request."""
    if not has_app_context():  # no database to ask: the PCs only
        return empty
    if name not in g:
        setattr(g, name, find())
    return g.get(name)


def forget():
    """After a change in this request: the items and their assets are read again."""
    if has_app_context():
        for name in _KEPT:
            g.pop(name, None)


# ------------------------------------------------------------------ the rules
def apart():
    """Whether the Mac PCs have years of their own: not without the table."""
    return has_app_context() and ready()


def pc_rule():
    """The Windows PCs; every PC without the table."""
    from services.lab_custodian import it_assets
    from services.lab_custodian.laboratories import WINDOWS_PC
    return Rule(WINDOWS_ID, WINDOWS_PC if apart() else PC, it_assets.serviceable_life_years(), it_assets.reminder_years())


def _rows():
    return _once("_serviceable_life_rows", lambda: [
        Rule(row.item_id, row.name, row.serviceable_life_years, row.reminder_years)
        for row in ServiceableLifeItem.query.order_by(func.lower(ServiceableLifeItem.name))] if ready() else [], [])


def mac_rule():
    from services.lab_custodian.laboratories import MAC_PC
    saved = next((row for row in _rows() if row.name == MAC_PC), pc_rule())
    return Rule(MAC_ID, MAC_PC, saved.life, saved.remind)


def pc_rules():
    return [pc_rule(), mac_rule()] if apart() else [pc_rule()]


def added():
    """The rules of the added items, by name."""
    from services.lab_custodian.laboratories import MAC_PC
    return [row for row in _rows() if row.name != MAC_PC]


def rules():
    return [*pc_rules(), *added()]


def rule(item_id):
    """The rule of an item, or None when it was removed."""
    return next((r for r in rules() if r.item_id == item_id), None)


def is_pcs(ref):
    """Whether a reminder is about PCs."""
    return ref // _STEP in (WINDOWS_ID, MAC_ID)


def ref_of(item_id, year):
    return item_id * _STEP + year


def split(ref):
    """(the rule or None, the acquisition year) of a reminder."""
    return rule(ref // _STEP), ref % _STEP


# ------------------------------------------------------------------ names
def _forms(name):
    name = " ".join((name or "").lower().split())
    return {name} | {name[:-len(end)] for end in ("s", "es") if name.endswith(end) and len(name) > len(end) + 2}


def known_kinds():
    from services.lab_custodian import laboratories as labs
    return [(PC if slot == "system_unit" else labs.SLOT_LABEL[slot], pattern) for slot, pattern in labs._SLOT_WORDS] + list(labs._TYPE_WORDS)


def canonical(name):
    """The name of the kind that a typed name means (printers -> Printer, aircon -> Air Conditioner), else the name as typed."""
    forms = _forms(name)
    for label, pattern in known_kinds():
        if label.lower() in forms or any(re.fullmatch(pattern, form) for form in forms):
            return label
    name = " ".join((name or "").split())
    return name[:1].upper() + name[1:]


def _word(name):
    """The pattern of an added word, in the singular or the plural."""
    return re.compile(rf"(?<!\w)(?:{'|'.join(re.escape(form) for form in sorted(_forms(name)))})(?:s|es)?(?!\w)")


# ------------------------------------------------------------------ the assets
def _find_members():
    from services.lab_custodian import asset_imports, equipment_disposal, laboratories as labs
    items = added()
    if not items:
        return {}
    labels = {label for label, _ in known_kinds()}
    kinds = {r.name: r.item_id for r in items if r.name in labels}
    words = [(_word(r.name), r.item_id) for r in sorted(items, key=lambda r: -len(r.name)) if r.name not in labels]
    A = ItAsset
    rows = db.session.query(A.asset_id, A.description, A.station_slot, A.acquisition_year, A.first_import_id, A.last_import_id).filter(equipment_disposal.in_use()).all()
    types = asset_imports.types_of(rows) if kinds else {}
    found = {}
    for row in rows:
        if labs.is_pc(row):
            continue
        head = labs._head(row.description)
        item_id = next((item_id for word, item_id in words if word.search(head)), None) or kinds.get(types.get(row.asset_id))
        if item_id:
            found[row.asset_id] = (item_id, row.acquisition_year)
    return found


def members():
    """{asset id: (item id, acquisition year)} of the assets that are an added item."""
    return _once("_serviceable_life_members", _find_members, {})


def _find_macs():
    from services.lab_custodian import pc_distribution
    from services.lab_custodian.laboratories import pcs
    return pc_distribution._macs(ItAsset.query.filter(pcs()).all()) if ready() else set()


def macs():
    """The ids of the PCs that are Macs."""
    return _once("_serviceable_life_macs", _find_macs, set())


def item_of(asset):
    """The item id an asset counts as (WINDOWS_ID or MAC_ID: a PC), or None: it has no serviceable life."""
    from services.lab_custodian.laboratories import is_pc
    if is_pc(asset):
        return MAC_ID if getattr(asset, "asset_id", None) in macs() else WINDOWS_ID
    found = members().get(getattr(asset, "asset_id", None))
    return found[0] if found else None


def pcs_of(item_id):
    """Query condition, among the PCs: those that are Macs, or those that are not."""
    return ItAsset.asset_id.in_(macs()) if item_id == MAC_ID else ItAsset.asset_id.notin_(macs())


def _find_groups():
    from services.lab_custodian import serviceable_dates
    from services.lab_custodian.laboratories import pcs_in_labs
    pcs = db.session.query(ItAsset.asset_id, ItAsset.acquisition_year).filter(ItAsset.acquisition_year.isnot(None), pcs_in_labs()).all()
    found = {}
    for asset, item_id, year in [*((asset, MAC_ID if asset in macs() else WINDOWS_ID, year) for asset, year in pcs),
                                 *((asset, item_id, year) for asset, (item_id, year) in members().items() if year)]:
        found.setdefault(ref_of(item_id, year), []).append(serviceable_dates.day_of(asset, year))
    return found


def groups():
    """{ref: the full acquisition date, or None, of each of its assets}: everything a reminder can be about, the PCs in a laboratory and the added items."""
    return _once("_serviceable_life_groups", _find_groups, {})


def terms(ref):
    """The serviceable life (serviceable_dates.Term) of each asset of a reminder; without any, that of its year."""
    from services.lab_custodian import serviceable_dates
    its_rule, year = split(ref)
    return [serviceable_dates.term(year, its_rule.life, day) for day in groups().get(ref) or (None,)]


def condition(ref):
    """Query condition: the assets a reminder is about."""
    from services.lab_custodian.laboratories import pcs_in_labs
    item_id, year = divmod(ref, _STEP)
    if is_pcs(ref):
        return (ItAsset.acquisition_year == year) & pcs_in_labs() & pcs_of(item_id)
    return ItAsset.asset_id.in_([asset for asset, found in members().items() if found == (item_id, year)])
