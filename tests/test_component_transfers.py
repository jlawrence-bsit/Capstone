"""Transferring components of a PC on their own (services/lab_custodian/component_transfers.py).
Run against the configured database inside transactions that are rolled back: nothing is kept."""
import re

import pytest
from werkzeug.datastructures import MultiDict

from clients import app, client_for  # noqa: F401 - fixtures
from services.lab_custodian import component_transfers as parts, equipment_transfers as rules, laboratories as labs, transfer_proof
from test_equipment_transfers import USER, _asset, _form, _lab, world  # noqa: F401 - fixture


def _offer(pc):
    lab, items = rules.items_at([pc.station_id])
    return parts.offer(items, lab)


def _values(to, pc, *keys, **more):
    return {**_form(to), "parts": list(keys), "to_pc": pc, **more}


def _send(pc, *args):
    values, found = _values(*args), _offer(pc)
    assert parts.form_problems(values, found, pc.station.lab) == []
    return parts.transfer(pc.station_id, pc.station.lab_id, values, USER)


def _status(pc, key):
    return labs.component(pc.station, key)["status"]


def test_a_component_goes_to_a_pc_without_a_working_one(world):  # noqa: F811
    (one, (pc, near)), (two, (far, full)) = _lab(world, "ZZ Lab 1", 2), _lab(world, "ZZ Lab 2", 2)
    labs.apply_statuses(far.station, {"mouse": "Missing", "monitor": "Not Working"}, USER, issues={"monitor": "No display"})
    world.session.flush()
    labs.forget_records()
    found = _offer(pc)
    assert "system_unit" not in {part["key"] for part in found.parts} and found.asset is pc
    here = parts.receivers(found)
    assert here["ZZ Lab 2"] == [["1", {"mouse": "Missing", "monitor": "Not Working"}]] and here["ZZ Lab 1"] == []
    report, receiver = _send(pc, two, "PC 1", "mouse", "monitor")
    assert receiver is far.station and (_status(pc, "mouse"), _status(far, "mouse"), _status(far, "monitor")) == ("Missing", "Working", "Working")
    assert labs.pc_status(pc.station) == "Incomplete" and labs.pc_status(far.station) == "Complete" and pc.station.lab is one
    assert [(i.property_number, i.description, i.condition, i.from_pc, i.to_pc) for i in report.items] == [
        ("ZZ Lab 1-1", "Monitor (component of PC 1)", "Working", "1", "1"), ("ZZ Lab 1-1", "Mouse (component of PC 1)", "Working", "1", "1")]
    assert (report.from_place, report.to_place) == ("ZZ Lab 1", "ZZ Lab 2")
    assert rules.item_names()[report.transfer_id] == {"Monitor": 1, "Mouse": 1}
    assert report in rules.transfers_query(rules.list_filters({"item": "Mouse"})).all() and report not in rules.transfers_query(rules.list_filters({"item": "Keyboard"})).all()
    # within the same laboratory, and its issue goes with it
    labs.apply_statuses(near.station, {"keyboard": "Not Working"}, USER, issues={"keyboard": "Stuck keys"})
    labs.apply_statuses(pc.station, {"keyboard": "Missing"}, USER)
    report, _ = _send(near, one, "1", "keyboard")
    assert labs.component(pc.station, "keyboard")["issue"] == "Stuck keys" and report.items[0].condition == "Not Working (Stuck keys)"


