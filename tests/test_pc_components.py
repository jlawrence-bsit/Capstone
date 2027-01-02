"""The components of a PC have a status, not an item picked for each (services/lab_custodian/laboratories.py component, pc_status).
Run against the configured database inside transactions that are rolled back: nothing is kept."""
from clients import app  # noqa: F401 - fixture
from services.lab_custodian import equipment_disposal, equipment_transfers, laboratories as labs, pc_distribution
from test_equipment_transfers import USER, _asset, _form, _lab, world  # noqa: F401 - fixture

GIVEN = {"monitor": "Working", "keyboard": "Working", "mouse": "Working", "ups": "For Repair"}


def _state(lab):
    labs.forget_records()
    return {name for name, found in labs.lab_states().items() if lab.lab_id in found}


def test_the_status_of_a_pc_follows_its_components(world):  # noqa: F811
    lab, (pc,) = _lab(world, "ZZ Lab 1", 1)
    station = pc.station
    pc.condition = "Good"
    assert labs.component(station, "system_unit") == {"item": pc, "status": "Working", "state": 1, "fixed": False, "issue": ""}
    parts = labs.components_of(lab)
    assert [name for name, _ in labs.part_groups([{"key": key} for key, _ in parts])] == ["Main Components", "Internal Parts", "Cables"]
    assert {"Motherboard", "Memory (RAM)", "Power Cable", "Display Cable"} <= {label for _, label in parts}
    assert {labs.component(station, key)["status"] for key, _ in parts} == {"Working"} and station.details == {}  # filled in by itself
    assert labs.pc_status(station) == "Complete" and _state(lab) == {"clear"}
    assert labs.apply_statuses(station, GIVEN, USER) == 1 and labs.apply_statuses(station, GIVEN, USER) == 0
    assert station.details == {labs.STATUS: {"ups": "For Repair"}}
    assert labs.pc_status(station) == "With Issues" and _state(lab) == {"issue"}
    labs.apply_statuses(station, {"mouse": "Not Working"}, USER)
    assert labs.pc_status(station) == "With Issues" and _state(lab) == {"issue"}
    labs.apply_statuses(station, {"keyboard": "Missing"}, USER)
    assert labs.pc_status(station) == "Incomplete" and _state(lab) == {"issue"}  # the PC itself works
    labs.apply_statuses(station, {"cable_display": "Not Working"}, USER, issues={"cable_display": "No signal"})
    headings, (row,) = labs.export_lab(lab)
    assert ("pc_status", "PC Status") in headings and (row["pc_status"], row["c:keyboard"], row["c:system_unit"]) == ("Incomplete", "Missing", "ZZ Lab 1-1")
    assert row["pc_issues"] == "Keyboard: Missing; Mouse: Not Working; UPS: For Repair; Display Cable: Not Working (No signal)"
    labs.apply_statuses(station, dict.fromkeys([*GIVEN, "cable_display"], "Working"), USER)
    assert station.details == {} and labs.pc_status(station) == "Complete"
    pc.condition = None  # nothing is known of the unit: its status can be chosen
    assert not labs.component(station, "system_unit")["fixed"]
    assert labs.component(station, "system_unit")["status"] == "Working" and labs.status_problems({"monitor": ""}, [station], {})
    said = lambda key, status, issue="": labs.status_problems({key: status}, [station], {key: issue})
    assert said("system_unit", "Missing") and not said("system_unit", "For Repair")
    assert said("monitor", "Not Working") == ["State the issue of the Monitor."] and not said("monitor", "Not Working", "No display")
    assert said("monitor", "Not Working", "x" * 201)


def test_only_the_statuses_that_fit_a_component(world, monkeypatch):  # noqa: F811
    from services.shared import audit
    _, (pc,) = _lab(world, "ZZ Lab 1", 1)
    assert {key for key, _ in labs.components_of(pc.station.lab)} == set(labs._CHOICES)  # each one was thought of
    assert labs.status_choices("keyboard") == ("Working", "Not Working", "Missing") and "For Repair" in labs.status_choices("ups")
    # Not Applicable: only where a PC can be without one, and then it is no issue
    assert {key for key, _ in labs.components_of(pc.station.lab) if "Not Applicable" in labs.status_choices(key)} == {"ups", "part_graphics"}
    pc.station.details = {labs.STATUS: {"ups": "Not Applicable", "part_graphics": "Not Applicable", "mouse": "Not Applicable"}}
    assert [labs.component(pc.station, key)["status"] for key in ("ups", "mouse")] == ["Not Applicable", "Working"]  # the mouse: from before
    assert labs.pc_status(pc.station) == "Complete" and labs.part_issues(pc.station, labs.components_of(pc.station.lab)) == [] and labs.parts_condition(pc.station) == ""
    pc.station.details = {labs.STATUS: {"mouse": "For Repair"}}  # given before: still a choice, so the page can be saved
    assert "For Repair" in labs.status_choices("mouse", [pc.station])
    entries = []
    monkeypatch.setattr(audit, "log_event", lambda action, **more: entries.append(more["remarks"]))
    for status, issue, count in (("Not Working", "No click", 1), ("Not Working", "No click", 0), ("Not Working", "Broken wheel", 1), ("Working", "", 1)):
        assert labs.apply_statuses(pc.station, {"mouse": status}, USER, issues={"mouse": issue}) == count
    assert pc.station.details == {}  # the issue goes with it
    assert "from “Not Working (No click)” to “Not Working (Broken wheel)”" in entries[1]


