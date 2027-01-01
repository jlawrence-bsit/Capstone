"""IT Asset imports: each file keeps its own display, while its rows are connected to the same physical assets
(services/lab_custodian/asset_imports.py).

The page tests run against the configured database but leave nothing in it: each runs in one transaction that is
rolled back; kept files go to a temporary folder."""

import io
import json
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import Workbook

from clients import app, client_for, no_access_denied_rows  # noqa: F401 - fixtures
from services.lab_custodian import asset_imports as imports
from services.lab_custodian import it_assets as rules
from services.shared.proposal_import import find_tesseract

FILES = Path(__file__).parent / "fixtures" / "assets"
PDF_ROWS = [["ZZ-2023-0001", "Laptop computer 1", "ZZLAP0001", "CCSFP", "Good"],
            ["ZZ-2023-0002", "Laptop computer 2", "ZZLAP0002", "CCSFP", "For Repair"],
            ["ZZ-2023-0003", "Laptop computer 3", "ZZLAP0003", "CCSFP", "Good"],
            ["ZZ-2023-0004", "Laptop computer 4", "ZZLAP0004", "CCSFP", "For Repair"]]


def _xlsx(*sheets):
    book = Workbook()
    book.remove(book.active)
    for n, rows in enumerate(sheets, 1):
        sheet = book.create_sheet(f"Sheet {n}")
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _index(*assets):
    """An Index of (id, Property Number, [serials]) without the database."""
    index = object.__new__(imports.Index)
    from collections import defaultdict
    index.names, index.numbers, index.codes = {}, defaultdict(set), defaultdict(set)
    index.serials, index.of_asset = defaultdict(set), defaultdict(set)
    for id_, number, serials in assets:
        index.names[id_] = number
        index.numbers[imports.number_key(number)].add(id_)
        for serial in serials:
            index.add_serial(id_, serial)
    return index


# ------------------------------------------------------------------ reading
def _table(app, name):
    with app.app_context():
        return imports.read_import(name, (FILES / name).read_bytes())


def test_an_xls_file_keeps_its_own_columns_and_values(app):
    table = _table(app, "assets.xls")
    assert table["headers"] == ["Asset Tag", "Item Name", "Serial No.", "Date Acquired", "Unit Cost", "Warranty"]
    assert [imports.cell_text(c) for c in table["rows"][0][1:]] == \
        ["ZZ-2024-0001", "Printer", "ZZPRN0001", "03/05/2024", "8,500.00", "3 years"]


@pytest.mark.parametrize("name", ["assets.pdf", "assets_no_lines.pdf"])  # ruled over two pages; no lines at all
def test_a_pdf_table_is_read_as_one_table(app, name):
    table = _table(app, name)
    assert table["headers"] == ["Property No.", "Description", "Serial Number", "Office", "Condition"]
    assert [row[1:] for row in table["rows"]] == PDF_ROWS  # the headings repeated on page 2 are not a row


@pytest.mark.skipif(not find_tesseract(), reason="Tesseract OCR is not installed")
def test_a_scanned_pdf_is_read_with_ocr(app):
    table = _table(app, "assets_scanned.pdf")
    assert table["source"] == "Scanned PDF (OCR)"
    assert [row[1:3] for row in table["rows"]] == [row[:2] for row in PDF_ROWS]


def test_files_that_cannot_be_read_say_why(app):
    with app.app_context():
        for name, body in (("a.docx", b"x"), ("a.pdf", b"not a pdf"), ("a.xls", b"not excel"), ("a.xlsx", b"")):
            with pytest.raises(rules.ImportError_):
                imports.read_import(name, body)


def test_every_sheet_that_lists_assets_is_read_and_notes_are_not(app):
    body = _xlsx([["PC #", "Property No.", "Issues"], [1, "A-1", "None"]], [["Property No.", "Issue"], ["B-1", "Fan"]],
                 [["Notes on rows 222 to 330"], ["COLUMN", "ROWS", "WHAT WAS ENTERED"],
                  ["NEW PROPERTY CODE", "222-241 (Lab 1)", "2025-05-030-0521-20 to 2025-05-030-0540-20"],
                  ["ACQUISITION COST", "222-330", "42,500 each"], [117, "Lab 2 PC 9", "TD300KGNNS001225000797"]])
    with app.app_context():
        table = imports.read_import("a.xlsx", body)
    assert table["left_out"] == ["Sheet 3"]
    assert table["headers"] == ["Sheet", "PC #", "Property No.", "Issues", "Issue"]
    assert table["rows"] == [[2, "Sheet 1", "1", "A-1", "None", ""], [3, "Sheet 2", "", "B-1", "", "Fan"]]


# ------------------------------------------------------------------ columns
def _map(headers, *rows, index=None):
    return imports.map_columns(headers, [[n, *r] for n, r in enumerate(rows, 2)], index or _index())


def test_identifiers_are_recognized_whatever_the_columns_are_called():
    assert _map(["Equipment Serial Number", "PAR No.", "Particulars"]) == \
        {"serial_number": 0, "property_number": 1, "description": 2}
    found = _map(["Ref", "Code", "X"], ["1", "2025-05-030-0301-20", "SN1234"], ["2", "2025-05-030-0302-20", "SN5678"],
                 index=_index((1, "A", ["SN1234"]), (2, "B", ["SN5678"])))
    assert found["property_number"] == 1 and found["serial_number"] == 2  # known by their values


def test_the_files_own_condition_column_is_used():
    assert _map(["Property No.", "Status", "Physical Condition"])["condition"] == 2
    assert _map(["Property No.", "Status"], ["A-1", "Working"], ["A-2", "For Repair"])["condition"] == 1
    assert "condition" not in _map(["Property No.", "Status"], ["A-1", "Issued"], ["A-2", "Returned"])
    assert "condition" not in _map(["Property No.", "Air Conditioner"])


