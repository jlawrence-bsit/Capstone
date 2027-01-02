"""Transfer Report (services/lab_custodian/equipment_transfers.py): where equipment can go, what moves with it, and the report that is kept.
Run against the configured database inside transactions that are rolled back: nothing is kept."""

import re
from types import SimpleNamespace

import pytest

from clients import app, client_for, no_access_denied_rows  # noqa: F401 - fixtures
from services.lab_custodian import equipment_transfers as rules
from services.lab_custodian import it_assets, pc_distribution
from services.lab_custodian import laboratories as labs

USER = SimpleNamespace(id=None, full_name="ZZ Custodian")


@pytest.fixture
def world(app, monkeypatch):
    from database.connection import db
    with app.app_context(), app.test_request_context():
        if not rules.ready():
            pytest.skip("migrations/manual/45_equipment_transfers.sql was not run")
        monkeypatch.setattr(db.session, "commit", db.session.flush)
        try:
            yield db
        finally:
            db.session.rollback()


def _asset(db, number, description="CPU (ACER)", **more):
    from database.models import ItAsset
    asset = ItAsset(property_number=number, description=description, condition="Good", acquisition_year=2024, accountable_person="Ana Cruz", **more)
    db.session.add(asset)
    db.session.flush()
    return asset


def _lab(db, name, count=0, description="CPU (ACER)"):
    """A laboratory with `count` PCs: (it, its PCs)."""
    from database.models import Laboratory, LabStation
    lab, pcs = Laboratory(name=name, station_columns=[]), []
    db.session.add(lab)
    db.session.flush()
    for n in range(1, count + 1):
        station = LabStation(lab=lab, name=str(n), position=n, details={})
        db.session.add(station)
        db.session.flush()
        pcs.append(_asset(db, f"{name}-{n}", description, location=name))
        labs.place_asset(pcs[-1], station, "system_unit", USER, log=False)
    db.session.flush()
    labs.forget_records()
    return lab, pcs


def _form(to, **more):
    return {"transferred_on": it_assets.today().isoformat(), "to": getattr(to, "name", to), "released_by": "Ana Cruz", "received_by": "Ben Reyes",
            "approved_by": "", "reason": "More PCs needed", **more}


def _choices(lab, *pcs):
    return {place.name: place.fits for place in rules.destinations(rules.items_of([a.asset_id for a in pcs], lab.lab_id)[1], lab)}


def test_a_pc_goes_to_the_next_number_of_the_other_laboratory(world):
    one, (pc, stays) = _lab(world, "ZZ Lab 1", 2)
    two, _ = _lab(world, "ZZ Lab 2", 3)
    monitor = _asset(world, "ZZ-MON", "MONITOR (ACER)")
    labs.place_asset(monitor, pc.station, "monitor", USER, log=False)
    world.session.flush()
    left = pc.station
    lab, items = rules.items_at([left.station_id])
    assert lab is one and [item.asset for item in items] == [pc, monitor]
    report = rules.transfer([pc.asset_id, monitor.asset_id], one.lab_id, _form(two), USER)
    assert (pc.station.lab, pc.station.name, monitor.station) == (two, "4", pc.station) and monitor.station_slot == "monitor"
    assert pc.location == monitor.location == "ZZ Lab 2" and pc.accountable_person == "Ana Cruz" and stays.station.lab is one
    assert pc_distribution.MARK not in pc.station.details
    assert re.fullmatch(rf"PTR-{it_assets.today().year}-\d{{2,}}", report.report_number)
    assert (report.from_place, report.to_place, report.received_by, report.approved_by) == ("ZZ Lab 1", "ZZ Lab 2", "Ben Reyes", None)
    assert [(i.property_number, i.from_pc, i.to_pc, i.accountable_person, i.condition) for i in report.items] == [
        ("ZZ Lab 1-1", "1", "4", "Ana Cruz", "Good"), ("ZZ-MON", "1", "4", "Ana Cruz", "Good")]
    assert (labs.pc_count(one), labs.pc_count(two)) == (1, 4)  # a vacant number is not a PC
    assert {lab.name: n for lab, n in labs.labs_query(labs.list_filters({"q": "ZZ Lab"}))} == {"ZZ Lab 1": 1, "ZZ Lab 2": 4}
    # the number it left is free, and is the first one taken
    back = rules.transfer([pc.asset_id], two.lab_id, _form(one), USER)
    assert pc.station is left and back.items[0].to_pc == "1" and int(back.report_number.split("-")[2]) == int(report.report_number.split("-")[2]) + 1
    assert monitor.station.lab is two  # only what was chosen
    # the report stays as it was
    pc.condition = "For Repair"
    assert report.items[0].condition == "Good"


