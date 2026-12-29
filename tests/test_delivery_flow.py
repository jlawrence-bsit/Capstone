"""Delivery and Acquisition from documents: reading the Notice of Delivery and the items lists (any layout), comparing
the delivered list with the expected one, the review rules, and the whole flow through the app.

The flow tests run against the configured database but leave nothing in it: each request's transaction is rolled back
(commit only flushes), audit entries written on their own are captured, and every file written is removed."""

import io
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from werkzeug.datastructures import MultiDict

from clients import _user_id, app, audit_entries, client_for, no_access_denied_rows, officer  # noqa: F401 - fixtures
from proposal_fixtures import _write_pdf, encrypt_pdf
from services.property_manager import delivery_compare as compare
from services.property_manager import delivery_reading as reading

BASE = "/property-officer/delivery-acquisition"
SECRET = "s3cret pass"


# ------------------------------------------------------------------ sample documents, as in the CGSO samples
def _pdf(lines, rows, widths):
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "doc.pdf"
        _write_pdf_rows(path, lines, rows, widths)
        return path.read_bytes()


def _write_pdf_rows(path, lines, rows, widths):
    height, ops, y = 842, ["0.6 w"], 60
    for line in lines:
        safe = line.replace("(", "\\(").replace(")", "\\)")
        ops.append(f"BT /F1 10 Tf 50 {height - y:.0f} Td ({safe}) Tj ET")
        y += 16
    y += 10
    for row in rows:
        x = 50
        for width, cell in zip(widths, row):
            ops.append(f"{x} {height - y - 20} {width} 20 re S")
            if cell:
                safe = cell.replace("(", "\\(").replace(")", "\\)")
                ops.append(f"BT /F1 7 Tf {x + 3} {height - y - 13} Td ({safe}) Tj ET")
            x += width
        y += 20
    stream = "\n".join(ops).encode("cp1252")
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
               "/Resources << /Font << /F1 5 0 R >> >> >>",
               f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    _write_pdf(objects, path)


NOTICE = dict(
    lines=["CITY GENERAL SERVICES OFFICE", "NOTICE OF DELIVERY", "Date: December 14, 2026",
           "Control No.: 2026-12-03092", "To: City Accountant's Office"],
    rows=[["P.R. No.", "2026-09-01480"], ["C.A.F.O.A. No.", "09915-11-2026-100"],
          ["Contract/P.O. No.", "2026-11-02747"], ["Delivery Receipt/Sales Invoice", "0029/0030"],
          ["A.I.R. No.", "2026-12-03092"]],
    widths=[180, 220])
EXPECTED = dict(
    lines=["DELIVERY/ISSUE LIST"],
    rows=[["No", "Qty", "Unit", "Description"],
          ["17", "2", "pc(s)", "DOCUMENT TRAY (IN-AND-OUT TRAY), Metal, Three Layer"],
          ["18", "1000", "pc(s)", "ENVELOPE, brown long"],
          ["19", "5", "ream", "BOND PAPER, A4"]],
    widths=[30, 40, 50, 330])
DELIVERED = dict(
    lines=["DELIVERED ITEMS"],
    rows=[["Description", "Quantity", "UOM"],  # other headings, in another order
          ["Document tray, in and out tray, metal, three layer", "2", "pcs"],
          ["Envelope brown long", "800", "pieces"],
          ["Ballpen, black", "10", "pc"]],
    widths=[330, 50, 50])


@pytest.fixture(scope="module")
def documents():
    return {name: _pdf(**spec) for name, spec in (("notice", NOTICE), ("expected", EXPECTED), ("delivered", DELIVERED))}


# ------------------------------------------------------------------ reading
def test_the_notice_details_are_found_in_tables_and_lines(documents):
    fields = {f["key"]: f for f in reading.notice_fields(reading.read([("notice.pdf", documents["notice"])]))}
    assert fields["control_no"]["value"] == "2026-12-03092" and fields["date"]["value"] == "December 14, 2026"
    assert fields["pr_no"]["value"] == "2026-09-01480" and fields["cafoa_no"]["value"] == "09915-11-2026-100"
    assert fields["po_no"]["value"] == "2026-11-02747" and fields["dr_si_no"]["value"] == "0029/0030"
    assert fields["air_no"]["value"] == "2026-12-03092" and fields["to"]["value"] == "City Accountant's Office"
    assert "supplier" not in fields  # not kept
    assert not any(f["review"] for f in fields.values())
    assert fields["control_no"]["place"] == "slip" and fields["po_no"]["place"] == "table"  # shown as on the slip


def test_a_slip_table_with_its_labels_in_one_row_is_read_by_column():
    fields = {f["key"]: f for f in reading.notice_fields({"ocr": False, "lines": [], "tables": [[
        ["P.R. No.", "C.A.F.O.A. No.", "Contract/P.O. No.", "Delivery Receipt/Sales Invoice", "A.I.R. No."],
        ["2026-09-01480", "09915-11-2026-100", "2026-11-02747", "0029/0030", "2026-12-03092"]]]})}
    assert fields["pr_no"]["value"] == "2026-09-01480" and fields["cafoa_no"]["value"] == "09915-11-2026-100"
    assert fields["po_no"]["value"] == "2026-11-02747" and fields["dr_si_no"]["value"] == "0029/0030"
    assert fields["air_no"]["value"] == "2026-12-03092"
    assert all(fields[k]["place"] == "table" for k in reading.TABLE_KEYS)


def test_a_supplier_on_the_slip_is_dropped():
    fields = reading.notice_fields({"ocr": False, "tables": [[["Supplier", "ABC Trading"]]],
                                    "lines": ["Supplier: ABC Trading", "Control No.: 2026-12-03092"]})
    assert not any(f["key"] == "supplier" or "ABC" in f["value"] for f in fields)
    assert next(f for f in fields if f["key"] == "control_no")["value"] == "2026-12-03092"


