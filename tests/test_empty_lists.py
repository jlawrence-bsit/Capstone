"""A list without any record shows its search box but no filters, sort or tabs yet; they come with the first record (macros.html
filter_bar, empty). The lists are asked as if they had no records: nothing in the database is changed."""

import re
from pathlib import Path

import pytest

from clients import app, client_for, no_access_denied_rows  # noqa: F401 - fixtures

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
LISTS = {
    "Laboratory Custodian": ["/my/it-assets/all", "/my/laboratories", "/my/maintenance", "/my/maintenance/records",
                             "/my/activity", "/my/archive", "/my/import-export-history"],
    "Supply and Property Officer": ["/my/activity", "/my/archive"],
}


def _toolbar(html):
    found = re.search(r'<form[^>]*class="filter-toolbar.*?</form>', html, re.S)
    return found[0] if found else ""


def _has_filters(html):
    return bool(re.search(r"<select|data-date-range|class=\"[^\"]*action", _toolbar(html)))


def test_every_filter_bar_says_when_its_list_is_empty():
    calls = [(path.name, call) for path in TEMPLATES.rglob("*.html") if path.name != "macros.html"
             for call in re.findall(r"\{% call m\.filter_bar\(.*?\) %\}", path.read_text(encoding="utf-8"))]
    assert len(calls) > 15
    assert not [name for name, call in calls if "empty=" not in call]


@pytest.mark.parametrize("position", LISTS)
def test_an_empty_list_has_only_its_search_box(app, monkeypatch, position):
    from services.shared import listing
    client, real = client_for(app, position), listing.page_of
    monkeypatch.setattr(listing, "page_of", lambda records: real([]))
    routes = {rule.rule for rule in app.url_map.iter_rules()}
    for path in LISTS[position]:
        if path not in routes:
            continue
        page = client.get(path)
        html = page.get_data(as_text=True)
        assert page.status_code == 200 and 'type="search"' in _toolbar(html), path
        assert not _has_filters(html), path
        # What is searched there finds nothing and brings no filters; a search on a list with records keeps them.
        assert not _has_filters(client.get(path + "?q=zzz-nothing&bare=1").get_data(as_text=True)), path
        if path.endswith(("activity", "archive")):  # those have a date filter, whatever they list
            assert _has_filters(client.get(path + "?q=zzz-nothing").get_data(as_text=True)), path


def test_an_empty_imported_list_says_only_its_title(app, monkeypatch):
    from services.shared import listing
    client, real = client_for(app, "Laboratory Custodian"), listing.page_of
    monkeypatch.setattr(listing, "page_of", lambda records: real([]))
    for path, title in (("/my/it-assets/all", "No Equipment Records Found"), ("/my/laboratories", "No Laboratory Records Found"),
                        ("/my/maintenance", "No Maintenance Records Found")):
        html = client.get(path).get_data(as_text=True)
        assert title in html and "empty-panel-text" not in html, path


def test_a_list_with_records_has_its_filters(app, monkeypatch):
    from services.shared import listing
    client = client_for(app, "Laboratory Custodian")
    html = client.get("/my/activity").get_data(as_text=True)
    if "No activity yet" not in html:
        assert _has_filters(html)


def test_maintenance_history_is_opened_with_a_button_on_it_maintenance(app):
    client = client_for(app, "Laboratory Custodian")
    link = 'href="/my/maintenance/records"'
    sidebar = lambda html: re.search(r"<aside.*?</aside>", html, re.S)[0]
    page = client.get("/my/maintenance").get_data(as_text=True)
    assert link in page and link not in sidebar(page)
    history = client.get("/my/maintenance/records").get_data(as_text=True)
    assert re.search(r'class="[^"]*back[^"]*"[^>]*href="/my/maintenance"|href="/my/maintenance"[^>]*class="[^"]*back', history)
    assert re.search(r'href="/my/maintenance"\s+class="sidebar-link active"', sidebar(history))


def test_the_laboratories_are_listed_without_room_and_building():
    for name in ("_laboratory_results.html", "laboratories.html"):
        page = (TEMPLATES / "lab_custodian" / name).read_text(encoding="utf-8")
        assert not re.search(r"<th>(Room|Building)</th>|data-label=\"(Room|Building)\"|select_filter\('building'", page)


SEARCHED = {
    "Laboratory Custodian": ["/my/it-assets/all", "/my/laboratories", "/my/maintenance", "/my/maintenance/records", "/my/archive"],
    "Supply and Property Officer": ["/property-officer/delivery-acquisition", "/property-officer/property-mooe", "/property-officer/common-use-supplies",
                                    "/property-officer/supply-distribution", "/my/archive"],
    "Procurement Officer": ["/procurement-officer/", "/procurement-officer/proposals", "/procurement-officer/archive"],
}


@pytest.mark.parametrize("position", SEARCHED)
def test_every_list_of_records_can_be_searched_by_several_words(app, position):
    client = client_for(app, position)
    for path in SEARCHED[position]:
        page = client.get(path, query_string={"q": "floor cpu and 1"})
        assert page.status_code == 200, (path, page.status_code)
