"""Inventory Report (Laboratory Custodian): every equipment item in the columns of the imported files, always with a Condition and a Remarks,
for the annual inventory. The values are those the items have now. Condition and Remarks are typed in the list itself, and saved as the Edit
page of an item saves them (it_assets.apply_edit), with the same entries in the Activity Logs.

Save Report keeps the whole inventory as it is at that moment (store). A saved report is never changed: later edits, transfers and imports are in the
list only. Until migrations/manual/50_inventory_reports.sql is run nothing can be saved.
"""
import json

from sqlalchemy import String, func, text

from database.connection import db
from database.models import InventoryReport, ItAsset, LabStation
from services.lab_custodian import asset_imports, asset_maintenance, it_assets, laboratories
from services.shared import audit
from services.shared.neat_text import neat
from services.shared.search import best_first

PANEL = "Inventory Report"
NOTED = {"condition": "Condition", "remarks": "Remarks"}  # what is filled in during the inventory, named so whatever a file calls it (2025 Remarks)
CONDITIONS = asset_maintenance.CONDITIONS
MOST = 100  # items of one save: the largest page
SAVED = "INVENTORY_REPORT_SAVED"
_READY = []
FILTERS = ("q", "location", "condition", "accountable", "acquired")


def list_filters(args):
    return {key: value if key in FILTERS else "" for key, value in it_assets.list_filters(args).items()}


def has_filters(filters):
    return any(filters.get(key) for key in FILTERS)


def assets_query(filters):
    """The items found, laboratory by laboratory, by PC Number, then by Property Number. Condemned ones are in Equipment Disposal."""
    used = it_assets._conditions(filters, it_assets.today())
    pc = db.session.query(LabStation.name).filter(LabStation.station_id == ItAsset.station_id).correlate(ItAsset).scalar_subquery()
    return it_assets._every().filter(*used.values()).order_by(
        *best_first(used), *asset_maintenance.by_place(), laboratories._natural(pc).asc().nulls_last(), func.lower(ItAsset.property_number))


def _in_use():
    """The fields that some item has a value in: shown also when no file has a column for them, on every page of the list alike."""
    columns = {f.key: getattr(ItAsset, f.key) for f in it_assets.FIELDS}
    row = it_assets._every().with_entities(*(func.count(func.nullif(func.btrim(c), "") if isinstance(c.type, String) else c) for c in columns.values())).one()
    return tuple(key for key, count in zip(columns, row) if count)


def table(assets):
    """([(key, heading)], [(asset, {key: value})]): the columns of the files as they name and place them (asset_imports.every_column)."""
    names, rows = asset_imports.every_column(assets, always=(*NOTED, *_in_use()))
    drop = _repeated_number(names)
    if drop == "property_number":
        for asset, row in zip(assets, rows):  # an item from a file without that column has its number there too
            row["new_property_code"] = row["new_property_code"] or asset.property_number
    return [(key, NOTED.get(key, name)) for key, name in names if key != drop], list(zip(assets, rows))


def _repeated_number(names):
    """The column that only repeats the property number, or None: files call it Property No. or New Property Code, and both are shown only when some item
    has two different ones. The column named by a file is the one that stays."""
    names, A = dict(names), ItAsset
    if not {"property_number", "new_property_code"} <= set(names):
        return None
    code = func.lower(func.btrim(A.new_property_code))
    if it_assets._every().filter(code != "", code != func.lower(func.btrim(A.property_number))).first() is not None:
        return None
    return "property_number" if names["property_number"] == it_assets.FIELD_BY_KEY["property_number"].label else "new_property_code"


def problems(values):
    return it_assets.edit_problems(values)


def _same(asset, key, shown):
    """Whether what the page showed is still what the item has."""
    now = getattr(asset, key) or ""
    return it_assets.clean_long(shown) in (it_assets.clean_long(now), it_assets.clean_long(neat(now, key)))


def save(ids, values, user, shown=None):
    """Save the condition and/or the remarks of items. shown: what the page had in these fields, for one item: when someone else changed them since,
    nothing is saved. Returns (the items found, how many changed, whether someone else had changed it). The caller commits."""
    assets = it_assets._every().filter(ItAsset.asset_id.in_(ids)).order_by(ItAsset.asset_id).with_for_update(of=ItAsset).populate_existing().all()
    if shown and any(not _same(asset, key, text) for asset in assets for key, text in shown.items()):
        return assets, 0, True
    changed = 0
    for asset in assets:
        edits = it_assets.apply_edit(asset, values, user)
        changed += bool(edits)
        for f, old, new in edits:
            audit.log_event(it_assets.EDIT_ACTIONS[f.key], category="USER", remarks=it_assets.edit_remark(asset, f, old, new))
    return assets, changed, False


# ------------------------------------------------------------------ the saved reports
def ready():
    """Whether migrations/manual/50_inventory_reports.sql was run."""
    if not _READY and db.session.execute(text("SELECT to_regclass('inventory_reports')")).scalar() is not None:
        _READY.append(True)
    return bool(_READY)


def title(report):
    return f"Inventory Report {report.report_year}"


def store(user):
    """Save the whole inventory as it is now. Returns the report, or None when there is no equipment. The caller commits."""
    names, found = table(assets_query(dict.fromkeys(it_assets.list_filters({}), "")).all())
    if not found:
        return None
    report = InventoryReport(
        report_year=it_assets.today().year, item_count=len(found), columns_json=json.dumps(names, ensure_ascii=False),
        rows_json=json.dumps([[row.get(key) for key, _ in names] for _, row in found], ensure_ascii=False, default=str),
        created_by=user.id, created_by_name=user.full_name)
    db.session.add(report)
    db.session.flush()
    audit.log_event(SAVED, category="USER", remarks=f"{title(report)} saved, {len(found):,} equipment item{'s' if len(found) != 1 else ''}")
    return report


def reports_query():
    """The saved reports, the latest first."""
    return InventoryReport.query.order_by(InventoryReport.created_at.desc(), InventoryReport.report_id.desc())


def contents(report):
    """([(key, heading)], [{key: value}]) of a saved report."""
    names = [tuple(pair) for pair in json.loads(report.columns_json)]
    return names, [dict(zip((key for key, _ in names), row)) for row in json.loads(report.rows_json)]
