"""The Serviceable Life page (Laboratory Management > Serviceable Life, services/lab_custodian/serviceable_life_settings.py and serviceable_life_items.py): the PCs
always have a serviceable life, and the Laboratory Custodian adds other items with years of their own. Run against the configured
database inside a transaction that is rolled back: nothing is kept."""

import re
from datetime import date

import pytest
from werkzeug.datastructures import MultiDict

from clients import app, no_access_denied_rows  # noqa: F401 - fixtures
from services.lab_custodian import it_assets
from services.lab_custodian import serviceable_life_items as items
from services.lab_custodian import serviceable_life_reminders as serviceable
from services.lab_custodian import serviceable_life_settings as settings


@pytest.fixture
def world(app, monkeypatch):
    """The database, with nothing kept."""
    from database.connection import db
    with app.app_context(), app.test_request_context():
        if not items.ready():
            pytest.skip("migrations/manual/43_serviceable_life_items.sql was not run")
        monkeypatch.setattr(db.session, "commit", db.session.flush)
        try:
            yield db
        finally:
            db.session.rollback()


def _asset(db, number, description, year=2020, **more):
    from database.models import ItAsset
    asset = ItAsset(property_number=number, description=description, acquisition_year=year, **more)
    db.session.add(asset)
    db.session.flush()
    items.forget()
    return asset


def _send(**fields):
    return settings.read_form(MultiDict({key: str(value) for key, value in fields.items()}))


def _add(name, life, remind):
    rows, new, errors = _send(new_item=name, life_new=life, remind_new=remind)
    assert not errors, errors
    assert settings.save(rows, new, None)
    return next(rule for rule in items.added() if rule.name == new[0])


def test_the_form_takes_whole_years_with_the_reminder_before_the_end(world):
    assert _send(life_0=6, remind_0=3) == ({0: (6, 3)}, None, {})
    assert _send(life_0=1, remind_0=0) == ({0: (1, 0)}, None, {})
    for life, remind, wrong in ((0, 0, "life_0"), (31, 2, "life_0"), ("five", 2, "life_0"), (4, 4, "remind_0"), (4, -1, "remind_0")):
        assert wrong in _send(life_0=life, remind_0=remind)[2]


def test_a_typed_name_becomes_the_kind_it_means():
    for typed, name in (("printers", "Printer"), ("aircon", "Air Conditioner"), ("air conditioner", "Air Conditioner"), ("UPS", "UPS"),
                        ("cpu", "PC"), ("laptop", "Laptop"), ("smart tv", "Smart tv"), ("chair", "Chair"), ("  office   table ", "Office table")):
        assert items.canonical(typed) == name


def test_an_item_can_be_added_only_once_and_with_a_name(world):
    assert "already in the list" in _send(new_item="Desktop", life_new=5, remind_new=2)[2]["new_item"]  # a PC
    _add("aircon", 10, 1)
    assert "already in the list" in _send(new_item="Air Conditioners", life_new=5, remind_new=2)[2]["new_item"]
    assert "new_item" in _send(add=1, new_item="", life_new=5, remind_new=2)[2]
    assert "new_item" in _send(new_item="<b>", life_new=5, remind_new=2)[2]
    assert _send(new_item="", life_new=5, remind_new=2) == ({}, None, {})  # Save Changes with nothing to add


def test_only_the_pcs_and_the_added_items_have_a_serviceable_life(world):
    printer = _asset(world, "ZZ-LIFE-1", "PRINTER (EPSON) MODEL L3210")
    chairs = _asset(world, "ZZ-LIFE-2", "MONOBLOC CHAIRS, WHITE")
    ink = _asset(world, "ZZ-LIFE-3", "Printer ink, black")
    pc = _asset(world, "ZZ-LIFE-4", "CPU (ACER)")
    on = date(2026, 6, 1)
    if not items.added():
        assert it_assets.serviceable_life(printer, on) is None and it_assets.serviceable_life(chairs, on) is None
    _add("Chair", 10, 1)
    _add("Printer", 6, 2)
    assert it_assets.serviceable_life(printer, on)["ends"] == 2026 and it_assets.serviceable_life(chairs, on)["ends"] == 2030
    assert it_assets.serviceable_life(ink, on) is None
    assert it_assets.serviceable_life(pc, on)["ends"] == 2020 + it_assets.serviceable_life_years()


