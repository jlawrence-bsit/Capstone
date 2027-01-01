"""Equipment Disposal (services/lab_custodian/equipment_disposal.py): which equipment can be condemned, what it leaves, and that it stays condemned.
Run against the configured database inside transactions that are rolled back: nothing is kept."""

import re
from types import SimpleNamespace

import pytest

from clients import app, client_for, no_access_denied_rows  # noqa: F401 - fixtures
from services.lab_custodian import asset_maintenance, cleaning_schedules, it_assets, pc_distribution
from services.lab_custodian import equipment_disposal as rules
from services.lab_custodian import laboratories as labs
from services.lab_custodian import serviceable_life_items as life_items

USER = SimpleNamespace(id=None, full_name="ZZ Custodian")


@pytest.fixture
def world(app, monkeypatch):
    from database.connection import db
    with app.app_context(), app.test_request_context():
        if not rules.ready():
            pytest.skip("migrations/manual/44_condemned_equipment.sql was not run")
        monkeypatch.setattr(db.session, "commit", db.session.flush)
        try:
            yield db
        finally:
            db.session.rollback()


def _asset(db, number, description, condition="Good", left=5, **more):
    """An item whose serviceable life, as a PC, has `left` years left."""
    from database.models import ItAsset
    year = it_assets.today().year - it_assets.serviceable_life_years() + left
    asset = ItAsset(property_number=number, description=description, condition=condition, acquisition_year=year, **more)
    db.session.add(asset)
    db.session.flush()
    labs.forget_records()
    return asset


def _lab(db, *assets, name="ZZ Laboratory"):
    from database.models import Laboratory, LabStation
    lab = Laboratory(name=name, station_columns=[])
    db.session.add(lab)
    db.session.flush()
    for n, asset in enumerate(assets, 1):
        station = LabStation(lab=lab, name=str(n), position=n, details={})
        db.session.add(station)
        db.session.flush()
        labs.place_asset(asset, station, "system_unit", USER, log=False)
        asset.location = name
    db.session.flush()
    labs.forget_records()
    return lab


def _listed(number):
    return it_assets.assets_query(it_assets.list_filters({"q": number})).count()


def test_what_can_be_condemned(world):
    pc, printer = "CPU (ACER)", "PRINTER (EPSON)"
    for description, condition, left, reason in (
            (pc, "Good", 5, ""), (pc, "Good", 1, ""), (pc, "For Repair", 5, "For Repair"), (pc, "Good", 0, "End of Serviceable Life"),
            (pc, "", -2, "End of Serviceable Life"), (pc, "for repair", -2, "For Repair, End of Serviceable Life"),
            (printer, "For Repair", 5, "For Repair"), (printer, "Unserviceable", 5, "Unserviceable"), (printer, "Good", -9, ""), (printer, None, 5, "")):
        asset = _asset(world, "ZZ-C-1", description, condition, left)
        assert rules.reason_of(asset) == reason, (description, condition, left)
        world.session.delete(asset)
        world.session.flush()


def test_a_condemned_pc_leaves_everything_for_good(world):
    from database.models import AssetMaintenance
    old, good = _asset(world, "ZZ-C-1", "CPU (ACER)", left=-1), _asset(world, "ZZ-C-2", "CPU (ACER)")
    lab = _lab(world, old, good)
    cleaning_schedules.set_up(USER, {old.asset_id, good.asset_id})
    on = lambda: {a for (a,) in world.session.query(AssetMaintenance.asset_id).filter(AssetMaintenance.asset_id.in_([old.asset_id, good.asset_id]))}
    assert on() == {old.asset_id, good.asset_id} and _listed("ZZ-C-1") == 1
    # the good one is left out, whatever was sent
    assert rules.condemn({old.asset_id, good.asset_id}, USER) == [old]
    assert on() == {good.asset_id} and _listed("ZZ-C-1") == 0 and _listed("ZZ-C-2") == 1
    record = rules.of(old)
    assert (record.reason, record.previous_location, record.condemned_by_name) == ("End of Serviceable Life", "ZZ Laboratory, PC 1", "ZZ Custodian")
    assert old.station_id is None and old.location == pc_distribution.STORAGE and [s.name for s in lab.stations] == ["1", "2"]
    assert "ZZ-C-1" not in labs.asset_numbers_in_labs()
    # nothing takes it again: not the assignment of PCs, a PC's form or its maintenance
    assert old.asset_id not in {pc.asset.asset_id for pc in pc_distribution.unassigned()} | pc_distribution.waiting()
    assert labs.find_asset("ZZ-C-1") is None and not asset_maintenance.items_query(ids=[old.asset_id]).all()
    assert rules.condemn({old.asset_id}, USER) == []
    cleaning_schedules.set_up(USER, {old.asset_id})
    assert on() == {good.asset_id}
    assert [asset for _, asset in rules.condemned_query(rules.list_filters({"q": "ZZ-C-1"}))] == [old]
    assert rules.condemned_query(rules.list_filters({"q": "ZZ-C-1", "reason": "For Repair"})).count() == 0


