"""The system says "Proposal No.", also for entries saved when it said PROP NO. or PROP ID (services/shared/activity_text.py)."""
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.shared import activity_text, notification_view, sms_notifications

ROOT = Path(__file__).resolve().parents[1]
LABELS = ("Proposal No.", "PROP NO.", "PROP ID")


@pytest.mark.parametrize("label", LABELS)
def test_saved_entries_read_proposal_no(label):
    for render, remark in ((activity_text._proposal_created, "2027-CCSFP-03 created from Event EVT-2027-0001: Days (document 4); office GSO"),
                           (activity_text._proposal_office, "2027-CCSFP-03 office: GSO -> Budget Office"),
                           (activity_text._proposal_archive("moved to the Archive"), "2027-CCSFP-03"),
                           (activity_text._proposal_completed, "2027-CCSFP-03: completed at GSO"),
                           (activity_text._proposal_reopened, "2027-CCSFP-03: completion undone"),
                           (activity_text._proposal_exported, "2027-CCSFP-03: printable record")):
        text = render(f"{label} {remark}", None)
        assert "Proposal No. 2027-CCSFP-03" in text and "PROP " not in text
    item = SimpleNamespace(title=f"Proposal needs follow-up: {label} 2027-CCSFP-03",
                           message=f"The proposal with {label} 2027-CCSFP-03 for Days has remained at GSO since Monday.")
    assert activity_text.proposal_label(item.title) == "Proposal needs follow-up: Proposal No. 2027-CCSFP-03"
    assert sms_notifications._not_moving([item]).startswith("Proposal No. 2027-CCSFP-03 needs follow-up.")
    named = notification_view.PURGED["PROPOSAL"][1](item)
    assert (named["id_label"], named["id_value"], named["title"]) == ("Proposal No.", "2027-CCSFP-03", "Days")


def test_a_file_name_keeps_its_own_words():
    assert activity_text.proposal_label("PROP NO. 2027-CCSFP-03 (PROP NO. 3.pdf)") == "Proposal No. 2027-CCSFP-03 (PROP NO. 3.pdf)"


def test_no_page_says_prop_no():
    for page in (ROOT / "templates").rglob("*.html"):
        assert not re.search(r"PROP (NO|ID)", page.read_text(encoding="utf-8")), page
