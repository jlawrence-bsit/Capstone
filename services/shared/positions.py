"""Registration positions: single source of truth for the registration form and colour coding."""
import re

from flask import current_app, g
from sqlalchemy import func

from config import DEFAULT_POSITION_COLORS, POSITIONS
from database.connection import db
from database.models import RegistrationPosition, User, UserAccountStatus

HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
FALLBACK_COLOR = "#475569"

# Limits of a position color. positions.js checks the same ones while a color is being chosen.
MIN_CONTRAST = 3.0  # against white
MIN_DISTANCE = 60   # between two positions (Euclidean RGB distance)

# The sidebar of each position: (section, ((icon, page), ...)). Registration Positions shows it as a small preview. The
# sidebars themselves are in templates/<role>/base.html; tests/test_position_preview.py checks that both are the same.
_ACCOUNT = ("Account", (("bell", "Notifications"), ("user", "My Profile")))
NAVIGATION = {
    "Laboratory Custodian": (
        ("Inventory", (("monitor", "IT Equipment Management"), ("building", "Laboratory Management"), ("wrench", "IT Maintenance"),
                       ("package-x", "Equipment Disposal"))),
        ("Records", (("clipboard-list", "Activity Logs"), ("clock", "Maintenance History"), ("move", "Transfer Report"),
                     ("file-text", "Inventory Report"), ("transfer", "Import & Export History"), ("archive", "Archive"))),
        _ACCOUNT,
    ),
    "Supply and Property Officer": (
        ("Supply and Property", (("package-check", "Delivery and Acquisition"), ("boxes", "Property and MOOE"),
                                 ("office-supplies", "Common-Use Supplies"), ("users", "Supply Distribution"))),
        ("Records", (("clipboard-list", "Activity Logs"), ("transfer", "Import & Export History"), ("archive", "Archive"))),
        _ACCOUNT,
    ),
    "Procurement Officer": (
        ("Procurement", (("calendar-days", "Program & Activity Schedule"), ("file-text", "Proposal Management"))),
        ("Records", (("clipboard-list", "Activity Logs"), ("transfer", "Import & Export History"), ("archive", "Archive"))),
        _ACCOUNT,
    ),
}
NOT_OPEN = ("Supply Distribution",)  # shown in the sidebar, but it cannot be opened yet


def navigation(name, procurement_transfers=True):
    """The sidebar of a position, as its users see it now. A position without its own pages has the general one."""
    sections = NAVIGATION.get(name, (("", (("layout-dashboard", "Dashboard"), ("user", "My Profile"))),))
    hidden = "Import & Export History" if name == "Procurement Officer" and not procurement_transfers else None
    return [(section, [(icon, page) for icon, page in pages if page != hidden]) for section, pages in sections]

# The two administrative roles are not registration positions, but the Activity Logs and Security Monitoring
# colour-code them alongside the positions. A registration position of the same name would take precedence.
ROLE_COLORS = {"administrator": "#1d4ed8", "super administrator": "#7c2d12"}


def ensure_default_positions():
    """Seed the three built-in positions when the table is empty (fresh install)."""
    if RegistrationPosition.query.count():
        return
    for order, name in enumerate(POSITIONS, start=1):
        db.session.add(RegistrationPosition(name=name, color=DEFAULT_POSITION_COLORS.get(name, FALLBACK_COLOR), sort_order=order))
    db.session.commit()


def active_position_names():
    """Every position is offered on the registration form; administrators only choose colours.
    (registration_positions.is_active is retained in the table but no longer used.)"""
    rows = (
        RegistrationPosition.query
        .order_by(RegistrationPosition.sort_order, func.lower(RegistrationPosition.name))
        .all()
    )
    return [row.name for row in rows] or list(current_app.config["POSITIONS"])


def color_map():
    """{lowercase name: colour} for every position, active or not, cached for the request."""
    if "position_colors" not in g:
        g.position_colors = {
            row.name.lower(): row.color
            for row in RegistrationPosition.query.with_entities(RegistrationPosition.name, RegistrationPosition.color)
        }
    return g.position_colors


def position_color(name):
    key = (name or "").strip().lower()
    return color_map().get(key) or ROLE_COLORS.get(key, FALLBACK_COLOR)


def role_name(user):
    """The label a user is colour-coded by: their administrative role, or their registration position."""
    if user is None:
        return ""
    if getattr(user, "account_role", "") == "SUPER_ADMINISTRATOR":
        return "Super Administrator"
    if getattr(user, "account_role", "") == "ADMINISTRATOR":
        return "Administrator"
    return (user.position or "").strip()


def page_primary(user):
    """The primary colour for a signed-in user's pages: their position's colour, or None to use the system theme.
    Administrators and the Super Administrator are not registration positions and keep the system colour."""
    if not getattr(user, "is_authenticated", False) or user.is_admin or user.is_super_admin:
        return None
    color = color_map().get((user.position or "").strip().lower())
    return color if valid_color(color) else None


def usage_by_status(accounts):
    """{lowercase position: {account status: number of accounts}} of `accounts`, a User query."""
    rows = (
        accounts.join(UserAccountStatus, UserAccountStatus.user_id == User.id)
        .with_entities(func.lower(User.position), UserAccountStatus.account_status, func.count(User.id))
        .group_by(func.lower(User.position), UserAccountStatus.account_status)
        .all()
    )
    usage = {}
    for position, status, total in rows:
        usage.setdefault(position or "", {})[status] = total
    return usage


def valid_color(value):
    return bool(value and HEX_COLOR.match(value))


# ------------------------------------------------------------------ colour rules
def _rgb(value):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def contrast_with_white(value):
    """WCAG contrast ratio of a colour against white."""
    def channel(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in _rgb(value))
    luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return 1.05 / (luminance + 0.05)


def colors_similar(first, second, threshold=MIN_DISTANCE):
    """True when two colours are too close to tell apart at a glance (Euclidean RGB distance)."""
    a, b = _rgb(first), _rgb(second)
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5 < threshold


def color_problem(value, others):
    """Return a user-presentable problem with a proposed color, or None when it is acceptable.
    `others` is the (name, color) of every other position, as they will be once saved."""
    if not valid_color(value):
        return "Choose a valid color."
    if contrast_with_white(value) < MIN_CONTRAST:
        return "This color is too light to read on white. Choose a darker one."
    for name, color in others:
        if colors_similar(value, color):
            return f"This color is too close to \"{name}\". Each position needs its own color."
    return None


SUGGESTED_COLORS = {
    "#0F766E": "Teal", "#B45309": "Orange", "#1D4ED8": "Blue", "#7C3AED": "Violet", "#BE123C": "Red",
    "#15803D": "Green", "#0E7490": "Cyan", "#A16207": "Gold", "#9D174D": "Magenta", "#4338CA": "Indigo",
}


def suggest_color():
    existing = [row.color for row in RegistrationPosition.query.all()]
    for candidate in SUGGESTED_COLORS:
        if not any(colors_similar(candidate, other) for other in existing):
            return candidate
    return "#475569"
