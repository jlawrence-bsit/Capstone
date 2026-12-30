"""The columns of an imported file that are no field of the inventory, on an asset's page (services/lab_custodian/asset_imports.py
other_columns). No database is used."""

from services.lab_custodian.asset_imports import other_columns

MAPPING = {"property_number": "PROPERTY NO.", "description": "ITEM", "condition": "STATUS", "serial_number": "SERIAL NO.",
           "warranty": "WARRANTY"}


def test_a_files_own_columns_are_shown_in_its_order():
    headers = ["NO.", "PROPERTY NO.", "BRAND", "ITEM", "SERIAL NO.", "STATUS", "WARRANTY", "SUPPLIER", ""]
    row = ["1", "A-1", "Acer", "Monitor", "SN1", "GC", "3 years", "", "x"]
    assert other_columns(MAPPING, headers, (5,), [row]) == [("BRAND", "Acer"), ("SERIAL NO.", "SN1"), ("SUPPLIER", "")]


def test_added_remarks_and_condition_are_not_repeated():
    mapping = {"property_number": "PROPERTY NO."}
    assert other_columns(mapping, ["PROPERTY NO.", "Remarks", "Condition"], (1, 2), [["A-1", "x", "GC"]]) == []


def test_the_first_row_with_a_value_counts_and_short_rows_are_fine():
    assert other_columns({}, ["BRAND", "COLOR"], (None, None), [["", None], ["Acer"]]) == [("BRAND", "Acer"), ("COLOR", "")]


def test_the_tables_of_a_file_leave_out_its_remarks_and_condition():
    from services.lab_custodian.asset_imports import hidden_columns
    headers = ["PROPERTY NO.", "STATUS", "2025 Remarks", "Physical Condition", "Air Conditioner", "Air Conditioning"]
    assert hidden_columns(headers) == {2, 3} and hidden_columns(headers, (1, None)) == {1, 2, 3}
