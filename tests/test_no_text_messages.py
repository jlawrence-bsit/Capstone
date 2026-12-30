"""Mobile numbers and text messages were removed; reminders in the system stay. No database is changed."""
from datetime import date
from pathlib import Path

import pytest

from clients import app, client_for  # noqa: F401
from services.procurement_officer import event_reminders
from services.super_admin import backup_service

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("address", ["/verify-mobile", "/registration/change-mobile", "/dev/sms-outbox"])
def test_the_pages_for_mobile_numbers_are_gone(app, address):  # noqa: F811
    assert client_for(app).get(address).status_code == 404


def test_registration_asks_for_no_mobile_number(app):  # noqa: F811
    page = client_for(app).get("/register")
    assert page.status_code == 200
    assert 'name="email"' in page.text and 'name="phone"' not in page.text and "Mobile" not in page.text


def test_no_page_or_script_of_the_system_mentions_text_messages():
    files = [f for folder in ("templates", "static") for f in (ROOT / folder).rglob("*") if f.suffix in (".html", ".js")]
    words = ("SMS", "phone_number", "text message")
    assert [f.name for f in files if any(word in f.read_text(encoding="utf-8") for word in words)] == []


def test_reminders_keep_the_key_of_those_already_saved():
    """Another key would show every reminder of the past again."""
    assert event_reminders.in_app_dedup_key(7, -3, date(2026, 12, 21), 5) == "EVENTSMS:7:-3:2026-12-21:5:INAPP"


def test_every_reminder_is_still_created_and_one_that_fails_stops_no_other(app, monkeypatch):  # noqa: F811
    from services.lab_custodian import maintenance_reminders, serviceable_life_reminders
    from services.property_manager import delivery_reminders
    done = []

    def fail(now):
        raise RuntimeError("test")

    monkeypatch.setattr(event_reminders, "create_in_app_reminders", lambda now: done.append("events") or 4)
    monkeypatch.setattr(event_reminders.proposal_reminders, "create_stalled_notifications", fail)
    monkeypatch.setattr(serviceable_life_reminders, "create_notifications", lambda: done.append("serviceable life"))
    monkeypatch.setattr(maintenance_reminders, "create_notifications", lambda today: done.append("maintenance"))
    monkeypatch.setattr(delivery_reminders, "create_notifications", lambda now: done.append("deliveries"))
    with app.app_context():
        assert event_reminders.process_reminders() == 4
    assert done == ["events", "serviceable life", "maintenance", "deliveries"]


@pytest.mark.parametrize("table, row, left_out", [
    ("notifications", {"channel": "SMS"}, True),
    ("notifications", {"channel": "IN_SYSTEM", "event_trigger": "EVENT_REMINDER_FAILED"}, True),
    ("notifications", {"channel": "IN_SYSTEM", "event_trigger": "EVENT_REMINDER"}, False),
    ("notifications", {"channel": "EMAIL", "event_trigger": "PROPOSAL_REMINDER"}, False),
    ("user_otp_records", {"otp_purpose": "registration_sms"}, True),
    ("user_otp_records", {"otp_purpose": "phone_change"}, True),
    ("user_otp_records", {"otp_purpose": "email_change"}, False),
])
def test_an_older_backup_restores_all_but_the_text_messages(table, row, left_out):
    assert backup_service._is_text_message(table, row) is left_out
    assert "phone_number" in backup_service.REMOVED_COLUMNS["users"]