# ------------------------------------------------------------------ asset identity
def test_a_row_is_connected_by_property_number_and_serial_number():
    index = _index((1, "2025-05-030-0001-20", ["SN0001"]), (2, "2025-05-030-0002-20", ["SN0002"]), (3, "P-3", []))
    find = lambda number, serial="": index.find(imports.number_key(number), serial)[0]
    assert find("2025–05–030–0001–20") == 1          # another kind of dash
    assert find("", "SN0002") == 2                   # the serial number alone
    assert find("SN0002") == 2                       # a serial number under "Property Number"
    assert find("P-3", "SN0009") == 3                # its serial number was not known yet
    assert find("P-9", "SN0009") == "new"
    assert find("") is None and find("", "SN0009") is None
    assert find("2025-05-030-0001-20", "SN0002") == 1           # they disagree: the Property Number decides
    assert find("P-9", "SN0001") == 1                           # another Property Number for a saved item: not a new one
    assert "SN0001" in index.find("2025-05-030-0001-20", "SN0009")[1]  # and the row says what is saved


def test_the_warranty_counts_from_the_first_import_that_gave_it():
    asset = SimpleNamespace(acquisition_year=2024)
    listed = [{"row": None}, {"row": {"warranty": "3 years"}}, {"row": {"warranty": "10 years"}}]
    assert imports.warranty(asset, listed, date(2026, 1, 1))["detail"] == "Until 2027"
    assert imports.warranty(asset, listed, date(2028, 1, 1))["status"] == "expired"
    assert imports.warranty(asset, [{"row": {"warranty": "05/30/2025"}}], date(2026, 1, 1))["detail"] == "Ended May 30, 2025"
    assert imports.warranty(asset, []) is None


# ------------------------------------------------------------------ the pages, from file to display
@pytest.fixture
def world(app, monkeypatch, tmp_path):
    """One transaction for a whole test: a commit only releases a savepoint in it, and it is rolled back at the end."""
    import threading
    import app as application
    from sqlalchemy.orm import scoped_session, sessionmaker
    from database.connection import db
    from services.shared import audit
    client = client_for(app, "Laboratory Custodian")
    pending = tmp_path / "pending"
    pending.mkdir()
    monkeypatch.setattr(rules, "import_folder", lambda: tmp_path)
    monkeypatch.setattr(rules, "_pending_folder", lambda: pending)
    monkeypatch.setattr(application, "start_background_reminders", lambda *args: None)
    monkeypatch.setattr(audit, "log_event", lambda *args, **kw: None)
    with app.app_context():
        connection = db.engine.connect()
        outer = connection.begin()
        make = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", query_cls=db.Query)
        usual, here = db.session.session_factory, threading.get_ident()
        shared = scoped_session(lambda: make() if threading.get_ident() == here else usual())
        shared()
        monkeypatch.setattr(db, "session", shared)
        monkeypatch.setattr(shared, "remove", lambda: None)
        try:
            yield client
        finally:
            scoped_session.remove(shared)
            outer.rollback()
            connection.close()


def _token(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html)[1]


def _upload(client, body, name="zz.xlsx"):
    csrf = _token(client.get("/my/it-assets/all").get_data(as_text=True))
    sent = client.post("/my/it-assets/import", data={"csrf_token": csrf, "file": (io.BytesIO(body), name)},
                       content_type="multipart/form-data")
    assert sent.status_code == 302 and "/import/" in sent.location, sent.location
    return sent.location


def _confirm(client, url, **sent):
    html = client.get(url).get_data(as_text=True)
    done = client.post(url + "/confirm", data={
        "csrf_token": _token(html), "digest": re.search(r'name="digest" value="(\w+)"', html)[1],
        **{key: json.dumps(value) for key, value in sent.items()}})
    assert done.status_code == 302 and done.location == "/my/it-assets", done.location
    from database.models import ItAssetImport
    newest = ItAssetImport.query.order_by(ItAssetImport.import_id.desc()).first()
    return html, SimpleNamespace(location=f"/my/it-assets/imports/{newest.import_id}")


def _asset(number):
    from database.models import ItAsset
    return ItAsset.query.filter_by(property_number=number).populate_existing().one()


FIRST = [["Property No.", "Item", "Serial No.", "Date Acquired", "Cost", "Warranty"],
         ["ZZ-T-1", "Printer", "ZZSNT0001", "2023", 8500, "5 years"], ["ZZ-T-2", "Scanner", "ZZSNT0002", "2024", 4200, ""]]
SECOND = [["S/N", "Physical Condition", "Room", "Year Acquired", "Amount", "Custom Field"],
          ["ZZSNT0001", "For Repair", "Lab 9", "2026", 99, "kept as is"]]


def test_each_import_has_its_own_display_and_the_asset_goes_on(world):
    from database.models import ItAsset, ItAssetImport
    before = ItAsset.query.count()
    preview, saved = _confirm(world, _upload(world, _xlsx(FIRST)), edits={"0": {"6": "Good"}, "1": {"1": "Changed"}})
    assert 'data-label="Condition"' not in preview and 'data-label="Remarks"' not in preview  # the file has neither
    first = world.get(saved.location).get_data(as_text=True)
    assert "Date Acquired" in first and "Scanner" in first and "Changed" not in first  # not editable
    asset = _asset("ZZ-T-1")
    assert (asset.condition, asset.acquisition_year, float(asset.acquisition_cost)) == (None, 2023, 8500)
    assert _asset("ZZ-T-2").description == "Scanner SERIAL NO. ZZSNT0002"

    _, again = _confirm(world, _upload(world, _xlsx(SECOND)))
    second = world.get(again.location).get_data(as_text=True)
    assert again.location != saved.location
    assert "Custom Field" in second and "Kept as is" in second and "Date Acquired" not in second
    assert world.get(saved.location).get_data(as_text=True).count("<tr") == first.count("<tr")  # the first one stays
    assert ItAsset.query.count() == before + 2  # the same printer, not another one
    asset = _asset("ZZ-T-1")
    assert (asset.acquisition_year, float(asset.acquisition_cost)) == (2023, 8500)  # its history is not replaced
    assert (asset.condition, asset.location) == ("For Repair", "Lab 9")
    page = world.get(f"/my/it-assets/{asset.asset_id}").get_data(as_text=True)
    refs = [imports.reference(r) for r in ItAssetImport.query.order_by(ItAssetImport.import_id.desc()).limit(2)]
    assert len(set(refs)) == 2 and "Until 2028" in page  # the references are listed on the imports page
    assert all(ref in world.get("/my/it-assets/imports").get_data(as_text=True) for ref in refs)


