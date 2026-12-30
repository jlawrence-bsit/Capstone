"""Which items have a serviceable life (Laboratory Management > Serviceable Life): the PCs always, and the items the Laboratory Custodian added
(serviceable_life_items), each with its own years. The PCs count once they are in a laboratory; the added items wherever they are.

An added item is a kind the system knows (laboratories.item_type: Printer, Air Conditioner, Monitor, ...), or any other word, which is
looked for in the name part of a description ("Chair" -> CHAIR, MONOBLOC). One asset has one serviceable life: a PC is a PC, then the longest
added word it has, then its kind.

A reminder is about one item and one acquisition year, in one number (ref): 2023 for the PCs, 32023 for the item with id 3.
"""
import re
from collections import namedtuple

from flask import g, has_app_context
from sqlalchemy import func, text

from database.connection import db
from database.models import ItAsset, ServiceableLifeItem

PC = "PC"
Rule = namedtuple("Rule", "item_id name life remind")  # item_id 0: the PCs, whose years are system settings
_STEP = 10000
_KEPT = ("_serviceable_life_rules", "_serviceable_life_members")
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
def pc_rule():
    from services.lab_custodian import it_assets
    return Rule(0, PC, it_assets.serviceable_life_years(), it_assets.reminder_years())


def added():
    """The rules of the added items, by name."""
    return _once("_serviceable_life_rules", lambda: [
        Rule(row.item_id, row.name, row.serviceable_life_years, row.reminder_years)
        for row in ServiceableLifeItem.query.order_by(func.lower(ServiceableLifeItem.name))] if ready() else [], [])


def rules():
    return [pc_rule(), *added()]


def rule(item_id):
    """The rule of an item, or None when it was removed."""
    return pc_rule() if not item_id else next((r for r in added() if r.item_id == item_id), None)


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
    from services.lab_custodian import asset_imports, laboratories as labs
    items = added()
    if not items:
        return {}
    labels = {label for label, _ in known_kinds()}
    kinds = {r.name: r.item_id for r in items if r.name in labels}
    words = [(_word(r.name), r.item_id) for r in sorted(items, key=lambda r: -len(r.name)) if r.name not in labels]
    A = ItAsset
    rows = db.session.query(A.asset_id, A.description, A.station_slot, A.acquisition_year, A.first_import_id, A.last_import_id).all()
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


def item_of(asset):
    """The item id an asset counts as (0: a PC), or None: it has no serviceable life."""
    from services.lab_custodian.laboratories import is_pc
    if is_pc(asset):
        return 0
    found = members().get(getattr(asset, "asset_id", None))
    return found[0] if found else None


def condition(ref):
    """Query condition: the assets a reminder is about."""
    from services.lab_custodian.laboratories import pcs_in_labs
    item_id, year = divmod(ref, _STEP)
    if not item_id:
        return (ItAsset.acquisition_year == year) & pcs_in_labs()
    return ItAsset.asset_id.in_([asset for asset, found in members().items() if found == (item_id, year)])
