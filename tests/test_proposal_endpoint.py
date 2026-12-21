"""Import from Proposal through the app: permissions, CSRF, uploads, results, and that nothing is saved before Save Record.

Runs against the configured database but leaves nothing in it: the import endpoint writes only an audit entry (captured
here instead), and the Save Record test runs in a transaction that is rolled back.
"""

import hashlib
import io
import re

import pytest
from flask_login.utils import _create_identifier
from sqlalchemy import text

from conftest import read

ENVIRON = {"HTTP_USER_AGENT": "ccsfp-tests", "REMOTE_ADDR": "127.0.0.1"}
ADD = "/procurement-officer/delivery-monitoring/records/new"
IMPORT = "/procurement-officer/delivery-monitoring/items/proposal"


@pytest.fixture(scope="module")
def app():
    import app as application
    return application.app


@pytest.fixture
def audit_entries(monkeypatch):
    from services import audit
    entries = []
    monkeypatch.setattr(audit, "record_event", lambda action, **kw: entries.append((action, kw)))
    return entries


def _user_id(app, position):
    from database.models import User
    with app.app_context():
        user = next((u for u in User.query.all() if u.position == position and u.is_approved
                     and not u.is_admin and not u.is_super_admin), None)
        if user is None:
            pytest.skip(f"no approved {position} account in the database")
        return user.id


def client_for(app, position=None):
    client = app.test_client()
    client.environ_base.update(ENVIRON)
    if position:
        user_id = _user_id(app, position)
        with app.test_request_context(environ_base=ENVIRON):
            identifier = _create_identifier()
        with client.session_transaction() as session:
            session.update({"_user_id": str(user_id), "_fresh": True, "_id": identifier})
    return client


@pytest.fixture
def officer(app):
    return client_for(app, "Procurement Officer")


def csrf(client):
    page = client.get(ADD)
    assert page.status_code == 200
    return re.search(r'name="csrf_token" value="([^"]+)"', page.get_data(as_text=True)).group(1)


def upload(client, files, token, **form):
    data = {"csrf_token": token, **form, "files": [(io.BytesIO(body), name) for name, body in files]}
    return client.post(IMPORT, data=data, content_type="multipart/form-data")


def counts(app):
    from database.connection import db
    with app.app_context():
        return {t: db.session.execute(text(f"select count(*) from {t}")).scalar()
                for t in ("delivery_records", "delivery_items", "delivery_transactions", "admin_activity_logs")}


# ------------------------------------------------------------------ the button
def test_add_page_has_the_import_controls(officer):
    html = officer.get(ADD).get_data(as_text=True)
    assert "Import from Proposal" in html and "Photos are pages of one proposal" in html
    assert 'data-import-proposal="/procurement-officer/delivery-monitoring/items/proposal"' in html
    assert 'accept=".docx,.doc,.odt,.rtf,.pdf,.xlsx,.csv,.jpg,.jpeg,.png,.tif,.tiff,.bmp,.webp"' in html


def test_add_page_items_list_is_read_only(officer):
    html = officer.get(ADD).get_data(as_text=True)
    sheet = html.split('data-item-rows', 1)[1].split('</table>', 1)[0]
    assert "data-items-empty" in sheet and "Use Import from Proposal" in sheet  # starts empty, with a hint
    assert "data-min-rows" not in html and "data-add-item" not in html and "Add Row" not in html
    assert "data-remove-item" not in html and "<datalist" not in html  # no Delete, no unit suggestions
    template = html.split("data-item-template>", 1)[1].split("</template>", 1)[0]
    inputs = re.findall(r"<input[^>]*>", template)
    assert inputs and all('type="hidden"' in tag for tag in inputs)  # nothing to type in
    header = html.split('id="sec-items"', 1)[1].split('class="panel-body"', 1)[0]
    assert "Import from Proposal" in header and "Photos are pages of one proposal" in header  # in the Items List header


