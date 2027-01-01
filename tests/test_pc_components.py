"""The components of a PC have a status, not an item picked for each (services/lab_custodian/laboratories.py component, pc_status).
Run against the configured database inside transactions that are rolled back: nothing is kept."""
from clients import app  # noqa: F401 - fixture
from services.lab_custodian import equipment_disposal, equipment_transfers, laboratories as labs, pc_distribution
from test_equipment_transfers import USER, _asset, _form, _lab, world  # noqa: F401 - fixture

WELL = {"monitor": "Working", "keyboard": "Working", "mouse": "Working", "ups": "Not Applicable"}


def _state(lab):
    labs.forget_records()
    return {name for name, found in labs.lab_states().items() if lab.lab_id in found}


def test_the_status_of_a_pc_follows_its_components(world):  # noqa: F811
    lab, (pc,) = _lab(world, "ZZ Lab 1", 1)
    station = pc.station
    pc.condition = "Good"
    assert labs.component(station, "system_unit") == {"item": pc, "status": "Working", "state": 1, "fixed": True}
    assert labs.pc_status(station) == "Not Checked"
    assert labs.apply_statuses(station, WELL, USER) == 4 and labs.apply_statuses(station, WELL, USER) == 0
    assert labs.pc_status(station) == "Complete" and _state(lab) == {"clear"}
    labs.apply_statuses(station, {"mouse": "For Repair"}, USER)
    assert labs.pc_status(station) == "With Issues" and _state(lab) == {"issue"}
    labs.apply_statuses(station, {"keyboard": "Missing"}, USER)
    assert labs.pc_status(station) == "Incomplete" and _state(lab) == {"issue"}  # the PC itself works
    headings, (row,) = labs.export_lab(lab)
    assert ("pc_status", "PC Status") in headings and (row["pc_status"], row["c:keyboard"], row["c:system_unit"]) == ("Incomplete", "Missing", "ZZ Lab 1-1")
    labs.apply_statuses(station, dict.fromkeys(WELL, ""), USER)
    assert station.details == {} and labs.pc_status(station) == "Not Checked"
    pc.condition = None  # nothing is known of the unit: its status can be chosen
    assert not labs.component(station, "system_unit")["fixed"]
    assert labs.status_problems({"system_unit": "Missing"}, station) and not labs.status_problems({"system_unit": "Not Working"}, station)


def test_several_pcs_are_updated_at_once(world, monkeypatch):  # noqa: F811
    from services.shared import audit
    from services.shared.activity_text import _as_written
    lab, pcs = _lab(world, "ZZ Lab 1", 3)
    stations = [pc.station for pc in pcs]
    pcs[0].condition, pcs[1].condition, pcs[2].condition = "Good", "For Repair", None
    parts = labs.components_of(lab)
    assert "system_unit" not in dict(labs.open_components(stations[:2], parts)) and "system_unit" in dict(labs.open_components(stations, parts))
    labs.apply_statuses(stations[1], {"mouse": "Missing", "ups": "Working"}, USER)
    entries = []
    monkeypatch.setattr(audit, "log_event", lambda action, **more: entries.append((action, more["remarks"])))
    assert labs.apply_statuses_to(stations, {"system_unit": "Working", "monitor": "Working", "ups": labs.NOT_CHECKED}, USER) == stations
    assert [s.details[labs.STATUS] for s in stations] == [{"monitor": "Working"}, {"mouse": "Missing", "monitor": "Working"},
                                                          {"system_unit": "Working", "monitor": "Working"}]  # not chosen: as it was
    (action, entry), = entries  # one, not one for each PC
    assert action == labs.COMPONENTS_UPDATED and "components of 3 PCs of ZZ Lab 1" in entry and entry.endswith("PC Number: 1, 2, 3.") and _as_written(entry, None)
    assert labs.apply_statuses_to(stations, {"monitor": "Working"}, USER) == []


def test_the_statuses_go_with_the_pc(world):  # noqa: F811
    (one, (pc, condemned)), (two, _) = _lab(world, "ZZ Lab 1", 2), _lab(world, "ZZ Lab 2", 1)
    left, other = pc.station, condemned.station
    labs.apply_statuses(left, WELL, USER)
    labs.apply_statuses(other, WELL, USER)
    equipment_transfers.transfer([pc.asset_id], one.lab_id, _form(two), USER)
    assert pc.station.lab is two and pc.station.details[labs.STATUS] == WELL and left.details == {}
    assert labs.vacant(left) and labs.pc_status(left) is None
    condemned.condition = "Unserviceable"
    assert equipment_disposal.condemn([condemned.asset_id], USER) == [condemned] and other.details == {}
    other.details = {labs.STATUS: WELL}  # left behind by any other way out: not a PC, and not of the next one
    world.session.flush()
    world.session.expire(other, ["assets"])
    assert labs.vacant(other) and world.session.query(labs.LabStation).filter(labs.occupied(), labs.LabStation.lab_id == one.lab_id).count() == 0
    new = _asset(world, "ZZ-NEW")
    assert pc_distribution.seat([new], one, USER)[0] in (left, other)
    new2 = _asset(world, "ZZ-NEW-2")
    pc_distribution.seat([new2], one, USER)
    assert {new.station, new2.station} == {left, other} and labs.STATUS not in left.details and labs.STATUS not in other.details
