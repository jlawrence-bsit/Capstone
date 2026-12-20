from flask import Blueprint

procurement_bp = Blueprint(
    "procurement",
    __name__,
    url_prefix="/procurement-officer"
)

from . import routes  # noqa: E402,F401
from . import schedule  # noqa: E402,F401
from . import activity  # noqa: E402,F401
from . import proposals  # noqa: E402,F401
from . import delivery  # noqa: E402,F401
from . import sheets  # noqa: E402,F401
from . import reminders  # noqa: E402,F401
from . import archive  # noqa: E402,F401