def test_an_item_on_its_own_goes_to_the_first_pc_without_one(world):
    one, (pc,) = _lab(world, "ZZ Lab 1", 1)
    two, others = _lab(world, "ZZ Lab 2", 2)
    first, second = _asset(world, "ZZ-M1", "MONITOR (ACER)"), _asset(world, "ZZ-M2", "MONITOR (ACER)")
    labs.place_asset(first, others[0].station, "monitor", USER, log=False)
    labs.place_asset(second, pc.station, "monitor", USER, log=False)
    world.session.flush()
    rules.transfer([second.asset_id], one.lab_id, _form(two), USER)
    assert second.station is others[1].station and pc.station.lab is one
    third = _asset(world, "ZZ-M3", "MONITOR (ACER)")
    labs.place_asset(third, pc.station, "monitor", USER, log=False)
    world.session.flush()
    with pytest.raises(rules.TransferError, match="already has a Monitor"):
        rules.transfer([third.asset_id], one.lab_id, _form(two), USER)


def test_to_the_storage_room(world):
    one, (pc, _) = _lab(world, "ZZ Lab 1", 2)
    report = rules.transfer([pc.asset_id], one.lab_id, _form(rules.STORAGE), USER)
    world.session.flush()
    assert pc.station_id is None and pc.location == report.to_place == "Storage Room" and report.items[0].to_pc is None
    # a person took it out: it is not offered for assignment, but can be chosen for a new laboratory
    assert pc.asset_id not in pc_distribution.waiting() and pc.asset_id in {found.asset.asset_id for found in pc_distribution.unassigned()}


def test_to_a_typed_place(world):
    """A place that is no laboratory: the equipment leaves its laboratory, as for the Storage Room."""
    (one, (pc, _)), (two, _) = _lab(world, "ZZ Lab 1", 2), _lab(world, "ZZ Lab 2", 1)
    number = pc.station.name
    report = rules.transfer([pc.asset_id], one.lab_id, _form("FACULTY ROOM"), USER)
    world.session.flush()
    assert pc.station_id is None and pc.location == report.to_place == "Faculty Room" and (report.items[0].from_pc, report.items[0].to_pc) == (number, None)
    assert pc.asset_id not in pc_distribution.waiting() and labs.pc_count(one) == 1
    # a number is the name of a room, never the id of a laboratory
    assert rules.place_of(str(two.lab_id), [rules.Place(two.name, "", True, two)]).lab is None


def test_the_status_on_the_form(world):
    one, (pc, other) = _lab(world, "ZZ Lab 1", 2)
    monitor = _asset(world, "ZZ-MON", "MONITOR (ACER)")
    labs.place_asset(monitor, pc.station, "monitor", USER, log=False)
    pc.station.details = {labs.STATUS: {"keyboard": "Missing"}}
    world.session.flush()
    lab, items = rules.items_at([pc.station_id, other.station_id])
    assert rules.statuses(items, lab) == {pc.asset_id: ("Incomplete", 3, [("Keyboard", "Missing")]), monitor.asset_id: ("Working", 1, []),
                                          other.asset_id: ("Complete", 1, [])}


def test_where_equipment_can_go(world, monkeypatch):
    monkeypatch.setattr(pc_distribution, "CAPACITY", 3)
    one, pcs = _lab(world, "ZZ Lab 1", 2)
    full, room, empty = _lab(world, "ZZ Lab 2", 3)[0], _lab(world, "ZZ Lab 3", 2)[0], _lab(world, "ZZ Lab 4")[0]
    mac, (imac, _) = _lab(world, "ZZ Mac Laboratory", 2, "IMAC (APPLE)")
    found = _choices(one, pcs[0])
    assert one.name not in found and found[rules.STORAGE]
    assert [found[lab.name] for lab in (full, room, empty, mac)] == [True, True, True, False]
    assert [_choices(one, *pcs)[lab.name] for lab in (full, room, empty)] == [True, True, True]
    assert [_choices(mac, imac)[lab.name] for lab in (one, room, empty)] == [False, False, True]
    with pytest.raises(rules.TransferError):
        rules.transfer([pcs[0].asset_id], one.lab_id, _form(mac), USER)
    # the limit of the automatic assignment does not stop a person, and the assignment does not add more there
    rules.transfer([pcs[0].asset_id], one.lab_id, _form(full), USER)
    assert pcs[0].station.name == "4" and pc_distribution.share_out(1, [4, 1], 3, 2)[0] == [0, 1]


