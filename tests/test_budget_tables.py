"""The Procurement and Non-Procurement tables shown on a proposal's page (services/procurement_officer/budget_tables.py)."""
import pytest
from flask import Flask

import proposal_fixtures as fx
from conftest import read
from services.procurement_officer import budget_tables
from services.shared import proposal_import as pi

HEAD = ["", "Particulars", "Qty", "Unit", "Unit Cost", "Total", "AIP Ref. No."]
FORM = [["PROPOSAL NO.", ":", "2027-CCSFP-03", pi.LEFT, pi.LEFT], ["TOTAL BUDGETARY\nREQUIREMENT AMOUNT", ":", "30,000.00", pi.LEFT, pi.LEFT]]


def stream(*rows):
    return [(r, {"kind": "table"}) if isinstance(r, list) else ([r], {"kind": "paragraph"}) for r in rows]


def form(total="30,000.00"):
    """Laid out like the college's form: its heading on every page, and a row cut in two by the end of a page."""
    return stream(*FORM, "E. DETAILED BUDGETARY REQUIREMENTS", HEAD, ["I. PROCUREMENT", pi.LEFT, "", "", "", "", ""],
                  ["A. MOOE", "Lights and\nsounds", "1", "Set", "12,000.00", "12,000.00", "3000-2-\n006"],
                  [pi.UP, "Lunch", "2", "Pax", "4,000.00", "8,000.00", pi.UP],
                  ["II. NON-PROCUREMENT", pi.LEFT, "", "", "", "", ""],
                  ["", "Prize", "3", "Group", "1st Place \u2013\n5,000.00\n2nd Place \u2013\n3,000.00", "10,000.00", "3000"],
                  "Page 2 of 5", *FORM, ["", "", "", "", "3rd Place \u2013\n2,000.00", "", ""],
                  ["GRAND TOTAL BUDGETARY REQUIREMENT", pi.LEFT, pi.LEFT, pi.LEFT, pi.LEFT, total, ""],
                  "F. PROJECT MANAGEMENT", ["a", "b", "c", "d", "e", "f", "g"])


def texts(section):
    return [[cell["text"] for cell in row["cells"]] for row in section["rows"]]


def test_the_form_of_the_college():
    result = budget_tables.tables(form())
    first, second = result["sections"]
    assert (first["name"], first["items"], first["total"]) == ("Procurement", 2, "20,000.00")
    assert (second["name"], second["items"], second["total"]) == ("Non-Procurement", 1, "10,000.00")
    assert texts(first)[0] == ["A. MOOE", "Lights and sounds", "1", "Set", "12,000.00", "12,000.00", "3000-2-006"]
    assert first["rows"][0]["cells"][0]["rows"] == 2 and len(first["rows"][1]["cells"]) == 5  # merged as in the file
    assert texts(second)[0][3] == "1st Place \u2013 5,000.00\n2nd Place \u2013 3,000.00\n3rd Place \u2013 2,000.00"
    assert second["columns"][0]["label"] == "Particulars"  # a column with no heading and no text is left out
    assert result["grand_total"] == "30,000.00" and result["notes"] == []


def test_a_grand_total_that_does_not_match_is_said():
    assert "add up to \u20b130,000.00" in budget_tables.tables(form("31,000.00"))["notes"][0]


def test_columns_follow_the_file():
    result = budget_tables.tables(stream(
        ["Item", "Specification", "Quantity", "Unit", "Unit Price", "Amount", "Supplier"], ["NON-PROCUREMENT"] + [""] * 6,
        ["Paper", "A4", "2", "ream", "200", "400", "Any"], ["Subtotal", "", "", "", "", "400", ""]))
    section = result["sections"][0]
    assert [c["label"] for c in section["columns"]] == ["Item", "Specification", "Quantity", "Unit", "Unit Price", "Amount", "Supplier"]
    assert section["rows"][-1]["kind"] == "total" and section["total"] is None  # the file has its own


def test_a_document_without_the_table():
    assert "No Procurement" in budget_tables.tables(stream("A letter", ["a", "b"]))["message"]


@pytest.mark.parametrize("name, proposal", [("basic", fx.BASIC), ("large", fx.LARGE)])
@pytest.mark.parametrize("extension", ["docx", "pdf", "xlsx", "csv"])
def test_every_format_has_both_tables(generated, name, proposal, extension):
    result = budget_tables.tables(pi.read_rows([(f"p.{extension}", read(f"{name}.{extension}"))])[1])
    assert [s["name"] for s in result["sections"]] == ["Procurement", "Non-Procurement"], result
    for section, key in zip(result["sections"], ("procurement", "non_procurement")):
        items = [m for _, groups in proposal[key] for _, ms in groups for m in ms]
        assert section["items"] == len(items)
        width = len(section["columns"])
        shown = " ".join(" ".join(row) for row in texts(section))
        assert all(m["particulars"] in shown for m in items)
        covered = [0] * width  # every row fills the sheet, with its merged cells
        for row in section["rows"]:
            assert sum(c["columns"] for c in row["cells"]) + sum(1 for n in covered if n) == width
            free = [i for i, n in enumerate(covered) if not n]
            covered = [max(0, n - 1) for n in covered]
            for cell in row["cells"]:
                for _ in range(cell["columns"]):
                    covered[free.pop(0)] = cell["rows"] - 1


def test_what_was_read_is_kept(tmp_path, monkeypatch):
    app = Flask(__name__, instance_path=str(tmp_path))
    file = tmp_path / "x.pdf"
    file.write_bytes(b"%PDF- one")
    calls = []
    monkeypatch.setattr(pi, "read_rows", lambda parts: calls.append(1) or ("PDF table", form()))
    monkeypatch.setattr(budget_tables.pdf_password, "unlock", lambda data, password: data)
    with app.app_context():
        assert budget_tables.saved(file) is None
        first = budget_tables.read(file, "x.pdf")
        assert budget_tables.read(file, "x.pdf") == first == budget_tables.saved(file) and len(calls) == 1
        file.write_bytes(b"%PDF- two")  # another file is read on its own
        assert budget_tables.saved(file) is None


def test_a_locked_pdf_is_read_with_its_password_and_nothing_is_kept(generated, tmp_path):
    app = Flask(__name__, instance_path=str(tmp_path))
    file = tmp_path / "x.pdf"
    file.write_bytes(fx.encrypt_pdf(read("basic.pdf"), "secret"))
    with app.app_context():
        asked = budget_tables.read(file, "x.pdf")
        assert asked["locked"] and not asked["wrong"] and not asked["sections"]
        assert budget_tables.read(file, "x.pdf", "other")["wrong"]
        assert [s["name"] for s in budget_tables.read(file, "x.pdf", "secret")["sections"]] == ["Procurement", "Non-Procurement"]
        assert budget_tables.saved(file) is None and budget_tables.read(file, "x.pdf")["locked"]
