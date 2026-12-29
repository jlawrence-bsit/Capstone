"""A permanently deleted proposal is erased at once and its Proposal No. can be used again (services/shared/archive.py).
Everything is undone at the end of each test."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from database.connection import db
from database.models import (Notification, ProcurementEventDocument, ProcurementProposal, ProgramEvent, SharedDocument, User, utcnow)
from services.procurement_officer import proposals as rules
from services.shared import archive, notification_urgency, notification_view
from users.procurement_officer.event_schedule import _number_in_use

NUMBER = "ZZ-TEST-2099-01"


@pytest.fixture
def user():
    from app import app
    with app.test_request_context("/"):
        found = User.query.filter_by(position="Procurement Officer").first()
        if found is None or rules.default_office() is None or ProcurementProposal.query.filter(ProcurementProposal.purged_at.isnot(None)).first():
            pytest.skip("needs a Procurement Officer, a starting office and no unfinished permanent deletion")
        yield found
        db.session.rollback()


def _event(code, *numbers):
    event = ProgramEvent(event_code=code, event_title="ZZ Institute Days", start_date=date.today() + timedelta(days=200),
                         end_date=date.today() + timedelta(days=201), proposal_lead_days=90, submission_status="SUBMITTED", submitted_at=utcnow())
    db.session.add(event)
    db.session.flush()
    for number in numbers:
        document = SharedDocument(file_name=f"{number}.pdf", file_path=f"uploads/zz-missing/{number}.pdf")
        db.session.add(document)
        db.session.flush()
        db.session.add(ProcurementEventDocument(event_id=event.event_id, document_id=document.document_id, proposal_number=number))
    db.session.flush()
    db.session.refresh(event)
    return event


def _submitted(user, code="EVT-2099-9001", *more):
    event = _event(code, NUMBER, *more)
    return event, rules.create_proposals_for_event(event, user)


def _notice(user, proposal):
    item = Notification(recipient_user_id=user.id, channel="IN_SYSTEM", event_trigger="PROPOSAL_NOT_MOVING", reference_type="PROPOSAL",
                        reference_id=proposal.proposal_id, title=f"Proposal needs follow-up: PROP NO. {NUMBER}",
                        message=f"The proposal with PROP NO. {NUMBER} for ZZ Institute Days has remained at GSO since Monday.",
                        deduplication_key=f"ZZ:{proposal.proposal_id}")
    db.session.add(item)
    db.session.flush()
    return item


def _delete(row, user, purge):
    (archive.archive_proposal if isinstance(row, ProcurementProposal) else archive.archive_event)(row, user)
    db.session.flush()
    if purge:
        paths = (archive.purge_proposal if isinstance(row, ProcurementProposal) else archive.purge_event)(row) or []
        return paths + archive.remove_unreferenced()


def test_the_number_is_free_again_although_a_notification_is_about_the_proposal(user):
    event, [proposal] = _submitted(user)
    notice, proposal_id = _notice(user, proposal), proposal.proposal_id
    assert "already exists" in _number_in_use(NUMBER)
    _delete(proposal, user, purge=True)
    assert db.session.get(ProcurementProposal, proposal_id) is None and _number_in_use(NUMBER) is None
    assert _event_again(user)  # the same number is accepted by the database as well

    # The notification stays: named from its own text, with nothing to open or to do.
    found = notification_view.related(notice, "procurement")
    assert (found["id_value"], found["deleted"], found["url"]) == (NUMBER, True, None)
    assert notification_urgency.status(notice, datetime.now(timezone.utc))["action"] == notification_urgency.GONE


def _event_again(user):
    _, [again] = _submitted(user, "EVT-2099-9002")
    return again.proposal_code == NUMBER


def test_the_event_and_its_other_proposals_are_not_changed(user):
    event, [first, second] = _submitted(user, "EVT-2099-9001", "ZZ-TEST-2099-02")
    paths = _delete(first, user, purge=True)
    db.session.expire_all()
    assert paths == [] and not event.is_deleted and len(event.event_documents) == 2  # the event keeps the file
    assert {d.proposal_number for d in event.event_documents} == {None, "ZZ-TEST-2099-02"}
    assert not second.is_deleted and "already exists" in _number_in_use("ZZ-TEST-2099-02")


def test_an_archived_proposal_keeps_its_number_until_it_is_permanently_deleted(user):
    _, [proposal] = _submitted(user)
    _delete(proposal, user, purge=False)
    archive.remove_unreferenced()
    assert "already exists" in _number_in_use(NUMBER)
    archive.restore_proposal(proposal)
    assert not proposal.is_deleted and proposal.proposal_code == NUMBER


@pytest.mark.parametrize("event_first", [True, False])
def test_the_event_and_the_file_go_with_the_last_proposal(user, event_first):
    event, [proposal] = _submitted(user)
    event_id, paths = event.event_id, []
    for row in ((event, proposal) if event_first else (proposal, event)):
        paths += _delete(row, user, purge=True)
    assert db.session.get(ProgramEvent, event_id) is None and [p.name for p in paths] == [f"{NUMBER}.pdf"]


def test_a_deleted_event_stays_while_it_has_a_proposal(user):
    event, [first, second] = _submitted(user, "EVT-2099-9001", "ZZ-TEST-2099-02")
    _delete(event, user, purge=True)
    paths = _delete(first, user, purge=True)
    assert [p.name for p in paths] == [f"{NUMBER}.pdf"]  # only the file of the erased proposal
    assert db.session.get(ProgramEvent, event.event_id) is event and second.event_id == event.event_id


def test_leftovers_of_older_deletions_are_erased(user, monkeypatch):
    event, [proposal] = _submitted(user)
    _notice(user, proposal)
    for row in (proposal, event):
        archive._mark(row, user)
        row.purged_at = utcnow()
    db.session.flush()
    monkeypatch.setattr(db.session, "commit", db.session.flush)
    monkeypatch.setattr(archive, "remove_files", lambda paths: None)
    archive.erase_leftovers()
    assert _number_in_use(NUMBER) is None
    assert db.session.execute(text("select count(*) from program_events where event_code = 'EVT-2099-9001'")).scalar() == 0