def test_unknown_labels_are_kept_and_doubtful_numbers_flagged():
    lines = ["Control No.: 2026-12-03O92  Fund Cluster: 101", "Inspected by: J. Cruz"]
    by = {f["label"]: f for f in reading.notice_fields({"ocr": True, "tables": [], "lines": lines})}
    assert by["Control No."]["value"] == "2026-12-03092"  # the letter O among the digits read as 0
    assert by["Control No."]["review"] and "2026-12-03O92" in by["Control No."]["note"]  # and shown as read
    assert by["Fund"]["value"] == "101" and not by["Fund"]["review"]  # "Fund Cluster" is a known detail
    assert "Inspected by" not in by  # from a photo, only the known details: a label OCR made up is not shown
    by = {f["label"]: f for f in reading.notice_fields({"ocr": False, "tables": [], "lines": lines})}
    assert by["Inspected by"]["review"] and by["Inspected by"]["value"] == "J. Cruz"  # from text: kept, to be checked


def test_what_cannot_be_read_from_a_photo_is_left_blank():
    fields = {f["key"]: f for f in reading.notice_fields({"ocr": True, "lines": [
        "Control No.: DOD 12a? nec 3, Se", "Date: ——__", "To: es"], "tables": [
        [["P.R. No.", "2026-09-01480"], ["A.I.R. No.", "es"]]]})}
    assert fields["control_no"]["value"] == "" and not fields["control_no"]["review"]
    assert fields["date"]["value"] == "" and fields["to"]["value"] == "" and fields["air_no"]["value"] == ""
    assert fields["pr_no"]["value"] == "2026-09-01480"
    rows = reading.item_rows({"ocr": True, "lines": [], "tables": [[
        ["No", "Qty", "Unit", "Description"], ["1", "5", "bus) «", "BOND PAPER, A4"], ["2", "3", "pets)", "——__ ."]]]})["rows"]
    assert [(r["unit"], r["description"]) for r in rows] == [("", "BOND PAPER, A4"), ("pc(s)", "")]


def test_items_are_read_by_their_headings_in_any_order(documents):
    rows = reading.item_rows(reading.read([("list.pdf", documents["expected"])]))["rows"]
    assert [(r["no"], r["quantity"], r["unit"]) for r in rows] == [("17", 2, "pc(s)"), ("18", 1000, "pc(s)"), ("19", 5, "ream")]
    assert rows[1]["description"] == "ENVELOPE, brown long" and not any(r["review"] for r in rows)
    other = reading.item_rows(reading.read([("d.pdf", documents["delivered"])]))["rows"]
    assert [(r["description"][:8], r["quantity"], r["unit"]) for r in other] == [
        ("Document", 2, "pcs"), ("Envelope", 800, "pieces"), ("Ballpen,", 10, "pc")]


def test_wrapped_text_totals_extra_columns_and_pages_without_headings():
    reading_ = {"tables": [
        [["Item No.", "Particulars", "Qty", "U/M", "Unit Cost"], ["1", "STAPLER, heavy duty,", "3", "pc", "250.00"],
         ["", "with remover", "", "", ""], ["", "TOTAL", "3", "", "750.00"]],
        [["2", "STAPLE WIRE #35", "10", "box", "35.00"], ["3", "FOLDER, long", "100", "pc", "5.00"]],  # next page
    ], "lines": []}
    found = reading.item_rows(reading_)
    assert [(r["description"], r["quantity"]) for r in found["rows"]] == [
        ("STAPLER, heavy duty, with remover", 3), ("STAPLE WIRE #35", 10), ("FOLDER, long", 100)]
    assert found["rows"][0]["details"] == {"Unit Cost": "250.00"} and found["headings"] == ["Unit Cost"]


def test_a_table_without_headings_is_worked_out_from_its_content():
    found = reading.item_rows({"tables": [[["1", "3", "box", "Marker, permanent, black"],
                                           ["2", "12", "pcs", "Folder, expanding"]]], "lines": []})
    assert [(r["no"], r["quantity"], r["unit"]) for r in found["rows"]] == [("1", 3, "box"), ("2", 12, "pcs")]


def test_lines_are_read_when_there_is_no_table():
    rows = reading.item_rows({"ocr": True, "tables": [], "lines": [
        "DELIVERY/ISSUE LIST", "18 1000 pc(s) ENVELOPE, brown long", "2 btl ALCOHOL 70%"]})["rows"]
    assert [(r["no"], r["quantity"], r["unit"], r["description"]) for r in rows] == [
        ("18", 1000, "pc(s)", "ENVELOPE, brown long"), ("", 2, "btl", "ALCOHOL 70%")]
    assert all(r["review"] for r in rows)  # read from a photo: to be checked


def test_uploads_are_checked_by_their_content():
    assert reading.check_file("n.pdf", b"%PDF-1.4 ...") is None
    assert reading.check_file("n.png", b"\x89PNG\r\n\x1a\n...") is None and reading.check_file("n.jpg", b"\xff\xd8\xff..") is None
    assert "not supported" in reading.check_file("n.docx", b"PK")
    assert "not really a PNG" in reading.check_file("n.png", b"%PDF-1.4")
    assert "empty" in reading.check_file("n.pdf", b"")


def test_an_excel_list_is_read_and_badly_read_documents_are_told_apart():
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    for row in EXPECTED["rows"]:
        sheet.append([int(c) if c.isdigit() else c for c in row])
    data = io.BytesIO()
    book.save(data)
    assert reading.check_file("list.xlsx", data.getvalue()) is None
    assert "not really a XLSX" in reading.check_file("list.xlsx", b"%PDF-1.4")
    found = reading.read([("list.xlsx", data.getvalue())])
    rows = reading.item_rows(found)["rows"]
    assert [(r["no"], r["quantity"], r["unit"]) for r in rows] == [("17", 2, "pc(s)"), ("18", 1000, "pc(s)"), ("19", 5, "ream")]
    assert reading.items_problem(rows) is None
    assert "No items" in reading.items_problem([])
    assert "1 of its 2 items" in reading.items_problem([rows[0], dict(rows[1], quantity=None)])
    assert reading.notice_problem([{"key": "control_no", "value": "1"}])  # one detail is not enough
    assert reading.notice_problem([{"key": k, "value": "1"} for k in reading.SHOWN_ALWAYS]) is None


def test_a_locked_pdf_needs_its_password(documents):
    from services.shared import pdf_password
    locked = encrypt_pdf(documents["notice"], SECRET)
    with pytest.raises(pdf_password.PasswordRequired):
        reading.read([("n.pdf", locked)])
    assert reading.notice_fields(reading.read([("n.pdf", locked)], SECRET))[0]["value"] == "2026-12-03092"


