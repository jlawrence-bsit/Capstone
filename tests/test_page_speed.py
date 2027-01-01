"""Pages ask the database as little as needed, and the account is still checked on every page."""
import uuid
from contextlib import contextmanager
from datetime import timedelta

import pytest
from flask import session
from sqlalchemy import event

from clients import app, client_for  # noqa: F401 - fixture
from database.connection import db
from database.models import SystemColor, User, utcnow
from services.admin import module_stats
from services.lab_custodian import it_assets
from services.shared.system_settings import system_settings


@contextmanager
def questions(app):
    """The statements sent to the database inside the block."""
    sent = []

    def note(_conn, _cursor, statement, *_rest):
        sent.append(statement)
    with app.app_context():
        engine = db.engine
    event.listen(engine, "before_cursor_execute", note)
    try:
        yield sent
    finally:
        event.remove(engine, "before_cursor_execute", note)


@pytest.fixture
def account(app):
    """A new approved account, signed in just now. Nothing is saved: the transaction is rolled back."""
    with app.test_request_context():
        user = User(first_name="Speed", last_name="Test", email=f"{uuid.uuid4().hex}@speed.test", account_role="OPERATIONAL",
                    position="Laboratory Custodian")
        user.set_password("Speed#Test12345")
        user.account_status = "Approved"
        db.session.add(user)
        db.session.flush()
        session["signed_in_at"] = utcnow().timestamp() + 60
        yield user.id
        db.session.rollback()


def _load(app, user_id):
    """The account as the next page reads it (app.py, load_user)."""
    db.session.flush()
    db.session.expunge_all()
    return app.login_manager._user_callback(str(user_id))


def test_design_files_do_not_ask_the_database(app):
    client = client_for(app, "Laboratory Custodian")
    with questions(app) as sent:
        response = client.get("/static/css/account.css")
    assert response.status_code == 200 and sent == []


def test_the_account_is_read_in_one_question(app, account):
    db.session.expunge_all()
    with questions(app) as sent:
        user = _load(app, account)
        assert user.is_approved and user.password_changed_at
    assert len(sent) == 1


@pytest.mark.parametrize("status", ("Inactive", "Suspended", "Rejected", "Pending"))
def test_an_account_that_is_not_approved_is_signed_out_at_once(app, account, status):
    _load(app, account).account_status = status
    assert _load(app, account) is None


def test_a_later_change_ends_the_sign_in(app, account):
    _load(app, account).password_changed_at = utcnow() + timedelta(minutes=5)
    assert _load(app, account) is None
    db.session.get(User, account).password_changed_at = utcnow()
    assert _load(app, account) is not None
    session["signed_in_at"] -= 600  # signed in before the status was last changed: an old session does not come back
    db.session.get(User, account).password_changed_at = utcnow() - timedelta(days=1)
    assert _load(app, account) is None


def test_the_settings_are_read_once_and_a_change_is_seen(app):
    with questions(app) as sent, app.app_context():
        if system_settings() is None:
            pytest.skip("no saved settings")
        for _ in range(20):
            it_assets.serviceable_life_years(), it_assets.reminder_years()
    assert len(sent) == 1
    with app.app_context():
        before = it_assets.serviceable_life_years()
        other = before + 1 if before < it_assets.MAX_SERVICEABLE_LIFE_YEARS else before - 1
        db.session.get(SystemColor, 1).serviceable_life_years = other
        db.session.flush()
        assert it_assets.serviceable_life_years() == other
        db.session.rollback()  # nothing is saved
        assert it_assets.serviceable_life_years() == before


def test_a_page_reads_the_laboratories_once_and_a_save_each_time(app):
    from services.lab_custodian import laboratories
    for method, once in (("GET", True), ("POST", False)):
        with app.test_request_context(method=method):
            laboratories.with_stations()
            with questions(app) as sent:
                laboratories.with_stations()
            assert (sent == []) == once, method
            laboratories.forget_records()  # something changed: read again
            with questions(app) as sent:
                laboratories.with_stations()
            assert sent, method


def test_the_dashboard_counts_match_counting_one_by_one(app):
    from database.models import DeliveryRecord, ProgramEvent
    from services.property_manager import delivery
    with app.app_context():
        figures, on = module_stats.procurement(), delivery.today()
        events = ProgramEvent.query.filter(ProgramEvent.is_deleted.is_(False))
        assert figures["events"] == {
            "total": events.count(),
            "upcoming": events.filter(ProgramEvent.start_date >= on, ProgramEvent.start_date <= on + timedelta(days=30)).count(),
            "ongoing": events.filter(ProgramEvent.start_date <= on, ProgramEvent.end_date >= on).count(),
            "pending": events.filter(ProgramEvent.submission_status == "PENDING").count()}
        records = DeliveryRecord.query.filter(delivery.active())
        for name in ("pending", "partial", "delivered"):
            assert figures["deliveries"][name] == records.filter(delivery._status_filter(name.upper())).count()
