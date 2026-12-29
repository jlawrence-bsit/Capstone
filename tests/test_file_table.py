"""A kept file as tables (services/shared/file_table.py). No database is used."""
import io

from openpyxl import Workbook

from services.shared import file_table


def test_a_sheet_is_shown_whole():
    grid = [[], ["", "LAB 1"], ["", "Checked in May"], ["", "", "INSTALLED"], ["", "PC #", "CLEAN", ""], ["", "1", "YES", "", "note"], [], ["", "2", "", ""]]
    assert file_table.table_of("LAB 1", grid) == {
        "name": "LAB 1", "lines": ["Checked in May"], "headers": ["PC #", "CLEAN", "Column E"], "rows": [["1", "YES", "note"], ["2", "", ""]]}
    assert file_table.table_of("Blank", [[], ["", ""]]) is None


def test_every_sheet_of_a_workbook_is_read(tmp_path):
    book = Workbook()
    book.active.append(["Item", "Qty"])
    book.active.append(["Chair", 3])
    book.create_sheet("Empty")
    book.create_sheet("More").append(["Item", "Remarks"])
    out = io.BytesIO()
    book.save(out)
    path = tmp_path / "a.xlsx"
    path.write_bytes(out.getvalue())
    tables, problem = file_table.read(path)
    assert problem is None and [(t["name"], t["rows"]) for t in tables] == [("Sheet", [["Chair", "3"]]), ("More", [])]


def test_a_csv_is_read(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("Item,Qty\nTable ñ,2\n", encoding="utf-8")
    assert file_table.read(path)[0][0]["rows"] == [["Table ñ", "2"]]
