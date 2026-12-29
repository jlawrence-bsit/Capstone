from flask import Blueprint

procurement_bp = Blueprint(
    "procurement",
    __name__,
    url_prefix="/procurement-officer"
)

from . import routes  # noqa: E402,F401
from . import event_schedule  # noqa: E402,F401
from . import activity_and_notifications  # noqa: E402,F401
from . import proposal_management  # noqa: E402,F401
from . import proposal_offices  # noqa: E402,F401
from . import shelf_life  # noqa: E402,F401
from . import excel_files  # noqa: E402,F401
from . import reminder_popups  # noqa: E402,F401
from . import archive  # noqa: E402,F401