# ------------------------------------------------------------------ comparison
EXPECTED_ITEMS = [
    {"id": 1, "no": "17", "description": "DOCUMENT TRAY (IN-AND-OUT TRAY), Metal, Three Layer", "quantity": 2, "unit": "pc(s)", "outstanding": 2},
    {"id": 2, "no": "18", "description": "ENVELOPE, brown long", "quantity": 1000, "unit": "pc(s)", "outstanding": 1000},
    {"id": 3, "no": "19", "description": "BOND PAPER, A4", "quantity": 5, "unit": "ream", "outstanding": 5},
]


def test_complete_incomplete_excess_and_discrepancy():
    result = compare.compare(EXPECTED_ITEMS, [
        {"no": "", "description": "Document tray in and out tray metal three layer", "quantity": 2, "unit": "pcs"},
        {"no": "", "description": "Envelope brown long", "quantity": 800, "unit": "pieces"},
        {"no": "", "description": "Bond paper A4", "quantity": 5, "unit": "box"},
        {"no": "", "description": "Ballpen, black", "quantity": 10, "unit": "pc"}])
    statuses = [(r["expected"] and r["expected"]["id"], r["status"]) for r in result["rows"]]
    assert statuses == [(1, "MATCH"), (2, "SHORT"), (3, "DIFFERENT"), (None, "EXCESS")]
    assert result["result"] == "DISCREPANCY" and result["findings"] == ["INCOMPLETE", "EXCESS", "DIFFERENT"]
    assert result["summary"]["accounted"] == 802 and result["summary"]["percent"] == 80  # of 1,007


def test_everything_delivered_is_complete_and_more_is_excess():
    rows = [{"no": "", "description": e["description"].lower(), "quantity": e["quantity"], "unit": "piece" if e["id"] < 3 else "rm"}
            for e in EXPECTED_ITEMS]
    done = compare.compare(EXPECTED_ITEMS, rows)
    assert done["result"] == "COMPLETE" and done["summary"]["percent"] == 100
    rows[0]["quantity"] = 5
    assert compare.compare(EXPECTED_ITEMS, rows)["rows"][0]["status"] == "OVER"
    missing = compare.compare(EXPECTED_ITEMS, rows[1:])
    assert missing["rows"][-1]["status"] == "MISSING" and missing["findings"] == ["INCOMPLETE"]


def test_a_pair_chosen_by_hand_stands():
    rows = [{"no": "", "description": "Mailing envelopes", "quantity": 1000, "unit": "pc"}]
    automatic = compare.compare(EXPECTED_ITEMS, rows)
    assert automatic["rows"][0]["status"] == "EXCESS"
    chosen = compare.compare(EXPECTED_ITEMS, rows, {0: 2})
    assert chosen["rows"][0]["status"] == "MATCH" and chosen["rows"][0]["expected"]["id"] == 2
    assert compare.compare(EXPECTED_ITEMS, rows, {0: 0})["rows"][0]["status"] == "EXCESS"


def test_only_what_is_still_expected_counts():
    partly = [dict(e, outstanding=0 if e["id"] == 2 else e["outstanding"]) for e in EXPECTED_ITEMS]
    result = compare.compare(partly, [{"no": "", "description": "envelope brown long", "quantity": 10, "unit": "pc"}])
    pairs = {r["expected"]["id"]: r["status"] for r in result["rows"] if r["expected"]}
    assert pairs[2] == "OVER" and pairs[1] == "MISSING" and pairs[3] == "MISSING"


# ------------------------------------------------------------------ the review rules
def _review_form(**extra):
    form = MultiDict([("field_key", "control_no"), ("field_label", "Control No."), ("field_value", "2026-12-03092"),
                      ("field_read", "2026-12-03O92"), ("field_review", "1"),
                      ("item_key", "r0"), ("item_no", "17"), ("item_description", "DOCUMENT TRAY"),
                      ("item_quantity", "2"), ("item_unit", "pc"), ("item_review", "")])
    for key, value in extra.items():
        form.setlist(key, value if isinstance(value, list) else [value])
    return form


def test_flagged_information_must_be_checked_and_rows_need_a_quantity():
    from services.property_manager import delivery_flow as flow
    sources = {"r0": {"no": "17", "description": "DOCUMENT TRAY", "quantity": 2, "unit": "pc", "details": {"Cost": "5"}}}
    _, cleaned, errors = flow.parse_record(_review_form(), sources)
    assert cleaned is None and any("highlighted" in e for e in errors)
    _, cleaned, errors = flow.parse_record(_review_form(reviewed="1"), sources)
    assert errors == [] and cleaned["fields"][0]["value"] == "2026-12-03092" and cleaned["items"][0]["quantity"] == 2
    _, _, errors = flow.parse_record(_review_form(reviewed="1", item_quantity="two"), sources)
    assert any("quantity from 1" in e for e in errors)
    _, _, errors = flow.parse_record(_review_form(reviewed="1", item_key=[], item_no=[], item_description=[],
                                                  item_quantity=[], item_unit=[], item_review=[]), sources)
    assert any("at least one expected item" in e for e in errors)


def test_corrections_to_what_was_read_are_listed():
    from services.property_manager import delivery_flow as flow
    sources = {"r0": {"no": "17", "description": "DOCUMENT TRAY", "quantity": 3, "unit": "pc"}}
    _, cleaned, _ = flow.parse_record(_review_form(reviewed="1"), sources)
    changes = flow._corrections(cleaned["fields"], cleaned["items"])
    assert changes[0] == "Control No.: “2026-12-03O92” → “2026-12-03092”" and "corrected “DOCUMENT TRAY”" in changes[1]


# ------------------------------------------------------------------ the pages
def counts(app):
    from database.connection import db
    with app.app_context():
        return {t: db.session.execute(text(f"select count(*) from {t}")).scalar()
                for t in ("delivery_records", "delivery_items", "delivery_transactions", "delivery_documents",
                          "delivery_acquisitions", "delivery_received_rows", "admin_activity_logs")}


def _token(client, url):
    page = client.get(url)
    assert page.status_code == 200
    return re.search(r'name="csrf_token" value="([^"]+)"', page.get_data(as_text=True)).group(1)


def test_only_the_property_officer_can_upload(app):
    for position in ("Procurement Officer", "Laboratory Custodian"):
        client = client_for(app, position)
        assert client.get(f"{BASE}/new").status_code in (403, 404)
        assert client.post(f"{BASE}/new").status_code in (400, 403, 404)


