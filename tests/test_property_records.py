"""Property and MOOE, and Common-Use Supplies: which record a row of an imported file is. No database is used."""
import pytest

from services.property_manager import property_records as rules

SECTION = rules.SECTIONS["property-mooe"]
HEADERS = ["Property No.", "Description", "Qty", "Unit Cost"]


@pytest.fixture
def plan(monkeypatch):
    def build(saved, rows, headers=HEADERS):
        known = {rules.plain(h): h for h in HEADERS} if saved else {}
        records = [(i, dict(zip(known, row))) for i, row in enumerate(saved, start=1)]
        monkeypatch.setattr(rules, "load", lambda section: rules.Listing(records, known, *rules._known(section, known)))
        data = {"headers": list(headers), "rows": [[n, *row] for n, row in enumerate(rows, start=2)], "notes": {}}
        return rules.build_plan(SECTION, data)
    return build


def kinds(result):
    return [(row.kind, row.record_id) for row in result.rows]


def test_an_empty_list_takes_every_row(plan):
    row = ["1", "Chair", "2", "50"]
    assert kinds(plan([], [row, row])) == [("add", None), ("add", None)]


def test_a_number_written_differently_is_the_same(plan):
    assert kinds(plan([["001", "Chair", "2", "83,000.00"]], [["001", "Chair", "2.0", "83000"]])) == [("same", 1)]
    assert kinds(plan([["001", "Chair", "2", "5"]], [["1", "Chair", "2", "5"]])) == [("add", None)]


def test_a_changed_row_updates_its_record(plan):
    result = plan([["001", "Chair", "2", "50"], ["002", "Table", "1", "90"]], [["002", "Table, wood", "3", "90"]])
    assert kinds(result) == [("update", 2)]
    assert result.rows[0].was == {1: "Table", 2: "1"}


def test_items_that_share_a_number_are_told_apart_by_description(plan):
    saved = [["ICS-7", "Chair", "2", "50"], ["ICS-7", "Table", "1", "90"]]
    assert kinds(plan(saved, [["ICS-7", "Table", "4", "90"], ["ICS-7", "Lamp", "1", "10"]])) == [("update", 2), ("add", None)]


def test_the_same_description_with_another_number_is_another_item(plan):
    assert kinds(plan([["001", "Chair", "2", "50"]], [["002", "Chair", "2", "50"]])) == [("add", None)]


def test_repeated_rows_match_one_record_each(plan):
    row = ["", "Chair", "1", "50"]
    assert kinds(plan([row, row], [row, row, row])) == [("same", 1), ("same", 2), ("add", None)]


def test_another_name_for_a_column_is_the_same_column(plan):
    saved = [["001", "Chair", "2", "50"]]
    result = plan(saved, [["001", "Chair", "3", "50", "GAA"]], ["Property Number", "Item Description", "Quantity", "Unit Price", "Fund"])
    assert kinds(result) == [("update", 1)] and result.rows[0].was == {2: "2", 4: ""}
    assert result.names == HEADERS + ["Fund", "Remarks", "Condition"]


def test_a_total_cost_is_not_a_unit_cost(plan):
    result = plan([["001", "Chair", "2", "50"]], [["001", "Chair", "100"]], ["Property No.", "Description", "Total Cost"])
    assert result.names[2] == "Total Cost" and result.rows[0].was == {2: ""}


def test_two_columns_of_a_file_never_become_one(plan):
    result = plan([["001", "Chair", "2", "50"]], [["001", "Chair", "Mesh back"]], ["Property No.", "Description", "Item"])
    assert result.names == ["Property No.", "Description", "Item", "Remarks", "Condition"]


def test_headings_and_totals_are_not_records():
    assert rules._skipped(["", "FURNITURE", "", ""]) == "Heading or note"
    assert rules._skipped(["Grand Total", "", "", "999"]) == "Total"
    assert rules._skipped(["001", "Total station, survey", "1", "9"]) == ""


def test_a_column_that_counts_the_rows_is_left_out():
    assert rules._is_row_number("No.", ["1", "2", "FURNITURE", "3", "4", "5"])
    assert not rules._is_row_number("No.", ["2024-1", "2024-2"])
    assert not rules._is_row_number("Qty", ["1", "2", "3"])


# ---- the remarks and the condition
def listed(monkeypatch, headers, rows, condition=None, remarks=None):
    known = {rules.plain(h): h for h in headers}
    found = rules.Listing([(i, dict(zip(known, row))) for i, row in enumerate(rows, start=1)], known,
                          *rules._known(SECTION, known), {name: key for name, key in (("remarks", remarks), ("condition", condition)) if key})
    monkeypatch.setattr(rules, "load", lambda section: found)


def file(headers, *rows):
    return {"headers": headers, "rows": [[n, *row] for n, row in enumerate(rows, start=2)], "notes": {}}