def test_a_pc_named_by_its_serial_number(world):
    from database.models import Laboratory, LabStation
    asset = _asset(world, "ZZ-C-1", "CPU (ACER) SERIAL NO. ZZSNC0001", "For Repair")
    columns = [("c_property_number", "PROPERTY NUMBER"), ("c_issues", "ISSUES")]
    lab = Laboratory(name="ZZ File Lab", station_columns=labs.saved_columns(columns, {key for key, _ in columns}, "PC #"))
    station = LabStation(lab=lab, name="7", position=1, details={"c_property_number": "ZZSNC0001", "c_issues": "NO ISSUE"})
    world.session.add_all([lab, station])
    world.session.flush()
    labs.forget_records()
    assert "ZZ-C-1" in labs.asset_numbers_in_labs()
    rules.condemn({asset.asset_id}, USER)
    assert rules.of(asset).previous_location == "ZZ File Lab, PC 7" and station.details == {"c_issues": "NO ISSUE"}
    assert "ZZ-C-1" not in labs.asset_numbers_in_labs()


def _form(**changed):
    return rules.form_values({"assessed_on": it_assets.today().isoformat(), "assessed_by": " ZZ  Technician ", "findings": "Mainboard is burnt", "method": "Donation",
                              "approved_by": "", **changed})


def test_the_assessment_form(world):
    from datetime import timedelta
    good, tomorrow = _form(), (it_assets.today() + timedelta(days=1)).isoformat()
    assert good["assessed_by"] == "ZZ Technician" and rules.form_problems(good) == []
    for changed in ({"assessed_on": ""}, {"assessed_on": tomorrow}, {"assessed_on": "0026-01-01"}, {"assessed_by": " "}, {"findings": ""},
                    {"method": ""}, {"method": "Throw away"}, {"findings": "x" * 1001}, {"approved_by": "x" * 151}):
        assert len(rules.form_problems(_form(**changed))) == 1, changed
    broken, fine = _asset(world, "ZZ-C-1", "CPU (ACER)", "For Repair"), _asset(world, "ZZ-C-2", "CPU (ACER)")
    _lab(world, broken, fine)
    assert rules.to_assess([fine.asset_id, broken.asset_id]) == [(broken, "For Repair", "ZZ Laboratory, PC 1")]
    rules.condemn([broken.asset_id], USER, good)
    world.session.flush()
    world.session.expire_all()
    kept = rules.of(broken).assessment
    assert (kept["assessed_by"], kept["method"], "approved_by" in kept) == ("ZZ Technician", "Donation", False)


def test_an_item_that_is_not_a_pc_keeps_its_location(world):
    printer = _asset(world, "ZZ-C-3", "PRINTER (EPSON)", "For Repair", location="Registrar")
    rules.condemn({printer.asset_id}, USER)
    assert printer.location == "Registrar" == rules.of(printer).previous_location
    assert printer.asset_id not in life_items.members()


def test_the_pages(app, monkeypatch):
    from database.connection import db
    from database.models import ItAsset
    monkeypatch.setattr(db.session, "commit", db.session.flush)
    client = client_for(app, "Laboratory Custodian")
    with app.app_context():
        if not rules.ready():
            pytest.skip("migrations/manual/44_condemned_equipment.sql was not run")
        taken = db.session.query(ItAsset.asset_id).limit(1).scalar()
    page = client.get("/my/equipment-disposal")
    assert page.status_code == 200 and "Condemned Equipment" in page.get_data(as_text=True)
    assert client.get("/my/equipment-disposal/export").status_code == 200
    assert client.get("/my/equipment-disposal?reason=For+Repair%7C%7CUnserviceable&q=zz").status_code == 200
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', client.get("/account/profile").get_data(as_text=True))[1]
    assert client.post("/my/equipment-disposal/condemn", data={"asset": "0"}).status_code == 400  # no token
    sent = client.post("/my/equipment-disposal/condemn", data={"csrf_token": token, "asset": "999999999"})
    assert sent.status_code == 302 and sent.headers["Location"].endswith("/my/it-assets")
    assert client.post(f"/my/equipment-disposal/{taken or 1}/restore", data={"csrf_token": token}).status_code == 404  # condemning is final
    for other in ("Procurement Officer", "Supply and Property Officer"):
        assert client_for(app, other).get("/my/equipment-disposal").status_code in (302, 403, 404)


def test_before_the_script_is_run(app, monkeypatch):
    monkeypatch.setattr(rules, "ready", lambda: False)
    client = client_for(app, "Laboratory Custodian")
    for path in ("/my/equipment-disposal", "/my/equipment-disposal/export", "/my/it-assets/all", "/my/maintenance"):
        page = client.get(path)
        assert page.status_code == 200 and b"/equipment-disposal/condemn" not in page.data, path
