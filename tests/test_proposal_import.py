"""Import from Proposal: extraction (services/shared/proposal_import.py), every format against the same expected items."""

import hashlib

import pytest

import proposal_fixtures as fx
from conftest import SAMPLE, read
from services.shared import proposal_import as pi

FIELDS = ("category", "particulars", "qty", "unit", "unit_cost", "total", "aip_ref")
NEEDS_TESSERACT = pytest.mark.skipif(not pi.find_tesseract(), reason="Tesseract OCR is not installed")
NEEDS_LIBREOFFICE = pytest.mark.skipif(not pi.find_libreoffice(), reason="LibreOffice is not installed")


def one(name, data=None, **options):
    return pi.extract_procurement([(name, data if data is not None else read(name))], options)[0]


def items(result):
    return [{k: row[k] for k in FIELDS} for row in result["rows"]]


def non_procurement_names(proposal):
    return {m["particulars"] for _, groups in proposal["non_procurement"] for _, ms in groups for m in ms}


# ------------------------------------------------------------------ every format, the same items
@pytest.mark.parametrize("name, proposal", [("basic", fx.BASIC), ("large", fx.LARGE)])
@pytest.mark.parametrize("extension", ["docx", "pdf", "xlsx", "csv"])
def test_text_formats_give_the_procurement_items(generated, name, proposal, extension):
    result = one(f"{name}.{extension}")
    assert result["status"] == "ok", result["message"]
    assert items(result) == fx.expected(proposal)
    assert not {r["particulars"] for r in result["rows"]} & non_procurement_names(proposal)


def test_table_split_in_two_with_repeated_header(generated):
    result = one("large_split.docx")
    assert result["status"] == "ok"
    assert items(result) == fx.expected(fx.LARGE)


def test_multi_page_pdf_repeats_the_header(generated):
    import pdfplumber
    with pdfplumber.open(str(generated / "large.pdf")) as document:
        pages = len(document.pages)
        headers = sum("Unit Cost" in (page.extract_text() or "") for page in document.pages)
    assert pages >= 3 and headers == pages  # the header row is on every page, and is not read as an item
    assert items(one("large.pdf")) == fx.expected(fx.LARGE)


def test_merged_category_and_aip_cells_reach_every_item(generated):
    rows = one("basic.docx")["rows"]
    assert [r["category"] for r in rows] == ["MOOE", "MOOE", "MOOE", "CO"]
    assert [r["aip_ref"] for r in rows] == ["1000-001", "1000-001", "1000-002", "2000-015"]


def test_wrapped_description_is_one_item(generated):
    for extension in ("docx", "pdf"):
        rows = one(f"basic.{extension}")["rows"]
        assert rows[2]["particulars"] == ("Tarpaulin printing, 3 x 6 ft, full colour with eyelets and rope for hanging")


def test_description_continued_on_the_next_row():
    data = ("DETAILED BUDGETARY REQUIREMENTS\nCategory,Particulars,Qty,Unit,Unit Cost,Total,AIP Ref. No.\n"
            "PROCUREMENT,,,,,,\nA. MOOE,Office chair with,2,unit,\"1,500.00\",\"3,000.00\",1-1\n"
            ",armrest and wheels,,,,,\n,Stapler,1,piece,90.00,90.00,1-2\nNON-PROCUREMENT,,,,,,\n,Food,9,pax,10,90,1-3\n")
    rows = one("p.csv", data.encode())["rows"]
    assert [r["particulars"] for r in rows] == ["Office chair with armrest and wheels", "Stapler"]


def test_numbered_headings_and_categories_without_a_category_column():
    data = ("Particulars,Qty,Unit,Unit Cost,Total,AIP Ref. No.\nI. PROCUREMENT,,,,,\nA. MOOE,,,,,\n"
            "Paper,2,ream,200,400,9-1\nB. Capital Outlay,,,,,\nPrinter,1,unit,8000,8000,9-2\nII. NON-PROCUREMENT,,,,,\n"
            "Snacks,5,pax,50,250,9-3\n")
    rows = one("p.csv", data.encode())["rows"]
    assert [(r["category"], r["particulars"]) for r in rows] == [("MOOE", "Paper"), ("Capital Outlay", "Printer")]


