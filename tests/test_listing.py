"""Every list shows 25 records a page, or as many as the user chose; the page bar and the choices are only there for more
than 25 (services/shared/listing.py)."""
import re
from pathlib import Path

import pytest
from flask import render_template_string

from services.shared import listing

ROOT = Path(__file__).resolve().parents[1]
PAGER = '{% import "shared/macros.html" as m %}{{ m.pager(page, "procurement.proposal_management") }}'


@pytest.fixture
def shown():
    from app import app

    def show(total, address="/records", chosen=None):
        with app.test_request_context(address, headers={"Cookie": f"rows-={chosen}"} if chosen else None):
            page = listing.page_of(list(range(total)))
            return page, render_template_string(PAGER, page=page)
    return show


@pytest.mark.parametrize("total, rows, bar", [(0, 0, None), (1, 1, None), (25, 25, None), (26, 25, "Page 1 of 2"), (60, 25, "Page 1 of 3")])
def test_25_a_page_and_no_bar_for_one_page(shown, total, rows, bar):
    page, html = shown(total)
    assert len(page.items) == rows
    assert (bar in html) if bar else ("pager" not in html)


def test_the_bar_keeps_the_search_and_the_sort(shown):
    page, html = shown(60, "/records?q=chair&sort=oldest&page=2")
    assert page.items == list(range(25, 50))
    links = re.findall(r'href="([^"]+)"', html)
    assert len(links) == 2 and all("q=chair" in link and "sort=oldest" in link for link in links)


@pytest.mark.parametrize("asked, number", [("0", 1), ("-3", 1), ("abc", 1), ("99", 3), ("9" * 30, 3)])
def test_a_page_that_is_not_there(shown, asked, number):
    page, _ = shown(60, f"/records?page={asked}")
    assert page.page == number and page.items


def test_an_old_address_cannot_ask_for_more_rows(shown):
    assert len(shown(60, "/records?per_page=100")[0].items) == 25


@pytest.mark.parametrize("total, chosen, rows, bar", [
    (60, 10, 10, "Page 1 of 6"), (60, 50, 50, "Page 1 of 2"), (60, 100, 60, None), (60, 7, 25, "Page 1 of 3"), (60, "x", 25, "Page 1 of 3")])
def test_the_rows_the_user_chose(shown, total, chosen, rows, bar):
    page, html = shown(total, chosen=chosen)
    assert len(page.items) == rows
    assert re.findall(r'<option value="(\d+)"', html) == ["10", "25", "50", "100"]
    assert (bar in html) if bar else ("Page 1" not in html)  # all of them at once: the choices stay, to go back


@pytest.mark.parametrize("total", [11, 25])
def test_no_choices_up_to_25_records(shown, total):
    page, html = shown(total, "/records?page=2", chosen=10)
    assert len(page.items) == total and "pager" not in html


def test_no_list_has_a_page_size_of_its_own():
    for folder in ("users", "services"):
        for path in (ROOT / folder).rglob("*.py"):
            if path.name != "listing.py":
                assert not re.search(r"\.paginate\(|per_page|PER_PAGE", path.read_text(encoding="utf-8")), path