def test_the_upload_page_and_its_checks(officer, audit_entries):
    html = officer.get(f"{BASE}/new").get_data(as_text=True)
    # each document is uploaded from its own section; nothing can be saved before the notice is read
    assert 'id="pick-NOTICE"' in html and 'id="pick-EXPECTED_LIST"' in html and html.count('name="files" multiple') == 2
    assert 'data-acq-pick-zone="NOTICE"' in html and "Create Delivery Record" in html
    assert re.search(r'data-loading-text="Saving\.\.\."\s+disabled', html)
    token = _token(officer, f"{BASE}/new")
    response = officer.post(f"{BASE}/new", data={"csrf_token": token, "notice_files": [(io.BytesIO(b"PK.."), "notice.docx")]},
                            content_type="multipart/form-data")
    assert response.status_code == 400 and "not supported" in response.get_data(as_text=True)
    assert officer.post(f"{BASE}/new", data={"csrf_token": token}).status_code == 400  # no notice
    assert audit_entries == []


def test_each_document_is_uploaded_from_its_section(app, officer, documents, audit_entries):
    """The notice first: its details are shown as read (nothing to type over), then the list's items. A list that is not properly read is kept, marked, opens the dialog and stops the
    save; uploading it again replaces it and keeps what was replaced."""
    from services.property_manager import delivery_flow as flow
    before = counts(app)
    token = _token(officer, f"{BASE}/new")
    response = officer.post(f"{BASE}/new/upload", data={
        "csrf_token": token, "group": "NOTICE", "files": [(io.BytesIO(documents["notice"]), "Notice.pdf")]},
        content_type="multipart/form-data")
    assert response.status_code == 302, response.get_data(as_text=True)[:300]
    review = response.headers["Location"]
    pending = review.rsplit("/", 1)[-1]
    disabled = re.compile(r'data-loading-text="Saving\.\.\."\s+disabled')
    try:
        html = officer.get(review).get_data(as_text=True)
        assert ">2026-12-03092<" in html and "Notice.pdf" in html and 'data-acq-pick-zone="EXPECTED_LIST"' in html
        assert 'name="field_value"' not in html and 'name="item_description"' not in html  # read-only
        assert "data-acq-problem" not in html and disabled.search(html)  # no items yet
        form = {"csrf_token": token, "group": "EXPECTED_LIST", "files": [(io.BytesIO(documents["expected"]), "Items.pdf")],
                "remarks": "Call before delivery", "expected_date": "2026-12-28"}
        response = officer.post(f"{BASE}/new/{pending}/upload", data=form, content_type="multipart/form-data")
        assert response.status_code == 302 and response.headers["Location"].endswith(pending)
        html = officer.get(review).get_data(as_text=True)
        assert "ENVELOPE, brown long" in html and "Notice.pdf" in html and "Items.pdf" in html
        assert not disabled.search(html) and 'name="remarks"' not in html and 'name="expected_date"' not in html
        # a list that is not properly read: kept, marked, the dialog opens, nothing can be saved
        response = officer.post(f"{BASE}/new/{pending}/upload", data={
            "csrf_token": token, "group": "EXPECTED_LIST", "files": [(io.BytesIO(b"%PDF-1.4 broken"), "Broken.pdf")]},
            content_type="multipart/form-data")
        assert response.status_code == 302
        html = officer.get(review).get_data(as_text=True)
        assert 'data-acq-problem="EXPECTED_LIST"' in html and "The document could not be read properly." in html
        assert "Broken.pdf" in html and "Items.pdf" not in html and "ENVELOPE, brown long" not in html
        assert ">2026-12-03092<" in html and disabled.search(html)  # the notice is kept as read
        response = officer.post(review, data={"csrf_token": token})
        assert response.status_code == 400 and "not properly read" in response.get_data(as_text=True)
        # uploaded again: read, and what was replaced is kept for the record's history
        response = officer.post(f"{BASE}/new/{pending}/upload", data={
            "csrf_token": token, "group": "EXPECTED_LIST", "files": [(io.BytesIO(documents["expected"]), "Items 2.pdf")]},
            content_type="multipart/form-data")
        html = officer.get(review).get_data(as_text=True)
        assert "data-acq-problem" not in html and "ENVELOPE, brown long" in html and "Broken.pdf" not in html
        with app.test_request_context():
            meta = flow.load(_user_id(app, "Supply and Property Officer"), "delivery", pending)
        assert [(h["files"], h["properly_read"]) for h in meta["history"]] == [
            (["Items.pdf"], True), (["Broken.pdf"], False)]
    finally:
        officer.post(f"{BASE}/new/{pending}/cancel", data={"csrf_token": token})
    assert not (Path(app.root_path) / "uploads" / "delivery_pending" / pending).exists()
    assert counts(app) == before


def _rolled_back(monkeypatch):
    """Commit only flushes: the request's transaction is rolled back at its end."""
    from database.connection import db
    monkeypatch.setattr(db.session, "commit", db.session.flush)


