"""The proof of a transfer (services/lab_custodian/transfer_proof.py): images and PDF files attached in its form or on its report.
Everything the pages save here is deleted again."""
import re
from io import BytesIO

import pytest

from clients import app, client_for  # noqa: F401 - fixtures
from services.lab_custodian import equipment_transfers as rules, transfer_proof
from test_equipment_transfers import _form, _lab

PNG, PDF, JPG = b"\x89PNG\r\n\x1a\n" + b"0" * 50, b"%PDF-1.7 signed", b"\xff\xd8\xff" + b"0" * 50


def _file(body, name):
    return BytesIO(body), name


@pytest.fixture
def lab(app):  # noqa: F811
    from database.connection import db
    from database.models import EquipmentTransfer, ItAsset, Laboratory
    with app.app_context():
        if not (rules.ready() and transfer_proof.ready()):
            pytest.skip("migrations/manual/48_equipment_transfer_files.sql was not run")
        (one, pcs), _ = _lab(db, "ZZ Proof Lab 1", 2), _lab(db, "ZZ Proof Lab 2", 1)
        ids = one.lab_id, pcs[0].asset_id, pcs[0].station_id
        db.session.commit()
    yield ids
    with app.app_context():
        db.session.rollback()
        for found in (EquipmentTransfer.query.filter(EquipmentTransfer.from_place.like("ZZ Proof%")), ItAsset.query.filter(ItAsset.property_number.like("ZZ Proof%")),
                      Laboratory.query.filter(Laboratory.name.like("ZZ Proof%"))):
            for row in found.all():
                db.session.delete(row)
        db.session.commit()


def test_attached_in_the_form_and_on_the_report(app, lab):  # noqa: F811
    from database.connection import db
    from database.models import EquipmentTransfer, EquipmentTransferFile
    lab_id, asset_id, station_id = lab
    client = client_for(app, "Laboratory Custodian")
    form = client.get(f"/my/transfer-report/new?pc={station_id}").get_data(as_text=True)
    assert "Proof of Transfer" in form and 'enctype="multipart/form-data"' in form
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', form)[1]

    def send(*files, **more):
        return client.post("/my/transfer-report/new", data={"csrf_token": token, "asset": asset_id, "from_lab": lab_id, **_form("ZZ Proof Lab 2"), **more, "proof": list(files)})

    with app.app_context():
        count = EquipmentTransfer.query.count()
    for files, said in (([_file(b"MZ", "virus.pdf")], "is not a valid PDF, JPG or PNG"), ([_file(PDF, "list.xlsx")], "is not a valid PDF, JPG or PNG"),
                        ([_file(PNG + b"0" * transfer_proof.MAX_BYTES, "big.png")], "larger than 5 MB"), ([_file(PNG, f"{n}.png") for n in range(6)], "up to 5 files")):
        bad = send(*files)
        assert bad.status_code == 400 and said in bad.get_data(as_text=True), said
    again = send(_file(PNG, "a.png"), received_by="").get_data(as_text=True)
    assert "Enter Received By" in again and "Attach the proof of transfer again." in again
    with app.app_context():
        assert EquipmentTransfer.query.count() == count  # nothing was transferred

    done = send(_file(PNG, "photo.png"), _file(PDF, "signed form.pdf"))
    assert done.status_code == 302
    url = done.headers["Location"]
    report = client.get(url).get_data(as_text=True)
    assert "photo.png" in report and "signed form.pdf" in report and "3 files maximum" in report
    links = re.findall(r'href="(/my/transfer-report/\d+/proof/\d+)"', report)
    opened, saved = client.get(links[0]), client.get(links[1] + "?download=1")
    assert opened.data == PNG and opened.mimetype == "image/png" and opened.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert saved.data == PDF and "attachment" in saved.headers["Content-Disposition"]

    # afterwards, on the report
    def add(*files):
        return client.post(url + "/proof", data={"csrf_token": token, "proof": list(files)}, follow_redirects=True).get_data(as_text=True)
    assert "Select a file to attach" in add()
    assert "up to 5 files only" in add(*[_file(JPG, f"{n}.jpg") for n in range(4)])
    assert "receipt.jpg" in add(_file(JPG, "receipt.jpg"))
    full = add(_file(JPG, "4.jpg"), _file(JPG, "5.jpg"))
    assert "5.jpg" in full and 'type="file"' not in full
    # only of this transfer, and only for the custodian
    assert client.get(re.sub(r"report/\d+/", "report/999999999/", links[0])).status_code == 404
    for other in ("Procurement Officer", "Supply and Property Officer"):
        assert client_for(app, other).get(links[0]).status_code in (302, 403, 404)
    with app.app_context():
        transfer_id = int(re.search(r"report/(\d+)", url)[1])
        assert len(transfer_proof.of(transfer_id)) == 5
        db.session.delete(db.session.get(EquipmentTransfer, transfer_id))
        db.session.commit()
        assert EquipmentTransferFile.query.filter_by(transfer_id=transfer_id).count() == 0


def test_before_the_script_is_run(app, lab, monkeypatch):  # noqa: F811
    monkeypatch.setattr(transfer_proof, "ready", lambda: False)
    lab_id, asset_id, station_id = lab
    client = client_for(app, "Laboratory Custodian")
    form = client.get(f"/my/transfer-report/new?pc={station_id}").get_data(as_text=True)
    assert "Proof of Transfer" not in form
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', form)[1]
    done = client.post("/my/transfer-report/new", data={"csrf_token": token, "asset": asset_id, "from_lab": lab_id, **_form("ZZ Proof Lab 2")})
    assert done.status_code == 302 and "Proof of Transfer" not in client.get(done.headers["Location"]).get_data(as_text=True)