def test_a_mac_is_a_complete_set(world):  # noqa: F811
    from database.models import ItAsset
    from services.lab_custodian import component_transfers, condition_reminders, equipment_transfers, maintenance_components
    lab, (mac, other) = _lab(world, "ZZ Mac Laboratory", 2, "iMac 24-inch")
    mac.station.details = {labs.STATUS: {"mouse": "Missing", "system_unit": "Not Working", labs.UNIT_AT: ""}}  # given before
    mac.condition = "GC"
    world.session.flush()
    labs.forget_records()
    assert labs.whole_set(mac.station) and labs.for_macs(lab) and labs.components_in(lab) == [] and labs.parts_of(mac.station) == []
    assert labs.pc_status(mac.station) is None and labs.part_issues(mac.station, labs.components_of(lab)) == []
    assert not [entry for entry in condition_reminders._entries() if entry.lab is lab]
    assert labs.status_values({"status_mouse": "Working"}, mac.station) == {} and maintenance_components.stations_of([mac]) == []
    assert [heading for _, heading in labs.export_lab(lab)[0]][-1] == "Condition" and "Mouse" not in dict(labs.export_lab(lab)[0]).values()
    _, items = equipment_transfers.items_at([mac.station_id])
    assert component_transfers.offer(items, lab) is None  # only the whole of it is transferred
    assert [place.fits for place in component_transfers.destinations() if place.lab is lab] == [False]
    # one with a property number of its own is still listed there
    monitor = ItAsset(property_number="ZZ-MAC-MON", description="MONITOR (ACER)", station=other.station, station_slot="monitor")
    world.session.add(monitor)
    world.session.flush()
    assert [part["key"] for part in labs.parts_of(other.station)] == ["monitor"]
    # a Windows PC keeps its components, also in the same laboratory
    windows, (pc,) = _lab(world, "ZZ Lab 1", 1)
    assert not labs.whole_set(pc.station) and labs.components_in(windows) == labs.components_of(windows) and labs.pc_status(pc.station) == "Complete"


def test_what_is_built_in_or_written_in_the_file(world):  # noqa: F811
    _, (one,) = _lab(world, "ZZ Lab 2", 1, "CPU (ACER) All-in-One")
    found = {key: labs.component(one.station, key)["status"] for key in ("monitor", "cable_display", "cable_monitor", "keyboard")}
    assert found == {"monitor": "", "cable_display": "", "cable_monitor": "", "keyboard": "Working"}
    assert labs.built_in(one.station, "monitor") and labs.component(one.station, "monitor")["fixed"] and labs.pc_status(one.station) == "Complete"
    _, (pc,) = _lab(world, "ZZ Lab 1", 1)
    pc.station.details = {"monitor": "Borrowed"}
    assert labs.component(pc.station, "monitor")["status"] == "" and not labs.status_problems({"monitor": ""}, [pc.station], {})
    assert labs.apply_statuses(pc.station, {"monitor": ""}, USER) == 0 and labs.apply_statuses(pc.station, {"monitor": "Working"}, USER) == 1
    assert labs.component(pc.station, "monitor")["status"] == "Working" and pc.station.details["monitor"] == "Borrowed"  # kept


def test_a_text_column_of_a_file_has_no_status(world):  # noqa: F811
    lab, (pc,) = _lab(world, "ZZ Lab 1", 1)
    lab.station_columns = labs.saved_columns([*labs.SLOTS, ("c_clean", "CLEAN")], {"c_clean"})
    world.session.flush()
    _, (row,) = labs.export_lab(lab)
    assert (row["c:c_clean"], row["c:monitor"]) == ("", "Working")
    assert ("CLEAN", "") in [(heading.upper(), value) for heading, value in labs.station_record(pc)["rows"]]


