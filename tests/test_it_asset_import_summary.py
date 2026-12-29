"""The words that sum up an IT asset import."""

from services.lab_custodian import it_assets as rules


def test_the_success_message_says_how_many_were_added_and_updated():
    from types import SimpleNamespace
    record = SimpleNamespace(added_count=109, updated_count=220, unchanged_count=0, skipped_count=0, report="{}")
    assert rules.import_summary(record) == "109 added, 220 updated"
    record.unchanged_count, record.skipped_count = 3, 2
    assert rules.import_summary(record) == "109 added, 220 updated, 3 unchanged, 2 skipped"