def test_the_system_unit_goes_with_its_internal_parts_and_what_is_ticked(world):  # noqa: F811
    (one, (pc, _)), (two, _) = _lab(world, "ZZ Lab 1", 2), _lab(world, "ZZ Lab 2", 1)
    labs.apply_statuses(pc.station, {"part_fan": "Not Working", "ups": "Not Applicable", "mouse": "Not Working"}, USER, issues={"part_fan": "Noisy", "mouse": "No click"})
    world.session.flush()
    left, found = pc.station, _offer(pc)
    values = parts.form_values(MultiDict([("part", "system_unit"), ("part", "mouse")]), found)
    assert values["parts"][0] == "system_unit" and {"mouse", "part_fan", "part_memory"} <= set(values["parts"]) and "monitor" not in values["parts"]
    say = lambda to: " ".join(parts.form_problems({**_form(to), **values}, found, one))
    assert say(two) == "" and "already in ZZ Lab 1" in say(one)
    report, receiver = parts.transfer(pc.station_id, one.lab_id, {**_form(two), **values}, USER)
    assert receiver is pc.station and (receiver.lab, receiver.name) == (two, "2") and labs.vacant(left)
    assert [(i.description, i.from_pc, i.to_pc) for i in report.items] == [("CPU (ACER)", "1", "2"), ("Mouse (component of PC 1)", "1", "2")]
    assert [_status(pc, key) for key in ("mouse", "monitor", "keyboard", "cable_power", "ups", "part_fan", "part_memory")] == [
        "Not Working", "Missing", "Missing", "Missing", "Not Applicable", "Not Working", "Working"]
    assert labs.component(pc.station, "mouse")["issue"] == "No click"
    report, receiver = parts.transfer(pc.station_id, two.lab_id, {**_form("Storage Room"), "parts": ["system_unit"], "to_pc": ""}, USER)
    assert receiver is None and pc.station is None and len(report.items) == 1


def test_to_a_place_that_is_no_laboratory(world):  # noqa: F811
    _, (pc,) = _lab(world, "ZZ Lab 1", 1)
    pc.condition = "GC"
    world.session.flush()
    report, receiver = _send(pc, "Storage Room", "", "part_memory", "cable_power")
    assert receiver is None and report.to_place == "Storage Room" and [i.to_pc for i in report.items] == [None, None]
    assert pc.condition == "For Repair" and pc.station_id and pc.location == "ZZ Lab 1"  # an internal part is missing; the PC stays
    assert _send(pc, "IT OFFICE", "", "mouse")[0].to_place == "IT Office"


def test_what_cannot_be_transferred(world):  # noqa: F811
    (one, (pc, other)), (two, _) = _lab(world, "ZZ Lab 1", 2), _lab(world, "ZZ Lab 2", 1)
    monitor = _asset(world, "ZZ-MON", "MONITOR (ACER)")
    labs.place_asset(monitor, pc.station, "monitor", USER, log=False)
    labs.apply_statuses(pc.station, {"ups": "Not Applicable", "mouse": "Missing"}, USER)
    world.session.flush()
    found = _offer(pc)
    assert not {"monitor", "ups", "mouse"} & {part["key"] for part in found.parts}  # an item of its own, or not there
    assert parts.form_values(MultiDict([("part", "ups"), ("part", "keyboard"), ("to_pc", " 3 ")]), found) == {"parts": ["keyboard"], "to_pc": "3"}
    say = lambda *args: " ".join(parts.form_problems(_values(*args), found, one))
    for args, problem in (((two, "1"), "at least one component"), ((two, "", "keyboard"), "Select the PC"), ((two, "9", "keyboard"), "no PC 9 in ZZ Lab 2"),
                          ((one, "1", "keyboard"), "already at PC 1"), ((two, "1", "keyboard"), "already has a working one"), (("", "", "keyboard"), "Select or enter where")):
        assert problem in say(*args), args
    lab, items = rules.items_at([pc.station_id, other.station_id])
    assert parts.offer(items, lab) is None  # several PCs: only as a whole
    with pytest.raises(rules.TransferError):  # taken meanwhile
        parts.transfer(pc.station_id, one.lab_id, _values("Storage Room", "", "mouse"), USER)


