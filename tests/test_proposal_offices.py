"""Proposal Offices belongs to the Procurement Officer (users/procurement_officer/proposal_offices.py)."""
from app import app


def test_only_the_procurement_officer_has_proposal_offices():
    rules = {rule.endpoint: rule.rule for rule in app.url_map.iter_rules()}
    for name in ("offices", "create_office", "update_office", "move_office", "toggle_office"):
        assert rules[f"procurement.{name}"].startswith("/procurement-officer/proposal-offices")
        assert f"admin.{name}" not in rules and f"superadmin.{name}" not in rules
    client = app.test_client()
    assert client.get("/procurement-officer/proposal-offices").status_code == 302  # signed out