def test_upload_review_and_save_a_delivery_record(app, officer, documents, audit_entries, monkeypatch):
    from services.property_manager import delivery_flow as flow
    before = counts(app)
    token = _token(officer, f"{BASE}/new")
    response = officer.post(f"{BASE}/new", data={
        "csrf_token": token, "notice_files": [(io.BytesIO(documents["notice"]), "Notice of Delivery.pdf")],
        "list_files": [(io.BytesIO(documents["expected"]), "Delivery Issue List.pdf")]}, content_type="multipart/form-data")
    assert response.status_code == 302, response.get_data(as_text=True)[:400]
    review = response.headers["Location"]
    pending = review.rsplit("/", 1)[-1]
    saved, stored = {}, []
    try:
        html = officer.get(review).get_data(as_text=True)
        assert ">2026-12-03092<" in html and ">2026-11-02747<" in html  # notice details, as read
        assert "ENVELOPE, brown long" in html and "Create Delivery Record" in html
        assert 'aria-labelledby="sheet-slip"' in html and 'aria-labelledby="sheet-table"' in html  # slip details, slip table
        assert 'name="field_value"' not in html and 'name="item_quantity"' not in html  # nothing read can be changed
        assert "data-acq-add-item-col" not in html and "data-acq-remove" not in html
        assert 'name="supplier"' not in html and ">Supplier<" not in html  # no supplier asked for
        assert officer.get(f"{BASE}/pending/{pending}/1").status_code == 200  # the original, to compare with
        assert client_for(app, "Procurement Officer").get(f"{BASE}/pending/{pending}/1").status_code == 403
        assert audit_entries and "Notice of Delivery" in audit_entries[0][1]["remarks"]

        real_create = flow.create_record

        def create(cleaned, meta, user):
            record, names = real_create(cleaned, meta, user)
            from database.connection import db
            db.session.flush()
            stored.extend(names)
            saved.update(code=record.delivery_code, status=record.acquisition_status, reference=record.reference,
                         fields={f["key"]: f["value"] for f in record.notice_fields},
                         remarks=record.remarks,
                         items=[(i.item_no, i.item_name, i.quantity, i.unit) for i in record.items],
                         documents=[(d.kind, d.file_name, bool(d.extraction)) for d in record.documents])
            return record, names

        monkeypatch.setattr(flow, "create_record", create)
        _rolled_back(monkeypatch)
        # what was read is saved as read: values posted for it are ignored
        form = {"csrf_token": token, "expected_date": "2026-12-28", "remarks": "Boxes sealed",
                "field_key": ["control_no", ""], "field_label": ["Control No.", "Fund Cluster"],
                "field_value": ["2026-12-99999", "01"], "field_read": ["", ""], "field_review": ["", ""],
                "item_key": ["r0"], "item_no": ["1"], "item_description": ["SOMETHING ELSE"], "item_quantity": ["9"],
                "item_unit": ["pc"], "item_review": [""]}
        response = officer.post(review, data=form)
        assert response.status_code == 302, response.get_data(as_text=True)[:600]
        assert "/records/" in response.headers["Location"]  # to the record's page
    finally:
        for name in stored:
            (flow_dir(app) / name).unlink(missing_ok=True)
        with app.test_request_context("/"):
            flow.discard(pending)
    assert saved["status"] == "AWAITING" and saved["reference"] == "P.O. No. 2026-11-02747"
    assert saved["fields"]["control_no"] == "2026-12-03092" and saved["fields"]["po_no"] == "2026-11-02747"
    assert None not in saved["fields"] and saved["remarks"] is None
    assert saved["items"] == [("17", "DOCUMENT TRAY (IN-AND-OUT TRAY), Metal, Three Layer", 2, "pc(s)"),
                              ("18", "ENVELOPE, brown long", 1000, "pc(s)"), ("19", "BOND PAPER, A4", 5, "ream")]
    assert saved["documents"] == [("NOTICE", "Notice of Delivery.pdf", True), ("EXPECTED_LIST", "Delivery Issue List.pdf", True)]
    assert counts(app) == before  # rolled back: nothing kept


def flow_dir(app):
    from services.property_manager import delivery_flow as flow
    with app.test_request_context("/"):
        return flow.documents_directory()


def test_a_locked_notice_asks_for_its_password_and_never_logs_it(app, officer, documents, audit_entries):
    from services.property_manager import delivery_flow as flow
    token = _token(officer, f"{BASE}/new")
    locked = encrypt_pdf(documents["notice"], SECRET)
    page = officer.post(f"{BASE}/new", data={"csrf_token": token, "notice_files": [(io.BytesIO(locked), "locked.pdf")]},
                        content_type="multipart/form-data")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "data-acq-locked" in html and 'data-file="locked.pdf"' in html
    unlock = re.search(r'action="([^"]+/unlock)"', html).group(1)
    pending = unlock.split("/")[-2]
    try:
        wrong = officer.post(unlock, data={"csrf_token": token, "password": "nope"}).get_data(as_text=True)
        assert "The password is incorrect" in wrong
        opened = officer.post(unlock, data={"csrf_token": token, "password": SECRET})
        assert opened.status_code == 302 and opened.headers["Location"].endswith(pending)
        assert "2026-12-03092" in officer.get(opened.headers["Location"]).get_data(as_text=True)
    finally:
        with app.test_request_context("/"):
            flow.discard(pending)
    assert audit_entries and not any(SECRET in str(entry) for entry in audit_entries)


