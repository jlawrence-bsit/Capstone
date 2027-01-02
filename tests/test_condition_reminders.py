"""The notification of the equipment that needs attention (services/lab_custodian/condition_reminders.py): at every sign-in until the conditions and
statuses are updated. Run against the configured database inside transactions that are rolled back: nothing is kept."""
from types import SimpleNamespace

import pytest

from clients import app  # noqa: F401 - fixture
from database.models import ItAsset, Notification, utcnow
from services.lab_custodian import condition_reminders as rules
from services.lab_custodian import laboratories as labs
from services.shared import notification_popups, notification_urgency, page_cache
from test_equipment_transfers import USER, _asset, _lab, world  # noqa: F401 - fixture


@pytest.fixture
def custodian(world, monkeypatch):  # noqa: F811
    from database.models import User
    from services.lab_custodian import serviceable_life_reminders
    people = serviceable_life_reminders.custodian_ids()
    if not people:
        pytest.skip("no approved Laboratory Custodian")
    user = world.session.get(User, people[0])
    monkeypatch.setattr(serviceable_life_reminders, "custodian_ids", lambda: people[:1])
    Notification.query.filter_by(recipient_user_id=user.id).delete()
    ItAsset.query.update({"condition": "GC"})
    for station in labs.LabStation.query:
        station.details = labs.without_status(station.details)
    world.session.flush()
    return user


def _mine(user):
    return Notification.query.filter_by(recipient_user_id=user.id, event_trigger=rules.TRIGGER).order_by(Notification.notification_id).all()


def test_what_needs_attention_and_what_it_says(world, custodian):  # noqa: F811
    lab, (one, two, three) = _lab(world, "ZZ Lab 1", 3)
    printer = _asset(world, "ZZ-PRN", "PRINTER (EPSON)", location="Registrar")
    assert rules.entries() == []
    labs.apply_statuses(one.station, {"mouse": "Missing", "ups": "Not Applicable"}, USER)
    labs.apply_statuses(two.station, {"monitor": "For Repair"}, USER)
    printer.condition = "For Condemn"
    world.session.flush()
    page_cache.forget()  # as on the next page
    found = rules.entries()
    assert [(entry.asset, entry.lab, entry.issues) for entry in found] == [(one, lab, [("Mouse", "Missing")]), (two, lab, [("Monitor", "For Repair")]), (printer, None, [])]
    assert rules.counts(found) == [("Unserviceable", 1), ("PCs with missing components", 1), ("PCs with defective components", 1)]
    title, message = rules.text(found)
    assert title == "Equipment requiring attention: 3 items"
    assert message == ("3 equipment items require attention: 1 unserviceable, 1 PC with missing components, 1 PC with defective components. "
                       "Assessment is required. This reminder remains until the condition and status are updated.")
    assert rules.popup(found)["rows"] == [["Items affected", "3"], ["Unserviceable", "1"], ["Missing parts", "1 PC"], ["Defective parts", "1 PC"]]
    three.condition = "For Repair"
    world.session.flush()
    page_cache.forget()
    assert dict(rules.counts(rules.entries()))["For repair"] == 1


def test_it_pops_up_at_every_sign_in_until_all_is_updated(world, custodian):  # noqa: F811
    sign_in = lambda: rules.check_at_sign_in(custodian)
    shown = lambda: [item for item in notification_popups._follow_ups(Notification.query.filter_by(recipient_user_id=custodian.id, is_deleted=False))]
    _, (pc,) = _lab(world, "ZZ Lab 1", 1)
    sign_in()
    assert _mine(custodian) == []
    labs.apply_statuses(pc.station, {"mouse": "Missing"}, USER)
    rules.refresh(custodian)  # right after saving: nothing pops up yet
    assert _mine(custodian) == []
    sign_in()
    (item,) = _mine(custodian)
    world.session.flush()
    item.is_read, item.read_at = True, utcnow()
    sign_in()
    assert _mine(custodian) == [item] == shown()  # read, and shown again
    state = notification_urgency.status(item)
    assert state["action"] == "open" and state["urgency"]["label"] == "Needs attention"
    labs.apply_statuses(pc.station, {"keyboard": "Not Working"}, USER, issues={"keyboard": "Keys stuck"})
    rules.refresh(custodian)
    assert "1 PC with defective components" in item.message

    item.is_deleted, item.deleted_at = True, utcnow()  # deleted before it was resolved: a new one at the next sign-in
    sign_in()
    old, new = _mine(custodian)
    assert old is item and notification_urgency.status(old)["action"] == "gone" and shown() == [new]

    labs.apply_statuses(pc.station, {"keyboard": "Working", "mouse": "Working"}, USER)
    rules.refresh(custodian)
    assert shown() == [] and notification_urgency.status(new)["action"] == "resolved"
    pc.condition = "For Repair"  # later: one of its own, and the one before stays completed
    world.session.flush()
    sign_in()
    assert len(_mine(custodian)) == 3 and len(shown()) == 1 and notification_urgency.status(new)["action"] == "resolved"


def test_only_a_laboratory_custodian_has_it(world, custodian):  # noqa: F811
    _asset(world, "ZZ-PRN", "PRINTER (EPSON)").condition = "For Repair"
    rules.check_at_sign_in(SimpleNamespace(id=custodian.id, position="Procurement Officer"))
    assert _mine(custodian) == []
