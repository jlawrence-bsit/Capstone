"""Inventory Report (services/lab_custodian/inventory_report.py): the columns of the imported files with the present values, and the Condition and
Remarks of each item saved from the list. Everything is rolled back (the world fixture of test_asset_imports)."""
import re

import pytest

from clients import app, client_for, no_access_denied_rows  # noqa: F401 - fixtures
from services.lab_custodian import equipment_disposal, it_assets
from services.lab_custodian import inventory_report as rules
from test_asset_imports import _asset, _confirm, _sheet, _upload, _xlsx, world  # noqa: F401 - fixture

URL = "/my/inventory-report"
FILE = [["Supplier", "PROPERTY CODE", "Description", "Lamp Hours"], ["Acme", "ZZ-T-1", "Projector", "320"], ["", "ZZ-T-2", "Printer", ""]]


def _heads(page):
    return [re.sub(r"<[^>]+>", "", head).strip() for head in re.findall(r"<th(?! class=.pick-cell)[^>]*>(.*?)</th>", page)]


def _send(world, *numbers, **fields):
    page = world.get(URL + "?q=ZZ-T-").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page)[1]
    return world.post(URL, data={"csrf_token": token, "asset": [_asset(n).asset_id for n in numbers], **fields}, headers={"X-Requested-With": "fetch"})


def test_the_columns_of_the_file_and_condition_and_remarks(world):
    _confirm(world, _upload(world, _xlsx(FILE)))
    page = world.get(URL + "?q=ZZ-T-").get_data(as_text=True)
    heads = _heads(page)
    places = [heads.index(name) for name in ("Supplier", "Property Code", "Description", "Lamp Hours")]
    assert places == sorted(places) and heads[-2:] == ["Condition", "Remarks"] and heads.count("Condition") == heads.count("Remarks") == 1
    assert "Acme" in page and "320" in page and page.count('data-note="condition"') == 2
    assert _heads(world.get(URL + "?q=ZZ-T-2").get_data(as_text=True)) == heads  # the same columns for every search


def test_the_property_number_is_not_shown_twice(world, monkeypatch):
    from database.models import ItAsset
    monkeypatch.setattr(equipment_disposal, "in_use", lambda: ItAsset.property_number.like("ZZ-%"))
    _confirm(world, _upload(world, _xlsx([["OLD PROPERTY CODE", "NEW PROPERTY CODE", "Description"], ["", "ZZ-T-1", "Projector"]])))
    page = world.get(URL).get_data(as_text=True)
    assert [h for h in _heads(page) if "Property" in h] == ["Old Property Code", "New Property Code"]
    assert '<strong class="asset-number">ZZ-T-1</strong>' in page and page.count(">ZZ-T-1<") == 1
    _confirm(world, _upload(world, _xlsx([["Property No.", "Description"], ["ZZ-T-2", "Printer"]])))  # another file names it otherwise: still one column
    page = world.get(URL).get_data(as_text=True)
    assert "Property No." in _heads(page) and "New Property Code" not in _heads(page)
    assert all(page.count(f'<strong class="asset-number">{n}</strong>') == page.count(f">{n}<") == 1 for n in ("ZZ-T-1", "ZZ-T-2"))
    assert _sheet(world, URL + "/export")[0].count("New Property Code") == 0
    _asset("ZZ-T-1").new_property_code = "ZZ-NEW-1"  # two different numbers: both are needed
    page = world.get(URL).get_data(as_text=True)
    assert "New Property Code" in _heads(page) and "Property No." in _heads(page)


def test_one_item_is_saved_and_the_export_has_it(world, monkeypatch):
    from services.shared import audit
    logs = []
    monkeypatch.setattr(audit, "log_event", lambda action, **kw: logs.append((action, kw["remarks"])))
    _confirm(world, _upload(world, _xlsx(FILE)))
    answer = _send(world, "ZZ-T-1", condition="For Repair", shown_condition="")
    assert answer.get_json()["changed"] == 1
    assert _send(world, "ZZ-T-1", remarks="Lamp is dim\r\nReplace it", shown_remarks="").get_json()["items"][str(_asset("ZZ-T-1").asset_id)]["condition"] == "For Repair"
    assert (_asset("ZZ-T-1").condition, _asset("ZZ-T-1").remarks, _asset("ZZ-T-2").condition) == ("For Repair", "Lamp is dim\nReplace it", None)
    assert [log for log in logs if log[0].startswith("IT_ASSET_")] == [
        ("IT_ASSET_CONDITION_UPDATED", "Property ZZ-T-1 (Projector): Condition changed from “” to “For Repair”"),
        ("IT_ASSET_REMARKS_UPDATED", "Property ZZ-T-1 (Projector): Remarks changed from “” to “Lamp is dim\nReplace it”")]
    assert _send(world, "ZZ-T-1", condition="For Repair", shown_condition="For Repair").get_json()["changed"] == 0  # the same again: nothing to save
    heads, *rows = _sheet(world, URL + "/export?q=ZZ-T-")
    one = dict(zip(heads, next(row for row in rows if "ZZ-T-1" in row)))
    assert (one["Condition"], one["Supplier"], one["Lamp Hours"]) == ("For Repair", "Acme", "320") and one["Remarks"].startswith("Lamp is dim")


