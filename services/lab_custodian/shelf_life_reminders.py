"""In-system reminders for IT assets near the end of their shelf life (IT Asset Management, Laboratory Custodian).

Only the IT assets in a laboratory (services.lab_custodian.laboratories.asset_numbers_in_labs) are counted. An asset's shelf life
is a number of years from its acquisition year (services.lab_custodian.it_assets.shelf_life). Once the
assets of one acquisition year have that many years left or less (both set by the Administrator in System
Configuration > IT Asset Shelf Life: services.lab_custodian.it_assets.shelf_life_years and reminder_years), every approved Laboratory Custodian
gets one notification for that year (not one per asset): how many assets, the year their shelf life ends and what is
left. It is reworded as time passes (2 years left, 1 year left, ends this year, ended) and when the number of assets
changes, so one acquisition year never fills the Inbox. Like the proposal and delivery follow-ups it pops up at every
sign-in while it still applies (services.shared.notification_popups.STANDING), until its assets leave the inventory or the
notification is deleted. Safe to run often: the deduplication key is unique. Run with the event reminders
(services/procurement_officer/event_reminders.py) and at the Laboratory Custodian's sign-in (account/routes.py new_notifications).
"""
from flask import current_app
from sqlalchemy import func

from database.connection import db
from database.models import ItAsset, Notification
from services.lab_custodian import it_assets, laboratories
from services.shared import notification_service

TRIGGER = "SHELF_LIFE_ENDING"
REFERENCE_TYPE = "IT_ASSET_YEAR"  # reference_id: the acquisition year
POSITION = "Laboratory Custodian"
FOLLOW_UP = "Assessment of their condition is required for replacement or disposal."


def custodian_ids():
    """Approved Laboratory Custodians."""
    return notification_service._approved_ids(lambda u: (u.position or "").strip() == POSITION)


def is_custodian(user):
    return bool(user) and (getattr(user, "position", None) or "").strip() == POSITION


def years_left(year, on):
    """Whole years left of the shelf life of assets acquired in `year` (0: it ends this year; below 0: it ended)."""
    return year + it_assets.shelf_life_years() - on.year


def left_text(left):
    if left > 1:
        return f"{left} years left"
    if left == 1:
        return "1 year left"
    if left == 0:
        return "Ends this year"
    return f"Ended {-left} year{'s' if left != -1 else ''} ago"


def years_due(on):
    """{acquisition year: number of assets} of the years with reminder_years() years left or less."""
    last = on.year - it_assets.shelf_life_years() + it_assets.reminder_years()
    # Which assets are in a laboratory takes longer to find out: only when an asset is old enough.
    if ItAsset.query.filter(ItAsset.acquisition_year <= last).first() is None:
        return {}
    rows = (db.session.query(ItAsset.acquisition_year, func.count(ItAsset.asset_id))
            .filter(ItAsset.acquisition_year.isnot(None), ItAsset.acquisition_year <= last, laboratories.in_labs())
            .group_by(ItAsset.acquisition_year).all())
    return {year: count for year, count in rows if count}


_attention = {"count": None, "text": ""}  # the last count, for the pages (attention)


def attention(fresh=False):
    """The number beside Laboratory Management in the Laboratory Custodian's sidebar: the PCs and equipment the
    reminders are about, {"count", "text" (in words)}. Matching the assets to the laboratories takes a moment, so a
    page shows the last count and the check for new notifications, which follows every page at once and then every half
    minute (static/js/notification_popup.js), counts again (fresh) and corrects it."""
    if not fresh and _attention["count"] is not None:
        return dict(_attention)
    on, near, beyond = it_assets.today(), 0, 0
    try:
        for year, count in years_due(on).items():
            if years_left(year, on) < 0:
                beyond += count
            else:
                near += count
    except Exception:  # noqa: BLE001 - a sidebar count must never stop a page from loading
        db.session.rollback()
        current_app.logger.exception("The IT assets near the end of their shelf life could not be counted")
        return {"count": _attention["count"] or 0, "text": _attention["text"]}
    parts = [f"{near:,} near the end of {'its' if near == 1 else 'their'} shelf life"] if near else []
    parts += [f"{beyond:,} beyond shelf life"] if beyond else []
    _attention.update(count=near + beyond, text="PCs and equipment: " + ", ".join(parts) if parts else "")
    return dict(_attention)