def test_edit_page_has_no_import_or_edit_controls(app, officer):
    from database.models import DeliveryRecord
    with app.app_context():
        record = DeliveryRecord.query.filter_by(is_deleted=False).first()
        if record is None:
            pytest.skip("no delivery record to open")
        record_id = record.record_id
    html = officer.get(f"/procurement-officer/delivery-monitoring/records/{record_id}/edit").get_data(as_text=True)
    assert "Add Row" not in html and "Import from Proposal" not in html and "data-remove-item" not in html


def test_save_with_no_items_asks_for_a_proposal(app, officer, audit_entries):
    token = csrf(officer)
    before = counts(app)
    response = officer.post(ADD, data={"csrf_token": token, "supplier": "Test Supplier", "category": "Office Supplies",
                                       "expected_date": "2027-03-01"}, content_type="multipart/form-data")
    assert response.status_code == 400 and "Import a proposal to add its items." in response.get_data(as_text=True)
    assert counts(app) == before


def test_edit_keeps_the_saved_items_whatever_is_posted(monkeypatch):
    """Items cannot be changed, added or removed on Edit: the server uses the saved ones."""
    from decimal import Decimal
    from types import SimpleNamespace
    from werkzeug.datastructures import MultiDict
    from services import delivery as rules

    monkeypatch.setattr(rules, "_items_with_history", lambda record: set())
    item = SimpleNamespace(item_id=7, item_name="Bond paper", quantity=10, unit="ream", delivered_quantity=0,
                           unit_cost=Decimal("250.00"), aip_reference_number="AIP-1", expense_class="MOOE")
    record = SimpleNamespace(items=[item], record_id=1, **{key: "x" for key in rules.FIELDS})
    record.expected_date = None
    fields = [("supplier", "S"), ("category", "C"), ("expected_date", "2027-03-01")]
    posted = MultiDict(fields + [
        ("item_key", "i7"), ("item_name", "Changed"), ("item_quantity", "99"), ("item_unit", "box"),
        ("item_unit_cost", "1.00"), ("item_aip_reference_number", ""), ("item_expense_class", "CO"),
        ("item_key", "n1"), ("item_name", "Added"), ("item_quantity", "1"), ("item_unit", "pc")])
    values, cleaned, errors = rules.parse_form(posted, record)
    assert errors == []
    assert [(i["key"], i["name"], i["quantity"], i["unit"], i["unit_cost"], i["aip_reference_number"], i["expense_class"])
            for i in cleaned["items"]] == [("i7", "Bond paper", 10, "ream", Decimal("250.00"), "AIP-1", "MOOE")]
    removed = rules.parse_form(MultiDict(fields), record)  # every row taken off
    assert removed[2] == [] and [i["key"] for i in removed[1]["items"]] == ["i7"]


# ------------------------------------------------------------------ who may import
def test_signed_out_is_sent_to_sign_in(app, generated):
    response = client_for(app).post(IMPORT, data={"files": [(io.BytesIO(read("basic.docx")), "basic.docx")]})
    assert response.status_code in (302, 400)  # sign in first (or refused for the missing CSRF token)


def test_other_positions_are_refused(app, generated, audit_entries):
    client = client_for(app, "Supply and Property Officer")
    response = client.post(IMPORT, data={"files": [(io.BytesIO(read("basic.docx")), "basic.docx")]})
    assert response.status_code in (400, 403) and not audit_entries


def test_csrf_token_is_required(officer, generated, audit_entries):
    response = officer.post(IMPORT, data={"files": [(io.BytesIO(read("basic.docx")), "basic.docx")]},
                            content_type="multipart/form-data")
    assert response.status_code == 400 and not audit_entries


