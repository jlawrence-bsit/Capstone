"""Assigning an item to a laboratory from its page (services/lab_custodian/laboratory_items.py), and the equipment of a laboratory that is not a PC: followed everywhere.
Run against the configured database inside transactions that are rolled back: nothing is kept."""
import re

import pytest

from clients import app  # noqa: F401 - fixture
from services.lab_custodian import asset_maintenance, equipment_disposal, equipment_transfers, it_assets, laboratory_items as rules
from services.lab_custodian import laboratories as labs, pc_distribution
from services.shared import deleted_records
from test_asset_imports import _asset as _found, _confirm, _upload, _xlsx, world as client  # noqa: F401 - fixture
from test_equipment_transfers import USER, _asset, _form, _lab, world  # noqa: F401 - fixture

AIRCON, PRINTER = "FLOOR MOUNTED (4.0HP) DAIKIN", "EPSON L3210 PRINTER"


@pytest.fixture(autouse=True)
def _ready(app):  # noqa: F811
    with app.app_context():
        if not rules.ready():
            pytest.skip("migrations/manual/46_laboratory_items.sql was not run")


def test_any_item_is_assigned_by_a_person(world):  # noqa: F811
    lab, _ = _lab(world, "ZZ Lab 1", 1)
    aircon, printer, pc = _asset(world, "ZZ-AC", AIRCON, location="Faculty Room"), _asset(world, "ZZ-PR", PRINTER), _asset(world, "ZZ-PC")
    assert rules.can_assign(aircon, None) and rules.can_assign(printer, None) and rules.can_assign(pc, None)
    assert rules.items_in(lab) == []  # nothing by itself
    rules.assign(aircon.asset_id, lab.lab_id, USER)
    assert rules.lab_of(aircon) is lab and aircon.location == "ZZ Lab 1" and rules.items_in(lab) == [aircon]
    assert labs.place_is_fixed(aircon, None) and not labs.place_is_fixed(printer, None)
    assert labs.pc_count(lab) == 1  # it is not a PC
    with pytest.raises(rules.AssignError):
        rules.assign(aircon.asset_id, lab.lab_id, USER)
    with pytest.raises(rules.AssignError, match="no longer in the list"):
        rules.assign(printer.asset_id, 999999999, USER)


def test_a_pc_gets_a_number_of_the_laboratory(world, monkeypatch):  # noqa: F811
    (lab, _), (macs, _) = _lab(world, "ZZ Lab 1", 2), _lab(world, "ZZ Mac Lab")
    pc, mac, late = _asset(world, "ZZ-PC", location="Storage Room"), _asset(world, "ZZ-MAC", "CPU (iMac A2438)"), _asset(world, "ZZ-LATE")
    offered = lambda asset: {one.name: (note, fits) for one, note, fits in rules.choices(asset) if one in (lab, macs)}
    assert offered(pc) == {"ZZ Lab 1": ("2 PCs", True), "ZZ Mac Lab": ("for Mac PCs only", False)}
    assert offered(mac) == {"ZZ Lab 1": ("for Windows PCs only", False), "ZZ Mac Lab": ("0 PCs", True)}
    _, _, station = rules.assign(pc.asset_id, lab.lab_id, USER)
    assert pc.station is station and station.name == "3" and station.lab is lab and pc.location == "ZZ Lab 1" and labs.pc_count(lab) == 3
    assert pc_distribution.MARK not in station.details and not rules.can_assign(pc, labs.station_record(pc))
    with pytest.raises(rules.AssignError, match="cannot receive"):
        rules.assign(mac.asset_id, lab.lab_id, USER)
    monkeypatch.setattr(pc_distribution, "CAPACITY", 3)
    assert offered(late)["ZZ Lab 1"] == ("full", False)
    with pytest.raises(rules.AssignError, match="cannot receive"):
        rules.assign(late.asset_id, lab.lab_id, USER)
    # one that a person took out of its laboratory can be assigned again
    equipment_transfers.transfer([pc.asset_id], lab.lab_id, _form(equipment_transfers.STORAGE), USER)
    assert pc.asset_id not in pc_distribution.waiting() and rules.can_assign(pc, labs.station_record(pc))


