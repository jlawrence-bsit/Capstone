"""Readable presentation of Activity Log entries.

The audit table (admin_activity_logs) is never changed: this module only turns a stored row (its action code and
raw remarks) into a clear, professional sentence when the row is displayed or exported. Every Activity Log page,
its exports and the dashboard activity lists use it, so the same entry reads the same everywhere.

Conventions:
  * Details are full sentences that start with a past-tense verb ("Created event ...", "Moved proposal ...").
  * Records are named with the IDs shown in the rest of the system: "Event ID EVT-2026-0001", "PROP ID 2026-0001".
  * Dates read "Dec 14, 2026"; timestamps are shown in Philippine time (Asia/Manila).
  * When a stored remark does not match a known pattern, it is shown tidied rather than hidden, so no audit
    information is ever lost from view.
"""
import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

MANILA = ZoneInfo("Asia/Manila")

STATUS_WORDS = {
    "APPROVED": "Approved", "PENDING": "Pending", "REJECTED": "Rejected",
    "SUSPENDED": "Suspended", "DEACTIVATED": "Deactivated",
}

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


# ------------------------------------------------------------------ dates
def short_date(value):
    """date or datetime -> 'Dec 14, 2026' (datetimes in Manila time)."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        value = _manila(value)
    return f"{_MONTHS[value.month - 1]} {value.day}, {value.year}"


def short_time(value):
    """datetime -> '08:05:42 AM' in Manila time."""
    if value is None:
        return ""
    return _manila(value).strftime("%I:%M:%S %p")


def timestamp(value):
    """datetime -> 'Dec 14, 2026 08:05:42 AM' in Manila time (exports)."""
    if value is None:
        return ""
    return f"{short_date(value)} {short_time(value)}"


def friendly_datetime(value):
    """datetime -> 'Dec 12, 2026 at 8:38 PM' in Manila time (detail pages)."""
    if value is None:
        return ""
    local = _manila(value)
    return f"{short_date(local)} at {local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"


def _manila(value):
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(MANILA)


def _tidy_dates(text):
    """ISO dates and zero-padded days inside stored text -> 'Dec 14, 2026'."""
    text = re.sub(
        r"\b(\d{4})-(\d{2})-(\d{2})\b",
        lambda m: short_date(date(int(m[1]), int(m[2]), int(m[3]))),
        text,
    )
    return re.sub(r"\b(" + "|".join(_MONTHS) + r") 0(\d), (\d{4})\b", r"\1 \2, \3", text)


# ------------------------------------------------------------------ wording helpers
def _count(number, word, plural=None):
    number = int(str(number).replace(",", ""))
    return f"{number:,} {word if number == 1 else (plural or word + 's')}"


def _quote(text):
    text = (text or "").strip().strip("'\"“”")
    return f"“{text}”"


def _sentence(text):
    text = _tidy_dates(" ".join((text or "").split()))
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def _event(code, title=None):
    return f"event {_quote(title)} (Event ID {code})" if title else f"the event with Event ID {code}"


def _po(code):
    return f"proposal PROP ID {code}"


def _offset_words(offset):
    if offset == 0:
        return "on the deadline"
    days = _count(abs(offset), "day")
    return f"{days} {'before' if offset < 0 else 'after'} the deadline"


def _reminders(listing):
    """'[-3, 0]' -> '3 days before the deadline and on the deadline'; '[]' -> 'none'."""
    offsets = [int(x) for x in re.findall(r"-?\d+", listing or "")]
    if not offsets:
        return "none"
    words = [_offset_words(o) for o in offsets]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _join(items):
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _person(user):
    if user is None:
        return "the account"
    name = getattr(user, "full_name", None) or getattr(user, "email", None)
    return name or "the account"


_AREAS = {
    "procurement-officer": "Procurement Officer",
    "property-officer": "Property Officer",
    "admin": "Administrator",
    "super-admin": "Super Administrator",
    "account": "My Profile",
}


def _page(path):
    """'/property-officer/delivery-status' -> 'Property Officer › Delivery Status'."""
    parts = [p for p in (path or "").split("?")[0].split("/") if p and not p.isdigit()]
    if not parts:
        return "the requested page"
    area = _AREAS.get(parts[0], parts[0].replace("-", " ").title())
    rest = " › ".join(p.replace("-", " ").replace("_", " ").title() for p in parts[1:])
    return f"{area} › {rest}" if rest else area


# ------------------------------------------------------------------ one function per kind of entry
def _event_created(r, _t):
    m = re.match(r"Event (\S+): (.*); (.+?); deadline (\S+); (\d+) reminder", r)
    if not m:
        return None
    code, title, period, deadline, reminders = m.groups()
    tail = "no reminders" if reminders == "0" else _count(reminders, "reminder")
    return (f"Created {_event(code, title)} for {period}, with a proposal submission deadline of "
            f"{deadline} and {tail}.")


_CHANGE_PATTERNS = (
    (r"title '(.*)' -> '(.*)'", lambda a, b: f"changed the title from {_quote(a)} to {_quote(b)}"),
    (r"description updated", lambda: "updated the description"),
    (r"period (.+) -> (.+)", lambda a, b: f"changed the event period from {a} to {b}"),
    (r"lead time (\S+) -> (\S+) days", lambda a, b: f"changed the proposal lead time from {_lead(a)} to {_lead(b)}"),
    (r"reminders (\[.*\]) -> (\[.*\])", lambda a, b: f"changed the reminders from {_reminders(a)} to {_reminders(b)}"),
)


def _lead(value):
    return "not set" if value in ("None", "") else _count(value, "day")


def _event_updated(r, _t):
    m = re.match(r"Event (\S+): (.*)", r)
    if not m:
        return None
    code, rest = m.groups()
    changes = []
    for part in [p.strip() for p in rest.split("; ") if p.strip()]:
        for pattern, render in _CHANGE_PATTERNS:
            hit = re.fullmatch(pattern, part)
            if hit:
                changes.append(render(*hit.groups()))
                break
        else:
            changes.append(part)
    return f"Updated {_event(code)}: {_join(changes)}."


def _po_ids_updated(r, _t):  # entries from when PO IDs were typed in
    m = re.match(r"Event (\S+): (?:added ([^;]+))?(?:; )?(?:removed (.+))?$", r)
    if not m or not (m[2] or m[3]):
        return None
    parts = []
    if m[2]:
        parts.append(f"added PROP ID {m[2]}")
    if m[3]:
        parts.append(f"removed PROP ID {m[3]}")
    return f"Updated {_event(m[1])}: {_join(parts)}."


def _documents_added(r, _t):
    m = re.match(r"Event (\S+): (.+)", r)
    if not m:
        return None
    code, names = m.groups()
    files = [n.strip() for n in names.split(", ") if n.strip()]
    if len(files) == 1:
        return f"Uploaded the document {_quote(files[0])} to {_event(code)}."
    return f"Uploaded {_count(len(files), 'document')} to {_event(code)}: {', '.join(files)}."


def _document_removed(r, _t):
    m = re.match(r"Event (\S+): (.+)", r)
    return m and f"Deleted the document {_quote(m[2])} from {_event(m[1])}."


def _event_submitted(r, _t):
    m = re.match(r"Event (\S+): (.*); (\d+) PO ID", r)  # entries from when PO IDs were typed in
    if m:
        return f"Submitted the proposal for {_event(m[1], m[2])} with {_count(m[3], 'PROP ID')}."
    m = re.match(r"Event (\S+): (.*); (\d+) document", r)
    return m and f"Submitted the proposal for {_event(m[1], m[2])} with {_count(m[3], 'document')}."


def _proposal_created(r, _t):
    m = re.match(r"(?:PROP ID|PO) (\S+) created from Event (\S+): (.*?)(?: \(document \d+\))?; office (.+)", r)
    return m and (f"Created {_po(m[1])} from the submitted {_event(m[2], m[3])} and assigned it to "
                  f"{m[4]}.")


def _proposal_office(r, _t):
    m = re.match(r"(?:PROP ID|PO) (\S+) office: (.+) -> (.+)", r)
    return m and f"Moved {_po(m[1])} from {m[2]} to {m[3]}."


def _event_archive(verb, place):
    def render(r, _t):
        m = re.match(r"Event (\S+): (.*?)(?:; (\d+) proposal\(s\)(?: and (\d+) document\(s\))? \w+ with it)?$", r)
        if not m:
            return None
        code, title, proposals, documents = m.groups()
        text = f"{verb} {_event(code, title)}{place}"
        extras = []
        if proposals and proposals != "0":
            extras.append(_count(proposals, "proposal"))
        if documents and documents != "0":
            extras.append(_count(documents, "document"))
        if extras:
            text += f", together with {_join(extras)}"
        return text + "."
    return render


def _proposal_archive(verb, place):
    def render(r, _t):
        m = re.match(r"(?:PROP ID|PO) (\S+)(?: \(with Event (\S+)\))?$", r)
        if not m:
            return None
        text = f"{verb} {_po(m[1])}{place}"
        if m[2]:
            text += f" as part of {_event(m[2])}"
        return text + "."
    return render


def _notification_archive(verb, place):
    def render(r, _t):
        m = re.match(r"Notification \"(.*)\"$", r)
        if m:
            return f"{verb} the notification {_quote(m[1])}{place}."
        m = re.match(r"(\d+) read notification\(s\) moved to the Archive", r)
        if m:
            return f"Moved {_count(m[1], 'read notification')} to the Archive."
        return None
    return render


def _delivery(verb):
    def render(r, _t):
        m = re.match(r"(\w+) \"(.*)\": ([\d,]+) ?(.*?), (.+?) / (.+)$", r)
        if m:
            kind, name, qty, unit, stage, status = m.groups()
            amount = f"{qty} {unit}".strip()
            if verb == "Added":
                return (f"Added the {kind.lower()} item {_quote(name)} (quantity: {amount}) to the {stage} stage "
                        f"with the status {_quote(status)}.")
            return (f"Updated the {kind.lower()} item {_quote(name)} (quantity: {amount}); it is now in the "
                    f"{stage} stage with the status {_quote(status)}.")
        m = re.match(r"(\w+) \"(.*)\" \((.+)\)$", r)
        if m:
            return f"Deleted the {m[1].lower()} item {_quote(m[2])} from the {m[3]} stage."
        # Newer entries are already written as sentences (services/delivery.py).
        return r if r.startswith(("Added ", "Updated ", "Deleted ")) else None
    return render


def _signed_in(r, _t):
    if not r:
        return "Signed in to the system."
    if r.startswith("Restored from remember me"):
        return "Signed in automatically from a saved “Remember me” session."
    method = "with Google" if r.startswith("Google") else "with email and password"
    extra = ", with “Remember me” enabled" if "remember me" in r else ""
    return f"Signed in {method}{extra}."


def _failed_sign_in(r, _t):
    m = re.match(r"Failed sign-in for (.*)", r)
    return m and f"Unsuccessful sign-in attempt for {m[1] or 'an unknown account'}."


def _blocked(r, _t):
    m = re.match(r"Sign-in refused: account is (\w+)", r)
    return m and f"Sign-in was refused because the account is {STATUS_WORDS.get(m[1], m[1]).lower()}."


def _access_denied(r, _t):
    m = re.match(r"(GET|POST|PUT|PATCH|DELETE) (\S+)", r)
    if not m:
        return None
    what = "open" if m[1] == "GET" else "perform an action on"
    return f"Attempted to {what} the {_page(m[2])} page without permission."


def _status_change(r, target):
    m = re.match(r"(\w+) -> (\w+)(?:: (.*))?$", r, re.S)
    if not m:
        return None
    old, new, reason = m.groups()
    text = (f"Changed the account status of {_person(target)} from {STATUS_WORDS.get(old, old.title())} "
            f"to {STATUS_WORDS.get(new, new.title())}.")
    return text + (f" Reason: {_sentence(reason)}" if reason else "")


def _rejected(r, target):
    text = f"Rejected the registration of {_person(target)}."
    return text + (f" Reason: {_sentence(r)}" if r else "")


def _system_name(r, _t):
    m = re.match(r"(.*) -> (.*)", r)
    if not m:
        return None
    new = "the default name" if m[2] == "default" else _quote(m[2])
    old = "the default name" if m[1] in ("None", "", "default") else _quote(m[1])
    return f"Changed the system name from {old} to {new}."


def _theme(r, _t):
    m = re.match(r"Primary: (\S+); Accent: (\S+)", r)
    return m and f"Updated the system colors: primary {m[1]}, accent {m[2]}."


def _position_updated(r, _t):
    m = re.match(r"(.*): colou?r (\S+) -> (\S+)", r)
    return m and f"Changed the color of the {_quote(m[1])} position from {m[2]} to {m[3]}."


def _office(verb):
    def render(r, _t):
        m = re.match(r"Office(?: added| renamed)?: (.+?)(?: -> (.+))?$", r)
        if not m:
            return None
        if m[2]:
            return f"Renamed the office {_quote(m[1])} to {_quote(m[2])}."
        return f"{verb} the office {_quote(m[1])}."
    return render


def _terms_draft(r, _t):
    m = re.search(r"Current published version: (\S+)", r)
    if not m:
        return None
    version = m[1].rstrip(".")
    tail = "No version has been published yet." if version == "None" else f"The published version is still version {version}."
    return f"Saved a draft of the Terms and Conditions. {tail}"


def _report(r, _t):
    m = re.match(r"(.*) \((\w+)\), (\d+) record", r)
    return m and f"Exported the {m[1]} as {m[2]} ({_count(m[3], 'record')})."


def _backup_created(r, _t):
    m = re.match(r"(\S+) \((\d+) rows, (\d+) files\)", r)
    return m and f"Created the backup {_quote(m[1])} ({_count(m[2], 'record')}, {_count(m[3], 'file')})."


def _backup_file(verb):
    return lambda r, _t: r and f"{verb} the backup {_quote(r)}."


def _backup_failed(r, _t):
    for pattern, render in (
        (r"Backup creation failed: (\w+)", lambda m: f"The backup could not be created ({m[1]})."),
        (r"Recovery refused: wrong password \((.+)\)",
         lambda m: f"Database recovery from {_quote(m[1])} was refused: the password was incorrect."),
        (r"Recovery refused \((.+?)\): (.+)", lambda m: f"Database recovery from {_quote(m[1])} was refused: {m[2]}"),
        (r"Recovery failed \((.+?)\): (\w+)", lambda m: f"Database recovery from {_quote(m[1])} failed ({m[2]})."),
    ):
        m = re.match(pattern, r)
        if m:
            return render(m)
    return None


def _restored(r, _t):
    m = re.match(r"Restored (\S+): (\d+) rows, (\d+) files\. Safety copy: (\S+)", r)
    return m and (f"Restored the database from {_quote(m[1])} ({_count(m[2], 'record')}, {_count(m[3], 'file')}). "
                  f"A safety copy was saved as {_quote(m[4])}.")


def _profile_updated(r, _t):
    m = re.match(r"Name updated: (.*)", r)
    return m and f"Updated the account name ({_join([f.strip() for f in m[1].split(',')])})."


def _code_sent(r, _t):
    m = re.match(r"Code requested to confirm a new (.+)", r)
    return m and f"Requested a verification code to confirm a new {m[1]}."


def _contact_changed(r, _t):
    m = re.match(r"(.+?) changed from (.*) to (.*?)(?: \(verified by code\))?$", r)
    if not m:
        return None
    old = "none" if m[2] in ("none", "") else m[2]
    return f"Changed the {m[1].lower()} from {old} to {m[3]} after confirming it with a verification code."


def _change_failed(r, _t):
    m = re.match(r"Incorrect or expired code for a new (.+)", r)
    if m:
        return f"The {m[1]} change was not completed: the verification code was incorrect or expired."
    m = re.match(r"(.+?) change refused: wrong password", r)
    if m:
        return f"The {m[1].lower()} change was refused: the current password was incorrect."
    return None


def _password_changed(r, _t):
    forced = "required at first sign-in" in (r or "")
    return "Changed the account password" + (", as required at first sign-in." if forced else ".")


def _registration_contact(r, _t):
    m = re.match(r"(.+?) changed; verification restarted", r)
    return m and f"Changed the {m[1].lower()} during registration; verification was restarted."


def _generic_request(r, _t):
    """Entries recorded automatically for a request: 'POST /path (selector)'."""
    m = re.match(r"(GET|POST|PUT|PATCH|DELETE) (\S+)(?: \((.+)\))?$", r)
    if not m:
        return None
    text = f"Performed an action on the {_page(m[2])} page"
    if m[3]:
        text += f" ({m[3].replace('_', ' ').replace('-', ' ')})"
    return text + "."


FIXED = {
    "LOGOUT": "Signed out of the system.",
    "CERTIFICATE_VERIFIED": "Verified the appointment certificate of {target}.",
    "CERTIFICATE_REJECTED": "Rejected the appointment certificate of {target}.",
    "ACCOUNT_APPROVED": "Approved the registration of {target} after verifying the email address, mobile number and appointment certificate.",
    "PASSWORD_RESET_COMPLETED": "Reset the account password through the Forgot Password process.",
    "EMAIL_VERIFIED": "Verified the email address during registration.",
    "MOBILE_VERIFIED": "Verified the mobile number during registration.",
    "SYSTEM_THEME_RESET": "Restored the system colors to the default CCSFP theme.",
    "SYSTEM_LOGO_UPDATED": "Uploaded a new system logo.",
    "SYSTEM_LOGO_RESET": "Restored the default CCSFP system logo.",
    "LOGIN_BACKGROUND_UPDATED": "Uploaded a new background image for the sign-in pages.",
    "LOGIN_BACKGROUND_RESET": "Restored the default background image of the sign-in pages.",
    "ACCOUNT_CANCEL_CHANGE": "Cancelled a pending email address or mobile number change.",
    "SUPERADMIN_MARK_ALERTS_READ": "Marked the security alerts as read.",
    "PROCUREMENT_MARK_NOTIFICATION": "Marked a notification as read.",
    "PROCUREMENT_OPEN_NOTIFICATION": "Opened a notification.",
    "ADMIN_MARK_NOTIFICATION": "Marked a notification as read.",
    "ADMIN_OPEN_NOTIFICATION": "Opened a notification.",
    "ADMIN_DELETE_NOTIFICATION": "Deleted a notification.",
}

_BULK_NOTIFICATION_ACTIONS = {
    "read all": "Marked all notifications as read.",
    "delete read": "Deleted all read notifications.",
}


def _bulk_notifications(r, _t):
    m = re.search(r"\((.+)\)$", r)
    choice = (m[1] if m else "").replace("_", " ").replace("-", " ").strip().lower()
    return _BULK_NOTIFICATION_ACTIONS.get(choice, "Updated the selected notifications.")

RENDERERS = {
    "PROCUREMENT_EVENT_CREATED": _event_created,
    "PROCUREMENT_EVENT_UPDATED": _event_updated,
    "PROCUREMENT_EVENT_PO_IDS_UPDATED": _po_ids_updated,
    "PROCUREMENT_EVENT_DOCUMENTS_ADDED": _documents_added,
    "PROCUREMENT_EVENT_DOCUMENT_REMOVED": _document_removed,
    "PROCUREMENT_EVENT_SUBMITTED": _event_submitted,
    "PROCUREMENT_PROPOSAL_CREATED": _proposal_created,
    "PROCUREMENT_PROPOSAL_OFFICE_UPDATED": _proposal_office,
    "PROCUREMENT_EVENT_ARCHIVED": _event_archive("Moved", " to the Archive"),
    "PROCUREMENT_EVENT_RESTORED": _event_archive("Restored", " from the Archive"),
    "PROCUREMENT_EVENT_PURGED": _event_archive("Permanently deleted", ""),
    "PROCUREMENT_PROPOSAL_ARCHIVED": _proposal_archive("Moved", " to the Archive"),
    "PROCUREMENT_PROPOSAL_RESTORED": _proposal_archive("Restored", " from the Archive"),
    "PROCUREMENT_PROPOSAL_PURGED": _proposal_archive("Permanently deleted", ""),
    "PROCUREMENT_NOTIFICATION_ARCHIVED": _notification_archive("Moved", " to the Archive"),
    "PROCUREMENT_NOTIFICATION_RESTORED": _notification_archive("Restored", " from the Archive"),
    "PROCUREMENT_NOTIFICATION_PURGED": _notification_archive("Permanently deleted", ""),
    # Written as sentences by services/delivery.py.
    "PROCUREMENT_DELIVERY_RECORD_CREATED": lambda r, _t: r or None,
    "PROCUREMENT_DELIVERY_RECORD_UPDATED": lambda r, _t: r or None,
    "PROCUREMENT_DELIVERY_RECORD_DELETED": lambda r, _t: r or None,
    "PROCUREMENT_DELIVERY_REVERSED": lambda r, _t: r or None,
    # From before supplier records.
    "PROCUREMENT_DELIVERY_ITEM_CREATED": _delivery("Added"),
    "PROCUREMENT_DELIVERY_ITEM_UPDATED": _delivery("Updated"),
    "PROCUREMENT_DELIVERY_ITEM_REMOVED": _delivery("Deleted"),
    "PROCUREMENT_DELIVERY_RECEIVED": lambda r, _t: f"Recorded a delivery for {r}" if r else None,
    "PROCUREMENT_DELIVERY_CONFIRMED": lambda r, _t: f"Confirmed the completed delivery of {r}" if r else None,
    "PROCUREMENT_DELIVERY_CORRECTED": lambda r, _t: r or None,
    "PROCUREMENT_DELIVERY_CORRECTION_REFUSED": lambda r, _t: r or None,
    "LOGIN_SUCCESS": _signed_in,
    "LOGIN_FAILED": _failed_sign_in,
    "LOGIN_BLOCKED": _blocked,
    "ACCESS_DENIED": _access_denied,
    "ACCOUNT_SUSPENDED": _status_change,
    "ACCOUNT_DEACTIVATED": _status_change,
    "ACCOUNT_REACTIVATED": _status_change,
    "ACCOUNT_REJECTED": _rejected,
    "SYSTEM_NAME_UPDATED": _system_name,
    "SYSTEM_THEME_UPDATED": _theme,
    "POSITION_UPDATED": _position_updated,
    "OFFICE_CREATED": _office("Created"),
    "OFFICE_RENAMED": _office("Renamed"),
    "OFFICE_ACTIVATED": _office("Activated"),
    "OFFICE_DEACTIVATED": _office("Deactivated"),
    "TERMS_DRAFT_SAVED": _terms_draft,
    "REPORT_EXPORTED": _report,
    "BACKUP_CREATED": _backup_created,
    "BACKUP_DOWNLOADED": _backup_file("Downloaded"),
    "BACKUP_DELETED": _backup_file("Deleted"),
    "BACKUP_FAILED": _backup_failed,
    "BACKUP_RESTORED": _restored,
    "PROFILE_UPDATED": _profile_updated,
    "PROFILE_EMAIL_CODE_SENT": _code_sent,
    "PROFILE_PHONE_CODE_SENT": _code_sent,
    "PROFILE_EMAIL_CHANGED": _contact_changed,
    "PROFILE_PHONE_CHANGED": _contact_changed,
    "PROFILE_CHANGE_FAILED": _change_failed,
    "PASSWORD_CHANGED": _password_changed,
    "REGISTRATION_SUBMITTED": lambda r, _t: (m := re.match(r"Registered as (.+)", r)) and f"Submitted a registration as {m[1]}.",
    "REGISTRATION_CONTACT_CHANGED": _registration_contact,
    "ADMIN_BULK_NOTIFICATIONS": _bulk_notifications,
    "PROCUREMENT_EVENT_MANAGEMENT": lambda r, _t: "Updated the event settings on the Event Management page.",
}


def describe(action, remarks, target=None):
    """The readable details for one Activity Log entry. Never raises: a remark that cannot be read is shown
    tidied up instead."""
    remarks = (remarks or "").strip()

    try:
        if action in FIXED:
            return FIXED[action].format(target=_person(target))

        render = RENDERERS.get(action)
        text = render(remarks, target) if render else None
        if not text and remarks:
            text = _generic_request(remarks, target)
        if text:
            return _sentence(text)
    except Exception:  # noqa: BLE001 - presentation must never hide or break the log
        pass

    return _sentence(remarks.replace(" -> ", " to "))


def describe_entry(entry, target=None):
    return describe(entry.action, entry.remarks, target)
