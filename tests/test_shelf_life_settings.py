"""PC Shelf Life settings (Laboratory Management > Shelf Life, services/lab_custodian/shelf_life_settings.py): the shelf life and its reminder
are set by the Laboratory Custodian instead of being fixed at 5 and 2 years. Run against the configured database inside a
transaction that is rolled back: nothing is kept."""

import re
from datetime import date

import pytest
from werkzeug.datastructures import MultiDict

from clients import app, no_access_denied_rows  # noqa: F401 - fixtures
from services.lab_custodian import it_assets
from services.lab_custodian import shelf_life_settings as settings
from services.lab_custodian import shelf_life_reminders as shelf


def _form(life, remind):
    return MultiDict({"shelf_life_years": str(life), "shelf_life_reminder_years": str(remind)})


def test_the_form_takes_whole_years_with_the_reminder_before_the_end():
    assert settings.read_form(_form(6, 3)) == (6, 3, {})
    assert settings.read_form(_form(1, 0)) == (1, 0, {})
    assert "shelf_life_years" in settings.read_form(_form(0, 0))[2]
    assert "shelf_life_years" in settings.read_form(_form(31, 2))[2]
    assert "shelf_life_years" in settings.read_form(_form("five", 2))[2]
    assert "shelf_life_reminder_years" in settings.read_form(_form(4, 4))[2]
    assert "shelf_life_reminder_years" in settings.read_form(_form(4, -1))[2]


def test_a_saved_shelf_life_applies_to_the_assets_and_the_reminders(app, monkeypatch):
    from database.connection import db
    from database.models import AdminActivityLog, ItAsset, SystemColor, User
    from services.shared import activity_text
    with app.app_context(), app.test_request_context():
        from services.lab_custodian import laboratories
        asset = ItAsset.query.filter(ItAsset.acquisition_year.isnot(None), laboratories.pcs()).first()
        admin = next((u for u in User.query.all() if u.is_admin and u.is_approved), None)
        if asset is None or admin is None:
            pytest.skip("no IT asset with an acquisition year, or no approved Administrator")
        monkeypatch.setattr(db.session, "commit", db.session.flush)  # rolled back below
        monkeypatch.setattr(shelf, "create_notifications", lambda on=None: 0)
        try:
            row = db.session.get(SystemColor, 1)
            old = (it_assets.shelf_life_years(), it_assets.reminder_years())
            new = (old[0] + 3, old[1] + 1)
            assert settings.save(*new, admin.id) is True
            assert settings.save(*new, admin.id) is False  # nothing changed
            assert (row.shelf_life_years, row.shelf_life_reminder_years) == new
            assert (it_assets.shelf_life_years(), it_assets.reminder_years()) == new

            on = date(asset.acquisition_year + 1, 6, 1)
            assert it_assets.shelf_life(asset, on)["ends"] == asset.acquisition_year + new[0]
            assert shelf.years_left(asset.acquisition_year, on) == new[0] - 1
            assert shelf.is_due(asset.acquisition_year, date(asset.acquisition_year + new[0] - new[1], 1, 1))
            assert not shelf.is_due(asset.acquisition_year, date(asset.acquisition_year + new[0] - new[1] - 1, 1, 1))
            assert f"{new[0]}-year shelf life" in shelf.text(asset.acquisition_year, 3, on)[1]

            entry = AdminActivityLog.query.filter_by(action=settings.ACTION).order_by(AdminActivityLog.id.desc()).first()
            words = activity_text.RENDERERS[settings.ACTION](entry.remarks, None)
            assert words.startswith(f"The PC shelf life was changed from {old[0]} years to {new[0]} years")
        finally:
            db.session.rollback()


def test_the_page_opens_from_a_button_in_laboratory_management(app):
    from clients import client_for
    custodian = client_for(app, "Laboratory Custodian")
    listed = custodian.get("/my/laboratories").get_data(as_text=True)
    assert 'href="/my/laboratories/shelf-life"' in listed
    page = custodian.get("/my/laboratories/shelf-life")
    assert page.status_code == 200 and "Shelf Life Rules" in page.get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.get_data(as_text=True))[1]
    refused = custodian.post("/my/laboratories/shelf-life", data={"csrf_token": token, "shelf_life_years": "0", "shelf_life_reminder_years": "0"})
    assert refused.status_code == 400 and "Enter a whole number of years from 1" in refused.get_data(as_text=True)


def test_the_page_is_for_the_laboratory_custodian_only(app):
    from clients import client_for
    assert client_for(app, "Supply and Property Officer").get("/my/laboratories/shelf-life").status_code in (302, 403)
    rules = {rule.rule for rule in app.url_map.iter_rules()}
    assert not {"/admin/settings/shelf-life", "/super-admin/settings/shelf-life"} & rules


def test_the_inventory_by_year_follows_the_settings(app):
    with app.app_context():
        on = date(2028, 6, 1)
        years = {y["year"]: y for y in settings.inventory_by_year(on, life=5, remind=2)}
        if 2025 in years:
            assert years[2025]["ends"] == 2030 and years[2025]["status"] == "reminded"
        years = {y["year"]: y for y in settings.inventory_by_year(on, life=8, remind=2)}
        if 2025 in years:
            assert years[2025]["status"] == "within" and years[2025]["left_text"] == "5 years left"
