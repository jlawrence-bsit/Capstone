"""Password-protected PDFs that the system must read: the readers ask for the password ("locked" results) and read the
document once it is given. Delivery and Acquisition's password step is in test_delivery_flow.py."""

import io

import pytest

from conftest import read
from proposal_fixtures import encrypt_pdf
from services.shared import pdf_password, proposal_import as pi
from services.procurement_officer import proposal_number as pn
from test_proposal_number import make_pdf

SECRET = "s3cret pass"


def test_unprotected_pdf_is_read_as_it_is():
    data = make_pdf(["PROPOSAL NO. : 2099-CCSFP-07"])
    assert pdf_password.unlock(data) is data and not pdf_password.is_protected(data)


def test_protected_pdf_needs_its_password():
    data = encrypt_pdf(make_pdf(["PROPOSAL NO. : 2099-CCSFP-07"]), SECRET)
    assert pdf_password.is_protected(data)
    with pytest.raises(pdf_password.PasswordRequired) as none:
        pdf_password.unlock(data)
    assert none.value.wrong is False and "password-protected" in str(none.value)
    with pytest.raises(pdf_password.PasswordRequired) as wrong:
        pdf_password.unlock(data, "not it")
    assert wrong.value.wrong is True and str(wrong.value) == "The password is incorrect. Try again."
    unlocked = pdf_password.unlock(data, SECRET)
    assert not pdf_password.is_protected(unlocked) and b"/Encrypt" not in unlocked


def test_damaged_pdf_is_left_for_the_reader_to_report():
    assert pdf_password.unlock(b"%PDF-1.4\n1 0 obj << /Type") == b"%PDF-1.4\n1 0 obj << /Type"


def test_proposal_number_of_a_protected_pdf():
    data = encrypt_pdf(make_pdf(["CITY COLLEGE OF SAN FERNANDO", "PROPOSAL NO. : 2099-CCSFP-07"]), SECRET)
    locked = pn.read_number("p.pdf", data)
    assert locked["status"] == "locked" and locked["wrong_password"] is False and locked["number"] == ""
    assert pn.read_number("p.pdf", data, password="nope")["wrong_password"] is True
    found = pn.read_number("p.pdf", data, password=SECRET)
    assert found["status"] == "found" and found["number"] == "2099-CCSFP-07"


def test_proposal_items_of_a_protected_pdf(generated):
    data = encrypt_pdf(read("basic.pdf"), SECRET)
    locked = pi.extract_procurement([("basic.pdf", data)])[0]
    assert locked["status"] == "locked" and locked["rows"] == [] and locked["wrong_password"] is False
    wrong = pi.extract_procurement([("basic.pdf", data)], {"password": "nope"})[0]
    assert wrong["status"] == "locked" and wrong["wrong_password"] is True
    opened = pi.extract_procurement([("basic.pdf", data)], {"password": SECRET})[0]
    plain = pi.extract_procurement([("basic.pdf", read("basic.pdf"))])[0]
    assert opened["status"] == "ok" and opened["rows"] == plain["rows"]
    import hashlib
    assert opened["file_hash"] == hashlib.sha256(data).hexdigest()  # the file as uploaded, not the unlocked copy
