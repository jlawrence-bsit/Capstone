"""Proposal Offices belongs to the Procurement Officer: a page opened from Proposal Management
(users/procurement_officer/proposal_offices.py)."""
from pathlib import Path

import pytest

from app import app

TEMPLATES = Path(__file__).resolve().parents[1] / "templates" / "procurement_officer"


def test_only_the_procurement_officer_has_proposal_offices():
    rules = {rule.endpoint: rule.rule for rule in app.url_map.iter_rules()}
    for name in ("offices", "create_office", "update_office", "move_office", "delete_office"):
        assert rules[f"procurement.{name}"].startswith("/procurement-officer/proposal-offices")
        assert f"admin.{name}" not in rules and f"superadmin.{name}" not in rules
    client = app.test_client()
    assert client.get("/procurement-officer/proposal-offices").status_code == 302  # signed out


def test_the_offices_open_from_proposal_management_and_not_from_the_sidebar():
    assert "procurement.offices" in (TEMPLATES / "proposal_management.html").read_text(encoding="utf-8")
    assert "procurement.offices" not in (TEMPLATES / "base.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("completed, waiting, status", [(True, 0, "Completed"), (False, 4, "Needs Follow-Up"), (False, 0, "In Progress")])
def test_the_list_names_each_status_as_its_filter_does(completed, waiting, status):
    from users.procurement_officer.proposal_management import STATUS_FILTERS
    with app.test_request_context():
        shown = app.jinja_env.get_template("shared/macros.html").make_module({}).proposal_status(completed, waiting)
    assert status in shown and status in STATUS_FILTERS.values()