def test_the_main_page_shows_the_newest_import_with_later_edits(world, monkeypatch):
    from database.connection import db
    from database.models import AdminActivityLog
    from openpyxl import load_workbook
    _confirm(world, _upload(world, _xlsx(FIRST), "first.xlsx"))
    _confirm(world, _upload(world, _xlsx(SECOND), "second.xlsx"))
    page = world.get("/my/it-assets").get_data(as_text=True)
    assert "second.xlsx" in page and "Custom Field" not in page and "Matched" not in page
    assert [_cells(page, name)["ZZ-T-1"] for name in rules.LISTED.values()] == [
        "ZZ-T-1", "2026", "Printer Serial No. ZZSNT0001", "99", "Lab 9", "For Repair"]  # not in the file (the code, the item): the asset's own
    assert 'data-more="ZZSNT0001 kept as is"' in page  # the search finds the file's other columns
    asset = _asset("ZZ-T-1")
    # Back and Cancel of Edit return to where it was opened: this page, or the asset's page.
    details = f"/my/it-assets/{asset.asset_id}"
    assert f"{details}/edit" not in page and ">Actions<" not in page  # a row opens the item; Edit is on its page
    leave = lambda url: re.findall(r'class="(?:appearance-back-button|schedule-btn)" href="([^"]+)"(?: aria-label|>Cancel)',
                                   world.get(url).get_data(as_text=True))
    assert leave(f"{details}/edit?opened=list") == ["/my/it-assets"] * 2
    assert leave(f"{details}/edit") == [details] * 2 and leave(details) == ["/my/it-assets"]
    asset.condition = "Repaired today"
    db.session.add(AdminActivityLog(action=rules.EDIT_ACTIONS["condition"], category="USER",
                                    remarks=rules.edit_remark(asset, rules.FIELD_BY_KEY["condition"], "For Repair", "Repaired today")))
    db.session.commit()
    for url in ("/my/it-assets", details):
        assert "Repaired today" in world.get(url).get_data(as_text=True)
    sheet = load_workbook(io.BytesIO(world.get("/my/it-assets/export-latest").data)).active
    assert [c.value for c in sheet[1]] == SECOND[0] and sheet["B2"].value == "Repaired today"
    everything = world.get("/my/it-assets/all?q=ZZ-T-").get_data(as_text=True)
    assert "ZZ-T-1" in everything and "ZZ-T-2" in everything
    assert world.get("/my/it-assets?acquired=2025").location == "/my/it-assets/all?acquired=2025"


def test_the_same_file_again_is_a_new_import(world):
    _, one = _confirm(world, _upload(world, _xlsx(FIRST)))
    _, two = _confirm(world, _upload(world, _xlsx(FIRST)))
    assert one.location != two.location and "ZZSNT0001" in world.get(two.location).get_data(as_text=True)


def test_importing_the_same_file_again_says_so(world):
    note = lambda: re.search(r"(?:File imported|File re-imported)[^<\"]*", world.get("/my/it-assets").get_data(as_text=True))[0].strip()
    body = _xlsx([["Property No.", "Condition"], ["ZZ-T-1", "Good"]])
    _confirm(world, _upload(world, body, "one.xlsx"))
    assert note() == "File imported successfully."
    _confirm(world, _upload(world, body, "one.xlsx"))
    assert note() == "File re-imported successfully. No changes detected."
    from database.connection import db
    _asset("ZZ-T-1").condition = "Fair"  # edited on its page since: the file's own comes back
    db.session.commit()
    _confirm(world, _upload(world, body, "one.xlsx"))
    assert note() == "File re-imported successfully. 1 equipment item updated."
    _confirm(world, _upload(world, _xlsx([["Property No.", "Condition"], ["ZZ-T-1", "Fair"]]), "one.xlsx"))
    assert note() == "File imported successfully."  # the same name, another file


def test_blank_cells_never_empty_a_saved_value(world):
    _confirm(world, _upload(world, _xlsx([["Property No.", "Remarks", "Condition"], ["ZZ-T-1", "Checked", "Good"]])))
    _confirm(world, _upload(world, _xlsx([["Property No.", "Remarks", "Condition"], ["ZZ-T-1", None, None]])))
    assert (_asset("ZZ-T-1").remarks, _asset("ZZ-T-1").condition) == ("Checked", "Good")


def _cells(html, label):
    """{property number: the cell of that column, without tags} of an import table."""
    table = re.search(r"<table[^>]*(?:data-import-rows|data-filter-table).*?</table>", html, re.S)[0]
    table = re.sub(r'<input[^>]* value="([^"]*)"[^>]*>', r"\1 ", table)  # what is in a field
    return {re.search(r"ZZ-\w+-\d", row)[0]: " ".join(re.sub(r"<[^>]+>", " ", re.search(
        rf'data-label="{label}"[^>]*>(.*?)</td>', row, re.S | re.I)[1]).split()) for row in table.split("<tr")[2:]}


def _kept(numbers):
    return [_asset(n).condition for n in numbers]


def test_the_condition_is_retrieved_kept_or_replaced_after_review(world):
    numbers = [f"ZZ-T-{n}" for n in range(1, 6)]
    _confirm(world, _upload(world, _xlsx([["Property No.", "Serial No.", "Condition"], *(
        [n, f"ZZSNT000{i}", v] for i, (n, v) in enumerate(zip(numbers, ["Good", None, "Good", None, "Good"]), 1))])))
    first = ["Good", None, "Good", None, "Good"]
    assert _kept(numbers) == first

    # No Condition or Remarks column: none is added, and what is saved stays with the asset.
    html, saved = _confirm(world, _upload(world, _xlsx([["Property No.", "Office"], ["ZZ-T-1", "x"], ["ZZ-T-2", "x"]])))
    page = world.get(saved.location).get_data(as_text=True)
    main = world.get("/my/it-assets").get_data(as_text=True)
    assert 'data-label="Office"' in html and 'data-label="Office"' in page
    assert 'data-label="Office"' not in main and 'data-fact-office="X"' in main  # a filter of the main list, not a column
    for shown in (html, page, main):
        assert "Added column" not in shown and 'data-label="Remarks"' not in shown
        assert ('data-label="Condition"' in shown) == (shown is main)  # the list has the saved one
    assert _kept(numbers) == first

    # Its own column, in another order: blank keeps, a new one fills, a different one is shown for review.
    rows = [["ZZ-T-1", None, None], ["ZZ-T-2", None, "Fair"], [None, "ZZSNT0003", "For Repair"], ["ZZ-T-4", None, None],
            ["ZZ-T-5", None, "N/A"], ["ZZ-N-1", None, "New"], ["ZZ-N-2", None, None]]
    review = _upload(world, _xlsx([["CONDITION", "Property No.", "Serial No."],
                                   *([v, number, serial] for number, serial, v in rows)]))
    preview = world.get(review).get_data(as_text=True)
    assert _cells(preview.replace("ZZSNT0003", "ZZ-T-3"), "CONDITION") == {  # a blank shows the saved one
        "ZZ-T-1": "Good", "ZZ-T-2": "Fair", "ZZ-T-3": "For Repair", "ZZ-T-4": "", "ZZ-T-5": "Good", "ZZ-N-1": "New", "ZZ-N-2": ""}
    assert "<th>Status" not in preview and "import-note" not in preview and "import-change" not in preview  # the file alone
    assert _kept(numbers) == first  # nothing is replaced before Confirm
    _confirm(world, review)
    after = ["Good", "Fair", "For Repair", None, "Good", "New", None]
    assert _kept(numbers + ["ZZ-N-1", "ZZ-N-2"]) == after


