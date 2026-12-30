"""Inventory files as people really make them: headings over two rows, merged cells, totals, signatures, several tables on a sheet,
and dates and amounts written in any way. Nothing here needs the database."""
import io
from decimal import Decimal

import pytest
from openpyxl import Workbook

from services.lab_custodian import asset_imports as imports
from services.lab_custodian import it_assets, laboratories
from services.property_manager import property_records
from test_asset_imports import _index

ONE, TWO, THREE = (f"2025-05-030-000{n}-20" for n in (1, 2, 3))
HEADS = ["Property No.", "Description", "Unit Cost"]


@pytest.fixture(scope="module", autouse=True)
def _app():
    from app import app
    with app.app_context():
        yield


def _book(rows, *merged):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    for cells in merged:
        book.active.merge_cells(cells)
    body = io.BytesIO()
    book.save(body)
    return body.getvalue()


def _read(body, name="a.xlsx"):
    table = imports.read_import(name, body)
    return table["headers"], [[imports.cell_text(cell) for cell in row[1:]] for row in table["rows"]]


def _plan(monkeypatch, rows):
    table = imports.read_import("a.xlsx", _book(rows))
    index = _index()
    monkeypatch.setattr(imports, "Index", lambda: index)
    return imports.build_plan({**table, "mapping": imports.map_columns(table["headers"], table["rows"], index)}).rows


def test_a_merged_cell_is_the_value_of_all_its_rows_but_a_cost_is_counted_once():
    heads, rows = _read(_book([["Property No.", "Accountable Person", "Unit Cost"], [ONE, "ANA", 900], [TWO], [THREE, "BEN", 5]], "B2:B3", "C2:C3"))
    assert rows == [[ONE, "ANA", "900"], [TWO, "ANA", ""], [THREE, "BEN", "5"]]


def test_a_heading_over_two_rows_names_each_column():
    heads, rows = _read(_book([["CITY COLLEGE"], ["Property No.", "Description", "Acquisition", None, "Location"], [None, None, "Date", "Cost"],
                               [ONE, "CPU", "2024", 5, "Lab"]], "A2:A3", "B2:B3", "C2:D2", "E2:E3"))
    assert heads == ["Property No.", "Description", "Acquisition Date", "Acquisition Cost", "Location"] and len(rows) == 1


def test_the_first_row_of_a_table_is_not_taken_for_a_heading():
    assert _read(_book([HEADS, ["COMPUTER LABORATORY 1"], [ONE, "CPU", 5]]))[0] == HEADS
    assert _read(_book([["Property No.", None, "Office"], [None, "Table", "Library"], [ONE, "CPU", "Library"]]))[0] == ["Property No.", "Column B", "Office"]


def test_every_table_of_a_sheet_is_read():
    heads, rows = _read(_book([HEADS, [ONE, "CPU", 5], [], ["PRINTERS"], ["Description", "Property No.", "Location"], ["Epson", TWO, "Lab"]]))
    assert heads == ["Sheet", *HEADS, "Location"]
    assert [row[1:] for row in rows] == [[ONE, "CPU", "5", ""], [TWO, "Epson", "", "Lab"]] and rows[1][0] == "PRINTERS"
    rows = _read(_book([HEADS + [None] + HEADS, [ONE, "CPU", 5, None, TWO, "AVR", 6]]))[1]
    assert [row[1:] for row in rows] == [[ONE, "CPU", "5"], [TWO, "AVR", "6"]]


def test_a_heading_repeated_on_every_page_is_not_an_item():
    assert _read(_book([HEADS, [ONE, "CPU", 5], HEADS, [TWO, "AVR", 6]]))[1] == [[ONE, "CPU", "5"], [TWO, "AVR", "6"]]


def test_totals_and_signatures_and_section_lines_are_never_new_assets(monkeypatch):
    rows = _plan(monkeypatch, [HEADS + ["Location"], ["COMPUTER LABORATORY 1"], [ONE, "CPU", 5], [TWO, "Total Station", 5, "Library"], ["TOTAL", None, 10],
                               ["Prepared by:", None, "Noted by:"], ["JUAN", None, "MARIA"]])
    assert [row["kind"] for row in rows] == ["check", "add", "add", "check", "check", "check"]
    assert [rows[n]["changes"]["location"] for n in (1, 2)] == ["COMPUTER LABORATORY 1", "Library"]
    assert rows[3]["note"] == "A total, not an item" and not rows[3]["number"]