def test_a_file_without_a_condition_gets_the_column_after_its_remarks(plan):
    result = plan([], [["1", "Chair", "Old"]], ["Property No.", "Description", "Remarks"])
    assert (result.headers[3], result.kept, result.added, result.rows[0].cells) == (
        "Condition", {"remarks": 2, "condition": 3}, ["condition"], ["1", "Chair", "Old", ""])


@pytest.mark.parametrize("header", ["Remarks", "REMARK", "Notes", "2025 Remarks"])
def test_the_files_own_remarks_column_is_used(plan, header):
    result = plan([], [["1", "Old", "Good"]], ["Property No.", header, "Condition"])
    assert not result.added and result.headers == ["Property No.", header, "Condition"] and result.kept["remarks"] == 1


def test_a_file_without_remarks_gets_the_column(plan):
    result = plan([], [["1", "Good", "x"]], ["Property No.", "Condition", "Fund"])
    assert result.headers == ["Property No.", "Condition", "Fund", "Remarks"] and result.added == ["remarks"]
    result = plan([], [["1", "x"]], ["Property No.", "Fund"])
    assert result.headers == ["Property No.", "Fund", "Remarks", "Condition"] and result.rows[0].cells == ["1", "x", "", ""]


def test_common_use_supplies_get_only_the_condition(monkeypatch):
    monkeypatch.setattr(rules, "load", lambda section: rules.Listing([], {}))
    result = rules.build_plan(rules.SECTIONS["common-use-supplies"], file(["Stock No.", "Item"], ["1", "Pen"]))
    assert result.headers == ["Stock No.", "Item", "Condition"]


def test_remarks_are_kept_replaced_or_typed(monkeypatch):
    listed(monkeypatch, ["Property No.", "Remarks"], [["1", "Old"], ["2", "Old"], ["3", "Old"]], remarks="remarks")
    data = file(["Property No.", "Remarks"], ["1", ""], ["2", "New"], ["3", "New"])
    before = rules.build_plan(SECTION, data)
    assert [(r.kind, r.cells[1], r.carried) for r in before.rows] == [("same", "Old", ["remarks"]), ("update", "New", []), ("update", "New", [])]
    after = rules.build_plan(SECTION, data, rules.read_edits('{"0": {"remarks": "a  b\\nc"}, "2": {"remarks": ""}}', before))
    assert [(r.kind, r.cells[1]) for r in after.rows] == [("update", "a b\nc"), ("update", "New"), ("same", "Old")]


def test_equal_items_are_matched_by_their_remarks_and_condition_first(monkeypatch):
    headers = ["Description", "Remarks", "Condition"]
    listed(monkeypatch, headers, [["Chair", "Room 1", "Good"], ["Chair", "Room 2", "Good"]], "condition", "remarks")
    result = rules.build_plan(SECTION, file(headers, ["Chair", "Room 2", "Bad"], ["Chair", "Room 1", "Good"]))
    assert kinds(result) == [("update", 2), ("same", 1)] and result.rows[0].was == {2: "Good"}


def test_remarks_are_edited_on_the_record_even_when_its_file_had_none(monkeypatch):
    from types import SimpleNamespace as N
    from database.models import utcnow
    listed(monkeypatch, ["Property No.", "Remarks", "Condition"], [["1", "", ""]], "condition", "remarks")
    monkeypatch.setattr(rules.audit, "log_event", lambda action, **kw: None)
    record = N(record_id=1, cells=[["Property No.", "1"]], updated_at=utcnow())
    assert [f[0] for f in rules.details(SECTION, record)[3]] == ["remarks"] and rules.is_long("remarks")
    rules.edit(SECTION, record, {"c_remarks": "Checked"}, N(id=5))
    assert record.cells == [["Property No.", "1"], ["Remarks", "Checked"]]
    assert [f[0] for f in rules.details(SECTION, record)[3]] == ["remarks"]  # once


@pytest.mark.parametrize("header, value, own", [("Condition", "", True), ("PHYSICAL CONDITION", "Good", True), ("Status", "Serviceable", True),
                                                ("Status", "Issued", False), ("Air Conditioner", "2", False)])
def test_the_files_own_condition_column_is_used(plan, header, value, own):
    result = plan([], [["1", "Chair", value]], ["Property No.", "Description", header])
    assert ("condition" in result.added) is not own and len(result.headers) == (4 if own else 5)


def test_a_file_without_a_condition_keeps_the_saved_one(monkeypatch):
    listed(monkeypatch, ["Property No.", "Description", "Condition"], [["1", "Chair", "Good"]], "condition")
    row = rules.build_plan(SECTION, file(["Property No.", "Description"], ["1", "Chair"])).rows[0]
    assert (row.kind, row.cells, row.carried, row.was) == ("same", ["1", "Chair", "", "Good"], ["condition"], {})


