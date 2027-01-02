"""Readable presentation of Activity Log entries.

The audit table (admin_activity_logs) is never changed: this module only turns a stored row (its action code and
raw remarks) into a clear, professional sentence when the row is displayed or exported. Every Activity Log page,
its exports and the dashboard activity lists use it, so the same entry reads the same everywhere.

Conventions:
  * Details are formal, complete statements about the record: what it is, then what was done to it ("Proposal
    No. 2026-0001 was forwarded from CCSFP to Budget Office."). Who did it is in its own column.
  * Records are named with the IDs shown in the rest of the system: "Event ID 2026-EVT-01", "Proposal No. 2026-0001".
  * Dates read "Dec 14, 2026"; timestamps are shown in Philippine time (Asia/Manila).
  * When a stored remark does not match a known pattern, it is shown tidied rather than hidden, so no audit
    information is ever lost from view.
"""
import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from services.shared import event_ids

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


def _day_word(day):
    age = (datetime.now(MANILA).date() - day).days
    return {0: "Today", 1: "Yesterday"}.get(age)


def day_heading(value):
    """datetime -> 'Today, Dec 17, 2026' or 'Monday, Dec 14, 2026' in Manila time (a day's group in a log)."""
    if value is None:
        return ""
    local = _manila(value)
    return f"{_day_word(local.date()) or local.strftime('%A')}, {short_date(local)}"


def short_when(value):
    """datetime -> 'Today, 4:51 PM' or 'Dec 14, 4:51 PM' in Manila time (dashboards); older years keep the year."""
    if value is None:
        return ""
    local = _manila(value)
    day = _day_word(local.date()) or short_date(local).replace(f", {datetime.now(MANILA).year}", "")
    return f"{day}, {friendly_datetime(local).rsplit(' at ', 1)[1]}"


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


def _were(number):
    return "was" if int(str(number).replace(",", "")) == 1 else "were"


def _event(code, title=None):
    return f"the event {_quote(title)} (Event ID {code})" if title else f"Event ID {code}"


def _po(code):
    return f"Proposal No. {code}"


def proposal_label(text):
    """A saved text about a proposal, with its label and Event IDs as the system writes them now: older ones say "PROP NO."
    or "PROP ID", and EVT-2026-0001.
    Only the first one: what follows can be the name of a file, which stays as it is."""
    text = event_ids.current(text)
    if text and text.endswith(" in Asset Maintenance."):  # a maintenance reminder from before the page was renamed
        text = text.removesuffix("Asset Maintenance.") + "IT Maintenance."
    return re.sub(r"\bPROP (?:ID|NO\.)", "Proposal No.", text, count=1)


def _curly(text):
    """Straight double quotes around a name -> curly ones."""
    return re.sub(r'"([^"]*)"', r"“\1”", text or "")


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


def _account(user):
    return "the account" if user is None else f"the account of {_person(user)}"


def _page(path):
    """'/property-officer/common-use-supplies' -> 'Property Officer › Common Use Supplies'."""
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
    return (f"{_event(code, title)} was created and scheduled for {period}, with a proposal submission deadline of "
            f"{deadline} and {tail}.")


