"""In-system reminders for items near the end of their serviceable life (IT Equipment Management, Laboratory Custodian).

The PCs in a laboratory (services.lab_custodian.laboratories.pcs_in_labs) and the items added in Laboratory Management >
Serviceable Life (services.lab_custodian.serviceable_life_items) are counted, each item with its own years. An asset's serviceable life
is a number of years from its acquisition. Once the
assets of one item and acquisition year have that many years left or less (both set in Laboratory
Management > Serviceable Life), every approved Laboratory Custodian
gets one notification for them (not one per asset): how many assets, the year their serviceable life ends and what is
left, counted in years only: the exact day is on the page of each asset (services.lab_custodian.serviceable_dates). It is reworded as time passes
(2 years left, 1 year left, ends this year, ended) and when the number of assets changes, so one acquisition year never fills the Inbox. Like the proposal and delivery follow-ups it pops up at every
sign-in while it still applies (services.shared.notification_popups.STANDING), until its assets leave the inventory or the
notification is deleted. Safe to run often: the deduplication key is unique. Run with the event reminders
(services/procurement_officer/event_reminders.py) and at the Laboratory Custodian's sign-in (account/routes.py new_notifications).
"""

from flask import current_app
from database.connection import db
from database.models import ItAsset, LabStation, Notification
from services.lab_custodian import it_assets, laboratories, serviceable_life_items
from services.shared import notification_service

TRIGGER = "SERVICEABLE_LIFE_ENDING"
REFERENCE_TYPE = "IT_ASSET_YEAR"  # reference_id: the item and the acquisition year (serviceable_life_items.split); for the Windows PCs just the year
POSITION = "Laboratory Custodian"
FOLLOW_UP = "Assessment of their condition is required for replacement or disposal."


def custodian_ids():
    """Approved Laboratory Custodians."""
    return notification_service._approved_ids(lambda u: (u.position or "").strip() == POSITION)


def is_custodian(user):
    return bool(user) and (getattr(user, "position", None) or "").strip() == POSITION


def years_left(ref, on):
    """Years left of the serviceable life of what a reminder is about, by the year alone (0: it ends this year; below 0: it ended). The day it
    ends is told for each item on its own page (serviceable_dates)."""
    rule, year = serviceable_life_items.split(ref)
    return year + rule.life - on.year


def left_text(ref, on):
    """What is left of it in words: "1 year left", "Ends this year", "Ended 2 years ago"."""
    left = years_left(ref, on)
    if left == 0:
        return "Ends this year"
    years = f"{abs(left)} year{'s' if abs(left) != 1 else ''}"
    return f"{years} left" if left > 0 else f"Ended {years} ago"


def due_count(ref, on):
    """How many assets a reminder is about: all those of its year once it is within its reminder period, or 0."""
    rule = serviceable_life_items.split(ref)[0]
    return serviceable_life_items.groups().get(ref, 0) if rule and years_left(ref, on) <= rule.remind else 0


def years_due(on):
    """{ref (serviceable_life_items.split): number of assets within their reminder period}."""
    rules = serviceable_life_items.rules()
    # Which assets are in a laboratory takes longer to find out: only when an asset is old enough.
    last = max(on.year - rule.life + rule.remind for rule in rules)
    if db.session.query(ItAsset.asset_id).filter(ItAsset.acquisition_year <= last).first() is None:
        return {}
    return {ref: count for ref in serviceable_life_items.groups() if (count := due_count(ref, on))}


def due_in_labs(on):
    """{laboratory id: {"soon", "due"}}: how many PCs of each laboratory the reminders are about. soon: their serviceable life ends within the
    reminder period; due: it ends this year or has ended. A laboratory without any is left out."""
    left = {ref: years_left(ref, on) for ref in years_due(on) if serviceable_life_items.is_pcs(ref)}
    if not left:
        return {}
    macs, found, unplaced = serviceable_life_items.macs(), {}, {}

    def count(lab_id, ref):
        found.setdefault(lab_id, {"soon": 0, "due": 0})["soon" if left[ref] > 0 else "due"] += 1

    rows = db.session.query(ItAsset.asset_id, ItAsset.property_number, ItAsset.acquisition_year, LabStation.lab_id).outerjoin(
        LabStation, LabStation.station_id == ItAsset.station_id).filter(
        ItAsset.acquisition_year.in_({serviceable_life_items.split(ref)[1] for ref in left}), laboratories.pcs_in_labs())
    for asset_id, number, year, lab_id in rows:
        ref = serviceable_life_items.ref_of(serviceable_life_items.MAC_ID if asset_id in macs else serviceable_life_items.WINDOWS_ID, year)
        if ref in left and lab_id is not None:
            count(lab_id, ref)
        elif ref in left:
            unplaced[number] = ref  # in a laboratory by its serial number only
    for number, places in (laboratories.places(list(unplaced)) if unplaced else {}).items():
        count(places[0][0].lab_id, unplaced[number])
    return found