def test_another_condition_updates_the_same_record(monkeypatch):
    headers = ["Description", "Condition"]
    listed(monkeypatch, headers, [["Chair", "Good"], ["Chair", "Good"]], "condition")
    result = rules.build_plan(SECTION, file(headers, ["Chair", "Damaged"], ["Chair", "Good"]))
    assert kinds(result) == [("update", 2), ("same", 1)] and result.rows[0].was == {1: "Good"}


def test_the_condition_goes_to_the_lists_own_column(monkeypatch):
    listed(monkeypatch, ["Property No.", "Status"], [["1", "Good"]], "status")
    result = rules.build_plan(SECTION, file(["Property No.", "Condition"], ["1", "Damaged"]))
    assert result.names == ["Property No.", "Status", "Remarks"] and result.rows[0].was == {1: "Good"}


def test_a_typed_condition_counts_as_the_files(monkeypatch):
    listed(monkeypatch, ["Property No.", "Condition"], [["1", "Good"]], "condition")
    data = file(["Property No."], ["1"], ["2"])
    before = rules.build_plan(SECTION, data)
    edits = rules.read_edits('{"0": {"condition": " For  Repair "}, "1": {"condition": "New"}, "9": {"condition": "x"}, "a": 1}', before)
    after = rules.build_plan(SECTION, data, edits)
    assert [(r.kind, r.cells[2]) for r in after.rows] == [("update", "For Repair"), ("add", "New")]
    assert rules.build_plan(SECTION, data).digest() == before.digest() and rules.read_edits("[bad", before) == {}


def test_only_the_condition_and_the_operational_columns_are_edited(monkeypatch):
    from types import SimpleNamespace as N
    from database.models import utcnow
    listed(monkeypatch, ["Property No.", "Description", "Location"], [["1", "Chair", "Room 1"]], "condition")
    logged = []
    monkeypatch.setattr(rules.audit, "log_event", lambda action, **kw: logged.append(kw["remarks"]))
    record = N(record_id=1, cells=[["Property No.", "1"], ["Description", "Chair"], ["Location", "Room 1"]], updated_at=utcnow())
    form = {"c_condition": "Good", "c_location": "Room 2", "c_description": "Table", "c_propertyno": "9"}
    changed, problems = rules.edit(SECTION, record, form, N(id=5))
    assert record.cells == [["Property No.", "1"], ["Description", "Chair"], ["Location", "Room 2"], ["Condition", "Good"]]
    assert set(changed) == {"condition", "location"} and len(logged) == 2 and not problems
    before = record.cells
    assert rules.edit(SECTION, record, {"c_condition": "x" * 101}, N(id=5))[1] and record.cells == before


# ---- the Type filter: property from 50,000, MOOE below
def view(monkeypatch, headers, rows, slug="property-mooe", **args):
    from werkzeug.datastructures import MultiDict
    listed(monkeypatch, headers, rows, "condition")
    return rules.View(rules.SECTIONS[slug], MultiDict(args))


@pytest.mark.parametrize("cost, kind", [("50,000.00", "property"), ("50000", "property"), ("49,999.99", "mooe"), ("₱83,000.00", "property"),
                                        ("P 1,200", "mooe"), ("0", "mooe"), ("", "none"), ("Donated", "none")])
def test_the_type_of_a_record_follows_its_cost(cost, kind):
    assert rules.type_of({"unitcost": cost}, ["unitcost"]) == kind


def test_a_total_never_decides_and_each_file_may_name_the_cost_its_own_way():
    columns = rules._cost_columns(["totalcost", "acquisitioncost", "acquisitiondate", "acquisitioncostunitvalue", "qty"])
    assert columns == ["acquisitioncostunitvalue", "acquisitioncost"]
    assert rules.type_of({"totalcost": "90,000", "acquisitioncost": "9,000"}, columns) == "mooe"


def test_the_list_is_filtered_and_counted_by_type(monkeypatch):
    headers, rows = ["Property No.", "Description", "Unit Cost"], [["1", "Aircon", "83,000"], ["2", "Chair", "1,500"], ["3", "Desk", "50,000"], ["4", "Lamp", ""]]
    everything = view(monkeypatch, headers, rows)
    assert [choice[2:] for choice in everything.options["type"]] == [(), (2,), (1,), (1,)] and not everything.has_filters
    assert [r[0] for r in view(monkeypatch, headers, rows, type="property").records] == [1, 3]
    assert [r[0] for r in view(monkeypatch, headers, rows, type="mooe").records] == [2]
    searched = view(monkeypatch, headers, rows, type="property", q="chair")
    assert not searched.records and [choice[2:] for choice in searched.options["type"]] == [(), (0,), (1,), (0,)]
    assert len(view(monkeypatch, headers, rows, type="other").records) == 4


def test_only_property_and_mooe_with_a_cost_has_the_type(monkeypatch):
    assert "type" not in view(monkeypatch, ["Stock No.", "Unit Cost"], [["1", "60,000"]], "common-use-supplies", type="mooe").options
    assert "type" not in view(monkeypatch, ["Property No.", "Total Cost"], [["1", "60,000"]]).options