_CHANGE_PATTERNS = (
    (r"title '(.*)' -> '(.*)'", lambda a, b: f"the title was changed from {_quote(a)} to {_quote(b)}"),
    (r"description updated", lambda: "the description was revised"),
    (r"period (.+) -> (.+)", lambda a, b: f"the event period was changed from {a} to {b}"),
    (r"lead time (\S+) -> (\S+) days", lambda a, b: f"the proposal lead time was changed from {_lead(a)} to {_lead(b)}"),
    (r"reminders (\[.*\]) -> (\[.*\])",
     lambda a, b: f"the reminder schedule was changed from {_reminders(a)} to {_reminders(b)}"),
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
    return f"{_event(code)} was updated: {'; '.join(changes)}."


def _po_ids_updated(r, _t):  # entries from when PO IDs were typed in
    m = re.match(r"Event (\S+): (?:added ([^;]+))?(?:; )?(?:removed (.+))?$", r)
    if not m or not (m[2] or m[3]):
        return None
    parts = []
    if m[2]:
        parts.append(f"Proposal No. {m[2]} was added")
    if m[3]:
        parts.append(f"Proposal No. {m[3]} was removed")
    return f"{_event(m[1])} was updated: {_join(parts)}."


def _documents_added(r, _t):
    m = re.match(r"Event (\S+): (.+)", r)
    if not m:
        return None
    code, names = m.groups()

    def shown(entry):  # "file.docx (Proposal No. 2027-CCSFP-03)" since Proposal Nos. are read on upload
        part = re.match(r"(.+) \((Proposal No\. [^)]+)\)$", entry)
        return f"{_quote(part[1])} ({part[2]})" if part else _quote(entry)

    files = [n.strip() for n in names.split(", ") if n.strip()]
    if len(files) == 1:
        return f"The document {shown(files[0])} was uploaded to {_event(code)}."
    return f"{_count(len(files), 'document')} were uploaded to {_event(code)}: {_join([shown(f) for f in files])}."


def _document_removed(r, _t):
    m = re.match(r"Event (\S+): (.+)", r)
    return m and f"The document {_quote(m[2])} was deleted from {_event(m[1])}."


def _document_number_set(r, _t):
    m = re.match(r"Event (\S+): (.+); Proposal No\. (.+) -> (.+)$", r)
    if not m:
        return None
    if m[3] == "none":
        return f"The Proposal No. of {_quote(m[2])} in {_event(m[1])} was set to {m[4]}."
    return f"The Proposal No. of {_quote(m[2])} in {_event(m[1])} was changed from {m[3]} to {m[4]}."


def _event_submitted(r, _t):
    m = re.match(r"Event (\S+): (.*); (\d+) PO ID", r)  # entries from when PO IDs were typed in
    if m:
        return f"The proposal for {_event(m[1], m[2])} was submitted with {_count(m[3], 'proposal')}."
    m = re.match(r"Event (\S+): (.*); (\d+) document", r)
    return m and f"The proposal for {_event(m[1], m[2])} was submitted with {_count(m[3], 'document')}."


def _proposal_created(r, _t):
    m = re.match(r"(?:Proposal No\.|PROP (?:ID|NO\.)|PO) (\S+) created from Event (\S+): (.*?)(?: \(document \d+\))?; office (.+)", r)
    return m and f"{_po(m[1])} was created from {_event(m[2], m[3])} and assigned to {m[4]}."


def _proposal_office(r, _t):
    m = re.match(r"(?:Proposal No\.|PROP (?:ID|NO\.)|PO) (\S+) office: (.+) -> (.+)", r)
    return m and f"{_po(m[1])} was forwarded from {m[2]} to {m[3]}."


def _event_archive(done):
    def render(r, _t):
        m = re.match(r"Event (\S+): (.*?)(?:; (\d+) proposal\(s\)(?: and (\d+) document\(s\))? \w+ with it)?$", r)
        if not m:
            return None
        code, title, proposals, documents = m.groups()
        text = f"{_event(code, title)} was {done}"
        extras = []
        if proposals and proposals != "0":
            extras.append(_count(proposals, "related proposal"))
        if documents and documents != "0":
            extras.append(_count(documents, "document"))
        if extras:
            text += f", together with {_join(extras)}"
        return text + "."
    return render


def _proposal_archive(done):
    def render(r, _t):
        m = re.match(r"(?:Proposal No\.|PROP (?:ID|NO\.)|PO) (\S+)(?: \(with Event (\S+)\))?$", r)
        if not m:
            return None
        return f"{_po(m[1])} was {done}" + (f", together with {_event(m[2])}." if m[2] else ".")
    return render


def _notification_archive(done):
    def render(r, _t):
        m = re.match(r"Notification \"(.*)\"$", r)
        if m:
            return f"The notification {_quote(proposal_label(m[1]))} was {done}."
        m = re.match(r"(\d+) read notification\(s\) moved to the Archive", r)
        return m and f"{_count(m[1], 'read notification')} {_were(m[1])} moved to the Archive."
    return render


# ------------------------------------------------------------------ deliveries (remarks by services/property_manager/delivery.py)
_RECORD = r"(\S+ \(.+?\))"  # DEL-2026-001 (supplier)


def _delivery_created(r, _t):
    m = re.match(rf"Added the delivery record {_RECORD}, (.+?): (.+)$", r, re.S)
    return m and (f"The delivery record {m[1]} was created under the category {_quote(m[2])} with the following "
                  f"items: {m[3]}.")


def _delivery_change(part):
    """One change of a delivery record -> a clause; None for the bare name of a changed field."""
    for pattern, text in (
        (r"replaced the purchase order file \((.+)\)", lambda m: f"the purchase order file was replaced with {_quote(m[1])}"),
        (r"(uploaded|removed) the purchase order file \((.+)\)",
         lambda m: f"the purchase order file {_quote(m[2])} was {m[1]}"),
        (r"added (.+)", lambda m: f"{m[1]} was added"),
        (r"changed (.+ \([\d,]+[^()]*\)) to (.+)", lambda m: f"{m[1]} was changed to {m[2]}"),
        (r"removed (.+)", lambda m: f"{m[1]} was removed"),
    ):
        m = re.fullmatch(pattern, part, re.S)
        if m:
            return text(m)
    return None


def _delivery_updated(r, _t):
    m = re.match(rf"Updated the delivery record {_RECORD}: (.+)$", r, re.S)
    if not m:
        return None
    fields, changes = [], []
    for part in m[2].split("; "):
        clause = _delivery_change(part)
        if clause:
            changes.append(clause)
        else:
            fields.append(part.lower())
    if fields:
        verb = "were" if len(fields) > 1 or fields == ["remarks"] else "was"
        changes.insert(0, f"the {_join(fields)} {verb} changed")
    return f"The delivery record {m[1]} was updated: {'; '.join(changes)}."


def _delivery_deleted(r, _t):
    m = re.match(rf"Deleted the delivery record {_RECORD}, (.+) \((\d+ items?), (.+)\)$", r, re.S)
    return m and f"The delivery record {m[1]} under the category {_quote(m[2])} was deleted ({m[3]}; status: {m[4]})."


def _delivery_archive(done):
    def render(r, _t):
        m = re.match(rf"Delivery {_RECORD}$", r or "", re.S)
        return m and f"The delivery record {m[1]} was {done}."
    return render


def _proposal_completed(r, _t):
    m = re.match(r"(?:Proposal No\.|PROP (?:ID|NO\.)) (\S+): completed at (.+)$", r or "", re.S)
    return m and f"{_po(m[1])} was confirmed as completed at the {m[2]}."


def _proposal_reopened(r, _t):
    m = re.match(r"(?:Proposal No\.|PROP (?:ID|NO\.)) (\S+): completion undone$", r or "")
    return m and f"The completion of {_po(m[1])} was undone; the proposal is in progress again."


def _proposal_exported(r, _t):
    m = re.match(r"(?:Proposal No\.|PROP (?:ID|NO\.)) (\S+): printable record$", r or "")
    return m and f"The printable record of {_po(m[1])} was opened."


def _event_exported(r, _t):
    m = re.match(r"Event (\S+): (.*); printable record$", r or "", re.S)
    return m and f"The printable record of {_event(m[1], m[2])} was opened."


def _assets_imported(r, _t):
    m = re.match(r"Imported “(.+)”: ([\d,]+) added, ([\d,]+) updated, ([\d,]+) unchanged, ([\d,]+) skipped"
                 r"(?:, ([\d,]+) removed)?", r or "", re.S)
    if not m:
        return None
    parts = [f"{_count(m[2], 'equipment item')} added", f"{m[3]} updated", f"{m[4]} unchanged"]
    if m[5] != "0":
        parts.append(f"{_count(m[5], 'row')} skipped")
    if m[6]:
        parts.append(f"{_count(m[6], 'equipment item')} not in the file removed from the inventory (kept in the import history)")
    return f"The inventory file {_quote(m[1])} was imported: {', '.join(parts[:-1])} and {parts[-1]}"


def _asset_changed(r, _t):
    """Property 2019-01-001 (Desktop computer): Location changed from “Lab 1” to “Lab 2”."""
    m = re.match(r"Location of (\d+) (?:assets?|equipments?|equipment items?) changed to “(.+)”; from the import of “(.+)”; before: (.+)$", r or "", re.S)
    if chosen := re.match(r"Location of (\d+) equipment items? changed to “(.+)”; assigned to the new laboratory; before: (.+)$", r or "", re.S):
        return f"The location of {_count(chosen[1], 'PC')} was changed to {_quote(chosen[2])}, the new laboratory. Before: {chosen[3]}."
    if m and m[2] == "Storage Room":  # its PCs in no laboratory
        return (f"The location of {_count(m[1], 'PC')} was changed to {_quote(m[2])}, as {'it is' if m[1] == '1' else 'they are'} not assigned "
                f"to a laboratory. Inventory file: {_quote(m[3])}. Before: {m[4]}.")
    if m:  # an import: the laboratory its assets are in
        return (f"The location of {_count(m[1], 'equipment item')} was changed to {_quote(m[2])}, the laboratory "
                f"{'it is' if m[1] == '1' else 'they are'} in. Inventory file: {_quote(m[3])}. Before: {m[4]}.")
    m = re.match(r"Property (.+?) \((.*)\): (.+?) changed from “(.*)” to “(.*)”$", r or "", re.S)
    if not m:
        return None
    number, name, label, old, new = m[1], m[2], m[3], m[4], m[5]
    noun = {"Assigned To": "assignee", "Accountable Person": "accountable person"}.get(label, label.lower())
    what = f"the {noun} of property {number} ({name})"
    if not old:
        return f"{what[0].upper() + what[1:]} was set to {_quote(new)}"
    if not new:
        return f"{what[0].upper() + what[1:]} was cleared; it was {_quote(old)}"
    return f"{what[0].upper() + what[1:]} was changed from {_quote(old)} to {_quote(new)}"


def _pc(name):
    """PC-01 as it is; "PC 7" for the 7 of a file. The remarks themselves say station."""
    return name if name.lower().startswith("pc") else f"PC {name}"


_STATION = r"Laboratory (.+?), station (.+?) \(#\d+\): "


def _changed_text(what, old, new):
    what = what[0].upper() + what[1:]
    if not old:
        return f"{what} was set to {_quote(new)}"
    if not new:
        return f"{what} was cleared; it was {_quote(old)}"
    return f"{what} was changed from {_quote(old)} to {_quote(new)}"


def _labs_imported(r, _t):
    one = re.match(r"Imported “(.+?)” (into|as the new laboratory) (.+?): "
                   r"((?:[\d,]+ (?:new|updated)(?:, )?)+|no changes)(?:; (.+))?$", r or "", re.S)
    if one:  # into one laboratory: a row is a station
        counts = [f"{_count(n, 'PC')} {'added' if w == 'new' else 'updated'}"
                  for n, w in re.findall(r"([\d,]+) (new|updated)", one[4])]
        done = " and ".join(counts) or "no PC changed"
        notes = "".join(f" {note[0].upper() + note[1:]}." for note in (one[5] or "").split("; ") if note)
        if one[2] == "into":
            return f"The file {_quote(one[1])} was imported into {_quote(one[3])}: {done}.{notes}"
        return f"Laboratory {_quote(one[3])} was added from the file {_quote(one[1])}: {done}.{notes}"
    m = re.match(r"Imported “(.+)”: (.+)$", r or "", re.S)
    if not m:
        return None
    words = {"new": "added", "updated": "updated"}
    parts = [f"{_count(n, 'row')} {words[w]}" for n, w in re.findall(r"([\d,]+) (new|updated)", m[2])]
    return f"The laboratories file {_quote(m[1])} was imported: {' and '.join(parts) or 'no changes'}."


def _lab_created(r, _t):
    m = re.match(r"Laboratory (.+?)(?: \((.+)\))? added with (\d+) stations?(?:; from the import of “(.+)”)?$", r or "", re.S)
    where = f" ({m[2]})" if m and m[2] else ""
    source = f" from the inventory file{'s' if "”, “" in m[4] else ''} {_quote(m[4])}" if m and m[4] else ""
    how = " automatically" if source else ""
    return m and f"Laboratory {_quote(m[1])}{where} was added{how} with {m[3]} PC{'s' if m[3] != '1' else ''}{source}."


def _lab_updated(r, _t):
    m = re.match(r"Laboratory (.+?): (.+?) changed from “(.*)” to “(.*)”$", r or "", re.S)
    if m and m[2] == "Name":
        return f"Laboratory {_quote(m[3])} was renamed {_quote(m[4])}."
    text = m and _changed_text(f"the {m[2].lower()} of laboratory {_quote(m[1])}", m[3], m[4]) + "."
    return text.replace("” was ", "” were ", 1) if m and m[2].endswith("columns") else text


def _lab_deleted(r, _t):
    m = re.match(r"Laboratory (.+) deleted with (\d+) stations?$", r or "", re.S)
    return m and f"Laboratory {_quote(m[1])} was deleted with its {m[2]} PC{'s' if m[2] != '1' else ''}."


def _stations_added(r, _t):
    m = re.match(r"Laboratory (.+?): (\d+) stations? added \((.+?)\)(?:; from the import of “(.+)”)?$", r or "", re.S)
    source = f" from the inventory file{'s' if "”, “" in m[4] else ''} {_quote(m[4])}" if m and m[4] else ""
    how = " automatically" if source else ""
    return m and f"{m[2]} PC{'s were' if m[2] != '1' else ' was'} added{how} to {_quote(m[1])}{source}: {m[3]}."


def _station_removed(r, _t):
    m = re.match(r"Laboratory (.+?): station (.+) removed$", r or "", re.S)
    return m and f"{_pc(m[2])} was removed from {_quote(m[1])}."


def _station_renamed(r, _t):
    m = re.match(_STATION + r"Name changed from “(.*)” to “(.*)”$", r or "", re.S)
    return m and f"PC {_quote(m[3])} of {_quote(m[1])} was renamed {_quote(m[4])}."


def _station_condition(r, _t):
    m = re.match(_STATION + r"Condition changed from “(.*)” to “(.*)”$", r or "", re.S)
    return m and _changed_text(f"the condition of {_pc(m[2])} of {_quote(m[1])}", m[3], m[4]) + "."


def _station_value(r, _t):
    m = re.match(_STATION + r"(.+?) changed from “(.*)” to “(.*)”$", r or "", re.S)
    return m and _changed_text(f"the {m[3]} of {_pc(m[2])} of {_quote(m[1])}", m[4], m[5]) + "."


def _station_asset_assigned(r, _t):
    m = re.match(_STATION + r"(.+?) set to property (.+)$", r or "", re.S)
    return m and f"Property {m[4]} was put at {_pc(m[2])} of {_quote(m[1])} as its {m[3]}."


def _station_asset_removed(r, _t):
    gone = re.match(_STATION + r"property (.+) removed from (.+?); not in the imported inventory file$", r or "", re.S)
    if gone:
        return (f"Property {gone[3]} was taken from the {gone[4]} of {_pc(gone[2])} of {_quote(gone[1])}, "
                f"because it was not in the imported inventory file.")
    gone = re.match(_STATION + r"property (.+) removed from (.+?); (station|laboratory) deleted$", r or "", re.S)
    if gone:
        return (f"Property {gone[3]} was taken from the {gone[4]} of {_pc(gone[2])} of {_quote(gone[1])}, "
                f"because the {'PC' if gone[5] == 'station' else gone[5]} was deleted.")
    m = re.match(_STATION + r"property (.+) removed from (.+?)(?:; moved to (.+))?$", r or "", re.S)
    if not m:
        return None
    moved = f", and moved to {m[5]}" if m[5] else ""
    return f"Property {m[3]} was taken from the {m[4]} of {_pc(m[2])} of {_quote(m[1])}{moved}."


def _delivery_exported(r, _t):
    m = re.match(rf"Delivery {_RECORD}: printable record$", r or "", re.S)
    return m and f"The printable record of delivery {m[1]} was opened."


def _delivery_received(r, _t):
    m = re.match(rf"{_RECORD}: (.+) on (\w{{3}} \d+, \d{{4}}); received by (.+?); status (.+?)(?:; proof of delivery: (.+))?$",
                 r, re.S)
    if m:
        return (f"A delivery for {m[1]} was received by {m[4]} on {m[3]}: {m[2]}. The delivery status is {_quote(m[5])}."
                + (f" Proof of delivery: {_quote(m[6])}." if m[6] else ""))
    return _item_received(r, _t) or (r and f"A delivery was recorded for {_curly(r)}")


def _item_received(r, _t):  # from before supplier records
    m = re.match(r"\"(.*)\": received (.+?) on (\w{3} \d+, \d{4})(?: \(received by (.+?)\))?; ([\d,]+) of ([\d,]+) "
                 r"delivered(; delivery confirmed)?$", r)
    if not m:
        return None
    name, amount, on, who, done, total, confirmed = m.groups()
    by = f" by {who}" if who else ""
    return (f"A delivery of {amount} of {_quote(name)} was received{by} on {on}. Total delivered: {done} of {total}."
            + (" The delivery was confirmed as complete." if confirmed else ""))


def _delivery_confirmed(r, _t):
    return _item_received(r, _t) or (r and f"The delivery was confirmed as complete: {_curly(r)}")


def _delivery_reversed(r, _t):
    m = re.match(rf"Reversed the delivery of (.+) on (.+?) in {_RECORD}; ([\d,]+) of ([\d,]+) delivered; status (.+)$", r, re.S)
    return m and (f"The delivery of {m[1]} on {m[2]} was reversed in the delivery record {m[3]}. "
                  f"Total delivered: {m[4]} of {m[5]}. The delivery status is {_quote(m[6])}.")


def _imported(r, _t):
    m = re.match(r"Imported “(.*)”: (.+?)\.?$", r, re.S)
    if not m:
        return None
    done = [f"{n} {noun} {_were(n)} {verb}"
            for verb, n, noun in re.findall(r"(added|updated) ([\d,]+) (.+?)(?= and |$)", m[2])]
    return f"The file {_quote(m[1])} was imported: {_join(done) or m[2]}."


def _delivery_item(done):  # from before supplier records
    def render(r, _t):
        m = re.match(r"(Added|Updated|Deleted) the (\w+ item) \"(.*?)\"(?: \(([^)]*)\))?(?:, ([^,:;]+)|: (.+))?$", r)
        if m:
            facts = "; ".join(x for x in (m[4], m[5] and f"status: {m[5]}") if x)
            return (f"The {m[2]} {_quote(m[3])} was {m[1].lower()}" + (f" ({facts})" if facts else "")
                    + (f": {_curly(m[6])}" if m[6] else "") + ".")
        m = re.match(r"(\w+) \"(.*)\": ([\d,]+) ?(.*?), (?:(.+?) / )?(.+)$", r)
        if m:
            kind, name, qty, unit, stage, status = m.groups()
            place = f"; stage: {stage}" if stage else ""
            return (f"The {kind.lower()} item {_quote(name)} was {done} (quantity: {f'{qty} {unit}'.strip()}{place}; "
                    f"status: {status}).")
        m = re.match(r"(\w+) \"(.*)\" \((.+)\)$", r)
        return m and f"The {m[1].lower()} item {_quote(m[2])} was deleted from the {m[3]} stage."
    return render


def _as_written(r, _t):
    return _curly(r) or None


# ------------------------------------------------------------------ sign-in, accounts and profile
def _signed_in(r, _t):
    if not r:
        return "The account was signed in to the system."
    if r.startswith("Restored from remember me"):
        return "The account was signed in automatically through a saved “Remember me” session."
    method = "a Google account" if r.startswith("Google") else "an email address and password"
    extra = ", with “Remember me” enabled" if "remember me" in r else ""
    return f"The account was signed in using {method}{extra}."


def _failed_sign_in(r, _t):
    m = re.match(r"Failed sign-in for (.*)", r)
    return m and f"A sign-in attempt for {m[1] or 'an unknown account'} was unsuccessful."


def _blocked(r, _t):
    m = re.match(r"Sign-in refused: account is (\w+)", r)
    return m and f"The sign-in was refused because the account is {STATUS_WORDS.get(m[1], m[1]).lower()}."


def _access_denied(r, _t):
    m = re.match(r"(GET|POST|PUT|PATCH|DELETE) (\S+)", r)
    if not m:
        return None
    what = "Access to" if m[1] == "GET" else "An action on"
    return f"{what} the {_page(m[2])} page was denied due to insufficient permission."


def _status_change(r, target):
    m = re.match(r"(\w+) -> (\w+)(?:: (.*))?$", r, re.S)
    if not m:
        return None
    old, new, reason = m.groups()
    text = (f"The status of {_account(target)} was changed from {STATUS_WORDS.get(old, old.title())} "
            f"to {STATUS_WORDS.get(new, new.title())}.")
    return text + (f" Reason: {_sentence(reason)}" if reason else "")


def _account_created(r, target):
    m = re.match(r"Position: (.+)", r)
    return f"{_account(target)} was created" + (f" with the position of {m[1]}." if m else ".")


def _rejected(r, target):
    text = f"The registration of {_person(target)} was rejected."
    return text + (f" Reason: {_sentence(r)}" if r else "")


# ------------------------------------------------------------------ system configuration
def _serviceable_life_settings(r, _t):
    """Serviceable life changed from 5 years to 6 years; Reminder changed from 2 years to 3 years before the end. An item other than
    the PCs: "Printer: " first, or "Printer: added with ..." and "Printer: removed"."""
    item, parts = "PC", []
    m = re.match(r"([^:]+): (.+)$", r or "")
    if m:
        item, r = m[1], m[2]
        if r == "removed":
            return f"{_quote(item)} was removed from Serviceable Life."
        if r.startswith("added with "):
            return f"{_quote(item)} was added to Serviceable Life, {r.removeprefix('added ')}."
    for part in (r or "").split("; "):
        m = re.match(r"Serviceable life changed from (.+) to (.+)$", part)
        if m:
            parts.append(f"the {item} serviceable life was changed from {m[1]} to {m[2]}")
            continue
        m = re.match(r"Reminder changed from (.+) to (.+) before the end$", part)
        if m:
            parts.append(f"the {'' if item == 'PC' else item + ' '}serviceable life reminder was changed from {m[1]} to {m[2]} before the end")
            continue
        return None
    if not parts:
        return None
    text = " and ".join(parts)
    return text[0].upper() + text[1:] + "."


def _system_name(r, _t):
    m = re.match(r"(.*) -> (.*)", r)
    if not m:
        return None
    new = "the default name" if m[2] == "default" else _quote(m[2])
    old = "the default name" if m[1] in ("None", "", "default") else _quote(m[1])
    if old == new:
        return f"The system name was saved without changes and remains {new}."
    return f"The system name was changed from {old} to {new}."


def _theme(r, _t):
    m = re.match(r"Primary: (\S+); Accent: (\S+)", r)
    return m and f"The system colors were updated (primary: {m[1]}; accent: {m[2]})."


def _position_updated(r, _t):
    m = re.match(r"(.*): colou?r (\S+) -> (\S+)", r)
    return m and f"The color of the {_quote(m[1])} position was changed from {m[2]} to {m[3]}."


def _office(done):
    def render(r, _t):
        m = re.match(r"Office(?: added| renamed)?: (.+?)(?: -> (.+))?$", r)
        if not m:
            return None
        if m[2]:
            return f"The proposal office {_quote(m[1])} was renamed to {_quote(m[2])}."
        return f"The proposal office {_quote(m[1])} was {done}."
    return render


def _office_moved(r, _t):
    m = re.match(r"Office moved: (.+) from (\d+) to (\d+)$", r)
    return m and f"The proposal office {_quote(m[1])} was moved from position {m[2]} to position {m[3]} in the office list."


def _office_default(r, _t):
    m = re.match(r"Starting office: (.*) -> (.+)", r)
    if not m:
        return None
    if m[1] in ("", "none"):
        return f"The starting office for new proposals was set to {_quote(m[2])}."
    return f"The starting office for new proposals was changed from {_quote(m[1])} to {_quote(m[2])}."


def _terms_draft(r, _t):
    m = re.search(r"Current published version: (\S+)", r)
    if not m:
        return None
    version = m[1].rstrip(".")
    tail = "No version has been published yet." if version == "None" else f"The published version remains version {version}."
    return f"A draft of the Terms and Conditions was saved. {tail}"


def _terms_published(r, _t):
    m = re.match(r"Published Terms and Conditions version (\d+)", r)
    return m and f"Version {m[1]} of the Terms and Conditions was published."


def _terms_acknowledged(r, _t):
    m = re.match(r"Acknowledged Terms and Conditions version (\d+)", r or "")
    return m and f"The update to the Terms and Conditions (version {m[1]}) was acknowledged."


def _terms_restored(r, _t):
    m = re.match(r"Restored content from Terms and Conditions version (\d+) and published it as new version (\d+)", r)
    return m and f"Version {m[1]} of the Terms and Conditions was restored and published as version {m[2]}."


# ------------------------------------------------------------------ reports and backups
_FILE_KINDS = {"XLSX": "an Excel file", "CSV": "a CSV file", "PDF": "a PDF file"}


# Exported lists by the names they were logged with: their pages were called IT Asset Management and Asset Maintenance.
_LISTS = {"laboratory IT assets": "laboratory IT equipment", "laboratory IT equipments": "laboratory IT equipment",
          "asset maintenance": "IT maintenance", "it maintenance": "IT maintenance"}


def _report(r, _t):
    m = re.match(r"(.*) \((\w+)\), (\d+) record", r)
    if not m:
        return None
    title = m[1].removesuffix(" for editing")
    title = _LISTS.get(title, title)
    what = f"list of {title}" if title[:1].islower() or title.startswith("IT ") else title
    return f"The {what} was exported as {_FILE_KINDS.get(m[2], m[2])} ({_count(m[3], 'record')})."


def _backup_created(r, _t):
    m = re.match(r"(\S+) \((\d+) rows, (\d+) files\)", r)
    return m and f"The backup {_quote(m[1])} was created ({_count(m[2], 'record')}, {_count(m[3], 'file')})."


def _backup_file(done):
    return lambda r, _t: r and f"The backup {_quote(r)} was {done}."


def _service_test(done):
    """The remark is only the service tested, "Email" (older entries also "SMS"): no address is kept."""
    return lambda r, _t: r and f"A test {'email' if r == 'Email' else 'text message'} {done}."


def _backup_failed(r, _t):
    for pattern, render in (
        (r"Backup creation failed: (\w+)", lambda m: f"The backup could not be created ({m[1]})."),
        (r"Backup check failed \((.+?)\): (.+)", lambda m: f"The backup {_quote(m[1])} did not pass verification: {m[2]}"),
        (r"Recovery refused: wrong password \((.+)\)",
         lambda m: f"The database recovery from {_quote(m[1])} was refused because the password was incorrect."),
        (r"Recovery refused \((.+?)\): (.+)", lambda m: f"The database recovery from {_quote(m[1])} was refused: {m[2]}"),
        (r"Recovery failed \((.+?)\): (\w+)", lambda m: f"The database recovery from {_quote(m[1])} was unsuccessful ({m[2]})."),
    ):
        m = re.match(pattern, r)
        if m:
            return render(m)
    return None


def _restored(r, _t):
    m = re.match(r"Restored (\S+): (\d+) rows, (\d+) files\. Safety copy: (\S+)", r)
    return m and (f"The database was restored from the backup {_quote(m[1])} ({_count(m[2], 'record')}, "
                  f"{_count(m[3], 'file')}). A safety copy of the previous data was saved as {_quote(m[4])}.")


# ------------------------------------------------------------------ profile and registration
def _profile_updated(r, _t):
    m = re.match(r"Name updated: (.*)", r)
    if not m:
        return None
    fields = [f.strip() for f in m[1].split(",") if f.strip()]
    return f"The {_join(fields)} on the account {_were(len(fields))} updated."


def _code_sent(r, _t):
    m = re.match(r"Code requested to confirm a new (.+)", r)
    return m and f"A verification code was requested to confirm a new {m[1]}."


def _contact_changed(r, _t):
    m = re.match(r"(.+?) changed from (.*) to (.*?)(?: \(verified by code\))?$", r)
    if not m:
        return None
    change = f"set to {m[3]}" if m[2] in ("none", "") else f"changed from {m[2]} to {m[3]}"
    return f"The {m[1].lower()} was {change} after confirmation with a verification code."


def _change_failed(r, _t):
    m = re.match(r"Incorrect or expired code for a new (.+)", r)
    if m:
        return f"The {m[1]} was not changed because the verification code was incorrect or expired."
    m = re.match(r"(.+?) change refused: wrong password", r)
    if m:
        return f"The {m[1].lower()} was not changed because the current password entered was incorrect."
    return None


def _password_changed(r, _t):
    forced = "required at first sign-in" in (r or "")
    return "The account password was changed" + (", as required at the first sign-in." if forced else ".")


def _registration_submitted(r, _t):
    m = re.match(r"Registered as (.+)", r)
    return m and f"A registration was submitted for the position of {m[1]}."


def _registration_contact(r, _t):
    m = re.match(r"(.+?) changed; verification restarted", r)
    return m and f"The {m[1].lower()} was changed during registration, and its verification was restarted."


def _generic_request(r, _t):
    """Entries recorded automatically for a request: 'POST /path (selector)'."""
    m = re.match(r"(GET|POST|PUT|PATCH|DELETE) (\S+)(?: \((.+)\))?$", r)
    if not m:
        return None
    text = f"An action was performed on the {_page(m[2])} page"
    if m[3]:
        text += f" ({m[3].replace('_', ' ').replace('-', ' ')})"
    return text + "."


FIXED = {
    "LOGOUT": "The account was signed out of the system.",
    "SESSIONS_ENDED": "The account was signed out on all other devices.",
    "PASSWORD_RESET_BY_ADMIN": "The password of {target} was reset. A new password is required at the next sign-in.",
    "ACCOUNT_SIGNED_OUT": "{account} was signed out on all devices.",
    "CERTIFICATE_VERIFIED": "The appointment certificate of {target} was reviewed and verified.",
    "CERTIFICATE_REJECTED": "The appointment certificate of {target} was reviewed and rejected.",
    "ACCOUNT_APPROVED": "The registration of {target} was approved following verification of the email address and appointment certificate.",
    "PASSWORD_RESET_COMPLETED": "The account password was reset through the Forgot Password process.",
    "EMAIL_VERIFIED": "The email address was verified during registration.",
    "MOBILE_VERIFIED": "The mobile number was verified during registration.",
    "SYSTEM_THEME_RESET": "The system colors were restored to the default CCSFP theme.",
    "SYSTEM_LOGO_UPDATED": "A new system logo was uploaded.",
    "SYSTEM_LOGO_RESET": "The system logo was restored to the default CCSFP logo.",
    "LOGIN_BACKGROUND_UPDATED": "A new background image was uploaded for the sign-in page.",
    "LOGIN_BACKGROUND_RESET": "The background image of the sign-in page was restored to the default.",
    "ACCOUNT_CANCEL_CHANGE": "A pending change of email address was cancelled.",
    "SUPERADMIN_MARK_ALERTS_READ": "The security alerts were marked as read.",
    "PROCUREMENT_MARK_NOTIFICATION": "A notification was marked as read.",
    "PROCUREMENT_OPEN_NOTIFICATION": "A notification was opened.",
    "ADMIN_MARK_NOTIFICATION": "A notification was marked as read.",
    "ADMIN_OPEN_NOTIFICATION": "A notification was opened.",
    "ADMIN_DELETE_NOTIFICATION": "A notification was deleted.",
    "PROCUREMENT_EVENT_MANAGEMENT": "The event settings were updated on the Event Management page.",
    # Older entries, recorded under the name of the page without saying which record.
    "ACCOUNT_UPDATE_NAME": "An update to the account name was submitted.",
    "PROCUREMENT_CREATE_EVENT": "A new event was submitted for creation.",
    "PROCUREMENT_DELETE_DELIVERY_ITEM": "The deletion of a delivery item was requested.",
}

_BULK_NOTIFICATION_ACTIONS = {
    "read all": "All notifications were marked as read.",
    "delete read": "All read notifications were deleted.",
}


def _bulk_notifications(r, _t):
    m = re.search(r"\((.+)\)$", r)
    choice = (m[1] if m else "").replace("_", " ").replace("-", " ").strip().lower()
    return _BULK_NOTIFICATION_ACTIONS.get(choice, "The selected notifications were updated.")


RENDERERS = {
    "PROCUREMENT_EVENT_CREATED": _event_created,
    "PROCUREMENT_EVENT_UPDATED": _event_updated,
    "PROCUREMENT_EVENT_PO_IDS_UPDATED": _po_ids_updated,
    "PROCUREMENT_EVENT_DOCUMENTS_ADDED": _documents_added,
    "PROCUREMENT_EVENT_DOCUMENT_REMOVED": _document_removed,
    "PROCUREMENT_EVENT_DOCUMENT_NUMBER_SET": _document_number_set,
    "PROCUREMENT_EVENT_SUBMITTED": _event_submitted,
    "PROCUREMENT_PROPOSAL_CREATED": _proposal_created,
    "PROCUREMENT_PROPOSAL_OFFICE_UPDATED": _proposal_office,
    "PROCUREMENT_EVENT_ARCHIVED": _event_archive("moved to the Archive"),
    "PROCUREMENT_EVENT_EXPORTED": _event_exported,
    "PROCUREMENT_EVENT_RESTORED": _event_archive("restored from the Archive"),
    "PROCUREMENT_EVENT_PURGED": _event_archive("permanently deleted"),
    "PROCUREMENT_PROPOSAL_ARCHIVED": _proposal_archive("moved to the Archive"),
    "PROCUREMENT_PROPOSAL_EXPORTED": _proposal_exported,
    "PROCUREMENT_PROPOSAL_COMPLETED": _proposal_completed,
    "PROCUREMENT_PROPOSAL_REOPENED": _proposal_reopened,
    "PROCUREMENT_PROPOSAL_RESTORED": _proposal_archive("restored from the Archive"),
    "PROCUREMENT_PROPOSAL_PURGED": _proposal_archive("permanently deleted"),
    "PROCUREMENT_NOTIFICATION_ARCHIVED": _notification_archive("moved to the Archive"),
    "PROCUREMENT_NOTIFICATION_RESTORED": _notification_archive("restored from the Archive"),
    "PROCUREMENT_NOTIFICATION_PURGED": _notification_archive("permanently deleted"),
    "PROCUREMENT_DELIVERY_RECORD_CREATED": _delivery_created,
    "PROCUREMENT_DELIVERY_RECORD_UPDATED": _delivery_updated,
    "PROCUREMENT_DELIVERY_RECORD_DELETED": _delivery_deleted,
    "PROCUREMENT_DELIVERY_ARCHIVED": _delivery_archive("moved to the Archive"),
    "PROCUREMENT_DELIVERY_EXPORTED": _delivery_exported,
    "IT_ASSETS_IMPORTED": _assets_imported,
    "IT_ASSET_CONDITION_UPDATED": _asset_changed,
    "IT_ASSET_LOCATION_UPDATED": _asset_changed,
    "IT_ASSET_ACCOUNTABLE_UPDATED": _asset_changed,
    "IT_ASSET_ASSIGNEE_UPDATED": _asset_changed,
    "IT_ASSET_REMARKS_UPDATED": _asset_changed,
    "IT_ASSET_DATE_FILLED": _asset_changed,
    "EQUIPMENT_TRANSFERRED": _as_written,
    "TRANSFER_PROOF_ADDED": _as_written,
    "INVENTORY_REPORT_SAVED": _as_written,
    "EQUIPMENT_CONDEMNED": _as_written,
    "EQUIPMENT_CONDEMNATION_REVERSED": _as_written,
    "LAB_IMPORTED": _labs_imported,
    "LAB_CREATED": _lab_created,
    "LAB_UPDATED": _lab_updated,
    "LAB_DELETED": _lab_deleted,
    "LAB_STATIONS_ADDED": _stations_added,
    "LAB_STATION_REMOVED": _station_removed,
    "LAB_STATION_RENAMED": _station_renamed,
    "LAB_STATION_CONDITION_UPDATED": _station_condition,
    "LAB_STATION_VALUE_UPDATED": _station_value,
    "LAB_STATION_ASSET_ASSIGNED": _station_asset_assigned,
    "LAB_STATION_ASSET_REMOVED": _station_asset_removed,
    "LAB_ITEM_ASSIGNED": _as_written,
    "LAB_COMPONENTS_UPDATED": _as_written,
    "LAB_COMPONENT_LIST_UPDATED": _as_written,
    "PROCUREMENT_DELIVERY_RESTORED": _delivery_archive("restored from the Archive"),
    "PROCUREMENT_DELIVERY_PURGED": _delivery_archive("permanently deleted"),
    "PROCUREMENT_DELIVERY_REVERSED": _delivery_reversed,
    "PROCUREMENT_DELIVERIES_IMPORTED": _imported,
    # From before supplier records.
    "PROCUREMENT_DELIVERY_ITEM_CREATED": _delivery_item("added"),
    "PROCUREMENT_DELIVERY_ITEM_UPDATED": _delivery_item("updated"),
    "PROCUREMENT_DELIVERY_ITEM_REMOVED": _delivery_item("deleted"),
    "PROCUREMENT_DELIVERY_RECEIVED": _delivery_received,
    "PROCUREMENT_DELIVERY_CONFIRMED": _delivery_confirmed,
    "PROCUREMENT_DELIVERY_CORRECTED": _as_written,
    "PROCUREMENT_DELIVERY_CORRECTION_REFUSED": _as_written,
    "LOGIN_SUCCESS": _signed_in,
    "LOGIN_FAILED": _failed_sign_in,
    "LOGIN_BLOCKED": _blocked,
    "ACCESS_DENIED": _access_denied,
    "ACCOUNT_SUSPENDED": _status_change,
    "ACCOUNT_DEACTIVATED": _status_change,
    "ACCOUNT_REACTIVATED": _status_change,
    "ACCOUNT_REJECTED": _rejected,
    "ACCOUNT_CREATED": _account_created,
    "SYSTEM_NAME_UPDATED": _system_name,
    "SERVICEABLE_LIFE_SETTINGS_UPDATED": _serviceable_life_settings,
    "SYSTEM_THEME_UPDATED": _theme,
    "POSITION_UPDATED": _position_updated,
    "OFFICE_CREATED": _office("added"),
    "OFFICE_RENAMED": _office("renamed"),
    "OFFICE_ACTIVATED": _office("activated"),
    "OFFICE_DEACTIVATED": _office("deactivated"),
    "OFFICE_DELETED": _office("deleted"),
    "OFFICE_MOVED": _office_moved,
    "OFFICE_DEFAULT_CHANGED": _office_default,
    "TERMS_DRAFT_SAVED": _terms_draft,
    "TERMS_VERSION_PUBLISHED": _terms_published,
    "TERMS_VERSION_RESTORED": _terms_restored,
    "TERMS_ACKNOWLEDGED": _terms_acknowledged,
    "REPORT_EXPORTED": _report,
    "BACKUP_CREATED": _backup_created,
    "BACKUP_DOWNLOADED": _backup_file("downloaded"),
    "BACKUP_VERIFIED": _backup_file("verified and can be restored"),
    "BACKUP_DELETED": _backup_file("deleted"),
    "BACKUP_UPLOADED": _backup_file("checked and added to the list"),
    "BACKUP_FAILED": _backup_failed,
    "BACKUP_RESTORED": _restored,
    "SERVICE_TEST_SENT": _service_test("was sent from System Health"),
    "SERVICE_TEST_FAILED": _service_test("could not be sent from System Health"),
    "PROFILE_UPDATED": _profile_updated,
    "PROFILE_EMAIL_CODE_SENT": _code_sent,
    "PROFILE_PHONE_CODE_SENT": _code_sent,
    "PROFILE_EMAIL_CHANGED": _contact_changed,
    "PROFILE_PHONE_CHANGED": _contact_changed,
    "PROFILE_CHANGE_FAILED": _change_failed,
    "PASSWORD_CHANGED": _password_changed,
    "REGISTRATION_SUBMITTED": _registration_submitted,
    "REGISTRATION_CONTACT_CHANGED": _registration_contact,
    "ADMIN_BULK_NOTIFICATIONS": _bulk_notifications,
}


def describe(action, remarks, target=None):
    """The readable details for one Activity Log entry. Never raises: a remark that cannot be read is shown
    tidied up instead."""
    remarks = event_ids.current(remarks).strip()

    try:
        if action in FIXED:
            return _sentence(FIXED[action].format(target=_person(target), account=_account(target)))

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