def test_several_pcs_are_updated_at_once(world, monkeypatch):  # noqa: F811
    from services.shared import audit
    from services.shared.activity_text import _as_written
    lab, pcs = _lab(world, "ZZ Lab 1", 3)
    stations = [pc.station for pc in pcs]
    pcs[0].condition, pcs[1].condition, pcs[2].condition = "Good", "For Repair", None
    parts = labs.components_of(lab)
    assert "system_unit" in dict(labs.open_components(stations[:2], parts))
    labs.apply_statuses(stations[1], {"mouse": "Missing", "ups": "Missing"}, USER)
    entries = []
    monkeypatch.setattr(audit, "log_event", lambda action, **more: entries.append((action, more["remarks"])))
    assert labs.apply_statuses_to(stations, {"system_unit": "For Repair", "monitor": "For Repair", "ups": "Working"}, USER) == stations
    assert [s.details[labs.STATUS] for s in stations] == [
        {"system_unit": "For Repair", labs.UNIT_AT: "For Repair", "monitor": "For Repair", labs.AUTO: ["For Repair", "Good"]},
        {"mouse": "Missing", "monitor": "For Repair"},  # its condition said so already
        {"system_unit": "For Repair", labs.UNIT_AT: "For Repair", "monitor": "For Repair", labs.AUTO: ["For Repair", ""]}]
    assert [pc.condition for pc in pcs] == ["For Repair"] * 3 and [entries.pop(0)[0] for _ in range(2)] == ["IT_ASSET_CONDITION_UPDATED"] * 2
    (action, entry), = entries  # one, not one for each PC
    assert action == labs.COMPONENTS_UPDATED and "components of 3 PCs of ZZ Lab 1" in entry and entry.endswith("PC Number: 1, 2, 3.") and _as_written(entry, None)
    assert labs.apply_statuses_to(stations, {"monitor": "For Repair"}, USER) == []


def test_the_statuses_go_with_the_pc(world):  # noqa: F811
    (one, (pc, condemned)), (two, _) = _lab(world, "ZZ Lab 1", 2), _lab(world, "ZZ Lab 2", 1)
    left, other = pc.station, condemned.station
    labs.apply_statuses(left, GIVEN, USER)
    labs.apply_statuses(other, GIVEN, USER)
    equipment_transfers.transfer([pc.asset_id], one.lab_id, _form(two), USER)
    assert pc.station.lab is two and pc.station.details[labs.STATUS] == {"ups": "For Repair"} and left.details == {}
    assert labs.vacant(left) and labs.pc_status(left) is None
    condemned.condition = "Unserviceable"
    assert equipment_disposal.condemn([condemned.asset_id], USER) == [condemned] and other.details == {}
    other.details = {labs.STATUS: GIVEN}  # left behind by any other way out: not a PC, and not of the next one
    world.session.flush()
    world.session.expire(other, ["assets"])
    assert labs.vacant(other) and world.session.query(labs.LabStation).filter(labs.occupied(), labs.LabStation.lab_id == one.lab_id).count() == 0
    new = _asset(world, "ZZ-NEW")
    assert pc_distribution.seat([new], one, USER)[0] in (left, other)
    new2 = _asset(world, "ZZ-NEW-2")
    pc_distribution.seat([new2], one, USER)
    assert {new.station, new2.station} == {left, other} and labs.STATUS not in left.details and labs.STATUS not in other.details


def test_the_condition_follows_the_internal_parts(world):  # noqa: F811
    _, (pc,) = _lab(world, "ZZ Lab 1", 1)
    pc.condition, station = "GC", pc.station
    def given(**statuses):
        labs.apply_statuses(station, statuses, USER, issues=dict.fromkeys(statuses, "Broken"))
        return pc.condition, labs.pc_status(station)
    assert given(mouse="Not Working", monitor="For Repair", ups="Not Working", cable_power="Not Working") == ("GC", "With Issues")
    assert given(keyboard="Missing") == ("GC", "Incomplete") and given(part_graphics="Missing") == ("GC", "Incomplete")
    assert given(**dict.fromkeys(("mouse", "monitor", "ups", "cable_power", "keyboard", "part_graphics"), "Working")) == ("GC", "Complete")
    assert given(part_memory="Not Working") == ("For Repair", "With Issues")
    assert given(part_motherboard="Not Working") == ("For Condemn", "With Issues")
    assert given(part_motherboard="Working") == ("For Repair", "With Issues")
    assert given(part_memory="Working") == ("GC", "Complete") and station.details == {}  # as it was before
    given(part_storage="Missing")
    assert pc.condition == "For Repair"
    pc.condition = "Serviceable"  # changed by a person since
    assert given(mouse="Not Working")[0] == "Serviceable" and given(part_storage="Working", mouse="Working")[0] == "Serviceable"
    pc.condition = "Unserviceable"  # as bad already: its own words stay
    assert given(part_motherboard="Not Working")[0] == "Unserviceable" and given(part_motherboard="Working")[0] == "Unserviceable"