def test_the_filter_and_the_page_follow_the_years_of_each_item(world):
    printer = _asset(world, "ZZ-LIFE-1", "PRINTER (EPSON) MODEL L3210")
    dateless = _asset(world, "ZZ-LIFE-5", "PRINTER (EPSON) MODEL L3210", None)
    rule = _add("Printer", 28, 2)
    on = date(2026, 6, 1)
    assert "28" in it_assets.serviceable_choices()

    def shown(choice):
        return {a.asset_id for a in it_assets.assets_query(it_assets.list_filters(MultiDict({"serviceable": choice, "q": "ZZ-LIFE-"})), on)}
    assert shown("22") == {printer.asset_id} and shown("unknown") == {dateless.asset_id}
    assert not shown("beyond") and not shown("0")
    assert not {printer.asset_id} & {a.asset_id for a in it_assets.assets_query(it_assets.list_filters(MultiDict({"serviceable": "21"})), on)}
    row = next(y for y in settings.inventory(on) if y["ref"] == items.ref_of(rule.item_id, 2020))
    assert (row["item"], row["ends"], row["left_text"], row["status"]) == ("Printer", 2048, "22 years left", "within")


def test_the_reminder_of_an_added_item(world):
    from database.models import Notification
    from services.shared import notification_popups, notification_urgency
    _asset(world, "ZZ-LIFE-6", "ZZWIDGET, BLUE", 2020)
    rule = _add("zzwidget", 6, 2)
    ref = items.ref_of(rule.item_id, 2020)
    assert ref not in serviceable.years_due(date(2023, 6, 1)) and serviceable.years_due(date(2024, 6, 1))[ref] == 1
    title, message = serviceable.text(ref, 1, date(2024, 6, 1))
    assert title == "Serviceable life ending in 2 years: 1 item (Zzwidget) acquired in 2020" and "6-year serviceable life in 2026" in message
    assert serviceable.popup(ref, 1, date(2024, 6, 1))["rows"][0] == ["Item", "Zzwidget"]
    people = serviceable.custodian_ids()
    if people:
        serviceable.create_notifications(date(2024, 6, 1))
        mine = Notification.query.filter_by(event_trigger=serviceable.TRIGGER, reference_id=ref, recipient_user_id=people[0]).one()
        assert notification_popups._serviceable_life(mine) is not None
        settings.remove(rule.item_id)
        assert notification_popups._serviceable_life(mine) is None  # its reminder ends with it
        from datetime import datetime, timezone
        assert notification_urgency.status(mine, datetime(2026, 6, 1, tzinfo=timezone.utc))["action"] == notification_urgency.RESOLVED


def test_the_changes_are_in_the_activity_logs(world):
    from database.models import AdminActivityLog
    from services.shared import activity_text

    def last():
        entry = AdminActivityLog.query.filter_by(action=settings.ACTION).order_by(AdminActivityLog.id.desc()).first()
        return activity_text.RENDERERS[settings.ACTION](entry.remarks, None)
    life, remind = it_assets.serviceable_life_years(), it_assets.reminder_years()
    assert settings.save({0: (life, remind)}, None, None) is False  # nothing changed
    assert settings.save({0: (life + 1, remind)}, None, None) is True
    assert it_assets.serviceable_life_years() == life + 1
    assert last() == f"The Windows PC serviceable life was changed from {life} years to {life + 1} years."
    rule = _add("Zzwidget", 5, 2)
    assert last() == "“Zzwidget” was added to Serviceable Life, with a serviceable life of 5 years and a reminder 2 years before the end."
    settings.save({rule.item_id: (7, 1)}, None, None)
    assert last() == ("The Zzwidget serviceable life was changed from 5 years to 7 years and the Zzwidget serviceable life reminder was changed "
                      "from 2 years to 1 year before the end.")
    assert settings.remove(rule.item_id) == "Zzwidget" and settings.remove(rule.item_id) is None
    assert last() == "“Zzwidget” was removed from Serviceable Life."


