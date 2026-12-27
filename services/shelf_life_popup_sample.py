"""TEMPORARY: samples of the shelf life reminder, in the pop-ups at sign-in and in the Inbox, to see how they look.

One for each stage: nearing the end, ends this year, and beyond the shelf life. The words come from the real reminder and
follow the Administrator's settings; the asset counts are made up. Nothing is saved in the database: they are kept in
memory, so read, unread and deleted last until the app restarts, and a deleted one does not go to the Archive. Only the
Laboratory Custodian sees them, and only on the computer that runs the app. To remove them, delete this file and the
lines marked TEMPORARY in account/routes.py, records/routes.py and app.py.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from flask import request, url_for

from services import it_assets, notification_urgency, notification_view, shelf_life_reminders as shelf

_kept = {}  # user id -> their samples


def samples(user):
    """The user's samples that were not deleted, newest first."""
    if request.remote_addr not in ("127.0.0.1", "::1") or not shelf.is_custodian(user):
        return []
    if user.id not in _kept:
        on, now = it_assets.today(), datetime.now(timezone.utc)
        this_year = on.year - it_assets.shelf_life_years()  # acquired then: the shelf life ends this year
        _kept[user.id] = made = []
        # Low ids: a pop-up answered with a high one would hold back the real notifications (notification_popup.js).
        for number, (left, count) in enumerate([(max(it_assets.reminder_years(), 1), 24), (0, 12), (-1, 5)], start=1):
            title, message = shelf.text(this_year + left, count, on)
            made.append(SimpleNamespace(
                notification_id=number, event_trigger=shelf.TRIGGER, reference_type=shelf.REFERENCE_TYPE,
                reference_id=this_year + left, title=f"{title} (sample)", message=message, is_read=False, read_at=None,
                created_at=now - timedelta(minutes=number), count=count))
    return list(_kept[user.id])


def find(user, notification_id):
    return next((item for item in samples(user) if item.notification_id == notification_id), None)


def is_sample(item):
    return isinstance(item, SimpleNamespace)


def delete(user, items):
    _kept[user.id] = [item for item in samples(user) if item not in items]


def unread(user):
    return sum(not item.is_read for item in samples(user))


def status(item):
    return notification_urgency.shelf_life_state(item.reference_id, datetime.now(timezone.utc))


def popups(user):
    """As services/notification_popups.py gives the real ones."""
    return [{"id": item.notification_id, "read": item.is_read, "type": "Shelf life reminder (sample)",
             "urgency": status(item)["urgency"]["level"], "view": "View Laboratory Management",
             "url": url_for("records.laboratories"),
             **shelf.popup(item.reference_id, item.count, it_assets.today())} for item in samples(user)]


def add_to_inbox(user, inbox):
    """The samples on top of the first page of the Inbox, following its tab and search."""
    mine = samples(user)
    inbox["has_unread"] = inbox["has_unread"] or any(not item.is_read for item in mine)
    inbox["has_read"] = inbox["has_read"] or any(item.is_read for item in mine)
    words = inbox["q"].lower().split()
    found = [item for item in mine
             if all(word in f"{item.title} {item.message} {notification_view.type_label(item)}".lower() for word in words)]
    inbox["total"] += len(found)
    inbox["unread"] += sum(not item.is_read for item in found)
    if inbox["pagination"].page == 1:
        shown = [item for item in found if not inbox["state"] or item.is_read == (inbox["state"] == "read")]
        inbox["pagination"].items = shown + list(inbox["pagination"].items)
