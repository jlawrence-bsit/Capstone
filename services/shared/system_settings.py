"""The saved settings of the system (the one row of system_color), read once for each page."""
from flask import g, has_app_context

from database.connection import db
from database.models import SystemColor


def system_settings():
    """The row, or None. SQLAlchemy forgets a row nothing holds on to and asks the database again each time, so it is kept
    for the rest of the request. A change saved in the request is seen: the row is read again after a commit."""
    row = db.session.get(SystemColor, 1)
    if has_app_context():
        g._system_settings = row
    return row