def test_the_list_marks_the_pcs_near_the_end_of_their_serviceable_life(world, monkeypatch):  # noqa: F811
    from services.lab_custodian import condition_reminders, serviceable_life_reminders as reminders
    monkeypatch.setattr(it_assets, "serviceable_life_years", lambda: 5)
    monkeypatch.setattr(it_assets, "reminder_years", lambda: 2)
    (one, pcs), (two, (new,)) = _lab(world, "ZZ Lab 1", 5), _lab(world, "ZZ Lab 2", 1)
    on = it_assets.today()
    for pc, left in zip(pcs, (3, 2, 1, 0, -1)):  # not yet, soon, soon, this year, ended
        pc.acquisition_year = on.year + left - 5
    new.acquisition_year, pcs[0].condition = on.year, "For Repair"
    aircon = _asset(world, "ZZ-AC", AIRCON)
    aircon.acquisition_year, aircon.condition = on.year - 9, "For Repair"
    rules.assign(aircon.asset_id, one.lab_id, USER)
    labs.forget_records()
    found = reminders.due_in_labs(on)
    assert found[one.lab_id] == {"soon": 2, "due": 2} and two.lab_id not in found  # the PCs only
    counted = sum(n for ref, n in reminders.years_due(on).items() if reminders.serviceable_life_items.is_pcs(ref))
    assert sum(sum(life.values()) for life in found.values()) == counted  # the same PCs as the reminders
    assert condition_reminders.pcs_with_issues().get(one.lab_id) == 1


def test_the_list_shows_them(client):  # noqa: F811
    page = client.get("/my/laboratories").get_data(as_text=True)
    if "lab-table" in page:
        assert all(f"<th>{name}</th>" in page for name in ("PCs", "Other Equipment", "PCs With Issues", "Serviceable Life", "Last Updated"))


def test_it_is_transferred_like_the_others(world):  # noqa: F811
    (one, (pc,)), (two, _) = _lab(world, "ZZ Lab 1", 1), _lab(world, "ZZ Lab 2")
    aircon = _asset(world, "ZZ-AC", AIRCON)
    rules.assign(aircon.asset_id, one.lab_id, USER)
    lab, items = equipment_transfers.items_of([pc.asset_id, aircon.asset_id])
    assert lab is one and [item.asset for item in items] == [pc, aircon] and items[1].station is None
    report = equipment_transfers.transfer([pc.asset_id, aircon.asset_id], one.lab_id, _form(two), USER)
    assert rules.lab_of(aircon) is two and aircon.location == "ZZ Lab 2" and pc.station.lab is two
    assert [(i.property_number, i.from_pc, i.to_pc) for i in report.items] == [("ZZ Lab 1-1", "1", "1"), ("ZZ-AC", None, None)]
    equipment_transfers.transfer([aircon.asset_id], two.lab_id, _form(equipment_transfers.STORAGE), USER)
    assert rules.lab_of(aircon) is None and aircon.location == "Storage Room" and rules.can_assign(aircon, None)
    with pytest.raises(equipment_transfers.TransferError):
        equipment_transfers.transfer([aircon.asset_id], two.lab_id, _form(one), USER)


def test_a_condemned_item_leaves_the_laboratory(world):  # noqa: F811
    lab, _ = _lab(world, "ZZ Lab 1")
    aircon = _asset(world, "ZZ-AC", AIRCON)
    rules.assign(aircon.asset_id, lab.lab_id, USER)
    aircon.condition = "Unserviceable"
    assert equipment_disposal.condemn([aircon.asset_id], USER) == [aircon]
    assert equipment_disposal.of(aircon).previous_location == "ZZ Lab 1" and aircon.location == "Storage Room"
    assert rules.items_in(lab) == []
    with pytest.raises(rules.AssignError):
        rules.assign(aircon.asset_id, lab.lab_id, USER)


def test_a_monitor_is_put_at_a_pc_of_its_own_laboratory(world):  # noqa: F811
    (one, (pc,)), (two, (other,)) = _lab(world, "ZZ Lab 1", 1), _lab(world, "ZZ Lab 2", 1)
    monitor = _asset(world, "ZZ-MON", "MONITOR (ACER)")
    rules.assign(monitor.asset_id, one.lab_id, USER)
    labs.place_asset(monitor, pc.station, "monitor", USER, log=False)
    world.session.flush()
    assert rules.lab_of(monitor) is None and monitor.station is pc.station  # in one place only


def test_a_deleted_laboratory_brings_them_back(world):  # noqa: F811
    from database.models import DeletedRecord, Laboratory
    if not deleted_records.ready():
        pytest.skip("migrations/manual/37_deleted_records.sql was not run")
    (one, _), (two, _) = _lab(world, "ZZ Lab 1"), _lab(world, "ZZ Lab 2")
    aircon, printer = _asset(world, "ZZ-AC", AIRCON), _asset(world, "ZZ-PR", PRINTER)
    for asset in (aircon, printer):
        rules.assign(asset.asset_id, one.lab_id, USER)
    assert deleted_records.keep_laboratory(one, USER)
    world.session.delete(one)
    world.session.flush()
    world.session.expire_all()
    assert rules.lab_of(aircon) is None
    rules.assign(printer.asset_id, two.lab_id, USER)
    row = DeletedRecord.query.filter_by(title="ZZ Lab 1").one()
    assert "2 other items" in row.summary
    assert "1 item is in another laboratory now" in deleted_records.restore(row, USER)
    back = Laboratory.query.filter_by(name="ZZ Lab 1").one()
    assert rules.items_in(back) == [aircon] and rules.lab_of(printer).name == "ZZ Lab 2"


