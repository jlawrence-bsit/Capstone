"""The Super Administrator's controls (services/shared/system_controls.py, auto_backup.py, error_log.py). No database is used."""
from datetime import datetime, timedelta

import pytest
from flask import Flask

from services.super_admin import auto_backup, error_log, incidents, performance
from services.shared import module_access, system_controls as controls, user_sessions
from services.super_admin.backup_service import MANILA


@pytest.fixture(autouse=True)
def server(tmp_path):
    app = Flask(__name__)
    app.config["SYSTEM_STATE_FOLDER"] = str(tmp_path)
    with app.app_context():
        yield app


def test_a_block_ends_by_itself_or_when_unblocked():
    controls.block("203.0.113.5", 60, "test", "A")
    controls.block("203.0.113.6", None, "", "A")
    assert controls.is_blocked("203.0.113.5") and controls.is_blocked("203.0.113.6") and not controls.is_blocked("203.0.113.7")
    entries = controls.get("blocked")
    entries["203.0.113.5"]["until"] = (controls.now() - timedelta(minutes=1)).isoformat()
    controls.put("blocked", entries)
    assert not controls.is_blocked("203.0.113.5")
    assert controls.unblock("203.0.113.6") and not controls.is_blocked("203.0.113.6")


def test_the_servers_own_address_cannot_be_blocked():
    for value in ("127.0.0.1", "::1", "0.0.0.0", "nonsense", "", None):
        assert controls.clean_address(value)[1]
    assert controls.clean_address(" 203.0.113.5 ") == ("203.0.113.5", None)


def test_a_damaged_file_keeps_the_last_settings():
    controls.block("203.0.113.5", None, "", "A")
    (controls.state_folder() / "system_controls.json").write_text("{", encoding="utf-8")
    assert controls.is_blocked("203.0.113.5")


def test_sign_out_everyone_ends_earlier_sign_ins_only():
    assert not controls.session_ended(100)
    controls.put("sessions_from", 200)
    assert controls.session_ended(100) and not controls.session_ended(201) and not controls.session_ended(None)


def _settings(**values):
    return {**controls.DEFAULTS["auto_backup"], **values}


def test_when_an_automatic_backup_is_due():
    noon = datetime(2026, 12, 28, 12, tzinfo=MANILA)  # a Monday
    assert not auto_backup.is_due(_settings(), noon) and auto_backup.next_run(_settings(), noon) is None
    daily = _settings(frequency="daily", hour=2, set_at=noon.isoformat())
    assert not auto_backup.is_due(daily, noon)  # saved after today's time
    assert auto_backup.next_run(daily, noon) == datetime(2026, 12, 29, 2, tzinfo=MANILA)
    later = noon + timedelta(days=3)  # the server was off: one backup, not three
    assert auto_backup.is_due(daily, later)
    assert not auto_backup.is_due({**daily, "last_ok": later.isoformat()}, later)
    failed = {**daily, "last_try": later.isoformat()}
    assert not auto_backup.is_due(failed, later + timedelta(minutes=30)) and auto_backup.is_due(failed, later + timedelta(hours=1))
    weekly = _settings(frequency="weekly", weekday=4, hour=22, set_at=noon.isoformat())
    assert auto_backup.next_run(weekly, noon) == datetime(2027, 1, 1, 22, tzinfo=MANILA)


def test_an_error_is_kept_without_its_values(server):
    server.logger.addHandler(error_log.ErrorLogHandler(server))
    for _ in range(2):
        try:
            raise ValueError("secret value")
        except ValueError:
            server.logger.exception("Could not save")
    errors, total = error_log.latest()
    assert total == 2 and errors[0]["times"] == 2 and errors[0]["kind"] == "ValueError"
    assert "secret" not in (controls.state_folder() / "errors.jsonl").read_text(encoding="utf-8")
    error_log.clear()
    assert error_log.latest() == ([], 0)


def _visit(server, seen):
    """One page opened by user 1 in the browser whose session is `seen`."""
    from flask import session
    server.secret_key = "test"
    with server.test_request_context("/", headers={"User-Agent": "Chrome Windows"}):
        session.update(seen)
        answer = user_sessions.check(1)
        seen.update(session)
        return answer


def test_an_ended_session_stays_ended(server):
    here, there = {"signed_in_at": 1.0}, {"signed_in_at": 2.0}
    assert _visit(server, here) is None and _visit(server, there) is None and len(user_sessions.active()) == 2
    assert user_sessions.end(here["sid"], "A") == 1 and user_sessions.end(here["sid"], "A") is None
    assert _visit(server, here) == "ended" and _visit(server, there) is None
    assert user_sessions.sign_in_ended(1, 1.0) and not user_sessions.sign_in_ended(1, 2.0)
    assert _visit(server, {"signed_in_at": 1.0}) == "ended"  # a copy without the session number


def test_an_idle_browser_is_signed_out_only_when_the_policy_says_so(server):
    from services.super_admin.monitor_store import connect
    browser = {"signed_in_at": 1.0}
    _visit(server, browser)
    with connect() as conn:
        conn.execute("UPDATE sessions SET last_seen = last_seen - 1000")
    controls.change("policy", idle_minutes=30)
    assert _visit(server, browser) is None
    with connect() as conn:
        conn.execute("UPDATE sessions SET last_seen = last_seen - 1900")
    assert _visit(server, browser) == "idle"


def test_a_locked_account_opens_again():
    controls.lock("a@example.com", 30)
    assert controls.is_locked("a@example.com") and not controls.is_locked("b@example.com")
    controls.lock("a@example.com", 0)
    assert not controls.is_locked("a@example.com") and controls.locked_accounts() == []


def test_the_same_problem_adds_to_its_open_incident():
    first = incidents.report("k", "Problem", "1", "high")
    assert incidents.report("k", "Problem", "2", "high") == first and incidents.get(first)[0]["times"] == 2
    incidents.update(first, "resolved", "high", "Fixed", "A")
    assert incidents.counts()["active"] == 0 and incidents.report("k", "Problem", "3", "high") != first
    assert [n["text"] for n in incidents.get(first)[1]] == ["Status changed from Open to Resolved.\nFixed"]
    assert incidents.find(q="100%") == []


def test_too_many_failing_pages_open_an_incident():
    performance.reset()  # the pages that other tests opened
    for number in range(30):
        performance.record("/page", 10, number < 10)
    summary, bars = performance.summary()
    assert (summary["requests"], summary["errors"], len(bars)) == (30, 10, 24)
    performance._watch(int(performance.time.time() // 3600))
    assert incidents.find("open")[0]["title"] == "Many pages are failing"


def test_module_access():
    assert module_access.module_of("/my/laboratories/3") == "laboratories"
    assert module_access.module_of("/procurement-officer/notifications") is None
    module_access.put("assets", module_access.VIEW, "Counting", "A")
    assert module_access.state("assets") == ("view", "Counting") and module_access.state("delivery") == ("open", "")
    module_access.put("assets", module_access.OPEN, "", "A")
    assert controls.get("modules") == {}