def test_a_column_that_an_earlier_import_added_is_not_shown(world):
    from database.connection import db
    from database.models import ItAssetImport
    heads = lambda url: [re.sub(r"<.*", "", h, flags=re.S).strip() for h in re.findall(
        r"<th(?: [^>]*)?>(.*?)</th>", world.get(url).get_data(as_text=True), re.S)]
    _confirm(world, _upload(world, _xlsx([["Property No.", "Condition", "Remarks"], ["ZZ-T-1", "Good", "Old"]])))
    review = _upload(world, _xlsx([["Property No.", "2025 Remarks", "Office"], ["ZZ-T-1", "Checked", "x"]]))
    assert heads(review) == ["Property No.", "2025 Remarks", "Office"]  # the file's own columns, no Status
    order = list(rules.LISTED.values())  # the list: always the same columns
    html, _ = _confirm(world, review)
    assert _cells(html, "2025 Remarks") == {"ZZ-T-1": "Checked"}
    assert heads("/my/it-assets") == order and (_asset("ZZ-T-1").condition, _asset("ZZ-T-1").remarks) == ("Good", "Checked")

    # An earlier import, saved with an added Condition at the end or before Remarks, is shown without it.
    record = ItAssetImport.query.order_by(ItAssetImport.import_id.desc()).first()
    saved = record.report
    for place in (3, 1):
        report = json.loads(saved)
        for cells, value in ((report["headers"], "Condition"), (report["rows"][0]["cells"], "Good")):
            cells.insert(place, value)
        report.update(condition=place, condition_added=True, remarks_added=False, remarks=report["remarks"] + (place == 1))
        record.report = json.dumps(report)
        db.session.commit()
        page = world.get("/my/it-assets").get_data(as_text=True)
        assert heads("/my/it-assets") == order
        assert "Checked" not in page and 'data-fact-office="X"' in page


@pytest.mark.parametrize("key, names", [
    ("property_number", ["Property Code", "PROPERTY NUMBER", "Property No.", "Property #", "Prop. Code", "Property No./Code", "Asset Code", "Code"]),
    ("acquisition_year", ["Acquisition Date", "Date Acquired", "Year Purchased", "Acquired"]),
    ("description", ["Description", "Item", "Articles", "Asset Name", "Name of Property"]),
    ("accountable_person", ["Accountable Officer", "Person Responsible", "Person-in-Charge"]),
    ("acquisition_cost", ["Unit Value", "Acquisition Cost/ Unit Value", "Purchase Cost", "Cost per Unit"]),
    ("location", ["Location", "Room Number", "Laboratory Room"])])
def test_different_names_of_a_field_are_the_same_field(key, names):
    for name in names:
        assert _map(["Fund", name], ["GAA", "x"]).get(key) == 1, name


def test_the_surest_name_is_the_field_when_a_file_has_two():
    found = _map(["Asset Code", "Item", "Total Cost", "Property No.", "Description", "Unit Cost"], ["a", "b", "9", "c", "d", "3"])
    assert (found["property_number"], found["description"], found["acquisition_cost"]) == (3, 4, 5)


def _sheet(world, url):
    from openpyxl import load_workbook
    return [["" if value is None else value for value in row] for row in load_workbook(io.BytesIO(world.get(url).data)).active.iter_rows(values_only=True)]


@pytest.mark.parametrize("written, shown", [
    ("OLD", "Old"), ("PROPERTY NO.", "Property No."), ("unit cost", "Unit Cost"), ("DATE OF PURCHASE", "Date of Purchase"),
    ("CPU SERIAL NO.", "CPU Serial No."), ("ICS NO.", "ICS No."), ("PC #", "PC #"), ("S/N", "S/N"), ("MOOE", "MOOE"), ("Date Acquired", "Date Acquired"),
    ("\U0001d40e\U0001d40b\U0001d403  CODE", "Old Code")])  # bold letters of another font
def test_headings_have_one_style_however_a_file_writes_them(written, shown):
    assert rules.tidy_heading(written) == shown


def test_the_assignment_comes_first_and_starts_with_the_accountable_person(world):
    _confirm(world, _upload(world, _xlsx([["Property No.", "Condition", "Location", "Assigned To", "Accountable Person"], ["ZZ-T-1", "GC", "Room 1", "BEN", "ANA"]])))
    for end in ("", "/edit"):
        page = world.get(f"/my/it-assets/{_asset('ZZ-T-1').asset_id}{end}").get_data(as_text=True)
        places = [page.index(text) for text in (">Assignment</h4>", ">Accountable Person<", ">Location<", ">Assigned To<", ">Current Status</h4>", ">Condition<")]
        assert places == sorted(places)


def test_a_column_named_only_old_is_the_old_property_number(world):
    _confirm(world, _upload(world, _xlsx([["DESCRIPTION", "PROPERTY CODE", "FUND SOURCE", "OLD"], ["Aircon", "ZZ-T-1", "GAA", ""]])))
    page = world.get(f"/my/it-assets/{_asset('ZZ-T-1').asset_id}").get_data(as_text=True)
    assert page.index("<dt>Old Property Code</dt>") < page.index("<dt>Property Number</dt>") < page.index("<dt>Fund Source</dt>")
    assert _sheet(world, "/my/it-assets/export-latest")[0] == ["DESCRIPTION", "PROPERTY CODE", "FUND SOURCE", "OLD"]  # the file's own


