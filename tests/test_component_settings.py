"""The list of components of the PCs (services/lab_custodian/pc_components.py): adding, removing and bringing back.
Run against the configured database inside transactions that are rolled back: nothing is kept."""
import re

import pytest

from clients import app, client_for  # noqa: F401 - fixtures
from services.lab_custodian import laboratories as labs, pc_components
from test_equipment_transfers import USER, _asset, _lab, world  # noqa: F401 - fixture


@pytest.fixture
def settings(world):  # noqa: F811
    from database.models import PcComponent
    if not pc_components.ready():
        pytest.skip("migrations/manual/47_pc_components.sql was not run")
    PcComponent.query.delete()
    labs.forget_records()
    yield world
    pc_components.forget()


def _names(lab):
    return [label for _, label in labs.components_of(lab)]


def test_an_added_component_is_one_of_every_pc(settings):
    lab, (pc,) = _lab(settings, "ZZ Lab 1", 1)
    assert pc_components.add("Main Components", "HEADSET", USER) == ("Headset", "Main Components")
    pc_components.add("Cables", "lan cable", USER)
    parts = labs.components_of(lab)
    names, key = [label for _, label in parts], next(key for key, label in parts if label == "Headset")
    assert names[:6] == ["System Unit", "Monitor", "Keyboard", "Mouse", "UPS", "Headset"] and names[-1] == "LAN Cable"
    grouped = {group: [p["key"] for p in found] for group, found in labs.part_groups([{"key": k} for k, _ in parts])}
    assert grouped["Main Components"][-1] == key and len(grouped["Cables"]) == 4
    assert labs.component(pc.station, key)["status"] == "Working" and labs.pc_status(pc.station) == "Complete"  # filled in by itself
    assert labs.status_choices(key) == labs.STATUSES and labs.status_choices(parts[-1][0]) == ("Working", "Not Working", "Missing", "Not Applicable")
    assert labs.apply_statuses(pc.station, {key: "Missing"}, USER) == 1 and labs.pc_status(pc.station) == "Incomplete"
    assert labs.part_issues(pc.station, parts) == [("Headset", "Missing")] and labs.label_of(lab, key) == "Headset"
    # taken off the list, it does not count any more; added again, it is as it was
    assert pc_components.remove(key, USER) == "Headset" and "Headset" not in _names(lab) and labs.pc_status(pc.station) == "Complete"
    pc_components.add("Internal Parts", "headset", USER)
    assert dict(labs.components_of(lab))[key] == "Headset" and labs.pc_status(pc.station) == "Incomplete"


def test_a_usual_component_can_be_removed_and_comes_back(settings):
    lab, (pc,) = _lab(settings, "ZZ Lab 1", 1)
    usual = _names(lab)
    labs.apply_statuses(pc.station, {"ups": "Missing"}, USER)
    assert pc_components.remove("ups", USER) == "UPS" and _names(lab) == [name for name in usual if name != "UPS"]
    assert labs.pc_status(pc.station) == "Complete" and pc_components.remove("ups", USER) is None
    assert pc_components.add("Cables", "ups", USER) == ("UPS", "Main Components") and _names(lab) == usual  # where it belongs
    assert labs.pc_status(pc.station) == "Incomplete"
    assert pc_components.remove("system_unit", USER) is None  # the PC itself
    monitor = _asset(settings, "ZZ-MON", "MONITOR (ACER)")
    labs.place_asset(monitor, pc.station, "monitor", USER, log=False)
    settings.session.flush()
    with pytest.raises(pc_components.ComponentError, match="recorded as the Monitor"):
        pc_components.remove("monitor", USER)


def test_the_condition_follows_the_internal_parts_of_the_list(settings):
    _, (pc,) = _lab(settings, "ZZ Lab 1", 1)
    pc.condition = "GC"
    settings.session.flush()
    labs.apply_statuses(pc.station, {"part_fan": "Missing"}, USER)
    assert pc.condition == "For Repair"
    pc_components.remove("part_fan", USER)
    assert pc.condition == "GC"
    pc_components.add("Internal Parts", "Cooling Fan", USER)
    assert pc.condition == "For Repair"
    labs.apply_statuses(pc.station, {"part_fan": "Working"}, USER)
    pc_components.add("Internal Parts", "WiFi Adapter", USER)
    key = pc_components.groups()["Internal Parts"][-1][0]
    labs.apply_statuses(pc.station, {key: "Not Working"}, USER, issues={key: "No signal"})
    assert pc.condition == "For Repair"
    for key, _ in list(pc_components.groups()["Internal Parts"]):  # none left: nothing decides it
        pc_components.remove(key, USER)
    assert pc.condition == "GC" and "Internal Parts" not in dict(labs.part_groups([{"key": k} for k, _ in labs.components_of(pc.station.lab)]))


def test_the_names(settings):
    for typed, wrong in (("", "Enter"), ("x" * 41, "at most 40"), ("<b>", "letters and numbers"), ("mouse", "already in the list"), ("power-cable", "already")):
        with pytest.raises(pc_components.ComponentError, match=wrong):
            pc_components.add("Cables", typed, USER)
    with pytest.raises(pc_components.ComponentError, match="groups"):
        pc_components.add("Other", "Headset", USER)


def test_the_page(app):  # noqa: F811
    from database.connection import db
    from database.models import PcComponent
    client = client_for(app, "Laboratory Custodian")
    with app.app_context():
        if not pc_components.ready():
            pytest.skip("migrations/manual/47_pc_components.sql was not run")
    url = "/my/laboratories/components"
    page = client.get(url).get_data(as_text=True)
    assert url in client.get("/my/laboratories").get_data(as_text=True)
    sent = {"csrf_token": re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page)[1]}
    try:
        assert client.post(url, data={**sent, "group": "Cables", "name": "zz test cable"}).status_code == 302
        pc_components.forget()
        page = client.get(url).get_data(as_text=True)
        key = re.search(r'component-delete-(added_\d+)', page)[1]
        bad = client.post(url, data={**sent, "group": "Cables", "name": "ZZ Test Cable"})
        assert bad.status_code == 400 and "already in the list" in bad.get_data(as_text=True)
        assert client.post(f"{url}/delete", data={**sent, "component": key}).status_code == 302
        pc_components.forget()
        assert key not in client.get(url).get_data(as_text=True)
        assert client_for(app, "Procurement Officer").get(url).status_code in (302, 403, 404)
    finally:
        with app.app_context():
            db.session.rollback()
            PcComponent.query.filter(PcComponent.name.ilike("zz test%")).delete()
            db.session.commit()
            pc_components.forget()


def test_before_the_script_is_run(app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pc_components, "ready", lambda: False)
    client = client_for(app, "Laboratory Custodian")
    assert "/my/laboratories/components" not in client.get("/my/laboratories").get_data(as_text=True)
    assert client.get("/my/laboratories/components").status_code == 302
