"""What a laboratory's records say about its PCs (the PC Conditions filter of Laboratory Management)."""
import pytest

from services.lab_custodian import laboratories as rules


@pytest.mark.parametrize("label, text, state", [
    ("WORKING", "WORKING", 1), ("WORKING", "NOT WORKING", 3), ("WORKING", "No", 3), ("WORKING", "", 0),
    ("ISSUE", "nO ISSUE", 1), ("ISSUES", "NO DISPLAY (MINSAN)", 2), ("ISSUE", "Ma-Lag", 2), ("ISSUES", "None", 1), ("ISSUES", "Yes", 2),
    ("REMARKS", "PC NOT WORKING", 3), ("REMARKS", "MISSING 1 RAM", 2), ("REMARKS", "NO ISSUE", 1),
    ("Condition", "Serviceable", 1), ("Condition", "Unserviceable", 3), ("Condition", "For Repair", 2),
    ("MONITOR", "DEFECTIVE", 2), ("MONITOR", "OK", 0), ("PERIPHERALS", "HDD NOT WORKING", 2), ("CLEAN", "YES", 0)])
def test_what_a_value_says_about_the_pc(label, text, state):
    assert rules.value_state(label, text) == state


def test_only_the_conditions_that_exist_are_offered(monkeypatch):
    monkeypatch.setattr(rules, "lab_states", lambda: {"broken": {1}, "issue": {1}, "clear": set(), "unknown": set(), "empty": set()})
    monkeypatch.setattr(rules, "count", lambda *_: {"building": {}, "state": {"broken": 1, "issue": 1}})
    monkeypatch.setattr(rules, "_all_labs", lambda: (None, None))
    options = rules.filter_options({"q": "", "building": "", "state": ""})
    assert [choice[1] for choice in options["state"]] == ["All PC Conditions", "With PCs Not Working", "With PC Issues"]