def test_an_old_column_of_an_earlier_import_is_named_and_placed_the_same(world):
    from database.connection import db
    from database.models import ItAssetImport
    _confirm(world, _upload(world, _xlsx([["PROPERTY CODE", "OLD"], ["ZZ-T-1", ""]])))
    record = ItAssetImport.query.order_by(ItAssetImport.import_id.desc()).first()
    record.column_map = json.dumps({"property_number": "PROPERTY CODE"})  # imported before "OLD" was known
    db.session.commit()
    page = world.get(f"/my/it-assets/{_asset('ZZ-T-1').asset_id}").get_data(as_text=True)
    assert page.count("<dt>Old Property Code</dt>") == 1 and page.index("<dt>Old Property Code</dt>") < page.index("<dt>Property Number</dt>")


def test_the_exports_have_every_column_and_row_of_the_files(world):
    first = [["No.", "Supplier", "Old Property No.", "PROPERTY CODE", "Date Acquired", "Description", "Serial No.", "Unit Cost", "2025 Remarks", "Empty"],
             ["1", "Acme", "OLD-1", "ZZ-T-1", "05/06/2024", "Projector", "ZZSNT0001", "12,500.00", "Checked", ""],
             ["2", "", "", "", "", "A row without a number", "", "", "", ""]]
    _confirm(world, _upload(world, _xlsx(first), "first.xlsx"))
    assert _sheet(world, "/my/it-assets/export-latest") == first  # as the file: hidden and blank columns, every row

    _confirm(world, _upload(world, _xlsx([["Property No.", "Lamp Hours", "Office"], ["ZZ-T-2", "320", "Registrar"]]), "second.xlsx"))
    heads, *rows = _sheet(world, "/my/it-assets/export?q=ZZ-T-")
    assert set(first[0]) - {"PROPERTY CODE"} | {"Property No.", "Lamp Hours", "Office"} <= set(heads)
    one, two = (dict(zip(heads, row)) for row in sorted(rows, key=lambda row: row[heads.index("Property No.")]))
    assert [one[h] for h in ("Property No.", "Supplier", "Old Property No.", "Date Acquired", "Serial No.", "Unit Cost", "2025 Remarks")] == [
        "ZZ-T-1", "Acme", "OLD-1", "05/06/2024", "ZZSNT0001", 12500, "Checked"]
    assert (two["Property No."], two["Lamp Hours"], two["Office"], two["Supplier"]) == ("ZZ-T-2", "320", "Registrar", "")

    # View: the old number before the present one, wherever the file has it.
    details = world.get(f"/my/it-assets/{_asset('ZZ-T-1').asset_id}").get_data(as_text=True)
    assert details.index("<dt>Old Property Code") < details.index("<dt>Property Number")


def test_the_lists_show_the_standard_columns_and_the_view_page_the_others(world):
    head = ["PROPERTY CODE", "ACQUISITION DATE", "DESCRIPTION", "ACCOUNTABLE PERSON", "ACQUISITION COST/ UNIT VALUE", "LOCATION"]
    row = ["ZZ-T-1", "2024", "Projector (EPSON)", "ANA CRUZ", "12,500.00", "Room 5"]
    _confirm(world, _upload(world, _xlsx([["SUPPLIER", *reversed(head), "Office", "Lamp Hours"], ["Acme", *reversed(row), "Registrar", "320"]])))
    names = ["Property Code", "Acquisition Date", "Description", "Acquisition Cost / Unit Value", "Location", "Condition"]
    for url in ("/my/it-assets", "/my/it-assets/all?q=ZZ-T-1"):
        page = world.get(url).get_data(as_text=True)
        assert re.findall(r'<td data-label="([^"]+)"', page) == names
        cells = [" ".join(re.sub(r"<[^>]+>", " ", cell).split()) for cell in re.findall(r'<td data-label=.*?>(.*?)</td>', page, re.S)]
        assert cells == [*row[:2], "Projector (Epson)", *row[4:], "—"]  # one style (services/shared/neat_text.py)
    details = world.get(f"/my/it-assets/{_asset('ZZ-T-1').asset_id}").get_data(as_text=True)
    assert all(text in details for text in ("Acme", "Lamp Hours", "320", "Registrar", "Ana Cruz")) and "supplier" in details.lower()


def test_the_list_has_the_condition_and_not_the_accountable_person(world):
    head = ["Property No.", "Accountable Person", "2026 Inventory Condition"]
    _confirm(world, _upload(world, _xlsx([head, ["ZZ-T-1", "ANA CRUZ", "GC"], ["ZZ-T-2", "ANA CRUZ", None]])))
    page = world.get("/my/it-assets").get_data(as_text=True)
    assert _cells(page, "Condition") == {"ZZ-T-1": "Good Condition", "ZZ-T-2": "—"} and 'data-label="Accountable Person"' not in page
    assert re.search(r'data-more="[^"]*ANA CRUZ', page) and _asset("ZZ-T-1").accountable_person == "ANA CRUZ"
    # A file without both: the saved ones stay, and nothing is made up for an item that has none.
    _confirm(world, _upload(world, _xlsx([["Property No.", "Office"], ["ZZ-T-1", "x"], ["ZZ-T-3", "x"]])))
    page = world.get("/my/it-assets").get_data(as_text=True)
    assert _cells(page, "Condition") == {"ZZ-T-1": "Good Condition", "ZZ-T-3": "—"} and re.search(r'data-more="[^"]*ANA CRUZ', page)
    assert _asset("ZZ-T-3").condition is None