@pytest.mark.parametrize("text, section", [
    ("I. PROCUREMENT", "PROCUREMENT"), ("|. PROCUREMENT", "PROCUREMENT"), ("l. PROCUREMENT", "PROCUREMENT"),
    ("||. NON-PROCUREMENT", "NON-PROCUREMENT"), ("|I. NON-PROCUREMENT", "NON-PROCUREMENT"),
    ("Procurement of laptops", None)])
def test_section_headings_with_the_numeral_misread_by_ocr(text, section):
    assert pi._section([text]) == section


@pytest.mark.parametrize("text, scanned, name", [
    ("A. MOOE", False, "MOOE"), ("B.CO", False, "CO"), ("I.T. Equipment", False, "I.T. Equipment"),
    ("Cc.cO", True, "CO"), ("co", True, "CO"), ("C.CcoO", True, "CO"), ("A. MOOE", True, "MOOE"), ("B. Capital Outlay", True, "Capital Outlay"), ("co", False, "co")])
def test_category_names(text, scanned, name):
    assert pi._class_name(text, scanned) == name


def test_numbers_read_twice_are_kept_only_as_read():
    first = [("10", 95), ("250.50", 96), ("2,905.00", 94)]
    again = [("10", 95), ("250.50", 96), ("2,505.00", 80)]
    assert pi._agreed(first, again) == ([("10", 95), ("250.50", 96), ("2,505.00", 80)], [False] * 3)
    wrong = [("2", 95), ("100", 95), ("300", 95)]  # wrong in the document: read the same twice, never corrected
    assert pi._agreed(wrong, wrong) == (wrong, [False] * 3)
    kept, doubtful = pi._agreed([("", 0), ("100", 95), ("700", 95)], [("5", 60), ("100", 95), ("700", 95)])
    assert kept[0] == ("5", 60) and doubtful == [True, False, False]  # nothing settles it: to be checked


def test_dynamic_more_items_and_categories(generated):
    rows = one("large.docx")["rows"]
    assert len(rows) == 40
    assert {r["category"] for r in rows} == {"MOOE", "PS", "CO"}


# ------------------------------------------------------------------ amounts
def test_total_that_does_not_match_is_kept_and_flagged(generated):
    rows = one("large.docx")["rows"]
    flagged = [r for r in rows if "Qty × Unit Cost" in r["warning"]]
    assert len(flagged) == 1
    wrong = next(m for e in fx.expected(fx.LARGE) for m in [e] if m["particulars"] == flagged[0]["particulars"])
    assert flagged[0]["total"] == wrong["total"]  # the proposal's figure, not a corrected one
    assert all(not r["warning"] for r in rows if r is not flagged[0])


def test_numbers_that_need_checking():
    data = ("Category,Particulars,Qty,Unit,Unit Cost,Total,AIP Ref. No.\nPROCUREMENT,,,,,,\n"
            "MOOE,Rice,2.5,kg,50.00,125.00,1\nMOOE,Paint,1O,can,abc,300,2\nMOOE,Tape,3,,₱1 250.00,P3750,3\n")
    rows = one("p.csv", data.encode())["rows"]
    assert "not a whole number" in rows[0]["warning"] and rows[0]["qty"] == "2.5"
    assert "Qty “1O” is not a number" in rows[1]["warning"] and "Unit Cost “abc”" in rows[1]["warning"]
    assert rows[2]["unit_cost"] == "1250.00" and rows[2]["total"] == "3750.00"
    assert "Unit is missing" in rows[2]["warning"] and "Qty × Unit Cost" not in rows[2]["warning"]


# ------------------------------------------------------------------ problems, one file at a time
def test_missing_procurement_section(generated):
    result = one("no_procurement.docx")
    assert result["status"] == "error" and result["message"] == "PROCUREMENT section not found."


def test_no_budget_table():
    result = one("notes.csv", b"Name,Remarks\nJuan,hello\n")
    assert result["status"] == "error" and "table" in result["message"]


@pytest.mark.parametrize("name", ["damaged.docx", "damaged.pdf"])
def test_damaged_files(generated, name):
    result = one(name)
    assert result["status"] == "error" and "damaged" in result["message"]


def test_file_checks(generated):
    assert pi.check_file("basic.pdf", read("basic.pdf")) is None
    assert "not really a PDF" in pi.check_file("x.pdf", read("basic.docx"))
    assert "not supported" in pi.check_file("virus.exe", b"MZ")
    for name in ("basic.docx", "large.xlsx", "large.csv", "basic_photo_p1.jpg"):  # uploads are PDF only
        assert "Upload a PDF file" in pi.check_file(name, read(name))
    assert "empty" in pi.check_file("x.pdf", b"")