def test_moved_since_the_form_was_opened(world):
    (one, (pc,)), (two, _) = _lab(world, "ZZ Lab 1", 1), _lab(world, "ZZ Lab 2", 1)
    rules.transfer([pc.asset_id], one.lab_id, _form(two), USER)
    with pytest.raises(rules.TransferError):
        rules.transfer([pc.asset_id], one.lab_id, _form(rules.STORAGE), USER)


def test_a_pc_named_by_its_serial_number(world):
    from database.models import Laboratory, LabStation
    pc = _asset(world, "ZZ-T-1", "CPU (ACER) SERIAL NO. ZZSNT0001")
    columns = [("c_property_number", "PROPERTY NUMBER"), ("c_issues", "ISSUES")]
    lab = Laboratory(name="ZZ File Lab", station_columns=labs.saved_columns(columns, {key for key, _ in columns}, "PC #"))
    station = LabStation(lab=lab, name="7", position=1, details={"c_property_number": "ZZSNT0001", "c_issues": "NO ISSUE"})
    world.session.add_all([lab, station])
    world.session.flush()
    two, _ = _lab(world, "ZZ Lab 2", 1)
    assert rules.transferable(lab) == {station.station_id} and rules.can_transfer(station)
    rules.transfer([pc.asset_id], lab.lab_id, _form(two), USER)
    assert pc.station.lab is two and station.details == {"c_issues": "NO ISSUE"} and not rules.transferable(lab)
    rules.transfer([pc.asset_id], two.lab_id, _form(lab), USER)
    place = labs.places(["ZZ-T-1"])["ZZ-T-1"]
    assert len(place) == 1 and place[0][0] is lab and pc.station_id is None


def test_what_the_form_needs(world):
    choices = [rules.Place("Laboratory 1", "3 PCs", True, None), rules.Place("Laboratory 2", "40 PCs, full", False, None)]
    say = lambda **more: " ".join(rules.form_problems(rules.form_values(_form(**{"to": "Laboratory 1", **more})), choices, SimpleNamespace(name="Laboratory 3")))
    assert say() == "" == say(to="Faculty Room")
    for more, problem in (({"to": "lab 2"}, "cannot go to Laboratory 2 (40 PCs, full)"), ({"to": " "}, "Select or enter where"),
                          ({"to": "-"}, "Select or enter where"), ({"to": "x" * 151}, "at most 150"), ({"to": "LAB 3"}, "already in Laboratory 3"), ({"received_by": " "}, "Enter Received By"),
                          ({"released_by": ""}, "Enter Released By"), ({"reason": ""}, "Enter Reason"), ({"transferred_on": "2999-01-01"}, "future"),
                          ({"transferred_on": "x"}, "Choose the date"), ({"received_by": "x" * 151}, "at most 150")):
        assert problem in say(**more), more


def test_the_list(world):
    (one, pcs), (two, _) = _lab(world, "ZZ Lab 1", 2), _lab(world, "ZZ Lab 2", 1)
    first = rules.transfer([pcs[0].asset_id], one.lab_id, _form(two), USER)
    second = rules.transfer([pcs[1].asset_id], one.lab_id, _form(rules.STORAGE), USER)
    found = lambda **args: [t for t in rules.transfers_query(rules.list_filters(args)) if t in (first, second)]
    assert found(q="ZZ") == [second, first] and found(q="ZZ Lab 1-1") == [first] and found(q=second.report_number) == [second]
    assert found(location="ZZ Lab 2") == [first] and found(location="ZZ Lab 2||Storage Room") == [second, first]
    assert found(q="ZZ", to="2001-01-01") == []
    # what was transferred: its kind, as a filter and as a word to search for
    assert rules.item_names()[second.transfer_id] == {"Windows PC": 1}
    assert second in found(item="Windows PC") and second not in found(item="Mac PC") and second in found(item="Mac PC||Windows PC") and second in found(q="windows")
    assert "Windows PC" in [name for name, *_ in rules.filter_options(rules.list_filters({}))["item"]]
    assert {name for name, *_ in rules.filter_options(rules.list_filters({}))["location"]} >= {"", "ZZ Lab 1", "ZZ Lab 2", "Storage Room"}