def test_the_pages_and_the_imports(client):  # noqa: F811
    from database.connection import db
    from database.models import Laboratory
    head = ["Property No.", "Description", "Acquisition Date", "Location", "Condition"]
    rows = [["ZZ-AC-1", AIRCON, "02/10/2023", "Faculty Room", "Good"], ["ZZ-PC-1", "CPU (ACER)", "02/10/2023", "", "Good"]]
    _confirm(client, _upload(client, _xlsx([head, *rows])))
    lab = Laboratory(name="ZZ Lab 1")
    db.session.add(lab)
    db.session.flush()
    lab_id, aircon, pc = lab.lab_id, _found("ZZ-AC-1").asset_id, _found("ZZ-PC-1").asset_id
    say = lambda url: client.get(url).get_data(as_text=True)
    assert f"/my/it-assets/{aircon}/assign" in say(f"/my/it-assets/{aircon}") and f"/my/it-assets/{pc}/assign" in say(f"/my/it-assets/{pc}")
    form = say(f"/my/it-assets/{pc}/assign")
    assert "ZZ Lab 1 (0 PCs)" in form
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', form)[1]
    assert client.post(f"/my/it-assets/{pc}/assign", data={"csrf_token": token, "lab_id": lab_id}).status_code == 302
    page = say(f"/my/it-assets/{pc}")
    assert "Assigned to PC 1 of ZZ Lab 1." in page and "Assign to Laboratory" not in page and re.search(r'href="/my/laboratories/stations/\d+/view">(?:(?!</a>).)*View Laboratory', page, re.S)
    assert client.get(f"/my/it-assets/{pc}/assign").status_code == 302  # it is in one now
    assert "ZZ-AC-1" not in say(f"/my/laboratories/{lab_id}")
    url = f"/my/it-assets/{aircon}/assign?origin=maintenance&back=q%3Dfloor"
    form = say(url)
    assert form.index("Item to Assign") < form.index("Assignment") and "ZZ Lab 1" in form
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', form)[1]
    refused = client.post(url, data={"csrf_token": token, "lab_id": ""})
    assert refused.status_code == 400 and "Choose the laboratory." in refused.get_data(as_text=True)
    done = client.post(f"/my/it-assets/{aircon}/assign", data={"csrf_token": token, "lab_id": lab_id, "origin": "maintenance", "back": "q=floor"})
    assert done.location.endswith(f"/my/maintenance/items/{aircon}?back=q%3Dfloor")
    page = say(f"/my/it-assets/{aircon}")
    assert "Assigned to ZZ Lab 1." in page and re.search(rf'href="/my/it-assets/{aircon}\?lab=\d+">(?:(?!</a>).)*View Laboratory', page, re.S) and "/my/transfer-report/new" in page and "Assign to Laboratory" not in page
    page = say(f"/my/laboratories/{lab_id}")
    assert "Other Equipment" in page and "ZZ-AC-1" in page and f"/my/transfer-report/new?asset={aircon}" in page
    assert "PC Number" not in say(f"/my/transfer-report/new?asset={aircon}").split("sec-items")[1]
    assert 'name="location"' not in say(f"/my/it-assets/{aircon}/edit")
    assert "ZZ-AC-1" in say(f"/my/maintenance?lab={lab_id}")  # the filter of IT Maintenance finds it there
    # The same file again: it stays where the person put it.
    rows[0][4] = "For Repair"
    _confirm(client, _upload(client, _xlsx([head, *rows], )))
    db.session.expire_all()
    found = _found("ZZ-AC-1")
    assert (found.location, found.condition, rules.lab_of(found).lab_id) == ("ZZ Lab 1", "For Repair", lab_id)


def test_before_the_script_is_run(client, monkeypatch):  # noqa: F811
    from database.connection import db
    from database.models import Laboratory
    _confirm(client, _upload(client, _xlsx([["Property No.", "Description"], ["ZZ-AC-1", AIRCON]])))
    lab = Laboratory(name="ZZ Lab 1")
    db.session.add(lab)
    db.session.flush()
    aircon = _found("ZZ-AC-1").asset_id
    monkeypatch.setattr(rules, "ready", lambda: False)
    for url in (f"/my/it-assets/{aircon}", f"/my/laboratories/{lab.lab_id}", "/my/maintenance"):
        found = client.get(url)
        assert found.status_code == 200 and "Assign to Laboratory" not in found.get_data(as_text=True), url
    assert client.get(f"/my/it-assets/{aircon}/assign").status_code == 302