# ------------------------------------------------------------------ results
def test_several_files_each_with_its_result_and_nothing_saved(app, officer, generated, audit_entries):
    before = counts(app)
    token = csrf(officer)
    response = upload(officer, [("basic.docx", read("basic.docx")), ("damaged.docx", read("damaged.docx")),
                                ("large.csv", read("large.csv")), ("virus.exe", b"MZ")], token)
    assert response.status_code == 200
    results = {r["file_name"]: r for r in response.get_json()["results"]}
    assert results["basic.docx"]["status"] == "ok" and len(results["basic.docx"]["rows"]) == 4
    assert results["large.csv"]["status"] == "ok" and len(results["large.csv"]["rows"]) == 40
    assert results["damaged.docx"]["status"] == "error" and "damaged" in results["damaged.docx"]["message"]
    assert results["virus.exe"]["status"] == "error" and "not supported" in results["virus.exe"]["message"]
    row = results["basic.docx"]["rows"][0]
    assert set(row) == {"category", "particulars", "qty", "unit", "unit_cost", "total", "aip_ref", "warning"}
    assert results["basic.docx"]["file_hash"] == hashlib.sha256(read("basic.docx")).hexdigest()
    assert response.headers["Cache-Control"] == "no-store"
    assert counts(app) == before  # nothing saved
    assert len(audit_entries) == 1 and audit_entries[0][0] == "PROCUREMENT_PROPOSAL_ITEMS_READ"
    assert "basic.docx: 4 items found" in audit_entries[0][1]["remarks"]


def test_already_imported_proposal_is_skipped(officer, generated, audit_entries):
    token = csrf(officer)
    digest = hashlib.sha256(read("basic.docx")).hexdigest()
    response = upload(officer, [("basic.docx", read("basic.docx")), ("large.docx", read("large.docx"))], token,
                      imported=[digest, "not-a-hash"])
    statuses = [r["status"] for r in response.get_json()["results"]]
    assert statuses == ["skipped", "ok"]


def test_photos_as_pages_give_one_result(officer, generated, audit_entries):
    token = csrf(officer)
    pages = [(f"large_photo_p{i}.jpg", read(f"large_photo_p{i}.jpg")) for i in (1, 2, 3)]
    one = upload(officer, pages, token, photos_one_proposal="1").get_json()["results"]
    separate = upload(officer, pages, token).get_json()["results"]
    assert len(one) == 1 and one[0]["file_name"] == "large_photo_p1.jpg (+2 pages)"
    assert len(separate) == 3


def test_no_files_and_too_many_files(officer, audit_entries):
    token = csrf(officer)
    assert officer.post(IMPORT, data={"csrf_token": token}).status_code == 400
    many = upload(officer, [(f"p{i}.csv", b"x") for i in range(11)], token)
    assert many.status_code == 400 and "at most 10" in many.get_json()["error"]


# ------------------------------------------------------------------ Save Record, with imported items
def test_save_record_keeps_imported_items_with_their_category(app, officer, generated, audit_entries, monkeypatch):
    """The existing Save Record, unchanged: imported values are posted like typed ones. Rolled back afterwards."""
    from database.connection import db
    import procurement.delivery as routes
    from services import delivery as rules

    token = csrf(officer)
    rows = upload(officer, [("basic.docx", read("basic.docx"))], token).get_json()["results"][0]["rows"]
    form = {"csrf_token": token, "supplier": "Test Supplier", "category": "Office Supplies",
            "expected_date": "2027-03-01", "remarks": "",
            "item_key": [f"n{i}" for i in range(len(rows))], "item_name": [r["particulars"] for r in rows],
            "item_quantity": [r["qty"] for r in rows], "item_unit": [r["unit"] for r in rows],
            "item_unit_cost": [r["unit_cost"] for r in rows], "item_aip_reference_number": [r["aip_ref"] for r in rows],
            "item_expense_class": [r["category"] for r in rows],
            "po_files": [(io.BytesIO(read("basic.docx")), "basic.docx")]}  # the imported proposal, as delivery.js sends it
    saved, stored = {}, []
    real_create, real_store = rules.create_record, routes._store_file

    def create(cleaned, user, po_files=()):
        record = real_create(cleaned, user, po_files)
        db.session.flush()
        saved["items"] = [(i.item_name, i.quantity, i.unit, str(i.unit_cost), i.aip_reference_number, i.expense_class)
                          for i in record.items]
        saved["supplier"], saved["category"] = record.supplier, record.category
        saved["files"] = [(f.file_name, f.stored_name.rsplit(".", 1)[-1]) for f in record.po_files]
        return record

    def store(directory, upload_):
        result = real_store(directory, upload_)
        stored.append(directory / result["stored"])
        return result

    before = counts(app)
    monkeypatch.setattr(rules, "create_record", create)
    monkeypatch.setattr(routes, "_store_file", store)
    monkeypatch.setattr(db.session, "commit", db.session.flush)  # the request's transaction is rolled back at its end
    try:
        response = officer.post(ADD, data=form, content_type="multipart/form-data")
    finally:
        for path in stored:
            path.unlink(missing_ok=True)
    assert response.status_code == 302, response.get_data(as_text=True)[:500]
    assert saved["supplier"] == "Test Supplier" and saved["category"] == "Office Supplies"
    assert saved["items"] == [(r["particulars"], int(r["qty"]), r["unit"], r["unit_cost"], r["aip_ref"], r["category"])
                              for r in rows]
    assert saved["files"] == [("basic.docx", "docx")]  # the proposal is the record's file
    assert counts(app) == before  # rolled back: nothing kept