def test_nothing_can_be_edited_in_the_preview(world):
    _confirm(world, _upload(world, _xlsx([["Property No.", "Condition", "Remarks"], *([f"ZZ-T-{n}", "Good", "Old"] for n in (1, 2, 3))])))
    review = _upload(world, _xlsx([["Property No.", "Item", "Condition", "Remarks"], ["ZZ-T-1", "Printer", "Bad", "New"],
                                   ["ZZ-T-2", "Mouse", "", ""], ["ZZ-T-3", "Cable", "", ""], [None, "ZZ-N-1 no number", "x", "x"]]))
    html = world.get(review).get_data(as_text=True)
    table = html[html.index("data-import-rows"):html.index("</table>")]
    assert not re.search(r"<(input|textarea|select)|contenteditable|Can be edited|Click to edit", table) and 'name="edits"' not in html
    assert _cells(html, "Condition") == {"ZZ-T-1": "Bad", "ZZ-T-2": "Good", "ZZ-T-3": "Good", "ZZ-N-1": "X"}  # both are shown
    assert _cells(html, "Remarks") == {"ZZ-T-1": "New", "ZZ-T-2": "Old", "ZZ-T-3": "Old", "ZZ-N-1": "X"}
    _, saved = _confirm(world, review, edits={"0": {"condition": "Typed", "remarks": "Typed"}, "1": {"condition": "Typed"}})  # sent anyway: not read
    assert _kept(["ZZ-T-1", "ZZ-T-2", "ZZ-T-3"]) == ["Bad", "Good", "Good"]
    assert [_asset(f"ZZ-T-{n}").remarks for n in (1, 2, 3)] == ["New", "Old", "Old"]  # a blank keeps
    page = world.get(saved.location).get_data(as_text=True)
    assert "Typed" not in page
    main = world.get("/my/it-assets").get_data(as_text=True)
    assert 'data-label="Condition"' not in page and 'data-label="Remarks"' not in page
    for shown in (main, world.get("/my/it-assets/all").get_data(as_text=True)):  # the lists have the condition
        assert 'data-label="Condition"' in shown and 'data-label="Remarks"' not in shown
    assert {n: _cells(main, "Condition")[n] for n in ("ZZ-T-1", "ZZ-T-2", "ZZ-T-3")} == {"ZZ-T-1": "Bad", "ZZ-T-2": "Good", "ZZ-T-3": "Good"}
    for end in ("", "/edit"):  # both are on the asset's pages
        details = world.get(f"/my/it-assets/{_asset('ZZ-T-2').asset_id}{end}").get_data(as_text=True)
        assert "Good" in details and "Old" in details


def test_edit_has_only_the_columns_of_the_newest_import(world):
    _confirm(world, _upload(world, _xlsx([["Property No.", "Location", "Remarks"], ["ZZ-T-1", "Room 9", "Old"]])))
    _confirm(world, _upload(world, _xlsx([["Property No.", "Remarks"], ["ZZ-T-1", "Checked"]])))
    url = f"/my/it-assets/{_asset('ZZ-T-1').asset_id}/edit"
    page = world.get(url).get_data(as_text=True)
    form = page[page.index("asset-edit-form"):]
    form = form[:form.index("</form>")]
    names = [n for n in re.findall(r'<(?:input|textarea)[^>]* name="(\w+)"', form) if n in rules.FIELD_BY_KEY]
    assert names == ["remarks", "condition"]
    assert "Old Property Code" not in page
    version = re.search(r'name="version" value="([^"]*)"', form)[1]
    data = {"version": version, "condition": "Good", "remarks": ""}
    token = re.search(r'name="csrf_token" value="([^"]*)"', form)
    world.post(url, data=data | ({"csrf_token": token[1]} if token else {}))
    asset = _asset("ZZ-T-1")  # a detail that is not on the form is kept
    assert (asset.condition, asset.remarks, asset.location) == ("Good", None, "Room 9")


def test_the_accountable_person_is_shown_but_never_edited(world):
    _confirm(world, _upload(world, _xlsx([["Property No.", "Accountable Person", "Location"], ["ZZ-T-1", "ANA CRUZ", "Room 9"]])))
    url = f"/my/it-assets/{_asset('ZZ-T-1').asset_id}/edit"
    page = world.get(url).get_data(as_text=True)
    assert 'name="accountable_person"' not in page and 'name="location"' in page and "<dt>Accountable Person</dt><dd>Ana Cruz</dd>" in page
    world.post(url, data={"csrf_token": _token(page), "version": re.search(r'name="version" value="([^"]*)"', page)[1],
                          "accountable_person": "SOMEONE", "location": "Room 10"})
    asset = _asset("ZZ-T-1")
    assert (asset.accountable_person, asset.location) == ("ANA CRUZ", "Room 10")


def test_the_assets_page_has_what_its_newest_import_has(world):
    _confirm(world, _upload(world, _xlsx([["Property No.", "New Property Code", "Location", "Date Acquired"],
                                          ["ZZ-T-1", "ZZ-T-1", "Room 9", "05/30/2023"]])))
    url = f"/my/it-assets/{_asset('ZZ-T-1').asset_id}"
    page = lambda: world.get(url).get_data(as_text=True)
    names = lambda: re.findall(r"<dt>(.*?)</dt>", page())
    assert "Location" in names() and "New Property Code" not in names()  # it is the Property Number again
    assert "<dd>05/30/2023</dd>" in page() and "Record History" not in page()
    for n in range(5):
        _confirm(world, _upload(world, _xlsx([["Property No.", "Office"], ["ZZ-T-1", f"x{n}"]])))
    assert not {"Location", "Accountable Person", "Assigned To", "Warranty"} & set(names())
    assert "<dd>05/30/2023</dd>" in page()  # its date goes on when a later file has none


def test_remarks_of_past_files_are_kept_until_a_file_or_an_edit_replaces_them(world):
    _confirm(world, _upload(world, _xlsx([["Property No.", "Remarks"], ["ZZ-T-1", "Past remark"]])))
    details = f"/my/it-assets/{_asset('ZZ-T-1').asset_id}"
    pages = lambda: [world.get(url).get_data(as_text=True) for url in ("/my/it-assets", details + "/edit")]
    view = lambda: world.get(details).get_data(as_text=True)
    kept = lambda: "Past remark" not in pages()[0] and "Past remark" in pages()[1] and "Past remark" in view()
    assert kept()

    # A blank cell or no Remarks column: the asset's pages still have them; the list does not.
    html, _ = _confirm(world, _upload(world, _xlsx([["Property No.", "Remarks"], ["ZZ-T-1", None]])))
    assert _cells(html, "Remarks") == {"ZZ-T-1": "Past remark"} and kept()
    html, _ = _confirm(world, _upload(world, _xlsx([["Property No.", "Office"], ["ZZ-T-1", "x"]])))
    main, edit = pages()
    assert 'data-label="Remarks"' not in html + main and "Past remark" not in main
    assert edit.count('name="remarks"') == 1 and "Past remark" in edit
    assert view().count("<dt>Remarks</dt>") == 1 and "Past remark" in view()

    # A different one replaces it after Confirm.
    html, _ = _confirm(world, _upload(world, _xlsx([["Property No.", "Remarks"], ["ZZ-T-1", "New remark"]])))
    assert _cells(html, "Remarks") == {"ZZ-T-1": "New remark"} and _asset("ZZ-T-1").remarks == "New remark"