def test_the_pages(app, monkeypatch):
    """A transfer from the laboratory's page to the signed form, as the custodian does it. Everything is deleted again."""
    from database.connection import db
    from database.models import EquipmentTransfer, ItAsset, Laboratory
    client = client_for(app, "Laboratory Custodian")
    with app.app_context():
        if not rules.ready():
            pytest.skip("migrations/manual/45_equipment_transfers.sql was not run")
        (one, pcs), (two, _) = _lab(db, "ZZ Page Lab 1", 2), _lab(db, "ZZ Page Lab 2", 1)
        one_id, two_id, pc_id, station_id = one.lab_id, two.lab_id, pcs[0].asset_id, pcs[0].station_id
        db.session.commit()
    try:
        page = client.get(f"/my/laboratories/{one_id}").get_data(as_text=True)
        assert f"/my/transfer-report/new?pc={station_id}" in page and 'name="pc"' in page
        assert f"/my/transfer-report/new?pc={station_id}" in client.get(f"/my/laboratories/stations/{station_id}/view").get_data(as_text=True)
        assert "opened=item" in client.get(f"/my/it-assets/{pc_id}").get_data(as_text=True)
        form = client.get(f"/my/transfer-report/new?pc={station_id}").get_data(as_text=True)
        assert "ZZ Page Lab 1-1" in form and "ZZ Page Lab 1-2" not in form and '["ZZ Page Lab 2", "1 PC", false]' in form
        assert re.findall(r"<th[^>]*>([^<]+)</th>", form) == ["PC", "Property Number", "Description", "Condition", "Status"] and "Complete" in form.split("sec-items")[-1]
        sent = {"csrf_token": re.search(r'name="csrf_token"[^>]*value="([^"]+)"', form)[1], "asset": pc_id, "from_lab": one_id, **_form("zz page laboratory 2")}
        bad = client.post("/my/transfer-report/new", data={**sent, "received_by": ""})
        assert bad.status_code == 400 and "Enter Received By" in bad.get_data(as_text=True)
        done = client.post("/my/transfer-report/new", data=sent)
        assert done.status_code == 302 and re.search(r"/my/transfer-report/\d+$", done.headers["Location"])
        report = client.get(done.headers["Location"]).get_data(as_text=True)
        assert "Ben Reyes" in report and "ZZ Page Lab 1-1" in report and "Accountability Form" in report
        printed = client.get(done.headers["Location"] + "/print").get_data(as_text=True)
        assert "Property Transfer Report" in printed and "Received by" in printed and "Prepared by" not in printed
        listed = client.get("/my/transfer-report?q=ZZ+Page").get_data(as_text=True)
        assert re.findall(r"<th[^>]*>([^<]+)</th>", listed) == ["Property Number", "Items Transferred", "From", "To", "Date Transferred", "Received By"]
        assert "ZZ Page Lab 1-1" in listed and "PTR-" not in listed and "All Items" in listed and ">Windows PC</div>" in listed
        assert client.get("/my/transfer-report/export?q=ZZ+Page").status_code == 200
        again = client.post("/my/transfer-report/new", data=sent)  # the same form sent twice
        assert again.status_code == 302 and again.headers["Location"].endswith(f"/my/laboratories/{one_id}")
        assert client.get("/my/transfer-report/999999999").status_code == 404
        for other in ("Procurement Officer", "Supply and Property Officer"):
            assert client_for(app, other).get("/my/transfer-report").status_code in (302, 403, 404)
    finally:
        with app.app_context():
            db.session.rollback()
            for found in (EquipmentTransfer.query.filter(EquipmentTransfer.from_place.like("ZZ Page%")), ItAsset.query.filter(ItAsset.property_number.like("ZZ Page%")),
                          Laboratory.query.filter(Laboratory.name.like("ZZ Page%"))):
                for row in found.all():
                    db.session.delete(row)
            db.session.commit()


def test_before_the_script_is_run(app, monkeypatch):
    monkeypatch.setattr(rules, "ready", lambda: False)
    client = client_for(app, "Laboratory Custodian")
    for path in ("/my/transfer-report", "/my/transfer-report/export", "/my/laboratories"):
        page = client.get(path)
        assert page.status_code == 200 and b"/transfer-report/new" not in page.data, path
    assert client.get("/my/transfer-report/new?pc=1").status_code == 302