def is_due(year, on):
    """Whether assets acquired in `year` are within the reminder period under the current settings."""
    return years_left(year, on) <= it_assets.reminder_years()


def count_of(year):
    return ItAsset.query.filter(ItAsset.acquisition_year == year, laboratories.in_labs()).count()


def text(year, count, on):
    left, life = years_left(year, on), it_assets.shelf_life_years()
    ends = year + life
    items = f"{count:,} laboratory IT asset{'s' if count != 1 else ''}"
    if left > 0:
        title = f"Shelf life ending in {left} year{'s' if left != 1 else ''}: {items} acquired in {year}"
        state = f"will reach the end of their {life}-year shelf life in {ends} ({left_text(left).lower()})"
    elif left == 0:
        title = f"Shelf life ends this year: {items} acquired in {year}"
        state = f"reach the end of their {life}-year shelf life this year ({ends})"
    else:
        title = f"Beyond shelf life: {items} acquired in {year}"
        state = f"reached the end of their {life}-year shelf life in {ends} and are beyond their shelf life"
    return title, f"{items} acquired in {year} {state}. {FOLLOW_UP}"


def popup(year, count, on):
    """The pop-up of one acquisition year (services/shared/notification_popups.py), in the layout of the other pop-ups:
    heading, what to do, and the details with the status beside the last one."""
    left, life = years_left(year, on), it_assets.shelf_life_years()
    one = count == 1
    these, their = ("This laboratory IT asset", "its") if one else ("These laboratory IT assets", "their")
    if left > 0:
        heading = f"Shelf life ending in {left} year{'s' if left != 1 else ''}"
        state = f"{'is' if one else 'are'} nearing the end of {their} shelf life"
    elif left == 0:
        heading = "Shelf life ends this year"
        state = f"{'reaches' if one else 'reach'} the end of {their} shelf life this year"
    else:
        heading = "Beyond shelf life"
        state = f"{'is' if one else 'are'} beyond {their} shelf life"
    return {"heading": heading, "body": f"{these} {state}. {FOLLOW_UP.replace('their', their)}",
            "rows": [["Assets affected", f"{count:,}"], ["Acquired in", str(year)],
                     ["Shelf life", f"{life} year{'s' if life != 1 else ''}"],
                     ["Ends in" if left >= 0 else "Ended in", str(year + life), left_text(left).replace(" left", " remaining")]]}


def key(year):
    return f"SHELF:{year}"


def create_notifications(on=None):
    """Raise or reword the reminder of every acquisition year with reminder_years() years left or less. Returns how
    many were created."""
    on = on or it_assets.today()
    people = custodian_ids()
    if not people:
        return 0
    created = updated = 0
    N = Notification
    for year, count in sorted(years_due(on).items()):
        title, message = text(year, count, on)
        updated += N.query.filter(
            N.event_trigger == TRIGGER, N.reference_id == year, N.recipient_user_id.in_(people),
            N.deduplication_key.startswith(key(year) + ":", autoescape=True), N.message != message,
            N.is_deleted.is_(False),  # a deleted one keeps the words it had when it was deleted
        ).update({N.title: title, N.message: message}, synchronize_session=False)
        created += len(notification_service._notify(
            people, TRIGGER, title, message, reference_type=REFERENCE_TYPE, reference_id=year, dedup_key=key(year)))
    if created or updated:
        db.session.commit()
    return created


def check_at_sign_in(user):
    """The Laboratory Custodian's first look at the pop-ups after signing in: bring the reminders up to date first."""
    refresh(user)


def refresh(user):
    """The reminders and the sidebar's number follow what was just saved in Laboratory Management."""
    if not is_custodian(user):
        return
    try:
        laboratories.forget_numbers()
        create_notifications()
        attention(fresh=True)
    except Exception:  # noqa: BLE001 - a failed check must not break the page
        db.session.rollback()
        current_app.logger.exception("Could not check the shelf life of the IT assets")