def test_property_records_leave_out_totals_and_signatures_too():
    table = property_records.read("a.xlsx", _book([HEADS, [ONE, "CPU", 5], ["TOTAL", None, 5], ["Prepared by:", None, "Noted by:"], ["JUAN", None, "MARIA"]]))
    assert list(table["notes"].values()) == ["Total", "Signature", "Signature"]


def test_a_laboratory_file_can_be_an_older_excel_file_or_have_two_heading_rows():
    from pathlib import Path
    body = (Path(__file__).parent / "fixtures" / "assets" / "assets.xls").read_bytes()
    assert len(it_assets.read_file("a.xls", body)["rows"]) == 2
    table = it_assets.read_file("a.xlsx", _book([["PC #", "CPU", None, "Monitor", None], [None, "Serial No.", "Brand", "Serial No.", "Brand"],
                                                 ["PC 1", "S1", "Acer", "S2", "LG"], ["PC 2"], ["TOTAL", 2]], "A1:A2", "B1:C1", "D1:E1"))
    assert table["headers"] == ["PC #", "CPU Serial No.", "CPU Brand", "Monitor Serial No.", "Monitor Brand"]
    assert [row[1] for row in table["rows"]] == ["PC 1", "PC 2"] and laboratories.file_mapping(table["headers"])["station"] == 0


@pytest.mark.parametrize("written,key", [("Desciption", "description"), ("Acquistion Date", "acquisition_year"), ("Loaction", "location"),
                                         ("Accountble Person", "accountable_person")])
def test_a_typing_mistake_in_a_heading_is_understood(written, key):
    assert it_assets.auto_map(["Qty", written]) == {key: 1}


def test_other_headings_are_not_taken_for_a_mistyped_one():
    assert it_assets.auto_map(["Brand", "Quantity", "Supplier", "Date Returned", "Model Number"]) == {}


@pytest.mark.parametrize("body", [f"Property No.\tDescription\n{ONE}\tCPU, ACER\n".encode("utf-16"), f"sep=;\nProperty No.;Description\n{ONE};CPU, ACER\n".encode(),
                                  f'City College,\nProperty No.,Description\n{ONE},"CPU, ACER"\n'.encode("cp1252")])
def test_a_csv_file_is_read_whatever_its_encoding_and_separator(body):
    assert _read(body, "a.csv") == (["Property No.", "Description"], [[ONE, "CPU, ACER"]])


@pytest.mark.parametrize("written,day", [("Sept. 3, 2023", "2023-09-03"), ("3rd of May 2023", "2023-05-03"), ("25-12-2023", "2023-12-25"), ("05/03/2023", "2023-05-03"),
                                         ("May 5,2023", "2023-05-05"), ("06/30/2022 10:00 AM", "2022-06-30"), ("2023-05-03T00:00:00", "2023-05-03"),
                                         ("August 9, 2023", "2023-08-09")])
def test_a_date_is_read_however_it_is_written(written, day):
    assert it_assets.parse_date(written)[0].isoformat() == day


@pytest.mark.parametrize("written,year", [("May 2023", 2023), ("05/2023", 2023), ("Sep-23", 2023), ("FY 2023", 2023), ("2019/2020", None), ("unknown", None)])
def test_only_a_sure_year_is_taken(written, year):
    assert it_assets.parse_year(written)[0] == year and bool(it_assets.parse_year(written)[1]) == (year is None)


@pytest.mark.parametrize("written,amount", [("Php. 1,234.00", "1234"), ("₱42,500.00 each", "42500"), ("12,000/pc", "12000"), ("1.234,56", "1234.56"),
                                            ("42500.5", "42500.5"), ("1,000.00 - 2,000.00", None), ("Free", None)])
def test_an_amount_is_read_however_it_is_written(written, amount):
    assert it_assets.parse_cost(written)[0] == (amount and Decimal(amount))
