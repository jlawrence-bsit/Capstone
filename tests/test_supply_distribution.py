"""Supply Distribution: usage per person, the suggested quantities, and the stock of Common-Use Supplies
(services/property_manager/supply_distribution.py). Whatever is saved is undone at the end of each test."""
from decimal import Decimal as D

import pytest

from services.property_manager import supply_distribution as rules

PEN = ("Ballpen, black", "piece")


def given(term, people, quantity, served="EMPLOYEES", group="", left_over=0, lacking=0, item=PEN):
    """One row of history(). term: "2024 FIRST"."""
    year, semester = term.split()
    return (served, group, f"{year}-{int(year) + 1}", semester, people, *item, D(quantity), D(left_over), D(lacking))


STEADY = [given("2024 FIRST", 100, 200), given("2024 SECOND", 50, 100), given("2025 FIRST", 80, 160)]


def only(rows, **kw):
    (item,) = rules.usage(rows, **kw).values()
    return item


# ---- usage per person
def test_what_was_needed_counts_not_what_was_given():
    assert only([given("2025 FIRST", 10, 100, left_over=20)]).periods[0].rate == 8
    assert only([given("2025 FIRST", 10, 100, lacking=20)]).periods[0].rate == 12


def test_a_semester_is_one_period_and_a_group_served_twice_counts_once():
    rows = [given("2025 FIRST", 10, 20, group="Registrar"), given("2025 FIRST", 12, 28, group=" registrar"), given("2025 FIRST", 8, 32, group="Library")]
    (period,) = only(rows).periods
    assert (period.people, period.needed, period.rate) == (20, 80, 4)


def test_a_group_is_part_of_all():
    rows = [given("2025 FIRST", 100, 100), given("2025 FIRST", 8, 20, group="Registrar")]
    assert only(rows).periods[0].people == 100


def test_semesters_are_in_order_and_names_are_the_same_whatever_their_capitals():
    rows = [given("2025 FIRST", 1, 1), given("2024 SUMMER", 1, 1, item=("BALLPEN,  Black", "Piece")), given("2024 SECOND", 1, 1)]
    assert [(p.school_year, p.semester) for p in only(rows).periods] == [("2024-2025", "SECOND"), ("2024-2025", "SUMMER"), ("2025-2026", "FIRST")]


def test_employees_and_students_and_units_are_never_mixed():
    rows = [given("2025 FIRST", 10, 10), given("2025 FIRST", 10, 10, served="STUDENTS"), given("2025 FIRST", 10, 10, item=("Ballpen, black", "box"))]
    assert len(rules.usage(rows)) == 3


def test_newer_semesters_count_more():
    rows = [given("2024 FIRST", 10, 10), given("2024 SECOND", 10, 10), given("2025 FIRST", 10, 20)]
    assert round(only(rows).average, 4) == round((2 + D("0.7") + D("0.49")) / D("2.19"), 4)


@pytest.mark.parametrize("newest, trend", [(200, "steady"), (219, "steady"), (230, "up"), (170, "down")])
def test_the_trend(newest, trend):
    assert only([*STEADY, given("2025 SECOND", 100, newest)]).trend == trend
    assert only(STEADY[:2]).trend == ""


# ---- the plan
def advice(rows, group="", people=120, allowance=10, stock=None):
    return rules.plan("EMPLOYEES", group, people, allowance, rows, stock or {})


def test_the_suggested_quantity_and_what_to_request():
    stock = {("ballpen, black", "piece"): rules.Supply(*PEN, D("20.5"))}
    (a,) = advice(STEADY, stock=stock)
    assert (a.suggested, a.stock, a.request) == (264, D("20.5"), 244)  # 2 x 120 + 10%
    assert advice(STEADY)[0].request == 264 and advice(STEADY, allowance=0)[0].suggested == 240
    assert advice(STEADY, people=1, stock=stock)[0].request == 0


def test_nothing_is_suggested_without_enough_history():
    (a,) = advice(STEADY[:2])
    assert (a.suggested, a.request, a.basis) == (None, None, "Only 2 of 3 needed")


def test_a_group_uses_its_own_history_only_when_it_has_enough():
    own = [given(row[2][:4] + " " + row[3], 10, 50, group="Registrar") for row in STEADY]
    (a,) = advice([*STEADY, *own], "registrar", 10, 0)
    assert a.suggested == 50 and a.basis == "Last 3 of this group"
    (b,) = advice([*STEADY, own[0]], "Registrar", 10, 0)
    assert "all employees" in b.basis and b.suggested > 20
    assert advice(STEADY, "Library", 10, 0)[0].suggested == 20