_attention = {"count": None, "text": ""}  # the last count, for the pages (attention)


def attention(fresh=False):
    """The number beside Laboratory Management in the Laboratory Custodian's sidebar: the items the
    reminders are about, {"count", "text" (in words)}. Matching the assets to the laboratories takes a moment, so a
    page shows the last count and the check for new notifications, which follows every page at once and then every half
    minute (static/js/notification_popup.js), counts again (fresh) and corrects it."""
    if not fresh and _attention["count"] is not None:
        return dict(_attention)
    on, near, beyond = it_assets.today(), 0, 0
    try:
        due = years_due(on)
        for ref, count in due.items():
            if years_left(ref, on) < 0:
                beyond += count
            else:
                near += count
    except Exception:  # noqa: BLE001 - a sidebar count must never stop a page from loading
        db.session.rollback()
        current_app.logger.exception("The IT assets near the end of their serviceable life could not be counted")
        return {"count": _attention["count"] or 0, "text": _attention["text"]}
    parts = [f"{near:,} near the end of {'its' if near == 1 else 'their'} serviceable life"] if near else []
    parts += [f"{beyond:,} beyond serviceable life"] if beyond else []
    _attention.update(count=near + beyond, text=("PCs: " if all(map(serviceable_life_items.is_pcs, due)) else "Items: ") + ", ".join(parts) if parts else "")
    return dict(_attention)


def is_due(year, on):
    """Whether what a reminder is about is within its reminder period under the current settings."""
    return due_count(year, on) > 0


def count_of(year):
    return ItAsset.query.filter(serviceable_life_items.condition(year)).count()


def text(ref, count, on):
    left, (rule, year) = years_left(ref, on), serviceable_life_items.split(ref)
    life, s, words = rule.life, "s" if count != 1 else "", _lower(left_text(ref, on))
    ends = year + life
    items = f"{count:,} laboratory {rule.name}{s}" if serviceable_life_items.is_pcs(ref) else f"{count:,} item{s} ({rule.name})"
    if left >= 0:
        title = f"Serviceable life {_ending(words)}: {items} acquired in {year}"
        state = f"will reach the end of their {life}-year serviceable life in {ends} ({words})"
    else:
        title = f"Beyond serviceable life: {items} acquired in {year}"
        state = f"reached the end of their {life}-year serviceable life in {ends} and are beyond their serviceable life"
    return title, f"{items} acquired in {year} {state}. {FOLLOW_UP}"


def _lower(words):
    return words[0].lower() + words[1:]


def _ending(words):
    """"1 year left" -> "ending in 1 year"; "ends this year" stays."""
    return f"ending in {words.removesuffix(' left')}" if words.endswith(" left") else words


def popup(ref, count, on):
    """The pop-up of one item and acquisition year (services/shared/notification_popups.py), in the layout of the other pop-ups:
    heading, what to do, and the details with the status beside the last one."""
    left, (rule, year) = years_left(ref, on), serviceable_life_items.split(ref)
    pcs = serviceable_life_items.is_pcs(ref)
    life, one, what = rule.life, count == 1, f"laboratory {rule.name}" if pcs else "item"
    these, their = (f"This {what}", "its") if one else (f"These {what}s", "their")
    if left >= 0:
        heading = f"Serviceable life {_ending(_lower(left_text(ref, on)))}"
        state = f"{'is' if one else 'are'} nearing the end of {their} serviceable life"
    else:
        heading = "Beyond serviceable life"
        state = f"{'is' if one else 'are'} beyond {their} serviceable life"
    return {"heading": heading, "body": f"{these} {state}. {FOLLOW_UP.replace('their', their)}",
            "rows": [*([[f"{rule.name}s affected", f"{count:,}"]] if pcs else [["Item", rule.name], ["Items affected", f"{count:,}"]]), ["Acquired in", str(year)],
                     ["Serviceable life", f"{life} year{'s' if life != 1 else ''}"],
                     ["Ends in" if left >= 0 else "Ended in", str(year + life), left_text(ref, on).replace(" left", " remaining")]]}


def key(year):
    return f"SERVICEABLE:{year}"


def create_notifications(on=None):
    """Raise or reword the reminder of every item and acquisition year within its reminder period. Returns how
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
    _follow(user)


def refresh(user):
    """After something was saved: _follow, and the equipment that needs attention."""
    _follow(user)
    from services.lab_custodian import condition_reminders
    condition_reminders.refresh(user)


def _follow(user):
    """The reminders and the sidebar's number follow what was just saved in Laboratory Management."""
    if not is_custodian(user):
        return
    try:
        laboratories.forget_numbers()
        serviceable_life_items.forget()
        create_notifications()
        attention(fresh=True)
    except Exception:  # noqa: BLE001 - a failed check must not break the page
        db.session.rollback()
        current_app.logger.exception("Could not check the serviceable life of the IT assets")