def test_the_mac_pcs_have_years_of_their_own(world):
    from database.models import Laboratory, LabStation, ServiceableLifeItem
    from services.admin import module_stats
    from services.lab_custodian import laboratories
    ServiceableLifeItem.query.filter_by(name="Mac PC").delete()
    before = module_stats.laboratory()["life"]
    lab = Laboratory(name="ZZ Life Lab")
    world.session.add(lab)
    stations = [LabStation(name=f"PC {n}", position=n) for n in (1, 2)]
    lab.stations.extend(stations)
    world.session.flush()
    windows = _asset(world, "ZZ-LIFE-7", "CPU (ACER)", station_id=stations[0].station_id)
    mac = _asset(world, "ZZ-LIFE-8", "iMac 24-inch", station_id=stations[1].station_id)
    laboratories.forget_records()
    on, life, remind = date(2026, 6, 1), it_assets.serviceable_life_years(), it_assets.reminder_years()
    refs = items.ref_of(items.WINDOWS_ID, 2020), items.ref_of(items.MAC_ID, 2020)
    assert refs[0] == 2020 and all(map(items.is_pcs, refs))
    assert [(r.name, r.life) for r in items.rules()[:2]] == [("Windows PC", life), ("Mac PC", life)]  # the same until it is saved
    assert it_assets.serviceable_life(mac, on)["ends"] == it_assets.serviceable_life(windows, on)["ends"] == 2020 + life

    rows, _, errors = _send(life_0=6, remind_0=2, life_90000=life, remind_90000=remind)
    assert not errors and settings.save(rows, None, None)  # only the Windows PCs change: the Mac PCs keep the years they had
    assert (items.pc_rule().life, items.mac_rule().life) == (6, life)
    assert settings.save({items.MAC_ID: (10, 3)}, None, None) and (items.pc_rule().life, items.mac_rule()[2:]) == (6, (10, 3))
    assert it_assets.serviceable_life(mac, on)["ends"] == 2030 and it_assets.serviceable_life(windows, on)["ends"] == 2026
    assert ServiceableLifeItem.query.filter_by(name="Mac PC").count() == 1 and "Mac PC" not in {r.name for r in items.added()}

    def shown(choice):
        return {a.asset_id for a in it_assets.assets_query(it_assets.list_filters(MultiDict({"serviceable": choice, "q": "ZZ-LIFE-"})), on)}
    assert shown("0") == {windows.asset_id} and shown("4") == {mac.asset_id}
    listed = {y["ref"]: (y["item"], y["ends"]) for y in settings.inventory(on)}
    assert listed[refs[0]] == ("Windows PC", 2026) and listed[refs[1]] == ("Mac PC", 2030)
    due = serviceable.years_due(on)
    assert refs[0] in due and refs[1] not in due and serviceable.years_due(date(2027, 6, 1))[refs[1]] == 1
    assert serviceable.text(refs[1], 1, date(2027, 6, 1))[0] == "Serviceable life ending in 3 years: 1 laboratory Mac PC acquired in 2020"
    assert serviceable.popup(refs[1], 2, date(2027, 6, 1))["rows"][0] == ["Mac PCs affected", "2"]
    stats = module_stats.laboratory()
    assert stats["life_years"] == "Windows PC 6 years, Mac PC 10 years" and sum(stats["life"].values()) == sum(before.values()) + 2

    saved = ServiceableLifeItem.query.filter_by(name="Mac PC").one()
    assert settings.remove(saved.item_id) is None and settings.remove(items.MAC_ID) is None  # always included
    for typed in ("Mac", "iMac", "Windows PC", "computers"):
        assert "already in the list" in _send(new_item=typed, life_new=5, remind_new=2)[2]["new_item"]
    from database.models import AdminActivityLog
    from services.shared import activity_text
    entry = AdminActivityLog.query.filter_by(action=settings.ACTION).order_by(AdminActivityLog.id.desc()).first()
    assert activity_text.RENDERERS[settings.ACTION](entry.remarks, None).startswith("The Mac PC serviceable life was changed from")


def test_without_the_table_the_pcs_go_on(world, monkeypatch):
    monkeypatch.setattr(items, "ready", lambda: False)
    items.forget()
    assert [rule.name for rule in items.rules()] == ["PC"] and items.members() == {}
    assert _send(new_item="Printer", life_new=5, remind_new=2) == ({}, None, {})
    assert settings.page_context()["can_add"] is False


def test_the_page_opens_from_a_button_in_laboratory_management(app):
    from clients import client_for
    custodian = client_for(app, "Laboratory Custodian")
    listed = custodian.get("/my/laboratories").get_data(as_text=True)
    assert 'href="/my/laboratories/serviceable-life"' in listed
    page = custodian.get("/my/laboratories/serviceable-life")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "<strong>Windows PC</strong>" in html and "<strong>Mac PC</strong>" in html
    token = re.search(r'name="csrf_token" value="([^"]+)"', html)[1]
    refused = custodian.post("/my/laboratories/serviceable-life", data={"csrf_token": token, "life_0": "0", "remind_0": "0"})
    assert refused.status_code == 400 and "Enter 1 to 30 years." in refused.get_data(as_text=True)


def test_the_years_left_stand_out_beside_the_year_it_ends(app):
    from clients import client_for
    with app.app_context():
        on, life = it_assets.today().year, it_assets.serviceable_life_years()
    page = client_for(app, "Laboratory Custodian").get(f"/my/laboratories/serviceable-life/{on - life + 1}").get_data(as_text=True)
    assert re.search(rf'<dt>Ends</dt><dd>{on + 1}<span class="serviceable-status is-(reminded|within)">1 year left</span></dd>', page)


def test_the_page_is_for_the_laboratory_custodian_only(app):
    from clients import client_for
    assert client_for(app, "Supply and Property Officer").get("/my/laboratories/serviceable-life").status_code in (302, 403)
    rules = {rule.rule for rule in app.url_map.iter_rules()}
    assert not {"/admin/settings/serviceable-life", "/super-admin/settings/serviceable-life"} & rules