def test_a_detail_blank_in_the_newest_import_is_blank_on_the_assets_page(world, monkeypatch):
    from database.connection import db
    from database.models import AdminActivityLog
    from services.shared import audit
    monkeypatch.setattr(audit, "log_event", lambda action, *, category="ADMIN", remarks=None, **kw: db.session.add(
        AdminActivityLog(action=action, category=category, remarks=remarks)))  # the pages read the edits from the log
    _confirm(world, _upload(world, _xlsx([["Property No.", "Location", "Condition"], ["ZZ-T-1", "Room-old", "GC"]])))
    _confirm(world, _upload(world, _xlsx([["Property No.", "Location"], ["ZZ-T-1", None]])))
    details = f"/my/it-assets/{_asset('ZZ-T-1').asset_id}"

    def save(**new):
        page = world.get(details + "/edit").get_data(as_text=True)
        form = {n: re.search(rf'name="{n}" value="([^"]*)"', page[page.index("asset-edit-form"):])[1]
                for n in ("csrf_token", "version", "condition", "location")}
        world.post(details + "/edit", data=form | new)
        return form["condition"], form["location"]

    assert re.search(r"<dt>Condition</dt><dd>Good Condition</dd>", world.get(details).get_data(as_text=True))
    assert save(location="") == ("Good Condition", "") and _asset("ZZ-T-1").location == "Room-old" and _asset("ZZ-T-1").condition == "GC"  # left blank: it is kept
    assert save(location="Room-old", condition="") == ("Good Condition", "")  # typed again: from now on it is shown
    assert "Room-old" in world.get("/my/it-assets").get_data(as_text=True) and _asset("ZZ-T-1").condition is None
    assert save(location="") == ("", "Room-old") and _asset("ZZ-T-1").location is None  # shown and then cleared: erased


def test_the_year_is_the_files_date_or_the_first_digits_of_the_property_number(world):
    head = ["Property No.", "Acquisition Date"]
    _confirm(world, _upload(world, _xlsx([[*head, "Description"], ["2021-ZZ-1", None, "CPU"], ["2021-ZZ-2", "05/30/2023", "CPU"], ["ZZ-T-3", None, "CPU"]])))
    years = lambda: [_asset(n).acquisition_year for n in ("2021-ZZ-1", "2021-ZZ-2", "ZZ-T-3")]
    assert years() == [2021, 2023, None]  # blank: from the number; a value: the value
    life = rules.serviceable_life(_asset("2021-ZZ-2"))
    assert life["ends"] == 2023 + rules.serviceable_life_years()
    # A real date replaces a year that came from the number; a real one is kept, also when the next file has none.
    _confirm(world, _upload(world, _xlsx([head, ["2021-ZZ-1", "2022"], ["2021-ZZ-2", None]])))
    assert years() == [2022, 2023, None]
    _confirm(world, _upload(world, _xlsx([head, ["2021-ZZ-1", "2024"]])))
    assert years()[0] == 2022


def test_the_file_is_followed_without_asking(world):
    from database.models import ItAsset
    _confirm(world, _upload(world, _xlsx(FIRST)))
    before = ItAsset.query.count()
    rows = [["Property No.", "Serial No.", "Remarks"], ["ZZ-T-1", "ZZSNT0002", "By number"],
            ["ZZ-T-9", "ZZSNT0002", "By serial"], [None, None, "Neither"]]
    html, saved = _confirm(world, _upload(world, _xlsx(rows)))
    table = re.search(r"<table[^>]*data-import-rows.*?</table>", html, re.S)[0]
    assert "<select" not in table and "The saved Serial Number" not in table  # it is not asked, and not told
    assert (_asset("ZZ-T-1").remarks, _asset("ZZ-T-2").remarks) == ("By number", "By serial")
    assert ItAsset.query.count() == before  # no second record of the same item
    page = world.get(saved.location).get_data(as_text=True)
    assert "Neither" not in page and "ZZ-T-9" in page and "Not connected" in page
    _confirm(world, _upload(world, _xlsx([["Serial No.", "Remarks"], ["ZZSNT0002", "Later"]])))
    assert (_asset("ZZ-T-1").remarks, _asset("ZZ-T-2").remarks) == ("By number", "Later")  # the serial is still its own


def test_imports_made_before_still_open(world):
    from database.models import ItAssetImport
    old = next((r for r in ItAssetImport.query.order_by(ItAssetImport.import_id) if imports.display(r) is None), None)
    if old is None:
        pytest.skip("no import made before each kept its own display")
    page = world.get(f"/my/it-assets/imports/{old.import_id}")
    assert page.status_code == 200 and imports.reference(old) in page.get_data(as_text=True)


