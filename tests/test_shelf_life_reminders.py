"""Shelf life reminders of the IT assets (services/lab_custodian/shelf_life_reminders.py): one notification per acquisition year
for every Laboratory Custodian once that year's assets have 2 years of shelf life left or less, its urgency and its
pop-up. Run against the configured database inside a transaction that is rolled back: nothing is kept."""

from datetime import date, datetime, timezone

import pytest

from clients import app  # noqa: F401 - fixture
from services.lab_custodian import shelf_life_reminders as shelf


@pytest.fixture(autouse=True)
def usual_settings(monkeypatch):
    """The default shelf life settings (5 years, reminded 2 years before), whatever the Administrator saved."""
    from services.lab_custodian import it_assets
    monkeypatch.setattr(it_assets, "shelf_life_years", lambda: 5)
    monkeypatch.setattr(it_assets, "reminder_years", lambda: 2)


def test_the_years_left_read_as_the_reminder_says_them():
    on = date(2028, 6, 1)
    assert [shelf.left_text(shelf.years_left(year, on)) for year in (2025, 2026, 2023, 2021, 2022)] == \
        ["2 years left", "3 years left", "Ends this year", "Ended 2 years ago", "Ended 1 year ago"]
    title, message = shelf.text(2025, 38, on)
    assert title == "Shelf life ending in 2 years: 38 laboratory PCs acquired in 2025"
    assert message.startswith("38 laboratory PCs acquired in 2025 will reach the end of their 5-year shelf life "
                              "in 2030")
    # Past its shelf life: beyond its shelf life.
    title, message = shelf.text(2022, 5, on)
    assert title == "Beyond shelf life: 5 laboratory PCs acquired in 2022"
    assert "are beyond their shelf life" in message


def test_the_pop_up_says_what_the_assets_are_and_what_to_do(monkeypatch):
    on = date(2028, 6, 1)
    said = lambda year, count: (shelf.popup(year, count, on)["heading"], shelf.popup(year, count, on)["body"])
    assert said(2025, 38) == ("Shelf life ending in 2 years", "These laboratory PCs are nearing the end of their "
                              "shelf life. Assessment of their condition is required for replacement or disposal.")
    assert said(2023, 1) == ("Shelf life ends this year", "This laboratory PC reaches the end of its shelf life "
                             "this year. Assessment of its condition is required for replacement or disposal.")
    assert said(2021, 2)[0] == "Beyond shelf life" and "are beyond their shelf life" in said(2021, 2)[1]
    # The details follow, as in the other pop-ups, with the status beside the last one.
    assert shelf.popup(2025, 38, on)["rows"] == [["PCs affected", "38"], ["Acquired in", "2025"], ["Shelf life", "5 years"],
                                                 ["Ends in", "2030", "2 years remaining"]]
    assert shelf.popup(2021, 2, on)["rows"][-1] == ["Ended in", "2026", "Ended 2 years ago"]


def test_the_sidebar_counts_the_equipment_the_reminders_are_about(monkeypatch):
    due = {2021: 3, 2022: 1, 2023: 4, 2025: 1200}
    monkeypatch.setattr("services.lab_custodian.it_assets.today", lambda: date(2028, 6, 1))
    monkeypatch.setattr(shelf, "years_due", lambda on: due)
    monkeypatch.setattr(shelf, "_attention", {"count": None, "text": ""})
    # Ending in 2 years (2025) and this year (2023) are near the end; 2021 and 2022 are past it.
    assert shelf.attention() == {"count": 1208, "text": "PCs: 1,204 near the end of their shelf life, "
                                                        "4 beyond shelf life"}
    # A page shows the last count; the check for new notifications counts again.
    due = {2023: 1}
    assert shelf.attention()["count"] == 1208
    assert shelf.attention(fresh=True) == {"count": 1, "text": "PCs: 1 near the end of its shelf life"}
    due = {}
    assert shelf.attention(fresh=True) == shelf.attention() == {"count": 0, "text": ""}


