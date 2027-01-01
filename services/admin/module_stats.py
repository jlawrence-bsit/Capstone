"""Read-only figures of the operational modules for the Administrator's dashboard (users/admin/dashboard.py).

Procurement (events and proposals of the Procurement Officer, deliveries of the Supply and Property Officer) and the
Laboratory Custodian's IT Equipment Management and Laboratories (serviceable life: only the PCs in a laboratory). Every figure uses the same rule as the module's own pages
(services.property_manager.delivery, services.procurement_officer.proposals, services.lab_custodian.it_assets), so the numbers agree with what the officers see.
"""
from datetime import timedelta

from sqlalchemy import func

from database.connection import db
from database.models import (
    DeliveryRecord,
    ItAsset,
    LabStation,
    Laboratory,
    ProcurementProposal,
    ProgramEvent,
)
from services.property_manager import delivery
from services.lab_custodian import equipment_disposal, it_assets, laboratories, serviceable_life_items
from services.procurement_officer import proposals
from services.lab_custodian import serviceable_life_reminders as serviceable

UPCOMING_DAYS = 30


def _count(query):
    return query.order_by(None).count()


def procurement():
    on = delivery.today()
    events = ProgramEvent.query.filter(ProgramEvent.is_deleted.is_(False))
    live = ProcurementProposal.query.filter(ProcurementProposal.is_deleted.is_(False))
    records = DeliveryRecord.query.filter(delivery.active())
    attention = delivery.attention_counts()
    return {
        "events": {
            "total": _count(events),
            "upcoming": _count(events.filter(ProgramEvent.start_date >= on,
                                             ProgramEvent.start_date <= on + timedelta(days=UPCOMING_DAYS))),
            "ongoing": _count(events.filter(ProgramEvent.start_date <= on, ProgramEvent.end_date >= on)),
            "pending": _count(events.filter(ProgramEvent.submission_status == "PENDING")),
        },
        "proposals": {
            "total": _count(live),
            "in_process": _count(live.filter(ProcurementProposal.proposal_status != proposals.COMPLETED_STATUS)),
            "completed": _count(live.filter(ProcurementProposal.proposal_status == proposals.COMPLETED_STATUS)),
        },
        "deliveries": {
            "total": _count(records),
            "pending": _count(records.filter(delivery._status_filter("PENDING"))),
            "partial": _count(records.filter(delivery._status_filter("PARTIAL"))),
            "delivered": _count(records.filter(delivery._status_filter("DELIVERED"))),
            "today": attention["today"],
            "overdue": attention["overdue"],
        },
        "upcoming_days": UPCOMING_DAYS,
    }


def laboratory():
    on = it_assets.today()
    total = _count(ItAsset.query.filter(equipment_disposal.in_use()))
    pcs = ItAsset.query.filter(laboratories.pcs_in_labs())  # serviceable life counts only the PCs in a laboratory
    A, life, rules = ItAsset.acquisition_year, dict.fromkeys(("within", "ending", "beyond", "unknown"), 0), serviceable_life_items.pc_rules()
    for rule in rules:  # the Windows PCs and the Mac PCs, each with their years
        mine, first = pcs.filter(serviceable_life_items.pcs_of(rule.item_id)), on.year - rule.life  # acquired in `first`: ends this year
        life["within"] += _count(mine.filter(A > first + 1, A <= on.year))  # 2 years or more left
        life["ending"] += _count(mine.filter(A >= first, A <= first + 1))  # ends this year or next
        life["beyond"] += _count(mine.filter(A < first))  # serviceable life passed: Beyond Serviceable Life
        life["unknown"] += _count(mine.filter(A.is_(None) | (A > on.year)))
    due = {ref: count for ref, count in serviceable.years_due(on).items() if serviceable_life_items.is_pcs(ref)}
    years, reminds = {rule.life for rule in rules}, {rule.remind for rule in rules}
    reminded = sum(count for year, count in due.items() if serviceable.years_left(year, on) >= 0)
    return {
        "assets": total,
        "placed": len(laboratories.asset_numbers_in_labs()),
        "labs": _count(Laboratory.query),
        "stations": db.session.query(func.count(LabStation.station_id)).filter(laboratories.occupied()).scalar() or 0,
        "life": life,
        "reminded": reminded,
        "life_years": f"{rules[0].life} years" if len(years) == 1 else ", ".join(f"{rule.name} {rule.life} years" for rule in rules),
        "reminder_years": rules[0].remind if len(reminds) == 1 else None,
    }
