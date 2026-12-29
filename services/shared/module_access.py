"""Module Access: each part of the system can be open, view only or closed (Super Administrator)."""
from services.shared import system_controls

OPEN, VIEW, CLOSED = "open", "view", "closed"
STATES = {OPEN: "Open", VIEW: "View only", CLOSED: "Closed"}
MODULES = {
    "procurement": ("Events & Proposals", "Procurement Officer", "calendar-days"),
    "delivery": ("Delivery & Acquisition", "Supply and Property Officer", "package-check"),
    "assets": ("IT Asset Management", "Laboratory Custodian", "monitor"),
    "laboratories": ("Laboratory Management", "Laboratory Custodian", "building"),
    "registration": ("Account Registration", "New users", "users"),
}
# Pages about the person or the system rather than the module stay open.
_OWN_PAGES = ("/procurement-officer/activity", "/procurement-officer/notifications", "/procurement-officer/reminders",
              "/procurement-officer/import-export-history", "/procurement-officer/it-asset-shelf-life")
_PREFIXES = (("/procurement-officer", "procurement"), ("/property-officer", "delivery"), ("/my/it-assets", "assets"), ("/my/maintenance", "assets"),
             ("/my/laboratories", "laboratories"), ("/register", "registration"))


def module_of(path, position=""):
    if path.startswith(_OWN_PAGES):
        return None
    if path.startswith("/my/archive") and position == "Supply and Property Officer":
        return "delivery"
    return next((module for prefix, module in _PREFIXES if path == prefix or path.startswith(prefix + "/")), None)


def state(module):
    """("open", "view" or "closed", the message for its users)."""
    entry = system_controls.get("modules").get(module) or {}
    return entry.get("state", OPEN), entry.get("message", "")


def put(module, new_state, message, by):
    modules = system_controls.get("modules")
    if new_state == OPEN:
        modules.pop(module, None)
    else:
        modules[module] = {"state": new_state, "message": message, "by": by, "at": system_controls.now().isoformat()}
    system_controls.put("modules", modules)