def test_an_acquisition_is_compared_confirmed_and_received(app, documents):
    """The acquisition stage on a record made in the same transaction, then rolled back."""
    from database.connection import db
    from services.property_manager import delivery_flow as flow
    before = counts(app)
    user = SimpleNamespace(id=_user_id(app, "Supply and Property Officer"), full_name="Test Officer")
    stored, tokens = [], []
    with app.test_request_context("/"):
        try:
            meta = flow.load(user.id, "delivery", _hold(flow, user, "delivery", {
                "NOTICE": [("notice.pdf", documents["notice"])], "EXPECTED_LIST": [("list.pdf", documents["expected"])]}, tokens))
            flow.keep(flow.read_groups(meta))
            extracted = flow.extracted_record(meta)
            values = flow.record_values(extracted)
            form = MultiDict([("reviewed", "1")])
            for f in values["fields"]:
                for name in ("key", "label", "value", "read", "place"):
                    form.add(f"field_{name}", f[name] or "")
                form.add("field_review", "")
            for i in values["items"]:
                for name in ("key", "no", "description", "quantity", "unit"):
                    form.add(f"item_{name}", i[name])
                form.add("item_review", "")
            sources = {f"r{n}": row for n, row in enumerate(extracted["items"])}
            _, cleaned, errors = flow.parse_record(form, sources)
            assert errors == []
            record, names = flow.create_record(cleaned, meta, user)
            stored += names
            db.session.flush()
            assert flow.editable(record) and record.status == "PENDING"
            html = _details_page(app, record, user)  # the slip, as on the paper: its details and its table
            slip, table = html.split("Slip details", 1)[1].split("Slip table", 1)
            assert "Control No." in slip and "2026-12-03092" in slip and "P.R. No." not in slip
            assert "P.R. No." in table and "2026-09-01480" in table and "09915-11-2026-100" in table
            # in this order: the notice, its items, the original documents, the dates, the remarks (the only input)
            places = [html.find(f"<h3{tail}") for tail in (">Notice of Delivery", ' id="items-title">Expected Items',
                                                          ">Documents", ">Date<", ">Remarks")]
            assert -1 not in places and places == sorted(places), places
            assert "notice.pdf" in html and "list.pdf" in html and "?download=1" in html
            assert 'name="remarks"' in html and "Save Remarks" in html and 'name="field_value"' not in html
            assert flow.update_remarks(record, "  Boxes sealed  ", user) and record.remarks == "Boxes sealed"
            assert not flow.update_remarks(record, "Boxes sealed", user)  # unchanged

            meta = flow.load(user.id, "acquisition", _hold(flow, user, "acquisition", {
                "DELIVERED_LIST": [("delivered.pdf", documents["delivered"])]}, tokens, record.record_id), record.record_id)
            flow.keep(flow.read_groups(meta))
            found = flow.extracted_delivered(meta)
            rows_form = MultiDict([("delivery_date", "2026-12-15"), ("remarks", "Received at the supply room"),
                                   ("discrepancy_reason", "Partial delivery"), ("follow_up", "Supplier to deliver the rest"),
                                   ("action", "confirm")])
            assert [c["label"] for c in found["columns"]] == ["Description", "Quantity", "UOM"]  # as on the list
            for column in found["columns"] + [{"key": None, "label": "Remarks"}]:  # a column added by the officer
                rows_form.add("row_layout", column["key"] or "")
                rows_form.add("row_col", column["label"])
            for n, row in enumerate(found["rows"]):
                for name, value in (("key", f"r{n}"), ("no", row["no"]), ("description", row["description"]),
                                    ("quantity", str(row["quantity"])), ("unit", row["unit"]), ("review", ""), ("match", "")):
                    rows_form.add(f"row_{name}", value)
                rows_form.add("row_extra", "damaged box" if n == 1 else "")
            values, rows, manual, errors = flow.parse_acquisition(rows_form, record, {f"r{n}": r for n, r in enumerate(found["rows"])})
            assert errors == []
            comparison = flow.run_comparison(record, rows, manual)
            from users.property_manager.delivery_acquisition import _render_acquisition
            review = _render_acquisition(record, meta, values, comparison, found)[0]  # the list with its own columns
            heads = review.split('data-acq-item-table', 1)[1].split("</thead>", 1)[0]
            assert [h in heads for h in ('value="UOM"', 'value="Remarks"', "Match to")] == [True, True, True]
            assert 'value="damaged box"' in review and "data-acq-add-item-col" in review
            assert [r["status"] for r in comparison["rows"]] == ["MATCH", "SHORT", "EXCESS", "MISSING"]
            acquisition, names = flow.confirm_acquisition(record, values, rows, comparison, meta, user)
            stored += names
            db.session.flush()
            items = {i.item_no: i for i in record.items}
            assert (items["17"].delivered_quantity, items["18"].delivered_quantity, items["19"].delivered_quantity) == (2, 800, 0)
            assert record.status == "PARTIAL" and record.acquisition_status == "DISCREPANCY"
            assert acquisition.findings == ["INCOMPLETE", "EXCESS"] and acquisition.follow_up == "Supplier to deliver the rest"
            assert [(r.match, r.matched_item_id is not None) for r in acquisition.rows] == [("MATCH", True), ("SHORT", True), ("EXCESS", False)]
            assert len(acquisition.documents) == 1 and acquisition.comparison["summary"]["accounted"] == 802
            assert [c["label"] for c in acquisition.item_columns] == ["Description", "Quantity", "UOM", "Remarks"]
            assert [r.details for r in acquisition.rows] == [{}, {"Remarks": "damaged box"}, {}]
            assert not flow.editable(record)
            page = _details_page(app, record, user).split("Delivered Items List (3)", 1)[1].split("</table>", 1)[0]
            assert all(f">{label}</th>" in page for label in ("Description", "Quantity", "UOM", "Remarks", "Result"))
            assert "damaged box" in page and "Not expected" in page
        finally:
            db.session.rollback()
            for name in stored:
                (flow.documents_directory() / name).unlink(missing_ok=True)
            for token in tokens:
                flow.discard(token)
    assert counts(app) == before


def _details_page(app, record, user):
    from flask_login import login_user
    from database.connection import db
    from database.models import User
    from users.property_manager.delivery_acquisition import render_delivery_details
    login_user(db.session.get(User, user.id))
    return render_delivery_details(
        record, "property_officer/delivery_details.html", nav="delivery_acquisition", can_edit=True, back_url="/",
        back_label="Delivery and Acquisition", proof_endpoint="property.delivery_proof",
        po_file_endpoint="property.delivery_po_file", record_endpoint="property.delivery_record",
        document_endpoint="property.delivery_document").get_data(as_text=True)


def _hold(flow, user, kind, groups, tokens, record_id=None):
    token = flow.hold(user.id, kind, groups, record_id)
    tokens.append(token)
    return token


def test_existing_records_and_the_archive_still_open(app, officer):
    from database.models import DeliveryRecord
    with app.app_context():
        live = DeliveryRecord.query.filter_by(is_deleted=False).first()
        archived = DeliveryRecord.query.filter_by(is_deleted=True).first()
        live_id, archived_id = live and live.record_id, archived and archived.record_id
    html = officer.get(BASE).get_data(as_text=True)
    assert "New Delivery" in html and ("Reference" in html or not live_id)
    if live_id:
        page = officer.get(f"{BASE}/records/{live_id}").get_data(as_text=True)
        assert "Acquisitions" in page or "Delivery Information" in page
        assert "Reverse" not in page and "Update Delivery" not in page
    if archived_id:
        assert officer.get(f"/my/archive/deliveries/{archived_id}").status_code == 200


def test_saved_proposal_files_are_served(app, tmp_path):
    import users.property_manager.delivery_acquisition as routes
    (tmp_path / "abc.docx").write_bytes(b"PK")
    with app.test_request_context("/"):
        response = routes._send_file(tmp_path, "abc.docx", "proposal.docx", routes.PO_FILE_EXTENSIONS)
        assert response.status_code == 200 and response.mimetype.endswith("wordprocessingml.document")
        response.close()
        with pytest.raises(Exception):
            routes._send_file(tmp_path, "abc.docx", "proposal.docx")  # proofs and documents stay PDF, PNG or JPG


