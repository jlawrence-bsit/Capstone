"""TEMPORARY hardcoded accounts for local testing. Remove before deployment.

To remove: delete this file and its two lines in app.py, then delete the users listed below."""
import logging
from urllib.parse import urlsplit

from sqlalchemy.exc import IntegrityError

from config import ADMINISTRATOR_POSITION, ROLE_ADMINISTRATOR, ROLE_OPERATIONAL, STATUS_APPROVED
from database.connection import db
from database.models import User, utcnow

log = logging.getLogger(__name__)

TEMP_PASSWORD = "@test101"

# (email, first name, last name, position, account role)
TEMP_ACCOUNTS = (
    ("admin@gmail.com", "Test", "Administrator", ADMINISTRATOR_POSITION, ROLE_ADMINISTRATOR),
    ("labcustodian@gmail.com", "Lab", "Custodian", "Laboratory Custodian", ROLE_OPERATIONAL),
    ("propertymanager@gmail.com", "Property", "Manager", "Supply and Property Officer", ROLE_OPERATIONAL),
    ("procurement@gmail.com", "Procurement", "Officer", "Procurement Officer", ROLE_OPERATIONAL),
)


def ensure_temp_accounts(app):
    """Create the missing test accounts. Existing accounts are never changed, and nothing is
    created unless APP_BASE_URL points to this computer."""
    if urlsplit(app.config["APP_BASE_URL"]).hostname not in ("localhost", "127.0.0.1"):
        return

    for email, first_name, last_name, position, role in TEMP_ACCOUNTS:
        if User.query.filter(db.func.lower(User.email) == email).first():
            continue

        account = User(
            first_name=first_name,
            last_name=last_name,
            email=email,
            position=position,
            account_role=role,
            account_status=STATUS_APPROVED,
        )
        account.set_password(TEMP_PASSWORD)
        account.email_verified_at = utcnow()
        db.session.add(account)

        try:
            db.session.commit()
            log.warning("Temporary test account created: %s", position)
        except IntegrityError:  # another process created it at the same moment
            db.session.rollback()
