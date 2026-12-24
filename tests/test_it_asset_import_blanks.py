"""An IT asset file is the inventory as it is: a blank cell in one of its columns empties that saved value; a column
the file does not have changes nothing. Only the import plan is worked out here: nothing is saved."""

import pytest

from clients import app  # noqa: F401 - fixture
from services import it_assets as rules

HEADINGS = {"location": "LOCATION", "remarks": "REMARKS", "condition": "CONDITION", "office": "OFFICE",
            "accountable_person": "ACCOUNTABLE PERSON", "assigned_to": "ASSIGNED TO"}


def test_a_blank_cell_empties_the_saved_value_and_a_missing_column_changes_nothing(app):
    from database.models import ItAsset
    with app.app_context():
        found = next(((asset, key) for asset in ItAsset.query.limit(500) for key in HEADINGS
                      if getattr(asset, key)), None)
        if found is None:
            pytest.skip("no IT asset with a value to empty in the database")
        asset, key = found
        # The file has Property Number and that column (blank) only: the other columns are not in it.
        table = {"headers": ["PROPERTY NUMBER", HEADINGS[key]], "rows": [[2, asset.property_number, ""]]}
        plan = rules.plan_import(table, rules.auto_map(table["headers"]))
        entry = next(e for e in plan.entries if e["number"] == asset.property_number)
        assert entry["kind"] == "update"
        assert entry["changes"] == {key: None}  # emptied; nothing else changes
        label = rules.FIELD_BY_KEY[key].label
        assert entry["lines"] == [{"label": label, "old": rules.show(rules.FIELD_BY_KEY[key], getattr(asset, key), asset),
                                   "new": "— (emptied)"}]


def test_files_are_added_to_the_inventory_one_after_another(app):
    """A file updates the saved Property Numbers it lists and adds the new ones; the assets it does not list stay."""
    from database.models import ItAsset
    with app.app_context():
        asset = ItAsset.query.first()
        if asset is None:
            pytest.skip("no IT asset in the database")
        table = {"headers": ["PROPERTY NUMBER", "REMARKS"],
                 "rows": [[2, asset.property_number, (asset.remarks or "") + " (checked)"], [3, "ZZ-TEST-NEW-0001", "New"]]}
        plan = rules.plan_import(table, rules.auto_map(table["headers"]))
        assert plan.count("update") == 1 and plan.count("add") == 1
        assert plan.removed == []  # the other saved assets are not in this file, and stay


def test_the_success_message_says_how_many_were_added_and_updated():
    from types import SimpleNamespace
    record = SimpleNamespace(added_count=109, updated_count=220, unchanged_count=0, skipped_count=0, report="{}")
    assert rules.import_summary(record) == "109 added, 220 updated"
    record.unchanged_count, record.skipped_count = 3, 2
    assert rules.import_summary(record) == "109 added, 220 updated, 3 unchanged, 2 skipped"
