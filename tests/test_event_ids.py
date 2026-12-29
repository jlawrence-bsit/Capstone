"""Event IDs are 2026-EVT-01; what was saved as EVT-2026-0001 is shown and found with the ID of today (services/shared/event_ids.py)."""
import pytest

from services.shared import activity_text, event_ids, search


@pytest.mark.parametrize("old, now", [("EVT-2026-0001", "2026-EVT-01"), ("EVT-2026-0042", "2026-EVT-42"),
                                      ("EVT-2026-0100", "2026-EVT-100")])
def test_old_and_new_spelling(old, now):
    assert event_ids.current(f"Event {old}: Days") == f"Event {now}: Days"
    assert event_ids.current(now) == now
    assert event_ids.former(now) == old


def test_other_texts_stay():
    assert event_ids.current(None) == ""
    assert event_ids.current("2026-CCSFP-03") == "2026-CCSFP-03"
    assert event_ids.former("2026-CCSFP-03") is None and event_ids.former("EVT") is None


def test_saved_log_shows_the_new_id():
    text = activity_text.proposal_label("PROP NO. 2027-CCSFP-03 created from Event EVT-2027-0001: Days")
    assert text == "Proposal No. 2027-CCSFP-03 created from Event 2027-EVT-01: Days"


def test_search_tries_both_spellings():
    assert search._spellings("evt-2026-0001") == {"evt-2026-0001", "2026-EVT-01"}
    assert search._spellings("2026-EVT-01") == {"2026-EVT-01", "EVT-2026-0001"}
    assert search._spellings("monitor") == {"monitor"}
