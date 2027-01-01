"""The server side of the mobile app (account/mobile_app.py). Run against the configured database inside transactions that are rolled
back: nothing is kept there; the list of sessions is a file of its own, in a temporary folder."""
import pytest
from flask import g

from clients import app, no_access_denied_rows  # noqa: F401 - fixtures
from account import mobile_app as rules
from database.connection import db
from database.models import Notification, User, utcnow
from services.shared import audit, system_controls, user_sessions
from services.shared.notification_service import notify_user

EMAIL, PASSWORD = "zz.mobile@example.com", "Zz#Mobile12345"


@pytest.fixture
def phone(app, monkeypatch, tmp_path):  # noqa: F811
    """A client that talks as the app does, and an approved Laboratory Custodian with two notifications."""
    from extensions import limiter
    with app.app_context():
        monkeypatch.setitem(app.config, "SYSTEM_STATE_FOLDER", str(tmp_path))
        monkeypatch.setattr(limiter, "enabled", False)
        monkeypatch.setattr(db.session, "commit", db.session.flush)
        monkeypatch.setattr(db.session, "remove", lambda: None)
        entries = []
        monkeypatch.setattr(audit, "record_event", lambda action, **more: entries.append(action))
        monkeypatch.setattr(rules, "record_failed_login", lambda *_: entries.append("LOGIN_FAILED"))
        for name in ("serviceable_life_reminders", "maintenance_reminders"):
            monkeypatch.setattr(getattr(rules, name), "check_at_sign_in", lambda user: None)
        user = User(first_name="Zz", last_name="Custodian", email=EMAIL, position="Laboratory Custodian")
        db.session.add(user)
        db.session.flush()
        user.set_password(PASSWORD)
        user.account_status, user.email_verified_at, user.password_changed_at = "Approved", utcnow(), utcnow()
        db.session.flush()
        for number in (1, 2):
            notify_user(user.id, "ZZ_NOTE", f"Title {number}", f"Message {number}")
        db.session.flush()
        from datetime import timedelta
        user.password_changed_at = utcnow() - timedelta(days=1)
        user.account_status_record.updated_at = utcnow() - timedelta(days=1)
        db.session.flush()

        class Phone:
            token, said, person = None, entries, user

            def ask(self, method, path, **more):
                g.pop("_login_user", None)  # one request after another in the same context here: nobody is left over from the last one
                headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
                answer = app.test_client().open(f"/api/app{path}", method=method, headers=headers, **more)
                return answer.status_code, answer.get_json(silent=True)

            def sign_in(self, email=EMAIL, password=PASSWORD):
                code, data = self.ask("POST", "/sign-in", json={"email": email, "password": password})
                self.token = data.get("token")
                return code, data
        try:
            yield Phone()
        finally:
            db.session.rollback()


def test_signing_in_and_out(phone):
    assert phone.ask("GET", "/notifications")[0] == 401 and set(phone.ask("GET", "/look")[1]["look"]) >= {"system_name", "primary", "accent", "logo"}
    assert phone.sign_in("", "") == (400, {"error": "", "errors": {"email": "Email is required.", "password": "Password is required."}})
    assert phone.sign_in("nobody@example.com")[1]["errors"] == {"email": "Invalid email."}
    assert phone.sign_in(password="wrong")[1]["errors"] == {"password": "Invalid password."} and phone.said == ["LOGIN_FAILED"] * 2
    code, data = phone.sign_in()
    assert code == 200 and data["user"]["name"] == "Zz Custodian" and data["user"]["position"] == "Laboratory Custodian" and phone.said[-1] == "LOGIN_SUCCESS"
    (row,) = user_sessions.active()
    assert user_sessions.device(row["agent"]) == "Mobile app on Android" and phone.ask("GET", "/notifications")[0] == 200
    assert phone.ask("POST", "/sign-out")[0] == 200 and phone.ask("GET", "/notifications")[0] == 401 and not user_sessions.active()