# ------------------------------------------------------------------ Purchase Order Information: the imported proposals
def test_add_and_edit_have_no_upload_box(app, officer):
    html = officer.get(ADD).get_data(as_text=True)
    assert "data-po-zone" not in html and "Drag and drop" not in html
    assert "data-po-empty" in html and "data-po-input" in html
    assert "data-po-remove" not in html and "data-po-undo" not in html and "po_remove" not in html


def test_a_file_that_is_not_a_proposal_is_refused_on_save(app, officer, audit_entries):
    token = csrf(officer)
    form = {"csrf_token": token, "supplier": "Test Supplier", "category": "Office Supplies", "expected_date": "2027-03-01",
            "item_key": ["n1"], "item_name": ["Bond paper"], "item_quantity": ["1"], "item_unit": ["ream"],
            "po_files": [(io.BytesIO(b"not really a word file"), "fake.docx")]}
    before = counts(app)
    response = officer.post(ADD, data=form, content_type="multipart/form-data")
    assert response.status_code == 400 and "fake.docx" in response.get_data(as_text=True)
    assert counts(app) == before


def test_saved_proposal_files_are_served(app, tmp_path):
    import procurement.delivery as routes
    (tmp_path / "abc.docx").write_bytes(b"PK")
    with app.test_request_context("/"):
        response = routes._send_file(tmp_path, "abc.docx", "proposal.docx", routes.PO_FILE_EXTENSIONS)
        assert response.status_code == 200 and response.mimetype.endswith("wordprocessingml.document")
        response.close()
        with pytest.raises(Exception):
            routes._send_file(tmp_path, "abc.docx", "proposal.docx")  # proofs of delivery stay PDF, PNG or JPG


# ------------------------------------------------------------------ viewing a proposal before Save Record
PREVIEW = "/procurement-officer/delivery-monitoring/files/preview"


def test_unsaved_proposal_is_shown_as_a_read_only_page(app, officer, generated, audit_entries):
    token = csrf(officer)
    before = counts(app)
    response = officer.post(PREVIEW, data={"csrf_token": token, "file": (io.BytesIO(read("basic.docx")), "basic.docx")},
                            content_type="multipart/form-data")
    assert response.status_code == 200 and response.mimetype == "text/html"
    assert "Bond paper" in response.get_data(as_text=True)
    assert response.headers["Content-Security-Policy"].startswith("default-src 'none'")
    assert counts(app) == before and not audit_entries  # only shown: nothing saved or logged


def test_unsaved_preview_refuses_other_files_and_people(app, officer, audit_entries):
    token = csrf(officer)
    for name, body in (("virus.exe", b"MZ"), ("fake.docx", b"not a word file"), ("scan.pdf", b"%PDF-1.4")):
        response = officer.post(PREVIEW, data={"csrf_token": token, "file": (io.BytesIO(body), name)},
                                content_type="multipart/form-data")
        assert response.status_code == 400, name
    assert officer.post(PREVIEW, data={"file": (io.BytesIO(b"a,b"), "x.csv")},
                        content_type="multipart/form-data").status_code == 400  # no CSRF token
    other = client_for(app, "Supply and Property Officer")
    assert other.post(PREVIEW, data={"file": (io.BytesIO(b"a,b"), "x.csv")}).status_code in (400, 403)