def test_the_condition_of_a_pc_without_one(world):  # noqa: F811
    (one, (pc,)), (two, _) = _lab(world, "ZZ Lab 1", 1), _lab(world, "ZZ Lab 2", 1)
    pc.condition = None
    labs.apply_statuses(pc.station, {"system_unit": "Not Working"}, USER, issues={"system_unit": "No power"})
    unit = labs.component(pc.station, "system_unit")
    assert pc.condition == "For Repair" and not unit["fixed"] and (unit["status"], unit["issue"]) == ("Not Working", "No power")
    equipment_transfers.transfer([pc.asset_id], one.lab_id, _form(two), USER)  # what was set goes with the PC
    assert labs.export_lab(two)[1][-1]["pc_condition"] == "For Repair" and ("pc_condition", "Condition") in labs.export_lab(two)[0]
    labs.apply_statuses(pc.station, {"system_unit": "Working"}, USER)
    assert pc.condition == "" or pc.condition is None
    assert pc.station.details.get(labs.STATUS) is None
    labs.apply_statuses(pc.station, {"part_fan": "Not Working"}, USER, issues={"part_fan": "Noisy"})
    assert pc.condition == "For Repair" and labs.component(pc.station, "system_unit")["status"] == "For Repair"  # the unit follows its parts
    labs.apply_statuses(pc.station, {"part_fan": "Working"}, USER)
    assert not pc.condition


def test_the_status_of_the_unit_can_be_chosen_whatever_the_condition(world):  # noqa: F811
    _, (pc,) = _lab(world, "ZZ Lab 1", 1)
    station = pc.station
    unit = lambda: (labs.component(station, "system_unit")["status"], labs.component(station, "system_unit")["issue"], pc.condition)
    def given(condition="", **statuses):
        labs.apply_statuses(station, statuses, USER, issues=dict.fromkeys(statuses, "No power"), given=condition)
        return unit()
    pc.condition = "For Repair"  # as imported
    assert unit() == ("For Repair", "", "For Repair")
    assert given(system_unit="For Repair", mouse="Missing") == ("For Repair", "", "For Repair") and station.details == {labs.STATUS: {"mouse": "Missing"}}
    assert given(system_unit="Not Working") == ("Not Working", "No power", "For Repair")
    assert given(system_unit="Working", mouse="Working") == ("Working", "", "GC") and station.details == {}
    assert given(system_unit="For Repair") == ("For Repair", "", "For Repair") and given(system_unit="Working") == ("Working", "", "GC")
    assert given(part_fan="Not Working") == ("For Repair", "", "For Repair")
    assert given(system_unit="Working") == ("Working", "", "For Repair")  # the fan still asks for it
    assert given(part_fan="Working") == ("Working", "", "GC") and station.details == {}
    pc.condition = "Unserviceable"  # nobody was asked for the issue, and the page can be saved without it
    assert unit()[0] == "Not Working" and not labs.status_problems({"system_unit": "Not Working"}, [station], {})
    assert given(system_unit="For Repair") == ("For Repair", "", "For Repair")
    given(system_unit="Not Working")
    pc.condition = "Good"  # changed by a person since: that one tells it
    assert unit() == ("Working", "", "Good")
    # the condition entered with a maintenance
    assert given("GC", mouse="Missing", system_unit="Working") == ("Working", "", "GC")
    assert given("For Repair", part_fan="Not Working") == ("For Repair", "", "For Repair") and given(part_fan="Working")[2] == "GC"
    assert given("For Condemn", part_memory="Missing")[2] == "For Condemn" and given(part_memory="Working")[2] == "For Condemn"
    wrong = lambda condition, **statuses: labs.condition_problem(station, statuses, condition)
    assert wrong("GC", part_motherboard="Not Working", mouse="Missing") == "The condition cannot be GC while the Motherboard is Not Working."
    assert wrong("GC", system_unit="For Repair") and not wrong("For Repair", part_motherboard="Not Working")
    assert not wrong("GC", mouse="Missing", monitor="Not Working", part_graphics="Missing", system_unit="Not Working")  # the unit as it was


def test_the_fields_of_the_list_of_a_laboratory(world):  # noqa: F811
    import re
    from flask import render_template
    from users.lab_custodian.laboratories import _stations_context
    lab, (pc, other) = _lab(world, "ZZ Lab 1", 2)
    labs.apply_statuses(pc.station, {"mouse": "Missing", "ups": "For Repair"}, USER)
    page = render_template("lab_custodian/_lab_stations.html", lab=lab, pcs=2, transferable={pc.station_id}, **_stations_context(lab))
    headings = [re.sub("<[^>]+>", "", th).strip() for th in re.findall(r"<th[ >].*?</th>", page, re.S)]
    assert headings == ["", "PC", "Property Number", "Description", "Condition", "Status", "Action"]
    assert "ZZ Lab 1-1" in page and "Mouse +1" in page and page.count('title="Transfer"') == 1 and 'title="Edit"' not in page