def test_a_reminder_is_raised_once_per_year_with_2_years_left(app, monkeypatch):
    from database.connection import db
    from database.models import ItAsset, Notification
    from services.lab_custodian import laboratories
    from services.shared import notification_popups, notification_urgency
    with app.app_context():
        year = db.session.query(ItAsset.acquisition_year).filter(ItAsset.acquisition_year.isnot(None),
                                                                 laboratories.pcs_in_labs()) \
            .order_by(ItAsset.acquisition_year.desc()).limit(1).scalar()
        people = shelf.custodian_ids()
        if year is None or not people:
            pytest.skip("no IT asset in a laboratory with an acquisition year, or no approved Laboratory Custodian")
        monkeypatch.setattr(db.session, "commit", db.session.flush)  # rolled back below
        try:
            too_early = date(year + 2, 6, 1)  # 3 years left: nothing yet
            assert year not in shelf.years_due(too_early)
            on = date(year + 3, 6, 1)  # 2 years left
            assert shelf.create_notifications(on) >= len(people)
            assert shelf.create_notifications(on) == 0  # safe to run again: no second one
            mine = Notification.query.filter_by(event_trigger=shelf.TRIGGER, reference_id=year,
                                                recipient_user_id=people[0]).all()
            assert len(mine) == 1 and mine[0].title.startswith("Shelf life ending in 2 years")
            # Its urgency follows the years left: amber with 2, orange with 1, red once it ends.
            for when, level in ((on, "upcoming"), (date(year + 4, 6, 1), "soon"), (date(year + 5, 6, 1), "urgent")):
                moment = datetime(when.year, when.month, when.day, 4, tzinfo=timezone.utc)
                state = notification_urgency.status(mine[0], moment)
                assert state["action"] == notification_urgency.OPEN and state["urgency"]["level"] == level
            # A year later it is reworded, not raised again.
            assert shelf.create_notifications(date(year + 4, 6, 1)) == 0
            db.session.refresh(mine[0])
            assert mine[0].title.startswith("Shelf life ending in 1 year:")
            # It is one of the reminders that pop up at sign-in, with the items to open.
            assert shelf.TRIGGER in notification_popups.STANDING
            monkeypatch.setattr("services.lab_custodian.it_assets.today", lambda: on)
            content = notification_popups._shelf_life(mine[0])
            assert content["heading"] == "Shelf life ending in 2 years"
            assert ["Acquired in", str(year)] in content["rows"]
            assert content["rows"][-1] == ["Ends in", str(year + 5), "2 years remaining"]
        finally:
            db.session.rollback()


def test_only_the_pcs_in_a_laboratory_are_counted(app):
    from database.models import ItAsset
    from services.lab_custodian import laboratories
    with app.app_context():
        numbers = laboratories.asset_numbers_in_labs()
        due = shelf.years_due(date(2100, 1, 1))  # every year is due by then
        found = ItAsset.query.filter(ItAsset.acquisition_year.isnot(None), ItAsset.property_number.in_(numbers or [""])).all()
        assert sum(due.values()) == sum(laboratories.is_pc(asset) for asset in found)


def test_only_a_pc_has_a_shelf_life(app):
    """The rule in Python and the one in the queries agree."""
    from database.connection import db
    from database.models import ItAsset
    from services.lab_custodian import it_assets, laboratories
    kinds = {"CPU (ACER) SERIAL NO. X": True, "Desktop Computer Processor: Intel i7": True, "SYSTEM UNIT, HP": True, "PC": True,
             "MONITOR (ACER) for CPU": False, "FLOOR MOUNTED (4.0HP)": False, "Laptop (ASUS) desktop replacement": False, "Printer model PC-90": False,
             "Upcycled chair": False, "KEYBOARD, PC": False, None: False}
    with app.app_context():
        try:
            assets = [ItAsset(property_number=f"ZZ-KIND-{n}", description=text, acquisition_year=2024) for n, text in enumerate(kinds)]
            assets.append(ItAsset(property_number="ZZ-KIND-X", description="All-in-one (LENOVO)", acquisition_year=2024, station_slot="system_unit"))
            with db.session.no_autoflush:
                wanted = {a.property_number for a in assets if laboratories.is_pc(a)}
                assert wanted == {f"ZZ-KIND-{n}" for n, yes in enumerate(kinds.values()) if yes} | {"ZZ-KIND-X"}
                assert all((it_assets.shelf_life(a) is not None) == (a.property_number in wanted) for a in assets)
            db.session.add_all(assets[:-1])
            db.session.flush()
            told = {a.property_number for a in ItAsset.query.filter(ItAsset.property_number.like("ZZ-KIND-%"), laboratories.pcs())}
            assert told == wanted - {"ZZ-KIND-X"}
        finally:
            db.session.rollback()


def test_the_list_can_show_one_acquisition_year():
    from werkzeug.datastructures import MultiDict
    from services.lab_custodian import it_assets
    filters = it_assets.list_filters(MultiDict({"acquired": "2025"}))
    assert filters["acquired"] == 2025 and it_assets.has_filters(filters)
    assert it_assets.list_filters(MultiDict({"acquired": "x"}))["acquired"] is None


def test_a_laboratory_item_past_its_shelf_life_is_beyond_shelf_life(monkeypatch):
    from types import SimpleNamespace
    from services.lab_custodian import it_assets, laboratories
    monkeypatch.setattr(it_assets, "today", lambda: date(2031, 3, 1))
    life = lambda year: it_assets.shelf_life(SimpleNamespace(description="CPU (ACER)", acquisition_year=year, acquisition_date_text=str(year)))
    assert laboratories.life_text(life(2025)) == "Beyond Shelf Life"  # ended in 2030
    assert laboratories.life_text(life(2026)) == "Ends this year"
    assert laboratories.life_text(life(2028)) == "2 years left"
    assert life(2025)["remaining"] == "Ended 1 year ago"  # IT Asset Management keeps its own words