def test_the_condition_and_remarks_of_the_file_are_kept_until_updated(world):
    _confirm(world, _upload(world, _xlsx([["Property No.", "Status", "Description", "2025 Remarks"], ["ZZ-T-1", "GC", "Projector", "With box"], ["ZZ-T-2", "", "Printer", ""]])))
    page = world.get(URL + "?q=ZZ-T-").get_data(as_text=True)
    assert 'value="GC"' in page and ">With box</textarea>" in page and _heads(page).count("Condition") == 1
    assert _send(world, "ZZ-T-1", "ZZ-T-2", condition="For Condemn").get_json()["changed"] == 2  # the ticked items
    heads, *rows = _sheet(world, URL + "/export?q=ZZ-T-")
    assert heads.index("Condition") < heads.index("Description") < heads.index("Remarks")  # where the file has them
    assert {row[heads.index("Condition")] for row in rows} == {"For Condemn"}
    assert _asset("ZZ-T-1").remarks == "With box"


def test_nothing_is_saved_over_what_someone_else_saved(world):
    from database.connection import db
    _confirm(world, _upload(world, _xlsx(FILE)))
    _asset("ZZ-T-1").condition = "GC"
    db.session.commit()
    answer = _send(world, "ZZ-T-1", condition="For Repair", shown_condition="")
    assert answer.status_code == 409 and "someone else" in answer.get_json()["error"]
    assert answer.get_json()["items"][str(_asset("ZZ-T-1").asset_id)]["condition"] == "GC" == _asset("ZZ-T-1").condition
    assert _send(world, "ZZ-T-1", condition="x" * 101, shown_condition="GC").status_code == 400
    assert _send(world, "ZZ-T-1").status_code == 400 and _send(world, condition="GC").status_code == 400


def test_a_report_is_saved_as_the_inventory_was_and_never_changes(world, monkeypatch):
    from database.connection import db
    from database.models import InventoryReport, ItAsset
    if not rules.ready():
        pytest.skip("migrations/manual/50_inventory_reports.sql was not run")
    monkeypatch.setattr(equipment_disposal, "in_use", lambda: ItAsset.property_number.like("ZZ-%"))
    assert "Save Report" not in world.get(URL).get_data(as_text=True)  # nothing to save
    _confirm(world, _upload(world, _xlsx([["Supplier", "Property No.", "Unit Cost", "Condition", "Remarks"], ["Acme", "ZZ-T-1", "1,500.50", "GC", "With box"], ["", "ZZ-T-2", "", "", ""]])))
    page = world.get(URL + "?q=ZZ-T-1").get_data(as_text=True)
    assert "Save Report" in page and "Inventory History" in page
    token = re.search(r'name="csrf_token" value="([^"]+)"', page)[1]
    done = world.post(f"{URL}/reports?q=ZZ-T-1", data={"csrf_token": token})  # the whole inventory, whatever is searched
    report = db.session.get(InventoryReport, int(done.location.rsplit("/", 1)[1]))
    assert (report.item_count, report.report_year) == (2, it_assets.today().year)
    sheet = _sheet(world, f"{done.location}/export")
    assert len(sheet) == 3 and dict(zip(sheet[0], sheet[1])) | {"Condition": "GC", "Remarks": "With box", "Supplier": "Acme", "Unit Cost": 1500.5} == dict(zip(sheet[0], sheet[1]))

    _send(world, "ZZ-T-1", condition="For Condemn", shown_condition="GC")
    _confirm(world, _upload(world, _xlsx([["Property No.", "Remarks"], ["ZZ-T-3", "New"]])))
    saved = world.get(done.location).get_data(as_text=True)
    assert _sheet(world, f"{done.location}/export") == sheet and "For Condemn" not in saved and "ZZ-T-3" not in saved  # as it was
    assert "1,500.50" in saved and "With Box" in saved.title() and not re.search(r"<(textarea|select)", saved.split('data-filter-table')[1].split('</table>')[0])
    listed = world.get(f"{URL}/reports").get_data(as_text=True)
    assert f"Inventory Report {report.report_year}" in listed and f'data-open="{done.location}"' in listed
    world.post(f"{URL}/reports", data={"csrf_token": token})
    assert [r.item_count for r in rules.reports_query().limit(2)] == [3, 2]  # each one is kept
    assert world.get(f"{URL}/reports/999999999").status_code == 404


def test_without_the_table_the_list_goes_on(world, monkeypatch):
    monkeypatch.setattr(rules, "ready", lambda: False)
    _confirm(world, _upload(world, _xlsx(FILE)))
    page = world.get(URL).get_data(as_text=True)
    assert "ZZ-T-1" in page and "Save Report" not in page and "Inventory History" not in page
    assert "No Inventory History Found" in world.get(f"{URL}/reports").get_data(as_text=True)


def test_condemned_items_are_left_out(world, monkeypatch):
    from database.models import ItAsset
    _confirm(world, _upload(world, _xlsx(FILE)))
    gone = _asset("ZZ-T-1").asset_id
    monkeypatch.setattr(equipment_disposal, "in_use", lambda: ItAsset.asset_id != gone)
    page = world.get(URL + "?q=ZZ-T-").get_data(as_text=True)
    assert "ZZ-T-2" in page and "ZZ-T-1<" not in page
    assert _send(world, "ZZ-T-1", condition="GC").status_code == 409 and _asset("ZZ-T-1").condition is None


def test_only_the_laboratory_custodian(app):  # noqa: F811
    assert client_for(app, "Supply and Property Officer").get(URL).status_code == 403
    assert client_for(app).get(URL).status_code == 302