def test_a_chosen_file_is_checked_for_a_password_at_once(app, officer, documents, audit_entries):
    """check_document, as acquisition.js calls it when a file is chosen: nothing is kept or logged."""
    token = _token(officer, f"{BASE}/new")
    locked = encrypt_pdf(documents["notice"], SECRET)

    def check(name, data, password=None):
        form = {"csrf_token": token, "file": (io.BytesIO(data), name)}
        if password is not None:
            form["password"] = password
        return officer.post(f"{BASE}/files/check", data=form, content_type="multipart/form-data").get_json()

    assert check("n.pdf", documents["notice"]) == {"status": "ok", "protected": False}
    assert check("n.pdf", locked) == {"status": "locked", "wrong": False}
    assert check("n.pdf", locked, "nope") == {"status": "locked", "wrong": True}
    assert check("n.pdf", locked, SECRET) == {"status": "ok", "protected": True}
    assert check("n.docx", b"PK")["status"] == "error"
    assert audit_entries == []
    assert client_for(app, "Procurement Officer").post(f"{BASE}/files/check").status_code in (400, 403)


def test_each_locked_file_is_read_with_its_own_password(app, officer, documents, audit_entries):
    """The passwords given when the files were chosen go with them, one per file: no password step after Read."""
    from services.property_manager import delivery_flow as flow
    token = _token(officer, f"{BASE}/new")
    response = officer.post(f"{BASE}/new", data={
        "csrf_token": token,
        "notice_files": [(io.BytesIO(encrypt_pdf(documents["notice"], SECRET)), "notice.pdf")],
        "password_for_notice_files": [SECRET],
        "list_files": [(io.BytesIO(encrypt_pdf(documents["expected"], "other one")), "list.pdf")],
        "password_for_list_files": ["other one"]}, content_type="multipart/form-data")
    assert response.status_code == 302, response.get_data(as_text=True)[:300]
    pending = response.headers["Location"].rsplit("/", 1)[-1]
    try:
        html = officer.get(response.headers["Location"]).get_data(as_text=True)
        assert '>2026-12-03092<' in html and "ENVELOPE, brown long" in html
    finally:
        with app.test_request_context("/"):
            flow.discard(pending)
    assert not any(SECRET in str(e) or "other one" in str(e) for e in audit_entries)


def _photo(pdf):
    """A page as a phone photo: rendered, slightly tilted and blurred, saved as PNG."""
    import pypdfium2
    from PIL import ImageFilter
    image = pypdfium2.PdfDocument(pdf)[0].render(scale=300 / 72).to_pil().convert("RGB")
    image = image.rotate(1.2, expand=True, fillcolor="white").filter(ImageFilter.GaussianBlur(0.8))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


@pytest.mark.skipif(__import__("services.shared.proposal_import", fromlist=["x"]).find_tesseract() is None,
                    reason="Tesseract OCR is not installed")
def test_photos_of_the_notice_and_the_list_are_read(documents):
    notice = reading.read([("notice.png", _photo(documents["notice"]))])
    assert notice["ocr"]
    fields = {f["key"]: f["value"] for f in reading.notice_fields(notice) if f["key"]}
    assert fields["control_no"] == "2026-12-03092" and fields["pr_no"] == "2026-09-01480"
    assert fields["cafoa_no"] == "09915-11-2026-100" and fields["po_no"] == "2026-11-02747"
    assert not [f for f in reading.notice_fields(notice) if not f["key"]]  # no label read twice under another spelling
    rows = reading.item_rows(reading.read([("list.png", _photo(documents["expected"]))]))["rows"]
    assert [(r["no"], r["quantity"], r["unit"]) for r in rows] == [("17", 2, "pc(s)"), ("18", 1000, "pc(s)"), ("19", 5, "ream")]
    assert rows[1]["description"] == "ENVELOPE, brown long"


def _blurry_photo(pdf):
    """A page as an average phone photo: seen at a slant, unevenly lit, blurred, small and JPEG-compressed, its
    letters about 8 pixels tall."""
    import cv2
    import numpy
    import pypdfium2
    page = numpy.array(pypdfium2.PdfDocument(pdf)[0].render(scale=200 / 72).to_pil().convert("L"))
    h, w = page.shape
    d = 0.04 * w
    corners = numpy.float32([[0, 0], [w, 0], [w, h], [0, h]])
    slanted = numpy.float32([[0.3 * d, 0.6 * d], [w - 0.8 * d, 0.2 * d], [w - 0.4 * d, h - 0.7 * d], [0.9 * d, h - 0.3 * d]])
    image = cv2.warpPerspective(page, cv2.getPerspectiveTransform(corners, slanted), (w, h), borderValue=200)
    image = (image * numpy.tile(numpy.linspace(0.8, 1.0, w), (h, 1))).astype("uint8")
    image = cv2.resize(cv2.GaussianBlur(image, (0, 0), 1.6), (1100, int(h * 1100 / w)), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 60])[1].tobytes()


@pytest.mark.skipif(__import__("services.shared.proposal_import", fromlist=["x"]).find_tesseract() is None,
                    reason="Tesseract OCR is not installed")
def test_a_blurry_photo_of_the_list_is_read(documents):
    """Blurred headings ("Unt", "Qty" read as "Cy") and units ("pets)") are still known; most quantities read."""
    found = reading.item_rows(reading.read([("list.jpg", _blurry_photo(documents["expected"]))]))
    keys = [c["key"] for c in found["columns"]]
    assert {"description", "quantity", "unit"} <= set(keys)
    assert [c["label"] for c in found["columns"] if c["key"] == "unit"] == ["Unit"]  # its usual name, not as misread
    rows = found["rows"]
    assert len(rows) == 3 and rows[0]["description"].startswith("DOCUMENT TRAY")
    assert [r["unit"] for r in rows][:2] == ["pc(s)", "pc(s)"]
    assert sum(r["quantity"] == q for r, q in zip(rows, (2, 1000, 5))) >= 2


# ------------------------------------------------------------------ requisition and issue slips: any columns
RIS = dict(
    lines=["REQUISITION AND ISSUE SLIP"],
    rows=[["Requisition", "", "", "", "Issuance", ""],
          ["Stock No.", "Unit", "Description", "Quantity", "Quantity", "Remarks"],
          ["", "pack(s)", "BATTERY, dry cell, size AA", "12", "12", ""],
          ["", "ream(s)", "BOND PAPER, A4, 80gsm", "50", "45", "5 to follow"],
          ["", "pc(s)", "ENVELOPE, brown long", "1000", "1000", ""]],
    widths=[50, 45, 190, 50, 50, 75])


