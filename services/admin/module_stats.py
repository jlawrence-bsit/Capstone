"""Read-only figures of the operational modules for the Administrator's dashboard (users/admin/dashboard.py).

Procurement (events and proposals of the Procurement Officer, deliveries of the Supply and Property Officer) and the
Laboratory Custodian's IT Equipment Management and Laboratories (serviceable life: only the PCs in a laboratory). Every figure uses the same rule as the module's own pages
(services.property_manager.delivery, services.procurement_officer.proposals, services.lab_custodian.it_assets), so the numbers agree with what the officers see.
"""
from datetime import timedelta

from sqlalchemy import and_, func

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
from services.lab_custodian import equipment_disposal, it_assets, laboratories, laboratory_items, serviceable_dates, serviceable_life_items
from services.procurement_officer import proposals
from services.lab_custodian import serviceable_life_reminders as serviceable

UPCOMING_DAYS = 30


def _count(query):
    return query.order_by(None).count()


def _counts(query, **conditions):
    """{name: how many records of `query` meet its condition; None: all of them}, in one question to the database."""
    row = query.order_by(None).with_entities(*(
        func.count() if condition is None else func.count().filter(condition) for condition in conditions.values())).one()
    return dict(zip(conditions, row))


def procurement():
    on = delivery.today()
    events = ProgramEvent.query.filter(ProgramEvent.is_deleted.is_(False))
    live = ProcurementProposal.query.filter(ProcurementProposal.is_deleted.is_(False))
    records = DeliveryRecord.query.filter(delivery.active())
    attention = delivery.attention_counts()
    return {
        "events": _counts(
            events, total=None,
            upcoming=and_(ProgramEvent.start_date >= on, ProgramEvent.start_date <= on + timedelta(days=UPCOMING_DAYS)),
            ongoing=and_(ProgramEvent.start_date <= on, ProgramEvent.end_date >= on),
            pending=ProgramEvent.submission_status == "PENDING"),
        "proposals": _counts(
            live, total=None,
            in_process=ProcurementProposal.proposal_status != proposals.COMPLETED_STATUS,
            completed=ProcurementProposal.proposal_status == proposals.COMPLETED_STATUS),
        "deliveries": {
            **_counts(records, total=None, pending=delivery._status_filter("PENDING"),
                      partial=delivery._status_filter("PARTIAL"), delivered=delivery._status_filter("DELIVERED")),
            "today": attention["today"],
            "overdue": attention["overdue"],
        },
        "upcoming_days": UPCOMING_DAYS,
    }


def laboratory():
    on = it_assets.today()
    total = _count(ItAsset.query.filter(equipment_disposal.in_use()))
    life, rules = dict.fromkeys(("within", "ending", "beyond", "unknown"), 0), serviceable_life_items.pc_rules()
    lives, macs = {rule.item_id: rule.life for rule in rules}, serviceable_life_items.macs()
    # serviceable life counts only the PCs in a laboratory: the Windows PCs and the Mac PCs, each with their years
    for asset, year in db.session.query(ItAsset.asset_id, ItAsset.acquisition_year).filter(laboratories.pcs_in_labs()):
        if year is None or year > on.year:
            life["unknown"] += 1
        else:
            years = lives[serviceable_life_items.MAC_ID if asset in macs else serviceable_life_items.WINDOWS_ID]
            life[serviceable_dates.status(serviceable_dates.term(year, years, serviceable_dates.day_of(asset, year)), on)] += 1
    due = {ref: count for ref, count in serviceable.years_due(on).items() if serviceable_life_items.is_pcs(ref)}
    years, reminds = {rule.life for rule in rules}, {rule.remind for rule in rules}
    reminded = sum(count - serviceable.ended_count(ref, count, on) for ref, count in due.items())
    return {
        "assets": total,
        "placed": len(laboratories.asset_numbers_in_labs() | laboratory_items.every_number()),
        "labs": _count(Laboratory.query),
        "stations": db.session.query(func.count(LabStation.station_id)).filter(laboratories.occupied()).scalar() or 0,
        "life": life,
        "reminded": reminded,
        "life_years": f"{rules[0].life} years" if len(years) == 1 else ", ".join(f"{rule.name} {rule.life} years" for rule in rules),
        "reminder_years": rules[0].remind if len(reminds) == 1 else None,
    }
