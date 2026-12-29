"""Terms and Conditions update notice: the pop-up a signed-in user gets when a new version is published.

Every user is asked to review the latest version, whether they were signed in when it was published or not, when:
  * it is an update (version 2 or later: version 1 is the first publication, accepted at registration);
  * the user did not publish it;
  * the user has not acknowledged it yet (accepting it at registration counts: that is the same record).
Nothing has to be sent to anyone: what each user still has to acknowledge follows from the published versions and
their own acknowledgements, so a user who was signed out gets the pop-up on the first page after signing in, and keeps
getting it at every sign-in until they acknowledge it.

Acknowledging stores a terms_and_conditions ACCEPTANCE row for that version, the same record registration makes
(unique per user and version). Signed-in pages ask static/js/terms_notice.js -> account.terms_update every
POLL seconds, so the notice appears without signing out and in again.
"""
from sqlalchemy.exc import IntegrityError

from database.connection import db
from database.models import TermsAndConditionsAcceptance, TermsAndConditionsVersion, utcnow


def latest():
    return TermsAndConditionsVersion.query.order_by(TermsAndConditionsVersion.version_number.desc()).first()


def acknowledged(user, version):
    return db.session.query(
        TermsAndConditionsAcceptance.query.filter_by(accepted_by=user.id, accepted_version_id=version.id).exists()
    ).scalar()


def pending(user):
    """The version the user still has to review, or None."""
    version = latest()
    if version is None or (version.version_number or 0) < 2:
        return None
    if version.published_by == user.id:
        return None
    if acknowledged(user, version):
        return None
    return version


def acknowledge(user, version):
    """Record that the user was told about this version. True if it was recorded now, False if it already was."""
    if acknowledged(user, version):
        return False
    try:
        with db.session.begin_nested():
            db.session.add(TermsAndConditionsAcceptance(
                accepted_by=user.id, accepted_version_id=version.id, accepted_at=utcnow(), content=""))
    except IntegrityError:  # acknowledged at the same moment in another tab
        return False
    return True
