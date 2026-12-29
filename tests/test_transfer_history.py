"""Import & Export History: what a record of it says. No database is used."""
from datetime import date
from types import SimpleNamespace

import pytest

from services import transfer_history as history


def test_the_filters_of_an_export_are_told_in_words():
    options = {"status": [("", "All"), ("in_progress", "In Progress", 4)], "office": [("", "All"), (3, "Budget Office", 1)]}
    filters = {"q": "chairs", "status": "in_progress", "office": 3, "date_from": date(2026, 12, 1), "date_to": None}
    assert history.used(filters, options, "Last Update") == [
        ("Search", "chairs"), ("Status", "In Progress"), ("Office", "Budget Office"), ("Last Update", "From Dec 1, 2026")]
    assert history.used({"q": "", "status": "", "office": None}, options) == []


@pytest.mark.parametrize("start, end, text", [
    (date(2026, 12, 1), date(2026, 12, 5), "Dec 1, 2026 to Dec 5, 2026"), (date(2026, 12, 1), date(2026, 12, 1), "Dec 1, 2026"),
    (None, date(2026, 12, 5), "Until Dec 5, 2026")])
def test_a_period_is_told_in_words(start, end, text):
    assert history.period(start, end) == text


def test_the_records_of_an_import_and_of_an_export():
    item = dict(added_count=67, updated_count=0, total_rows=70)
    assert history.records_text(SimpleNamespace(kind="IMPORT", **item)) == "67 added, 0 updated"
    assert history.records_text(SimpleNamespace(kind="EXPORT", **{**item, "total_rows": 1})) == "1 record"


@pytest.mark.parametrize("user, role", [
    (dict(is_super_admin=True, is_admin=True, position="x"), "Super Administrator"),
    (dict(is_super_admin=False, is_admin=True, position="x"), "Administrator"),
    (dict(is_super_admin=False, is_admin=False, position=" Procurement Officer "), "Procurement Officer")])
def test_whose_history_it_is(user, role):
    assert history.role_of(SimpleNamespace(**user)) == role
