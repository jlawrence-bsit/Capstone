"""Program and Activity Schedule rules: event periods, submission deadlines and reminder offsets.

Pure functions only (no database, no Flask), so the same rules are used by the pages, the reminder
processor and the tests.

* An event period is a date range picked on a calendar. It may start and end on any day, but it stays within
  one or two consecutive calendar months. It is stored as program_events.start_date / end_date.
* Submission deadline = first day of the event period (its start date) - lead days. It is never stored, so it cannot go stale
  when the period or the lead time changes.
* A reminder is a signed day offset from the deadline: negative = before, 0 = on the deadline, positive = after.
"""
import calendar
from datetime import date, datetime, timedelta

MIN_LEAD_DAYS = 90  # the standard lead time; an event can have more, not less
MAX_LEAD_DAYS = 365
MAX_OFFSET_DAYS = 365
DEFAULT_LEAD_DAYS = MIN_LEAD_DAYS
MAX_REMINDERS = 20
MAX_DESCRIPTION_LENGTH = 1000
SUGGESTED_OFFSETS = (-7, -3, -1, 0, 1, 3)

TIMINGS = ("before", "on", "after")


class ScheduleError(ValueError):
    """A problem with user input that can be shown as-is."""


# ------------------------------------------------------------------ description
def parse_description(value):
    """Optional free text; surrounding blanks trimmed. Returns None when empty."""
    text = (value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > MAX_DESCRIPTION_LENGTH:
        raise ScheduleError(f"Event Description must not exceed {MAX_DESCRIPTION_LENGTH} characters.")
    return text or None


# ------------------------------------------------------------------ period
def parse_month(value):
    """'2027-01' -> date(2027, 1, 1)."""
    try:
        parsed = datetime.strptime((value or "").strip(), "%Y-%m")
    except ValueError:
        raise ScheduleError("Select the month the event is expected to start.")
    if not 2000 <= parsed.year <= 2100:
        raise ScheduleError("Select a month between 2000 and 2100.")
    return parsed.date().replace(day=1)


def parse_date(value, label):
    """'2027-03-05' -> date(2027, 3, 5)."""
    try:
        parsed = datetime.strptime((value or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ScheduleError(f"Select the {label} of the event period on the calendar.")
    if not 2000 <= parsed.year <= 2100:
        raise ScheduleError("Select event dates between 2000 and 2100.")
    return parsed


def parse_period(start_value, end_value):
    """(start_date, end_date) from the two calendar dates; the range covers at most two consecutive months."""
    start = parse_date(start_value, "start date")
    end = parse_date(end_value, "end date")
    if end < start:
        raise ScheduleError("The event period cannot end before it starts.")
    if period_months(start, end) > 2:
        raise ScheduleError("An event period covers one or two consecutive months. Choose an end date no later than "
                            "the end of the month after the start date.")
    return start, end


def period_months(start, end):
    return (end.year - start.year) * 12 + end.month - start.month + 1


def period_form_values(start, end):
    """(start, end) as 'YYYY-MM-DD' strings used to pre-fill the form's calendar."""
    return start.isoformat(), end.isoformat()


def _is_month_period(start, end):
    return (
        start.day == 1
        and end.day == calendar.monthrange(end.year, end.month)[1]
        and 1 <= period_months(start, end) <= 2
    )


def period_label(start, end):
    """'January 2027', 'January-February 2027' or 'December 2026-January 2027'.
    Events created before this redesign may have arbitrary dates; those show as a date range."""
    if start is None or end is None:
        return "—"
    if _is_month_period(start, end):
        if start.month == end.month and start.year == end.year:
            return start.strftime("%B %Y")
        if start.year == end.year:
            return f"{start.strftime('%B')}–{end.strftime('%B %Y')}"
        return f"{start.strftime('%B %Y')}–{end.strftime('%B %Y')}"
    if start == end:
        return start.strftime("%b %d, %Y")
    return f"{start.strftime('%b %d, %Y')} – {end.strftime('%b %d, %Y')}"


def month_bounds(month_start):
    """(first, last) day of the month that contains month_start."""
    return month_start.replace(day=1), month_start.replace(day=calendar.monthrange(month_start.year, month_start.month)[1])


# ------------------------------------------------------------------ deadline
def parse_lead_days(value):
    try:
        days = int(str(value).strip())
    except (TypeError, ValueError):
        raise ScheduleError("Lead time must be a whole number of days.")
    if not MIN_LEAD_DAYS <= days <= MAX_LEAD_DAYS:
        raise ScheduleError(f"Lead time must be between {MIN_LEAD_DAYS} and {MAX_LEAD_DAYS} days.")
    return days


def submission_deadline(start_date, lead_days):
    """First day of the event period minus the lead time, or None when no lead time is set."""
    if start_date is None or lead_days is None:
        return None
    return start_date - timedelta(days=lead_days)


# ------------------------------------------------------------------ reminders
def offset_from_form(timing, days):
    """Return the signed offset for one form row, or None when the row is blank."""
    timing = (timing or "").strip().lower()
    raw = (days or "").strip()

    if timing not in TIMINGS:
        raise ScheduleError("Choose before, on or after the deadline for each reminder.")
    if timing == "on":
        return 0
    if not raw:
        return None
    try:
        count = int(raw)
    except ValueError:
        raise ScheduleError("Reminder days must be whole numbers.")
    if not 1 <= count <= MAX_OFFSET_DAYS:
        raise ScheduleError(f"Reminders can be 1 to {MAX_OFFSET_DAYS} days before or after the deadline.")
    return -count if timing == "before" else count


def parse_reminders(timings, days_values):
    """Sorted unique offsets from the repeated form fields. Overlapping or late reminders are allowed;
    only identical ones are merged."""
    offsets = set()

    for timing, days in zip(timings or [], days_values or []):
        offset = offset_from_form(timing, days)
        if offset is not None:
            offsets.add(offset)

    if len(offsets) > MAX_REMINDERS:
        raise ScheduleError(f"An event can have at most {MAX_REMINDERS} reminders.")

    return sorted(offsets)


def offset_label(offset):
    if offset == 0:
        return "On the deadline"
    unit = "day" if abs(offset) == 1 else "days"
    return f"{abs(offset)} {unit} {'before' if offset < 0 else 'after'} deadline"


def offset_kind(offset):
    if offset < 0:
        return "Reminder"
    if offset == 0:
        return "Deadline reminder"
    return "Overdue reminder"


def offset_form_row(offset):
    """(timing, days) used to pre-fill an editor row."""
    if offset == 0:
        return "on", ""
    return ("before" if offset < 0 else "after"), abs(offset)


def reminder_date(deadline, offset):
    return deadline + timedelta(days=offset)


def reminder_message(title, event_id, deadline, offset):
    """The SMS text. It depends only on the offset (not on the clock), so a retry sends the same words."""
    title = " ".join((title or "").split())
    if len(title) > 41:
        title = title[:38].rstrip() + "..."
    when = f"{deadline.strftime('%b')} {deadline.day}, {deadline.year}"
    head = f'CCSFP Reminder: Obtain and submit the proposal for "{title}" (Event ID {event_id}).'

    if offset < 0:
        days = abs(offset)
        return f"{head} Due {when} - {days} day{'s' if days != 1 else ''} remaining."
    if offset == 0:
        return f"{head} It is due today, {when}. Submit it today."
    return f"{head} It was due {when} - {offset} day{'s' if offset != 1 else ''} overdue. Submit it now."


def in_app_reminder_text(title, event_code, deadline, offset):
    """(title, message) for the reminder in the officer's notification panel. Written for the screen, so it is
    fuller than the SMS: the event, its ID, the full deadline date and what to do."""
    name = " ".join((title or "").split()) or "this event"
    event = f"{name} (Event ID {event_code})" if event_code else name
    when = f"{deadline.strftime('%A, %B')} {deadline.day}, {deadline.year}"
    days = abs(offset)
    plural = "s" if days != 1 else ""

    if offset < -1:
        heading = f"Proposal due in {days} days: {name}"
        message = (f"The proposal for {event} is due on {when}, {days} days from now. "
                   "Obtain it from the event head and submit it before the deadline.")
    elif offset == -1:
        heading = f"Proposal due tomorrow: {name}"
        message = (f"The proposal for {event} is due tomorrow, {when}. "
                   "Obtain it from the event head and submit it before the deadline.")
    elif offset == 0:
        heading = f"Proposal due today: {name}"
        message = (f"The proposal for {event} is due today, {when}. "
                   "Obtain it from the event head and submit it before the end of the day.")
    else:
        heading = f"Proposal overdue: {name}"
        message = (f"The proposal for {event} was due on {when} and is now {days} day{plural} overdue. "
                   "Obtain it from the event head and submit it as soon as possible.")

    return heading[:200], message


def deadline_state(deadline, today, submitted):
    """('', text) or ('overdue'|'soon', text) for the details page."""
    if deadline is None:
        return "", "No lead time set"
    if submitted:
        return "", "Submitted"
    remaining = (deadline - today).days
    if remaining < 0:
        return "overdue", f"{abs(remaining)} day{'s' if remaining != -1 else ''} overdue"
    if remaining == 0:
        return "soon", "Due today"
    return ("soon" if remaining <= 7 else ""), f"{remaining} day{'s' if remaining != 1 else ''} remaining"
