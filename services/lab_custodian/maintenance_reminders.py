"""In-system notifications for IT assets that need maintenance (Asset Maintenance, Laboratory Custodian).

Every approved Laboratory Custodian gets one notification for the items of one schedule that are due on the same date
(not one per item): the first when that date is SOON_DAYS away or less, and another once it has passed with items still
not maintained. The number of items is reworded as they are maintained. Recording the maintenance, or giving the items
another due date, completes it; the next due date gets its own. Like the other follow-ups they pop up at every sign-in
while they are open (services.shared.notification_popups.STANDING). Safe to run often: the
deduplication key is unique. Run with the event reminders (services/procurement_officer/event_reminders.py) and at the Laboratory
Custodian's sign-in (account/routes.py new_notifications), and after every change in Asset Maintenance (refresh).
"""
from datetime import date, timedelta

from flask import current_app
from sqlalchemy import func

from database.connection import db
from database.models import AssetMaintenance, ItAsset, MaintenanceRecord, MaintenanceSchedule, Notification
from services.lab_custodian import asset_maintenance as rules
from services.lab_custodian import it_assets, shelf_life_reminders
from services.shared import notification_service

SOON, OVERDUE = "MAINTENANCE_DUE_SOON", "MAINTENANCE_OVERDUE"
TRIGGERS = (SOON, OVERDUE)
REFERENCE_TYPE = "MAINTENANCE_SCHEDULE"
FOLLOW_UP = {SOON: "Completion must be recorded in Asset Maintenance.",
             OVERDUE: "No maintenance has been recorded in Asset Maintenance."}


def _long_date(value):
    return f"{value:%A, %B} {value.day}, {value.year}"


def trigger_of(due, on, interval=None):
    """Which notification a due date needs on the day `on`, or None. Due today is still "due soon"."""
    return {"overdue": OVERDUE, "soon": SOON}.get(rules.status_of(due, on, interval))


def key(trigger, schedule_id, due):
    return f"MAINT:{'LATE' if trigger == OVERDUE else 'SOON'}:{schedule_id}:{due.isoformat()}"


def due_of(item):
    """The due date the notification was raised for (from its key), or None."""
    parts = (item.deduplication_key or "").split(":")
    try:
        return date.fromisoformat(parts[3]) if len(parts) >= 4 and parts[0] == "MAINT" else None
    except ValueError:
        return None


def count_of(schedule_id, due):
    """The items of the schedule that are still due on that date."""
    return AssetMaintenance.query.filter_by(schedule_id=schedule_id, next_due=due).count()


def how_done(schedule_id, due):
    """How the items due on that date were completed, in words."""
    last = (MaintenanceRecord.query.join(AssetMaintenance, AssetMaintenance.asset_id == MaintenanceRecord.asset_id)
            .filter(AssetMaintenance.schedule_id == schedule_id, MaintenanceRecord.due_on == due)
            .order_by(MaintenanceRecord.done_on.desc(), MaintenanceRecord.record_id.desc()).first())
    if last is None:
        return "The items were given another due date or schedule."
    recorded = f", recorded by {last.recorded_by_name}" if last.recorded_by_name and last.recorded_by_name != last.performed_by else ""
    return f"Maintenance done on {rules.day_text(last.done_on)} by {last.performed_by}{recorded}."


def text(trigger, name, months, due, count, on=None):
    """(title, message). on: the day it is said, to say "due today"."""
    items, one = f"{count:,} item{'s' if count != 1 else ''}", count == 1
    late = trigger == OVERDUE
    state = (f"{'was' if one else 'were'} due for maintenance on {_long_date(due)} and {'has' if one else 'have'} no maintenance recorded since"
             if late else f"{'is' if one else 'are'} due for maintenance on {_long_date(due)}")
    return (f"Maintenance {'overdue' if late else 'due today' if due == on else 'due soon'}: {name} ({items})",
            f"{items} on the schedule \u201c{name}\u201d ({rules.every(months).lower()}) {state}. {FOLLOW_UP[trigger]}")


def popup(schedule, due, on):
    """The pop-up of one notification (services/shared/notification_popups.py), as things are now."""
    numbers = [n for (n,) in db.session.query(ItAsset.property_number)
               .join(AssetMaintenance, AssetMaintenance.asset_id == ItAsset.asset_id)
               .filter(AssetMaintenance.schedule_id == schedule.schedule_id, AssetMaintenance.next_due == due)
               .order_by(ItAsset.property_number)]
    return popup_of(schedule.name, schedule.interval_months, numbers, due, on)


def popup_of(name, months, numbers, due, on):
    """The words of that pop-up. numbers: the property numbers of the items still due."""
    late, today = due < on, due == on
    shown = ", ".join(numbers[:3]) + (f" and {len(numbers) - 3:,} more" if len(numbers) > 3 else "")
    return {"heading": "Maintenance overdue" if late else "Maintenance due today" if today else "Maintenance due soon",
            "body": FOLLOW_UP[OVERDUE if late else SOON],
            "rows": [["Schedule", name], ["Interval", rules.every(months)],
                     ["Items", f"{len(numbers):,}"], ["Property No.", shown],
                     ["Was due" if late else "Due", _long_date(due), rules.due_text(due, on)]]}


def create_notifications(on=None):
    """Raise or reword the notification of every schedule and date due soon or overdue. Returns how many were created."""
    on = on or it_assets.today()
    people = shelf_life_reminders.custodian_ids()
    if not people:
        return 0
    A, S, N = AssetMaintenance, MaintenanceSchedule, Notification
    groups = (db.session.query(S.schedule_id, S.name, S.interval_months, A.next_due, func.count(A.asset_id))
              .join(A, A.schedule_id == S.schedule_id)
              .filter(A.next_due <= on + timedelta(days=rules.SOON_DAYS))
              .group_by(S.schedule_id, S.name, S.interval_months, A.next_due)
              .order_by(A.next_due, S.schedule_id).all())
    created = updated = 0
    for schedule_id, name, months, due, count in groups:
        trigger = trigger_of(due, on, months)
        if trigger is None:  # an interval in weeks is due soon later
            continue
        title, message = text(trigger, name, months, due, count, on)
        base = key(trigger, schedule_id, due)
        updated += N.query.filter(
            N.event_trigger == trigger, N.reference_id == schedule_id, N.recipient_user_id.in_(people),
            N.deduplication_key.startswith(base + ":", autoescape=True), (N.message != message) | (N.title != title),
            N.is_deleted.is_(False),  # a deleted one keeps the words it had when it was deleted
        ).update({N.title: title, N.message: message}, synchronize_session=False)
        created += len(notification_service._notify(
            people, trigger, title, message, reference_type=REFERENCE_TYPE, reference_id=schedule_id, dedup_key=base))
    if created or updated:
        db.session.commit()
    return created


def check_at_sign_in(user):
    """The Laboratory Custodian's first look at the pop-ups after signing in: bring the notifications up to date first."""
    refresh(user)


def refresh(user):
    """The notifications follow what was just saved: how many items are left, and what is due now."""
    if not shelf_life_reminders.is_custodian(user):
        return
    try:
        create_notifications()
    except Exception:  # noqa: BLE001 - a failed check must not break the page
        db.session.rollback()
        current_app.logger.exception("Could not check the maintenance of the IT assets")
