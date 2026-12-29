"""The imports made before Import & Export History: how they are read and matched. No database is used."""
from datetime import datetime, timedelta, timezone

import pytest

from services.lab_custodian import older_imports as older

AT = datetime(2026, 12, 20, 8, tzinfo=timezone.utc)


@pytest.mark.parametrize("remark, name, counts", [
    ("Imported “IT 2025.xlsx”: 1,067 added, 2 updated, 5 unchanged, 3 skipped (IMP-2026-0001)", "IT 2025.xlsx", (1067, 2, 5, 3)),
    ("Imported “LAB 1.xlsx” as the new laboratory LAB 1: 35 new", "LAB 1.xlsx", (35, 0, 0, 0)),
    ("Imported “a “b”.csv” into LAB 1: 2 new, 4 updated", "a “b”.csv", (2, 4, 0, 0)),
    ("Imported “lab.csv” into LAB 1: no changes", "lab.csv", (0, 0, 0, 0))])
def test_a_log_entry_is_read(remark, name, counts):
    assert older.read_remark(remark) == (name, dict(zip(("added", "updated", "unchanged", "skipped"), counts)))


def test_other_entries_are_not_imports():
    assert older.read_remark("Laboratory LAB 1 added") is None and older.read_remark(None) is None


def item(name="a.csv", seconds=0, page=older.ASSETS):
    return {"page": page, "name": name, "at": AT + timedelta(seconds=seconds)}


def test_only_what_the_history_misses_is_added():
    first, again, other = item(), item(seconds=30), item(page=older.LABS)
    assert older.unmatched([again, first, other], []) == [first, other, again]  # oldest first
    assert older.unmatched([first, again, other], [item(seconds=1)]) == [other, again]  # one record stands for one import
    assert older.unmatched([first, again, other], [first, again, other]) == []  # run again
    assert older.unmatched([first], [item(seconds=3600)]) == [first]