# ------------------------------------------------------------------ the filters of the list
@pytest.mark.parametrize("description, kind", [
    ("CPU (COOLER MASTER MESH) MODEL TD500V2 SERIAL NO. X1", "PC"), ("Desktop Computer Processor: Intel i7", "PC"),
    ("FLOOR MOUNTED (4.0HP) W/ LABOR AND MATERIALS", "Air Conditioner"), ("3.0TR DAIKIN FLOOR MOUNTED AIRCONDITIONING", "Air Conditioner"),
    ("Unmanage Switch BRAND: TP-LINK", "Network Switch"), ("42U DATA RACK COLOR: BLACK", "Data Rack"), ("HP LaserJet Printer", "Printer"), ("PRINTER (EPSON) L3210", "Printer"),
    ("Printer ink, black", "Other"), ("Table for printer", "Other"),
    # printers by their brand and model
    *((text, "Printer") for text in (
        "EPSON L3210", "EPSON (L3250) WIFI ALL IN ONE SERIAL NO. X8JZ001", "BRAND: EPSON MODEL: L3216 COLOR: BLACK", "Epson EcoTank L5290 w/ ink bottles",
        "Epson LQ-310 Dot Matrix", "EPSON TM-T82", "HP LaserJet Pro M404dn", "HP Smart Tank 515", "HP DESKJET 2335", "HP M141W", "CANON G3010",
        "Canon PIXMA E470", "CANON (IMAGECLASS) MF3010", "Canon LBP6030", "BROTHER DCP-T420W", "BROTHER (HL-L2320D)", "MFC-J2330DW", "BROTHER", "KYOCERA ECOSYS M2040dn",
        "RICOH MP 2014", "Fuji Xerox DocuPrint P115w", "PANTUM P2500", "Samsung SL-M2020", "Desktop Printer EPSON", "Print, Scan, Copy L3150", "EPSON BLACK",
        "SCANNER/COPIER (EPSON) L3210")),
    # the same brands, and the same words, but not printers
    ("EPSON EB-X06", "Other"), ("EPSON EB-E01 3300 LUMENS PROJECTOR", "Projector"), ("SCANNER (EPSON) DS-530", "Scanner"), ("Canon LiDE 300", "Other"),
    ("CANON EOS 1500D CAMERA", "Camera"), ("CANON POWERSHOT G12", "Other"), ("CANON CALCULATOR", "Other"), ("INK (EPSON 003) FOR L3210", "Other"),
    ("EPSON 003 INK BOTTLE", "Other"), ("HP LaserJet Toner 83A", "Other"), ("USB CABLE FOR EPSON L3210", "Other"), ("HP 24 inch", "Other"),
    ("LAPTOP (HP) MODEL M141W", "Laptop"), ("CPU (HP) MODEL P2055", "PC"), ("MONITOR (HP) P204V", "Monitor"), ("Battery (CANON)", "Other"),
    ("CPU (ACER) SERIAL NO. L3210", "PC"), ("Chair SERIAL NO. L3210", "Other"), ("ROUTER (TP-LINK) WIFI", "Access Point"),
    ("LAPTOP (ASUS) MODEL VIVOBOOK 15", "Laptop"), ("MONITOR (ACER)", "Monitor"), ("UPS (APC)", "UPS"), ("Plastic chair", "Other"), (None, "")])
def test_the_kind_of_an_item_is_read_from_its_description(description, kind):
    from services.lab_custodian.laboratories import item_type
    assert item_type(description) == kind


def test_the_list_can_be_filtered_by_type_but_not_by_serviceable_life(world):
    year = date.today().year
    _confirm(world, _upload(world, _xlsx([["Property No.", "Description", "Date Acquired"],
                                          ["ZZ-T-1", "CPU (ACER)", str(year)], ["ZZ-T-2", "Projector (EPSON)", "2001"]])))
    page = world.get("/my/it-assets").get_data(as_text=True)
    assert 'data-fact-type="Windows PC"' in page and 'data-fact-type="Projector"' in page
    assert "data-fact-life" not in page and '"Serviceable Life"' not in page and '"Assignment"' not in page
    assert "Filter by Serviceable Life" not in world.get("/my/it-assets/all").get_data(as_text=True)
    import re as _re
    projector = world.get(f"/my/it-assets/{_asset('ZZ-T-2').asset_id}").get_data(as_text=True)
    assert "Serviceable Life" not in _re.sub(r"<(nav|aside).*?</\1>", "", projector, flags=_re.S)
    assert "Serviceable Life" in world.get(f"/my/it-assets/{_asset('ZZ-T-1').asset_id}").get_data(as_text=True)


def test_the_serviceable_life_filter_tells_the_years_left(world):
    on, life = date.today(), rules.serviceable_life_years()
    years = [on.year - life - 1, on.year - life, on.year - life + 1, on.year]
    _confirm(world, _upload(world, _xlsx([["Property No.", "Description", "Date Acquired"],
                                          *([f"ZZ-L-{i}", "CPU (ACER)", str(y)] for i, y in enumerate(years))])))
    choices = rules.serviceable_choices()
    assert list(choices)[:3] == ["beyond", "0", "1"] and choices["1"] == "1 year left"
    for i, choice in enumerate(["beyond", "0", "1", str(life)]):
        found = {a.property_number: a for a in rules.assets_query(rules.list_filters({"serviceable": choice, "q": "ZZ-L-"}), on)}
        assert list(found) == [f"ZZ-L-{i}"]
        assert rules.life_text(rules.serviceable_life(found[f"ZZ-L-{i}"], on)) == choices[choice]  # the same words on both lists
    offered = [choice[0] for choice in rules.filter_options(rules.list_filters({"q": "ZZ-L-"}), on)["serviceable"]]
    assert offered == ["", "beyond", "0", "1", str(life)]  # none without an asset
    assert rules.list_filters({"serviceable": "within"})["serviceable"] == ""  # a choice of an older link


def test_a_serviceable_life_is_not_taken_for_a_condition():
    rows = lambda *values: [(None, value) for value in values]
    assert not imports._holds_conditions(rows("Beyond Serviceable Life", "2 years left"), 0)
    assert imports._holds_conditions(rows("Serviceable", "Unserviceable"), 0)


def test_a_search_finds_the_items_with_any_of_its_words(world):
    _confirm(world, _upload(world, _xlsx([["Property No.", "Description", "Location"], ["ZZ-T-1", "FLOOR MOUNTED (4.0HP)", "ZZLAB 1"],
                                          ["ZZ-T-2", "CPU (ACER)", "ZZLAB 2"], ["ZZ-T-3", "PRINTER (EPSON)", "ZZLAB 2"], ["ZZ-T-4", "ZZQ CPU FOR THE FLOOR", "ZZHALL"]])))
    from database.connection import db
    from database.models import ItAsset
    db.session.query(ItAsset).filter(ItAsset.property_number.notlike("ZZ-T-%")).update({"description": "Other"}, synchronize_session=False)
    db.session.commit()
    def shown(q):
        page = world.get("/my/it-assets/all", query_string={"q": q}).get_data(as_text=True)
        return [n for n in re.findall(r'class="asset-number row-link"[^>]*>([^<]+)<', page) if n.startswith("ZZ-T-")]
    assert shown("floor cpu") == ["ZZ-T-4", "ZZ-T-1", "ZZ-T-2"]  # with both words first, then with one of them
    assert shown("floor mounted") == ["ZZ-T-1"] and shown("printer") == ["ZZ-T-3"] and shown("zzlab 1") == ["ZZ-T-1"]  # as typed
    assert shown("nothing zzzz") == []
