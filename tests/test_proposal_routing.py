"""Office routing of proposals: the sequence (the offices in the configured order, the last one final), Forward to Next
Office, Return to an office already visited, nothing outside the sequence, and nothing past the final office.

Pure: offices, proposals and their tracking history are stand-ins, so nothing is read from or written to the database."""

from types import SimpleNamespace

from services.procurement_officer import proposals as rules


def office(office_id, name, default=False):
    return SimpleNamespace(office_id=office_id, office_name=name, is_default=default)


START, FIN, ACC, BUD, MAYOR, GSO = (office(1, "CCSFP", True), office(3, "Financial Office"), office(4, "Accounting Office"),
                                    office(2, "Budget Office"), office(5, "Mayor's Office"),
                                    office(6, "GSO (General Services Office)"))
SEQUENCE = [START, FIN, ACC, BUD, MAYOR, GSO]


def proposal_through(*offices):
    """A proposal that went through `offices` in order (the first is where it started) and is at the last one."""
    tracking, before = [], None
    for number, at in enumerate(offices):
        tracking.append(SimpleNamespace(previous_office_id=before.office_id if before else None,
                                        new_office_id=at.office_id, created_at=None, tracking_id=number))
        before = at
    return SimpleNamespace(office_id=offices[-1].office_id, tracking=tracking)


def plan_of(*offices):
    return rules.route_plan(proposal_through(*offices), SEQUENCE)


def allowed(plan, target):
    return rules.route_error(plan, target) is None


def test_the_configured_order_is_the_routing_order():
    """Whatever the names: GSO placed third is passed through like any office, and the last office is the final one."""
    sequence = [START, FIN, GSO, ACC]
    plan = rules.route_plan(proposal_through(START, FIN), sequence)
    assert plan["next"] is GSO and [s["final"] for s in plan["steps"]] == [False, False, False, True]
    at_gso = rules.route_plan(proposal_through(START, FIN, GSO), sequence)
    assert not at_gso["at_final"] and at_gso["next"] is ACC
    at_end = rules.route_plan(proposal_through(START, FIN, GSO, ACC), sequence)
    assert at_end["at_final"] and at_end["next"] is None


def test_a_new_proposal_goes_only_to_the_next_office():
    plan = plan_of(START)
    assert plan["next"] is FIN and plan["back"] == [] and not plan["at_final"]
    assert [s["state"] for s in plan["steps"]] == ["current", "next", "upcoming", "upcoming", "upcoming", "upcoming"]
    assert [s["final"] for s in plan["steps"]] == [False] * 5 + [True]
    assert allowed(plan, FIN)
    assert not allowed(plan, ACC) and "not the next office" in rules.route_error(plan, ACC)  # no skipping
    assert not allowed(plan, GSO)


def test_after_moving_on_the_offices_passed_are_completed_and_can_be_returned_to():
    plan = plan_of(START, FIN, ACC)
    assert plan["next"] is BUD and plan["back"] == [START, FIN] and plan["done_count"] == 3
    assert plan["previous"] is FIN  # where it came from
    assert [s["label"] for s in plan["steps"]] == ["Completed", "Completed", "Current office", "Next", "Upcoming", "Upcoming"]
    assert allowed(plan, BUD) and allowed(plan, START) and allowed(plan, FIN)
    assert not allowed(plan, MAYOR) and not allowed(plan, GSO)


def test_route_back_then_forward_again_from_there():
    plan = plan_of(START, FIN, ACC, START)
    assert plan["next"] is FIN  # the sequence goes on from where it is now
    assert plan["back"] == [ACC]  # FIN is offered once, as Proceed
    assert plan["previous"] is ACC  # it came from ACC
    assert not allowed(plan, BUD)


def test_nothing_goes_past_gso():
    plan = plan_of(*SEQUENCE)
    assert plan["at_final"] and plan["next"] is None and plan["missed"] == []
    assert plan["back"] == SEQUENCE[:-1] and plan["steps"][-1]["state"] == "current"
    assert all(s["state"] == "done" for s in plan["steps"][:-1])
    assert allowed(plan, ACC)  # back is still possible
    assert "final office" in rules.route_error(plan, office(7, "Some New Office"))


def test_offices_skipped_before_the_sequence_was_enforced_come_first():
    """Moved straight to GSO by the old dropdown: it can only go back, and then on through what it skipped."""
    plan = plan_of(START, GSO)
    assert plan["at_final"] and plan["next"] is None and plan["missed"] == [FIN, ACC, BUD, MAYOR]
    assert plan["back"] == [START] and not allowed(plan, FIN)
    assert plan_of(START, GSO, START)["next"] is FIN
    jumped = plan_of(START, BUD)  # past FIN and ACC, not at GSO: the first skipped office is next
    assert jumped["next"] is FIN and allowed(jumped, FIN) and not allowed(jumped, MAYOR)


def test_a_completed_proposal_has_no_next_office():
    proposal = proposal_through(START, FIN, GSO, ACC, MAYOR, BUD)  # completed at Budget under the old free routing
    proposal.proposal_status = rules.COMPLETED_STATUS
    plan = rules.route_plan(proposal, SEQUENCE)
    assert plan["completed"] and plan["next"] is None and plan["done_count"] == 6
    assert [s["state"] for s in plan["steps"]] == ["done", "done", "done", "current", "done", "done"]


def test_an_archived_proposal_has_no_next_office():
    proposal = proposal_through(START, FIN)
    proposal.is_deleted = True
    plan = rules.route_plan(proposal, SEQUENCE)
    assert plan["next"] is None and [s["state"] for s in plan["steps"][:3]] == ["done", "current", "upcoming"]


def test_an_office_taken_out_of_the_sequence():
    """At an office deactivated since: the first office it has not been at is next."""
    retired = office(8, "Records Office")
    plan = rules.route_plan(proposal_through(START, FIN, retired), SEQUENCE, current=retired)
    assert plan["off_sequence"] and plan["next"] is ACC and plan["back"] == [START, FIN]