def test_a_requisition_slip_keeps_its_own_columns():
    found = reading.item_rows(reading.read([("ris.pdf", _pdf(**RIS))]))
    assert [(r["description"], r["quantity"], r["unit"]) for r in found["rows"]] == [
        ("BATTERY, dry cell, size AA", 12, "pack(s)"), ("BOND PAPER, A4, 80gsm", 50, "ream(s)"),
        ("ENVELOPE, brown long", 1000, "pc(s)")]  # the requested quantity is the one expected
    assert found["columns"] == [{"key": "unit", "label": "Unit"}, {"key": "description", "label": "Description"},
                                {"key": "quantity", "label": "Quantity"}, {"key": None, "label": "Issuance Quantity"},
                                {"key": None, "label": "Remarks"}]  # Stock No. is empty on this slip: not shown
    assert found["rows"][1]["details"] == {"Issuance Quantity": "45", "Remarks": "5 to follow"}


def _sideways_slip():
    """A requisition and issue slip ruled only between its columns, photographed sideways, small and tilted."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        font, bold = ImageFont.truetype("arial.ttf", 30), ImageFont.truetype("arialbd.ttf", 32)
    except OSError:
        pytest.skip("no TrueType font to draw the slip with")
    page = Image.new("L", (1800, 1250), 255)
    draw = ImageDraw.Draw(page)
    rules = [60, 260, 430, 1060, 1260, 1460, 1740]
    for x in rules:
        draw.line([(x, 80), (x, 1180)], fill=0, width=4)
    for y in (80, 150, 230, 1180):
        draw.line([(rules[0], y), (rules[-1], y)], fill=0, width=4)
    for x, text in ((80, "Stock No."), (290, "Unit"), (680, "Description"), (1090, "Quantity"), (1290, "Quantity"),
                    (1520, "Remarks")):
        draw.text((x, 170), text, font=bold, fill=0)
    draw.text((640, 98), "Requisition", font=bold, fill=0)
    y = 260
    for unit, lines, requested, issued in (("pack(s)", ["BATTERY, dry cell, size AA, Two(2)", "pieces per blister pack"], "12", "12"),
                                           ("ream(s)", ["BOND PAPER, A4, 80gsm, 500 sheets"], "50", "50"),
                                           ("box(es)", ["CHALK, white, 12s"], "60", "60"),
                                           ("pc(s)", ["ENVELOPE, brown long"], "1000", "1000"),
                                           ("pc(s)", ["FOLDER, 14pts., Long (brown outside", "and white inside)"], "1500", "1500")):
        draw.text((300, y + 22 * (len(lines) - 1)), unit, font=font, fill=0)
        for n, line in enumerate(lines):
            draw.text((450, y + 44 * n), line, font=font, fill=0)
        draw.text((1100, y), requested, font=font, fill=0)
        draw.text((1300, y), issued, font=font, fill=0)
        y += 44 * len(lines) + 40
    photo = page.rotate(-90, expand=True, fillcolor=255).rotate(1.5, expand=True, fillcolor=255)
    photo = photo.resize((photo.width * 2 // 5, photo.height * 2 // 5))  # a small picture, as sent from a phone
    out = io.BytesIO()
    photo.convert("RGB").save(out, "PNG")
    return out.getvalue()


@pytest.mark.skipif(__import__("services.shared.proposal_import", fromlist=["x"]).find_tesseract() is None,
                    reason="Tesseract OCR is not installed")
def test_a_sideways_photo_of_a_slip_ruled_only_between_columns():
    found = reading.item_rows(reading.read([("slip.png", _sideways_slip())]))
    assert [(r["quantity"], r["unit"]) for r in found["rows"]] == [(12, "pack(s)"), (50, "ream(s)"), (60, "box(es)"),
                                                                    (1000, "pc(s)"), (1500, "pc(s)")]
    descriptions = [r["description"] for r in found["rows"]]
    assert descriptions[0].startswith("BATTERY") and descriptions[0].endswith("blister pack")  # wrapped text joined
    assert descriptions[4].startswith("FOLDER") and "inside" in descriptions[4]
    assert [c["label"] for c in found["columns"]] == ["Unit", "Description", "Quantity", "Quantity (2)"]
    assert found["rows"][3]["details"] == {"Quantity (2)": "1000"}


def test_the_items_table_columns_are_reviewed_and_kept():
    from services.property_manager import delivery_flow as flow
    form = MultiDict([("field_key", "control_no"), ("field_label", "Control No."), ("field_value", "1"),
                      ("field_read", "1"), ("field_review", ""), ("field_place", "slip")])
    for key, label in (("unit", "U/M"), ("description", "Particulars"), ("quantity", "Qty"), ("", "Stock No."),
                       ("", "Remarks")):
        form.add("item_layout", key)
        form.add("item_col", label)
    for key, description, quantity, unit, stock, remarks in (("r0", "Bond paper", "5", "ream", "SP-01", ""),
                                                             ("", "Envelope", "10", "pc", "", "rush")):
        for name, value in (("key", key), ("no", ""), ("description", description), ("quantity", quantity),
                            ("unit", unit), ("review", "")):
            form.add(f"item_{name}", value)
        form.add("item_extra", stock)
        form.add("item_extra", remarks)
    values, cleaned, errors = flow.parse_record(form, {"r0": {"details": {"Old": "x"}}})
    assert errors == []
    assert cleaned["columns"] == [{"key": "unit", "label": "U/M"}, {"key": "description", "label": "Particulars"},
                                  {"key": "quantity", "label": "Qty"}, {"key": None, "label": "Stock No."},
                                  {"key": None, "label": "Remarks"}]
    assert [r["details"] for r in cleaned["items"]] == [{"Stock No.": "SP-01"}, {"Remarks": "rush"}]  # as typed

    form.setlist("item_col", ["U/M", "Particulars", "Qty", "Remarks", "Remarks"])
    assert any("two “Remarks” columns" in e for e in flow.parse_record(form, {})[2])
    form.setlist("item_col", ["U/M", "Particulars", "Qty", "", "Remarks"])
    assert any("heading" in e for e in flow.parse_record(form, {})[2])
