"""Proposal No. recognition on the Event page: reading the number, checking it, and making it the PROP ID.

Runs against the configured database but leaves nothing in it: every request that writes runs in one transaction that
is rolled back (commit is replaced by flush), and uploaded files go to a temporary folder.
"""

import io
import zipfile
from xml.sax.saxutils import escape

import pytest
from sqlalchemy import text

from services.procurement_officer import proposal_number as pn
from clients import client_for, no_access_denied_rows  # noqa: F401 - fixture

W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _p(value):
    return f"<w:p><w:r><w:t xml:space=\"preserve\">{escape(value)}</w:t></w:r></w:p>"


def _row(*cells):
    return "<w:tr>" + "".join(f"<w:tc>{_p(c)}</w:tc>" for c in cells) + "</w:tr>"


def make_docx(header_rows=(), body=()):
    """A small DOCX: a header table (rows of cells) and body paragraphs or tables (lists of rows)."""
    parts = []
    for block in body:
        parts.append("<w:tbl>" + "".join(_row(*r) for r in block) + "</w:tbl>" if isinstance(block, list) else _p(block))
    document = f'<?xml version="1.0"?><w:document {W_NS}><w:body>{"".join(parts)}</w:body></w:document>'
    header = f'<?xml version="1.0"?><w:hdr {W_NS}>' + (
        "<w:tbl>" + "".join(_row(*r) for r in header_rows) + "</w:tbl>" if header_rows else "") + "</w:hdr>"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("word/document.xml", document)
        archive.writestr("word/header1.xml", header)
    return out.getvalue()


def make_pdf(lines):
    """A one-page PDF with the given lines of text."""
    stream = "BT /F1 11 Tf 50 780 Td 14 TL " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
               f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


HEADER = [("PROPOSAL NO.", ":", "2027-CCSFP-03"), ("PROJECT TITLE", ":", "INSTITUTE DAYS 2027")]
BODY = ["DETAILED BUDGETARY REQUIREMENTS",
        [("Particulars", "Qty", "AIP Ref. No."), ("Bond paper", "10", "3000-2-3-06-026-006")],
        "Project No. 2026-0045", "Reference No. REF-77"]
PDF = make_pdf(["CITY COLLEGE OF SAN FERNANDO", "PROPOSAL NO. : 2099-CCSFP-03", "DETAILED BUDGETARY REQUIREMENTS"])


# ------------------------------------------------------------------ reading the number
def test_docx_number_in_the_header_table_exactly_as_written():
    result = pn.read_number("p.docx", make_docx(HEADER, BODY))
    assert result == {"number": "2027-CCSFP-03", "status": "found", "message": "Read from the document."}


def test_leading_zeros_letters_slashes_and_case_are_kept():
    for written in ("0007-ccsfp-003", "CCS/2027/0045", "P.2027.01"):
        assert pn.read_number("p.docx", make_docx(body=[f"Proposal No.: {written}"]))["number"] == written


def test_never_takes_aip_project_or_other_numbers():
    result = pn.read_number("p.docx", make_docx(body=BODY))
    assert result["status"] == "missing" and result["number"] == ""


def test_label_and_value_in_separate_paragraphs():
    assert pn.read_number("p.docx", make_docx(body=["Proposal Number:", "2027-CCSFP-09", "Title"]))["number"] == "2027-CCSFP-09"


def test_blank_or_placeholder_is_not_a_number():
    for line in ("Proposal No.: ________", "Proposal No.: N/A", "PROPOSAL NO. | : |"):
        assert pn.read_number("p.docx", make_docx(body=[line]))["status"] == "missing"


def test_two_different_numbers_ask_for_a_check():
    result = pn.read_number("p.docx", make_docx(HEADER, ["Proposal No. 2027-CCSFP-04"]))
    assert result["status"] == "check" and result["number"] == "2027-CCSFP-03" and "2027-CCSFP-04" in result["message"]


