"""The status of an event on the Event Schedule. No database is used."""
from datetime import date
from types import SimpleNamespace

import pytest

from users.procurement_officer import event_schedule as schedule


@pytest.mark.parametrize("today, submission, status, label", [
    (date(2026, 12, 21), "PENDING", "due", "Due"),  # the day of the deadline only
    (date(2026, 12, 22), "PENDING", "overdue", "Overdue"),
    (date(2026, 12, 29), "PENDING", "overdue", "Overdue"),
    (date(2026, 12, 29), "SUBMITTED", "submitted", "Submitted")])
def test_due_is_the_day_of_the_deadline_and_overdue_the_days_after(monkeypatch, today, submission, status, label):
    monkeypatch.setattr(schedule, "_today", lambda: today)
    event = SimpleNamespace(start_date=date(2027, 1, 4), end_date=date(2027, 1, 6), proposal_lead_days=14, submission_status=submission)
    row = schedule._row(event)
    assert (row["status"], row["status_label"]) == (status, label)
    assert row["due_today"] is (status == "due") and row["overdue"] is (status == "overdue")