def test_the_form(app):  # noqa: F811
    from database.connection import db
    from database.models import EquipmentTransfer, ItAsset, Laboratory
    client = client_for(app, "Laboratory Custodian")
    with app.app_context():
        if not rules.ready():
            pytest.skip("migrations/manual/45_equipment_transfers.sql was not run")
        one, pcs = _lab(db, "ZZ Part Lab 1", 2)
        labs.apply_statuses(pcs[1].station, {"mouse": "Missing"}, USER)
        one_id, pc_id, station_id, other_id = one.lab_id, pcs[0].asset_id, pcs[0].station_id, pcs[1].station_id
        db.session.commit()
    try:
        form = client.get(f"/my/transfer-report/new?pc={station_id}").get_data(as_text=True)
        assert "Components Only" in form and 'name="part" value="mouse"' in form and '["2", {"mouse": "Missing"}]' in form
        assert form.index("sec-items") < form.index("sec-transfer")
        assert "Components Only" not in client.get(f"/my/transfer-report/new?pc={station_id}&pc={other_id}").get_data(as_text=True)
        sent = {"csrf_token": re.search(r'name="csrf_token"[^>]*value="([^"]+)"', form)[1], "asset": pc_id, "from_lab": one_id, "what": "parts", "part": "mouse",
                **_form("ZZ Part Lab 1"), "to_pc": "2"}
        # the button of one component: the list of components, with that one ticked
        for path in (f"/my/laboratories/stations/{station_id}/view", f"/my/laboratories/stations/{station_id}"):
            page = client.get(path).get_data(as_text=True)
            assert f"opened=station&amp;pc={station_id}&amp;only=mouse" in page and "only=system_unit" in page
        page = client.get(f"/my/laboratories/stations/{other_id}/view").get_data(as_text=True)
        assert "only=mouse" not in page and "only=keyboard" in page  # a missing one is not there
        alone = client.get(f"/my/transfer-report/new?opened=station&pc={station_id}&only=mouse").get_data(as_text=True)
        ticked = lambda page: re.findall(r'name="part" value="(\w+)"[^>]* checked', page)
        assert "Components to Transfer" in alone and ticked(alone) == ["mouse"] and "Whole PC" not in alone and 'value="keyboard"' in alone
        assert re.findall(r'<h3 id="sec-[^"]+">([^<]+)</h3>', alone) == ["PC Details", "Components to Transfer", "Transfer Details", "Accountability", *(["Proof of Transfer"] if transfer_proof.ready() else [])]
        assert alone.count("ZZ Part Lab 1-1") == 1 and "Ana Cruz" not in alone  # the PC it comes from
        offered = re.search(r"""name="released_by"[^>]*data-choices='([^']+)'""", alone)[1]
        assert offered.count("false") == 1 and '"Laboratory Custodian"' in offered  # only the custodian releases it
        unit = ticked(client.get(f"/my/transfer-report/new?opened=station&pc={station_id}&only=system_unit").get_data(as_text=True))
        assert unit[0] == "system_unit" and "part_memory" in unit and "mouse" not in unit
        assert f"/my/laboratories/stations/{station_id}/view" in alone
        gone = client.get(f"/my/transfer-report/new?opened=station&pc={other_id}&only=mouse")
        assert gone.status_code == 302 and gone.headers["Location"].endswith(f"/stations/{other_id}/view")
        sent.update(only="mouse", opened="station")
        bad = client.post("/my/transfer-report/new", data={**sent, "to_pc": ""})
        assert bad.status_code == 400 and "Select the PC that receives" in bad.get_data(as_text=True) and ticked(bad.get_data(as_text=True)) == ["mouse"]
        done = client.post("/my/transfer-report/new", data=sent)
        assert done.status_code == 302 and re.search(r"/my/transfer-report/\d+$", done.headers["Location"])
        for path in ("", "/print"):
            assert "Mouse (component of PC 1)" in re.sub(r"\s+", " ", client.get(done.headers["Location"] + path).get_data(as_text=True))
        assert client.get("/my/transfer-report?q=ZZ+Part").status_code == client.get("/my/transfer-report/export?q=ZZ+Part").status_code == 200
        again = client.post("/my/transfer-report/new", data=sent)  # the same form sent twice
        assert again.status_code == 400 and "Select at least one component." in again.get_data(as_text=True)
        with app.app_context():
            assert EquipmentTransfer.query.filter_by(from_place="ZZ Part Lab 1").count() == 1
    finally:
        with app.app_context():
            db.session.rollback()
            for found in (EquipmentTransfer.query.filter(EquipmentTransfer.from_place.like("ZZ Part%")), ItAsset.query.filter(ItAsset.property_number.like("ZZ Part%")),
                          Laboratory.query.filter(Laboratory.name.like("ZZ Part%"))):
                for row in found.all():
                    db.session.delete(row)
            db.session.commit()
