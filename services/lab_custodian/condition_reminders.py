"""In-system notification of the equipment that needs attention (Laboratory Custodian): every item in use whose condition is for repair or
unserviceable, and every PC of a laboratory with a component that is missing, for repair or not working.

Every approved Laboratory Custodian has one notification for all of them, which counts them. Like the other follow-ups it pops up at every sign-in
(services.shared.notification_popups.STANDING), read or not, until the conditions and statuses are updated. One that was deleted before that comes
back, as a new one, at the next sign-in. Once nothing needs attention it is completed, and equipment that needs attention later gets a new one: the
deduplication key says which one is open. Run with the event reminders (services/procurement_officer/event_reminders.py), at the sign-in
(account/routes.py new_notifications), and, for its words only, after what is saved in the panels (refresh).
"""
from collections import namedtuple

from flask import current_app
from sqlalchemy import func, or_

from database.connection import db
from database.models import ItAsset, Notification
from services.lab_custodian import equipment_disposal, it_assets, laboratories, serviceable_life_reminders
from services.shared import notification_service, page_cache

TRIGGER, REFERENCE_TYPE, REFERENCE_ID = "EQUIPMENT_CONDITION", "EQUIPMENT_CONDITION", 1  # about all of them, not one record
OPEN, DONE, REPLACED = "ATTENTION:OPEN", "ATTENTION:DONE", "ATTENTION:REPLACED"  # the keys of the one in use and of those before
FOLLOW_UP = "Assessment is required. This reminder remains until the condition and status are updated."

Entry = namedtuple("Entry", "asset lab station issues")  # an item, or a PC with [(component, status)]; asset: None for a PC without a record


def entries():
    """Everything that needs attention, laboratory by laboratory, then what is in none. Read once for a page."""
    return page_cache.once("equipment_attention", _entries)


def _entries():
    labs, found, seen = laboratories.with_stations(), [], set()
    bad = {asset.asset_id: asset for asset in ItAsset.query.filter(equipment_disposal.in_use(), or_(*(
        func.lower(ItAsset.condition).contains(word) for word in ("repair", *it_assets._UNSERVICEABLE_WORDS))))
        if it_assets.condition_state(asset.condition) > 1}
    for lab in labs:
        components = laboratories.components_of(lab)
        for station in lab.stations:
            here = laboratories.slots_of(station)
            unit = here.get(laboratories.UNIT)
            # a component with a record of its own is listed as that item
            issues = laboratories.part_issues(station, [(key, laboratories.tidy_heading(label)) for key, label in components if key not in here and (
                key != laboratories.UNIT)]) if components and not laboratories.vacant(station) else []
            if issues or unit is not None and unit.asset_id in bad:
                found.append(Entry(unit, lab, station, issues))
                seen.add(unit.asset_id if unit is not None else None)
            for asset in station.assets:
                if asset is not unit and asset.asset_id in bad:
                    found.append(Entry(asset, lab, station, []))
                    seen.add(asset.asset_id)
    others = [asset for id_, asset in bad.items() if id_ not in seen]
    return found + [Entry(asset, None, None, []) for asset in sorted(others, key=lambda a: ((a.location or "~").lower(), a.property_number.lower()))]


def pcs_with_issues():
    """{laboratory id: how many of its PCs need attention, for their condition or for a component}."""
    found = {}
    for entry in entries():
        if entry.lab is not None and (entry.asset is None or laboratories.slots_of(entry.station).get(laboratories.UNIT) is entry.asset):
            found.setdefault(entry.lab.lab_id, set()).add(entry.station.station_id)
    return {lab_id: len(stations) for lab_id, stations in found.items()}


def counts(found):
    """[(what, how many)] of the entries; a PC can count for its condition and for its components. None that is 0."""
    state = lambda entry: it_assets.condition_state(entry.asset.condition) if entry.asset is not None else 0
    missing = sum(any(status == laboratories.MISSING for _, status in entry.issues) for entry in found)
    broken = sum(any(status != laboratories.MISSING for _, status in entry.issues) for entry in found)
    return [(what, count) for what, count in (
        ("For repair", sum(state(entry) == 2 for entry in found)), ("Unserviceable", sum(state(entry) == 3 for entry in found)),
        ("PCs with missing components", missing), ("PCs with defective components", broken)) if count]


def _items(count):
    return f"{count:,} equipment item{'s' if count != 1 else ''}"


def text(found):
    """(title, message) of the notification."""
    told = []
    for what, count in counts(found):
        words = what if what.startswith("PC") else what.lower()
        told.append(f"{count:,} {words.replace('PCs', 'PC', 1) if count == 1 else words}")
    return (f"Equipment requiring attention: {len(found):,} item{'s' if len(found) != 1 else ''}",
            f"{_items(len(found))} {'requires' if len(found) == 1 else 'require'} attention: {', '.join(told)}. {FOLLOW_UP}")


def popup(found):
    """The pop-up (services/shared/notification_popups.py), in the layout of the others."""
    short = {"PCs with missing components": "Missing parts", "PCs with defective components": "Defective parts"}
    return {"heading": "Equipment requiring attention", "body": FOLLOW_UP,
            "rows": [["Items affected", f"{len(found):,}"], *(
                [short[what], f"{count:,} PC{'s' if count != 1 else ''}"] if what in short else [what, f"{count:,}"] for what, count in counts(found))]}


def create_notifications(new=True, signing_in=None):
    """Bring the notification up to date: its words, and whether it is completed. new: raise it when there is none yet. signing_in: the id of the user
    who signs in; the one they deleted is replaced. Returns how many were created."""
    people, N = serviceable_life_reminders.custodian_ids(), Notification
    if not people:
        return 0
    page_cache.forget()
    found, created, changed = entries(), 0, False
    for item in N.query.filter(N.event_trigger == TRIGGER, N.deduplication_key.startswith(OPEN + ":", autoescape=True)):
        if not found or item.is_deleted and item.recipient_user_id == signing_in:
            item.deduplication_key, changed = f"{REPLACED if found else DONE}:{item.notification_id}", True
        elif not item.is_deleted and (item.title, item.message) != text(found):
            (item.title, item.message), changed = text(found), True
    if found and new:
        db.session.flush()
        created = len(notification_service._notify(people, TRIGGER, *text(found), reference_type=REFERENCE_TYPE, reference_id=REFERENCE_ID, dedup_key=OPEN))
    if created or changed:
        db.session.commit()
    return created


def is_open(item):
    return (item.deduplication_key or "").startswith(OPEN + ":")


def _run(user, **how):
    if not serviceable_life_reminders.is_custodian(user):
        return
    try:
        create_notifications(**how)
    except Exception:  # noqa: BLE001 - a failed check must not break the page
        db.session.rollback()
        current_app.logger.exception("Could not check the equipment that needs attention")


def check_at_sign_in(user):
    """The Laboratory Custodian's first look at the pop-ups after signing in: bring the notification up to date first."""
    _run(user, signing_in=user.id)


def refresh(user):
    """The notification follows what was just saved. A new one waits for the next sign-in or check."""
    _run(user, new=False)