def test_pdf_text():
    data = make_pdf(["CITY COLLEGE OF SAN FERNANDO", "PROPOSAL NO. : 2027-CCSFP-03", "AIP Ref. No. 1000-001"])
    assert pn.read_number("p.pdf", data)["number"] == "2027-CCSFP-03"


def test_unreadable_files_ask_for_manual_entry():
    assert pn.read_number("p.docx", b"not a docx")["status"] == "missing"
    result = pn.read_number("p.pptx", b"PK")
    assert result["status"] == "missing" and "Type the Proposal No." in result["message"]


@pytest.mark.skipif(pn.proposal_import.find_libreoffice() is not None, reason="LibreOffice is installed")
def test_doc_without_libreoffice_says_so():
    result = pn.read_number("p.doc", b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1" + b"\0" * 600)
    assert result["status"] == "missing" and "LibreOffice" in result["message"]


@pytest.mark.skipif(pn.proposal_import.find_tesseract() is not None, reason="Tesseract is installed")
def test_scan_without_tesseract_says_so():
    from PIL import Image
    image = io.BytesIO()
    Image.new("RGB", (200, 100), "white").save(image, "PNG")
    result = pn.read_number("scan.png", image.getvalue())
    assert result["status"] == "missing" and "Tesseract" in result["message"]


@pytest.mark.skipif(pn.proposal_import.find_tesseract() is None, reason="Tesseract OCR is not installed")
def test_scan_is_read_and_marked_for_checking():
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (1400, 300), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("arial.ttf", 40)
    except OSError:
        font = ImageFont.load_default()
    draw.text((40, 100), "PROPOSAL NO. : 2027-CCSFP-03", fill="black", font=font)
    data = io.BytesIO()
    image.save(data, "PNG")
    result = pn.read_number("scan.png", data.getvalue())
    assert result["status"] == "check" and result["number"] == "2027-CCSFP-03"


def test_format_rule_matches_the_database():
    assert pn.valid("2027-CCSFP-03") is None and pn.valid("2026-0001") is None
    for bad in ("", "AB", "ABC-DEF", "2027 CCSFP 03", "2027--03", "-2027", "x" * 51 + "1"):
        assert pn.valid(bad)


# ------------------------------------------------------------------ the database
@pytest.fixture(scope="module")
def app():
    import app as application
    return application.app


def test_automatic_numbers_ignore_proposal_nos(app):
    from database.connection import db
    with app.app_context():
        try:
            db.session.execute(text("CREATE TEMP TABLE codes_test (code VARCHAR(50))"))
            db.session.execute(text("INSERT INTO codes_test VALUES ('2026-0005'), ('2026-CCSFP-03'), ('2026-9X99')"))
            code = db.session.execute(text("SELECT procurement_next_code('codes_test', 'code', '2026-06-01'::timestamptz)")).scalar()
            assert code == "2026-0006"
        finally:
            db.session.rollback()


def test_prop_id_accepts_a_proposal_no_and_refuses_bad_ones(app):
    from database.connection import db
    with app.app_context():
        rule = db.session.execute(text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_proposal_code'")).scalar()
        assert "[A-Za-z0-9]+" in rule
        width = db.session.execute(text(
            "SELECT character_maximum_length FROM information_schema.columns "
            "WHERE table_name = 'procurement_proposals' AND column_name = 'proposal_code'")).scalar()
        assert width == 50


# ------------------------------------------------------------------ the Event page
@pytest.fixture
def pending_event(app):
    from database.models import ProgramEvent
    with app.app_context():
        events = ProgramEvent.query.filter_by(submission_status="PENDING", is_deleted=False).all()
        if not events:
            pytest.skip("no event waiting to be submitted")
        return max(events, key=lambda e: len(e.event_documents)).event_id  # one with documents, when there is one


@pytest.fixture
def officer(app):
    return client_for(app, "Procurement Officer")


def _token(client, event_id):
    import re
    page = client.get(f"/procurement-officer/events/{event_id}/details").get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)


def _base(event_id):
    return f"/procurement-officer/events/{event_id}/documents"


def test_event_page_asks_for_the_proposal_no(officer, pending_event):
    html = officer.get(f"/procurement-officer/events/{pending_event}/details").get_data(as_text=True)
    assert "data-read-numbers=" in html and "data-check-numbers=" in html
    if "doc-files-table" in html:
        assert "<th>Proposal No.</th>" in html and 'name="proposal_number"' in html


def test_numbers_are_read_and_checked_for_duplicates(app, officer, pending_event):
    from database.models import ProcurementProposal
    with app.app_context():
        used = ProcurementProposal.query.first()
        if used is None:
            pytest.skip("no proposal in the database")
        used_code = used.proposal_code
    token = _token(officer, pending_event)
    files = [(io.BytesIO(PDF), "a.pdf"),
             (io.BytesIO(make_pdf([f"Proposal No. {used_code.lower()}"])), "b.pdf"),
             (io.BytesIO(make_pdf(["DETAILED BUDGETARY REQUIREMENTS", "Project No. 2026-0045"])), "c.pdf")]
    response = officer.post(f"{_base(pending_event)}/proposal-numbers", data={"csrf_token": token, "documents": files},
                            content_type="multipart/form-data")
    results = response.get_json()["results"]
    assert [r["status"] for r in results] == ["found", "duplicate", "missing"]
    assert results[0]["number"] == "2099-CCSFP-03" and used_code in results[1]["message"]

    checked = officer.post(f"{_base(pending_event)}/proposal-numbers/check",
                           data={"csrf_token": token, "number": [used_code, "TEST-2099-XYZ-1", "bad number"]}).get_json()
    assert checked["problems"][used_code] and checked["problems"]["TEST-2099-XYZ-1"] == ""
    assert checked["problems"]["bad number"]


def test_reading_numbers_needs_csrf_and_the_procurement_officer(app, pending_event):
    url = f"{_base(pending_event)}/proposal-numbers"
    def data():
        return {"documents": [(io.BytesIO(make_docx(HEADER)), "a.docx")]}
    assert client_for(app).post(url, data=data(), content_type="multipart/form-data").status_code in (302, 400, 401, 403)
    officer = client_for(app, "Procurement Officer")
    assert officer.post(url, data=data(), content_type="multipart/form-data").status_code in (400, 403)  # no CSRF token


@pytest.fixture
def rolled_back(app, monkeypatch, tmp_path):
    """One app context for the test and its requests: commit only flushes, and everything is rolled back after."""
    from database.connection import db
    import users.procurement_officer.event_schedule as schedule
    from services.shared import audit
    logged = []
    real_log = audit.log_event
    monkeypatch.setattr(audit, "log_event", lambda action, **kw: (logged.append((action, kw.get("remarks"))), real_log(action, **kw)))
    monkeypatch.setattr(schedule, "_document_directory", lambda: tmp_path)
    with app.app_context():
        real_rollback = db.session.rollback
        monkeypatch.setattr(db.session, "commit", db.session.flush)
        # A route's own rollback (a refused request) would also undo the test's earlier steps: kept for the end.
        monkeypatch.setattr(db.session, "rollback", lambda: None)
        try:
            yield logged
        finally:
            real_rollback()


def test_upload_needs_a_valid_unused_number_for_every_file(app, officer, pending_event, rolled_back):
    token = _token(officer, pending_event)
    url = _base(pending_event)  # Upload Documents
    doc = PDF  # uploads are PDF only
    # No numbers: refused.
    officer.post(url, data={"csrf_token": token, "documents": [(io.BytesIO(doc), "a.pdf")]}, content_type="multipart/form-data")
    assert not [a for a, _ in rolled_back if a == "PROCUREMENT_EVENT_DOCUMENTS_ADDED"]
    # The same number twice: only the first file is uploaded.
    officer.post(url, data={"csrf_token": token, "documents": [(io.BytesIO(doc), "a.pdf"), (io.BytesIO(doc), "b.pdf")],
                            "proposal_number": ["TEST-2099-A1", "test-2099-a1"]}, content_type="multipart/form-data")
    added = [r for a, r in rolled_back if a == "PROCUREMENT_EVENT_DOCUMENTS_ADDED"]
    assert len(added) == 1 and "a.pdf (Proposal No. TEST-2099-A1)" in added[0] and "b.pdf" not in added[0]


def test_submit_makes_each_proposal_no_the_prop_id(app, officer, pending_event, rolled_back, monkeypatch):
    from database.connection import db
    from database.models import ProcurementEventDocument
    from services.procurement_officer import proposals as proposal_rules
    token = _token(officer, pending_event)
    doc = PDF
    officer.post(_base(pending_event), data={"csrf_token": token, "proposal_number": ["TEST-2099-001", "TEST-2099-002"],
                                             "documents": [(io.BytesIO(doc), "a.pdf"), (io.BytesIO(doc), "b.pdf")]},
                 content_type="multipart/form-data")
    documents = ProcurementEventDocument.query.filter_by(event_id=pending_event).all()
    assert {"TEST-2099-001", "TEST-2099-002"} <= {d.proposal_number for d in documents}

    # A document without a number (one uploaded before numbers were asked for): Submit is refused.
    first = next(d for d in documents if d.proposal_number == "TEST-2099-001")
    first.proposal_number = None
    db.session.flush()
    officer.post(f"/procurement-officer/events/{pending_event}/submit", data={"csrf_token": token})
    assert not [a for a, _ in rolled_back if a == "PROCUREMENT_EVENT_SUBMITTED"]

    # Its number entered on the page, and the others numbered: each Proposal No. becomes a PROP ID.
    officer.post(f"{_base(pending_event)}/{first.event_document_id}/number",
                 data={"csrf_token": token, "proposal_number": "TEST-2099-001"})
    assert first.proposal_number == "TEST-2099-001"
    assert any(a == "PROCUREMENT_EVENT_DOCUMENT_NUMBER_SET" for a, _ in rolled_back)
    # Once set it is fixed: shown as text, and refused when it is sent anyway.
    page = officer.get(f"/procurement-officer/events/{pending_event}/details").text
    assert "TEST-2099-001" in page and f"{first.event_document_id}/number" not in page
    officer.post(f"{_base(pending_event)}/{first.event_document_id}/number",
                 data={"csrf_token": token, "proposal_number": "TEST-2099-009"})
    assert first.proposal_number == "TEST-2099-001"
    for n, document in enumerate(d for d in documents if not d.proposal_number):
        document.proposal_number = f"TEST-2099-1{n:02d}"
    db.session.flush()
    numbers = sorted(d.proposal_number for d in documents)
    created = []
    real = proposal_rules.create_proposals_for_event
    monkeypatch.setattr(proposal_rules, "create_proposals_for_event",
                        lambda event, user: created.extend(real(event, user)) or created)
    officer.post(f"/procurement-officer/events/{pending_event}/submit", data={"csrf_token": token})
    assert sorted(p.proposal_code for p in created) == numbers
    assert any(a == "PROCUREMENT_EVENT_SUBMITTED" for a, _ in rolled_back)


def test_protected_pdf_number_is_read_once_its_password_is_given(officer, pending_event):
    from proposal_fixtures import encrypt_pdf
    token = _token(officer, pending_event)
    data = encrypt_pdf(make_pdf(["CITY COLLEGE OF SAN FERNANDO", "PROPOSAL NO. : 2099-CCSFP-08"]), "pass123")
    url = f"{_base(pending_event)}/proposal-numbers"

    def send(**form):
        return officer.post(url, data={"csrf_token": token, "documents": [(io.BytesIO(data), "locked.pdf")], **form},
                            content_type="multipart/form-data").get_json()["results"][0]
    locked = send()
    assert locked["status"] == "locked" and locked["wrong_password"] is False and locked["file_name"] == "locked.pdf"
    assert send(password="wrong")["wrong_password"] is True
    found = send(password="pass123")
    assert found["status"] == "found" and found["number"] == "2099-CCSFP-08"
