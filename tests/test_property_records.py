"""Property and MOOE, and Common-Use Supplies: which record a row of an imported file is. No database is used."""
import pytest

from services import property_records as rules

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
    assert result.names == HEADERS + ["Fund"]


def test_a_total_cost_is_not_a_unit_cost(plan):
    result = plan([["001", "Chair", "2", "50"]], [["001", "Chair", "100"]], ["Property No.", "Description", "Total Cost"])
    assert result.names[2] == "Total Cost" and result.rows[0].was == {2: ""}


def test_two_columns_of_a_file_never_become_one(plan):
    result = plan([["001", "Chair", "2", "50"]], [["001", "Chair", "Mesh back"]], ["Property No.", "Description", "Item"])
    assert result.names == ["Property No.", "Description", "Item"]


def test_headings_and_totals_are_not_records():
    assert rules._skipped(["", "FURNITURE", "", ""]) == "Heading or note"
    assert rules._skipped(["Grand Total", "", "", "999"]) == "Total"
    assert rules._skipped(["001", "Total station, survey", "1", "9"]) == ""


def test_a_column_that_counts_the_rows_is_left_out():
    assert rules._is_row_number("No.", ["1", "2", "FURNITURE", "3", "4", "5"])
    assert not rules._is_row_number("No.", ["2024-1", "2024-2"])
    assert not rules._is_row_number("Qty", ["1", "2", "3"])
