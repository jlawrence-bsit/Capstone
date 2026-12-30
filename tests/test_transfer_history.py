"""Import & Export History: what a record of it says. No database is used."""
from datetime import date
from types import SimpleNamespace

import pytest

from services.shared import transfer_history as history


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


@pytest.fixture
def other_computer(tmp_path, monkeypatch):
    """A computer without the file; the database gives b"sheet" for it."""
    session = SimpleNamespace(scalar=lambda query: b"sheet", scalars=lambda query: [1])
    monkeypatch.setattr(history, "db", SimpleNamespace(select=history.db.select, session=session))
    monkeypatch.setattr(history, "folder", lambda: tmp_path / "transfer_history")
    monkeypatch.setattr(history, "files_ready", lambda: True)
    return session


def test_a_file_of_another_computer_can_be_downloaded(other_computer):
    item = SimpleNamespace(transfer_id=1, stored_name="a.xlsx")
    assert history.kept([item]) == {1}
    path = history.file_path(item)
    assert path.read_bytes() == b"sheet" and [p.name for p in path.parent.iterdir()] == ["a.xlsx"]
    other_computer.scalar = None  # from here on it is read from this computer
    assert history.file_path(item) == path


def test_a_file_that_was_never_kept_cannot_be_downloaded(other_computer):
    item = SimpleNamespace(transfer_id=2, stored_name=None)
    assert history.kept([item]) == set() and history.file_path(item) is None


def test_a_file_that_is_nowhere_cannot_be_downloaded(other_computer):
    other_computer.scalar, other_computer.scalars = lambda query: None, lambda query: []
    item = SimpleNamespace(transfer_id=3, stored_name="b.xlsx")
    assert history.kept([item]) == set() and history.file_path(item) is None


def test_renamed_pages_keep_their_saved_name_and_show_the_new_one():
    from services.shared import activity_text, transfer_history as history
    assert history.page_name("IT Asset Management") == "IT Equipment Management" and history.page_name("Asset Maintenance") == "IT Maintenance"
    assert history.page_name("Laboratory Management") == "Laboratory Management"
    assert history.SAVED_PAGES["IT Equipment Management"] == "IT Asset Management"
    for remark, words in (("laboratory IT assets (XLSX), 2 record(s)", "laboratory IT equipment"), ("asset maintenance (XLSX), 2 record(s)", "IT maintenance"),
                          ("it maintenance (XLSX), 2 record(s)", "IT maintenance")):
        assert f"list of {words} was" in activity_text._report(remark, None)
    assert activity_text.proposal_label("Completion must be recorded in Asset Maintenance.").endswith("in IT Maintenance.")
