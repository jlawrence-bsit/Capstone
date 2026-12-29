"""Test clients signed in as a real account of the configured database, and the fixtures that go with them.

The accounts are only read: a test that would change the database runs in a transaction that is rolled back."""

import pytest
from flask_login.utils import _create_identifier

ENVIRON = {"HTTP_USER_AGENT": "ccsfp-tests", "REMOTE_ADDR": "127.0.0.1"}


@pytest.fixture(scope="module")
def app():
    import app as application
    return application.app


@pytest.fixture
def audit_entries(monkeypatch):
    """The audit entries written outside the request's transaction, captured instead of saved."""
    from services.shared import audit
    entries = []
    monkeypatch.setattr(audit, "record_event", lambda action, **kw: entries.append((action, kw)))
    return entries


def _user_id(app, position):
    from database.models import User
    with app.app_context():
        user = next((u for u in User.query.all() if u.position == position and u.is_approved
                     and not u.is_admin and not u.is_super_admin), None)
        if user is None:
            pytest.skip(f"no approved {position} account in the database")
        return user.id


def client_for(app, position=None):
    client = app.test_client()
    client.environ_base.update(ENVIRON)
    if position:
        user_id = _user_id(app, position)
        with app.test_request_context(environ_base=ENVIRON):
            identifier = _create_identifier()
        with client.session_transaction() as session:
            session.update({"_user_id": str(user_id), "_fresh": True, "_id": identifier})
    return client


@pytest.fixture
def officer(app):
    return client_for(app, "Supply and Property Officer")


@pytest.fixture(autouse=True)
def no_access_denied_rows(monkeypatch):
    """A refused page (403) writes an "Access denied" security entry through app.py's own record_event: tests that
    check refusals capture it instead of adding it to the Activity Logs. Autouse in every module that imports it."""
    import app as application
    denied = []
    monkeypatch.setattr(application, "record_event", lambda action, **kw: denied.append((action, kw)))
    return denied