# ---- the form
def values(**changes):
    return {**rules.blank(), "distributed_on": "2025-09-01", "people": "1,200",
            "items": [{"name": "Zz pen", "unit": "piece", "quantity": "30", "left_over": "", "lacking": ""}], **changes}


def item(**changes):
    return {"items": [{**values()["items"][0], **changes}]}


def test_a_right_form_has_no_problems():
    columns, items, problems = rules.check(values())
    assert not problems and columns["people"] == 1200 and (items[0].name, items[0].quantity) == ("Zz pen", 30)


@pytest.mark.parametrize("wrong", [
    {"distributed_on": "2999-01-01"}, {"distributed_on": ""}, {"school_year": "2025-2027"}, {"semester": "THIRD"}, {"served": "x"},
    {"people": "0"}, {"people": "1.5"}, {"items": [{}]}, item(name=""), item(unit=""), item(quantity="0"), item(quantity="1.234"),
    item(quantity="NaN"), item(quantity="-1"), item(left_over="31"), item(left_over="1", lacking="1"),
    {"items": values()["items"] * 2}])
def test_a_wrong_form_is_refused(wrong):
    assert len(rules.check(values(**wrong))[2]) == 1


@pytest.mark.parametrize("day, term", [("2026-12-29", ("2026-2027", "FIRST")), ("2026-02-01", ("2025-2026", "SECOND")), ("2026-07-01", ("2025-2026", "SUMMER"))])
def test_the_semester_of_a_day(day, term):
    from datetime import date
    assert rules.term_of(date.fromisoformat(day)) == term


# ---- the stock and the Archive
@pytest.fixture
def user():
    from app import app
    from database.connection import db
    from database.models import PropertyRecord, User
    with app.test_request_context("/"):
        found = User.query.filter_by(position="Supply and Property Officer").first()
        if found is None or not rules.ready():
            pytest.skip("needs a Supply and Property Officer and migration 38")
        column = next((h for k, h in rules.property_records.load(rules.SUPPLIES).headers.items() if k == rules._stock_column(rules.property_records.load(rules.SUPPLIES))), None)
        names = rules.property_records.load(rules.SUPPLIES)
        if names.records and not (column and names.description and names.unit):
            pytest.skip("Common-Use Supplies has no stock column")
        heads = (names.headers[names.description], names.headers[names.unit], column) if names.records else ("Item", "Unit", "Balance")
        for amount in ("1,020", "10"):
            db.session.add(PropertyRecord(section="COMMON_USE", cells=[[heads[0], "Zz pen"], [heads[1], "piece"], [heads[2], amount]]))
        db.session.flush()
        yield found
        db.session.rollback()


def stock():
    return rules.supplies()[("zz pen", "piece")].stock


def test_the_stock_is_taken_and_given_back(user):
    record, problems = rules.save(None, values(from_stock=True, **item(quantity="1025")), user)
    assert not problems and stock() == 5 and len(record.items[0].stock_taken) == 2
    record, problems = rules.save(record, values(from_stock=True, **item(quantity="1030")), user)  # its own is given back first
    assert not problems and stock() == 0
    rules.delete(record, user)
    assert stock() == 1030 and record.is_deleted
    rules.restore(record, user)
    assert stock() == 0 and not record.is_deleted
    rules.save(record, values(), user)
    assert stock() == 1030 and not record.items[0].stock_taken


def test_more_than_the_stock_is_refused_and_past_ones_leave_it(user):
    assert "only 1,030 piece in stock" in rules.save(None, values(from_stock=True, **item(quantity="1031")), user)[1][0]
    assert stock() == 1030
    record, problems = rules.save(None, values(**item(quantity="5000")), user)
    assert not problems and stock() == 1030
    assert not rules.save(None, values(from_stock=True, **item(name="Zz not listed")), user)[1]


def test_a_restore_without_enough_stock_is_refused(user):
    from services.shared.archive import ArchiveError
    record, _ = rules.save(None, values(from_stock=True, **item(quantity="1000")), user)
    rules.delete(record, user)
    rules.save(None, values(from_stock=True, **item(quantity="500")), user)
    with pytest.raises(ArchiveError):
        rules.restore(record, user)


def test_a_deleted_one_is_not_counted(user):
    record, _ = rules.save(None, values(**item(name="Zz only here")), user)
    key = ("EMPLOYEES", "zz only here", "piece")
    assert key in rules.usage(rules.history())
    rules.delete(record, user)
    assert key not in rules.usage(rules.history())