def test_who_cannot_sign_in(phone, monkeypatch):
    user = phone.person
    user.authentication_record.password_changed_at = None
    assert phone.sign_in()[0] == 403 and "temporary password" in phone.sign_in()[1]["error"]
    user.password_changed_at, user.email_verified_at = utcnow(), None
    assert "verify your email" in phone.sign_in()[1]["error"]
    user.email_verified_at, user.account_status = utcnow(), "Suspended"
    assert phone.sign_in()[0] == 403 and "suspended" in phone.sign_in()[1]["error"]
    user.account_status, user.position = "Approved", "Something Else"
    assert "no notifications" in phone.sign_in()[1]["error"]
    user.position = "Laboratory Custodian"
    monkeypatch.setattr(system_controls, "is_locked", lambda email: True)
    monkeypatch.setattr(system_controls, "lock_end", lambda email: system_controls.now())
    assert phone.sign_in()[0] == 403 and "locked for 1 more minute" in phone.sign_in()[1]["error"] and "token" not in phone.sign_in()[1]


def test_a_token_ends_as_a_sign_in_on_the_website_does(phone, monkeypatch):
    from datetime import timedelta
    user, later = phone.person, utcnow() + timedelta(seconds=30)
    phone.sign_in()
    for holder, name in ((user, "password_changed_at"), (user.account_status_record, "updated_at")):  # a new password; another account status
        before = getattr(holder, name)
        setattr(holder, name, later)
        assert phone.ask("GET", "/notifications")[0] == 401
        setattr(holder, name, before)
        assert phone.ask("GET", "/notifications")[0] == 200
    monkeypatch.setattr(system_controls, "session_ended", lambda at: True)  # Sign Out Everyone
    assert phone.ask("GET", "/notifications")[0] == 401
    monkeypatch.setattr(system_controls, "session_ended", lambda at: False)
    token, phone.token = phone.token, phone.token[:-3] + "abc"
    assert phone.ask("GET", "/notifications")[0] == 401  # not signed by the system
    phone.token = token
    user_sessions.end(user_sessions.active()[0]["sid"], "Administrator")  # Active Sessions
    assert phone.ask("GET", "/notifications")[0] == 401


def test_the_own_notifications_only(phone):
    user = phone.person
    other = db.session.query(User).filter(User.id != user.id).first()
    hidden = notify_user(other.id, "ZZ_NOTE", "Not yours", "Secret")
    db.session.flush()
    phone.sign_in()
    data = phone.ask("GET", "/notifications")[1]
    assert sorted(one["title"] for one in data["items"]) == ["Title 1", "Title 2"] and data["counts"] == {"all": 2, "unread": 2, "read": 0} and not data["more"]
    one = data["items"][0]["id"]
    assert phone.ask("GET", f"/notifications/{hidden.notification_id}")[0] == 404 and phone.ask("POST", f"/notifications/{hidden.notification_id}/read")[0] == 404
    new = phone.ask("GET", f"/notifications/new?after={one - 1 if one < data['last'] else one - 1}")[1]
    assert new["unread"] == 2 and new["last"] == data["last"]
    details = phone.ask("GET", f"/notifications/{one}")[1]
    assert details["unread"] == 1 and details["item"]["read"] and {"Type", "Received", "Read"} <= {fact[0] for fact in details["item"]["facts"]}
    assert [n["read"] for n in phone.ask("GET", "/notifications?state=read")[1]["items"]] == [True]
    assert phone.ask("GET", "/notifications?q=title+2")[1]["counts"]["all"] == 1 and phone.ask("GET", "/notifications?q=secret")[1]["items"] == []
    assert phone.ask("POST", f"/notifications/{one}/read", json={"read": False})[1]["unread"] == 2
    assert phone.ask("POST", "/notifications/read-all")[1]["changed"] == 2 and phone.ask("GET", "/notifications/new?after=0")[1]["items"] == []
    assert Notification.query.filter_by(notification_id=hidden.notification_id).one().is_read is False


def test_maintenance_mode_and_cookies(phone, app, monkeypatch):  # noqa: F811
    phone.sign_in()
    real = system_controls.get
    monkeypatch.setattr(system_controls, "get", lambda key: {"message": "Back at 5 PM."} if key == "maintenance" else real(key))
    assert phone.ask("GET", "/notifications") == (503, {"error": "Back at 5 PM."})
    monkeypatch.setattr(system_controls, "get", real)
    from clients import client_for
    g.pop("_login_user", None)
    page = client_for(app, "Laboratory Custodian")  # a browser's cookie is worth nothing here, so no other site can use it
    assert page.get("/api/app/notifications").status_code == 401 and page.post("/api/app/notifications/read-all").status_code == 401
