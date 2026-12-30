"""Delivery and Acquisition belongs to the Supply and Property Officer: the Procurement Officer has no delivery pages
any more, deleted delivery records are in the Supply and Property Officer's Archive, and only they get the delivery
reminders. Only pages are read here: nothing is written to the database."""

import re

import pytest

from clients import client_for, no_access_denied_rows  # noqa: F401 - fixture

BASE = "/property-officer/delivery-acquisition"


@pytest.fixture(scope="module")
def app():
    import app as application
    return application.app


def test_the_property_officer_has_the_full_panel(app):
    html = client_for(app, "Supply and Property Officer").get(BASE).get_data(as_text=True)
    assert ">Delivery and Acquisition</span>" in html  # the sidebar
    assert f'href="{BASE}/new"' in html  # New Delivery
    assert client_for(app, "Supply and Property Officer").get(f"{BASE}/new").status_code == 200


def test_the_procurement_officer_has_no_delivery_pages(app):
    client = client_for(app, "Procurement Officer")
    assert client.get("/procurement-officer/delivery-monitoring").status_code == 404
    assert client.get(BASE).status_code == 403
    assert client.get(f"{BASE}/new").status_code == 403
    html = client.get("/procurement-officer/proposals").get_data(as_text=True)
    sidebar = "".join(re.findall(r'class="sidebar-link[^"]*"[^>]*>.*?</a>', html, re.S))
    assert "Delivery" not in sidebar


def test_the_procurement_archive_has_no_deliveries(app):
    html = client_for(app, "Procurement Officer").get("/procurement-officer/archive").get_data(as_text=True)
    assert 'value="deliveries"' not in html
    assert client_for(app, "Procurement Officer").get("/procurement-officer/archive/deliveries/1").status_code == 404


def test_the_property_archive_filters_deliveries_and_notifications(app):
    html = client_for(app, "Supply and Property Officer").get("/my/archive?q=a").get_data(as_text=True)  # an empty Archive shows its filters only when searched
    assert 'value="deliveries"' in html and 'value="notifications"' in html


def test_the_laboratory_custodian_archive_stays_notifications_only(app):
    client = client_for(app, "Laboratory Custodian")
    assert 'value="deliveries"' not in client.get("/my/archive").get_data(as_text=True)
    assert client.get("/my/archive/deliveries/1").status_code == 404


def test_only_property_officers_get_the_delivery_reminders(monkeypatch):
    from services.property_manager import delivery_reminders
    from services.shared import notification_service
    asked = []
    monkeypatch.setattr(notification_service, "procurement_officer_ids", lambda: asked.append("procurement") or [1])
    monkeypatch.setattr(notification_service, "property_officer_ids", lambda: asked.append("property") or [])
    monkeypatch.setattr(delivery_reminders, "records_due", lambda on: [])
    delivery_reminders.create_notifications()
    assert "procurement" not in asked
    assert delivery_reminders.FOLLOW_UP == "Follow-up with the supplier is required."