def test_missing_programs_are_reported_and_others_continue(generated, monkeypatch):
    monkeypatch.setattr(pi, "find_tesseract", lambda: None)
    monkeypatch.setattr(pi, "find_libreoffice", lambda: None)
    results = pi.extract_procurement([("basic_photo_p1.jpg", read("basic_photo_p1.jpg")),
                                      ("basic.doc", b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1" + b"\0" * 100),
                                      ("basic.docx", read("basic.docx"))])
    assert [r["status"] for r in results] == ["error", "error", "ok"]
    assert "Tesseract OCR, which is not installed" in results[0]["message"]
    assert "LibreOffice, which is not installed" in results[1]["message"]


def test_several_files_with_one_failure(generated):
    results = pi.extract_procurement([(n, read(n)) for n in ("basic.docx", "damaged.pdf", "large.xlsx")])
    assert [r["status"] for r in results] == ["ok", "error", "ok"]
    assert [len(r["rows"]) for r in results] == [4, 0, 40]


# ------------------------------------------------------------------ duplicates
def test_same_file_twice_is_read_once(generated):
    results = pi.extract_procurement([("a.docx", read("basic.docx")), ("copy.docx", read("basic.docx"))])
    assert [r["status"] for r in results] == ["ok", "skipped"]
    assert results[0]["file_hash"] == hashlib.sha256(read("basic.docx")).hexdigest() == results[1]["file_hash"]


def test_already_imported_is_skipped_without_reading(generated):
    digest = hashlib.sha256(read("basic.docx")).hexdigest()
    results = pi.extract_procurement([("a.docx", read("basic.docx")), ("b.docx", read("large.docx"))],
                                     {"skip_hashes": {digest}})
    assert [r["status"] for r in results] == ["skipped", "ok"]
    assert results[0]["message"] == "already imported, skipped"


def test_photos_of_one_proposal_have_one_hash_in_page_order(generated):
    pages = [(f"large_photo_p{i}.jpg", read(f"large_photo_p{i}.jpg")) for i in (1, 2, 3)]
    grouped = pi._group(pages, True)
    assert len(grouped) == 1 and grouped[0][0] == "large_photo_p1.jpg (+2 pages)"
    forward, backward = pi._hash(pages), pi._hash(list(reversed(pages)))
    assert forward != backward  # another order is another proposal
    assert len(pi._group(pages, False)) == 3  # unchecked: each photo is its own proposal


# ------------------------------------------------------------------ scans and photos (Tesseract)
@NEEDS_TESSERACT
@pytest.mark.parametrize("name, proposal", [("basic", fx.BASIC), ("large", fx.LARGE)])
def test_scanned_pdf(generated, name, proposal):
    result = one(f"{name}_scanned.pdf")
    assert result["status"] == "ok", result["message"]
    assert items(result) == fx.expected(proposal)


@NEEDS_TESSERACT
def test_single_photo(generated):
    result = one("basic_photo_p1.jpg")
    assert result["status"] == "ok", result["message"]
    assert items(result) == fx.expected(fx.BASIC)


@NEEDS_TESSERACT
def test_photos_as_pages_of_one_proposal(generated):
    pages = [(f"large_photo_p{i}.jpg", read(f"large_photo_p{i}.jpg")) for i in (1, 2, 3)]
    result = pi.extract_procurement(pages, {"photos_one_proposal": True})[0]
    assert result["status"] == "ok", result["message"]
    assert items(result) == fx.expected(fx.LARGE)


# ------------------------------------------------------------------ DOC, ODT, RTF (LibreOffice)
@NEEDS_LIBREOFFICE
@pytest.mark.parametrize("extension", ["doc", "odt", "rtf"])
def test_converted_formats(generated, extension):
    result = one(f"basic.{extension}")
    assert result["status"] == "ok", result["message"]
    assert items(result) == fx.expected(fx.BASIC)


# ------------------------------------------------------------------ the real proposal
@pytest.mark.skipif(not SAMPLE.is_file(), reason="tests/fixtures/sample_proposal.docx has not been added")
def test_real_sample_proposal():
    result = pi.extract_procurement([(SAMPLE.name, SAMPLE.read_bytes())])[0]
    assert result["status"] == "ok", result["message"]
    assert result["rows"] and all(r["particulars"] for r in result["rows"])
