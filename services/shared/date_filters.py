"""Quick choices of the date filters (macros.html date_range, static/js/date_range.js), in Philippine time."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

MANILA = ZoneInfo("Asia/Manila")


def today():
    return datetime.now(MANILA).date()


def past_presets():
    """For records that already happened: (key, label, days back or None, from, to).

    A choice with days back is sent as its key where the server knows it (users/admin/routes.py RANGE_PRESETS), so a
    bookmarked "Last 7 days" keeps moving with the calendar. The others are sent as their two dates."""
    on = today()
    first = on.replace(day=1)
    previous = first - timedelta(days=1)

    def back(days):
        return days, (on - timedelta(days=days)).isoformat(), on.isoformat()

    yesterday = (on - timedelta(days=1)).isoformat()
    return [
        ("today", "Today", *back(0)),
        ("yesterday", "Yesterday", None, yesterday, yesterday),
        ("7d", "Last 7 days", *back(6)),
        ("30d", "Last 30 days", *back(29)),
        ("90d", "Last 90 days", *back(89)),
        ("this_month", "This month", None, first.isoformat(), on.isoformat()),
        ("last_month", "Last month", None, previous.replace(day=1).isoformat(), previous.isoformat()),
        ("this_year", "This year", None, on.replace(month=1, day=1).isoformat(), on.isoformat()),
    ]
