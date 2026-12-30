"""The dates and words of asset maintenance (services/lab_custodian/asset_maintenance.py). No database is used."""
from datetime import date, timedelta

import pytest

from services.lab_custodian import asset_maintenance as maintenance

TODAY = date(2026, 12, 28)


@pytest.mark.parametrize("day, months, expected", [
    (date(2026, 1, 31), 1, date(2026, 2, 28)),
    (date(2027, 11, 30), 3, date(2028, 2, 29)),
    (date(2026, 12, 28), 1, date(2027, 1, 28)),
    (date(2026, 6, 15), 6, date(2026, 12, 15)),
    (date(2026, 6, 15), 60, date(2031, 6, 15)),
])
def test_the_next_date_is_the_same_day_some_months_later(day, months, expected):
    assert maintenance.add_months(day, months) == expected


@pytest.mark.parametrize("interval, expected", [
    (-1, date(2027, 1, 4)), (-2, date(2027, 1, 11)), (-10, date(2027, 3, 8)), (1, date(2027, 1, 28))])
def test_the_next_date_of_weeks_and_of_months(interval, expected):
    assert maintenance.next_date(TODAY, interval) == expected


def test_a_short_interval_is_due_soon_later():
    assert [maintenance.soon_days(n) for n in (None, 1, 6, -1, -2, -4, -20)] == [30, 30, 30, 2, 4, 9, 30]
    due = TODAY + timedelta(days=7)
    assert (maintenance.status_of(due, TODAY, -1), maintenance.status_of(due, TODAY, 1)) == ("ok", "soon")


@pytest.mark.parametrize("months, expected", [
    (-1, "Every week"), (-2, "Every 2 weeks"), (1, "Every month"), (3, "Every 3 months"), (12, "Every year"), (18, "Every 18 months"), (24, "Every 2 years"),
])
def test_an_interval_reads_naturally(months, expected):
    assert maintenance.every(months) == expected


@pytest.mark.parametrize("days, status, text", [
    (-5, "overdue", "5 days overdue"), (-1, "overdue", "1 day overdue"), (0, "soon", "Due today"),
    (1, "soon", "In 1 day"), (30, "soon", "In 30 days"), (31, "ok", ""),
])
def test_the_status_follows_the_due_date(days, status, text):
    due = TODAY + timedelta(days=days)
    assert maintenance.status_of(due, TODAY) == status
    assert maintenance.due_text(due, TODAY) == text


@pytest.mark.parametrize("days, mark", [(-5, "is-due-today"), (0, "is-due-today"), (1, "is-due-soon"), (30, "is-due-soon"), (31, "")])
def test_the_mark_stays_from_due_soon_until_the_date_moves(days, mark):
    assert maintenance.mark_class(TODAY + timedelta(days=days), TODAY) == mark
    assert maintenance.mark_class(None, TODAY) == ""


def test_an_item_without_a_schedule_is_not_due():
    assert maintenance.status_of(None, TODAY) == "none" and maintenance.due_text(None, TODAY) == ""


def test_title_says_when_it_is_due():
    from services.lab_custodian import maintenance_reminders as reminders

    def title(days):
        due = TODAY + timedelta(days=days)
        return reminders.text(reminders.trigger_of(due, TODAY), "Aircon", 6, due, 2, TODAY)[0]
    assert [title(d) for d in (-3, 0, 5)] == [
        "Maintenance overdue: Aircon (2 items)", "Maintenance due today: Aircon (2 items)", "Maintenance due soon: Aircon (2 items)"]


def test_the_reminder_has_the_number_of_items_and_the_days_on_their_own_row():
    from services.lab_custodian.maintenance_reminders import popup_of
    rows = lambda due: popup_of("PC Cleaning", -1, 97, due, date(2026, 12, 30))["rows"]
    assert rows(date(2026, 12, 31)) == [["Schedule", "PC Cleaning"], ["Interval", "Every week"], ["Items", "97"],
                                        ["Due", "Thursday, December 31, 2026"], ["Days Remaining", "1 day"]]
    assert rows(date(2026, 12, 30))[-1] == ["Days Remaining", "Due today"]
    assert rows(date(2026, 12, 28))[-2:] == [["Was due", "Monday, December 28, 2026"], ["Days Remaining", "2 days overdue"]]
