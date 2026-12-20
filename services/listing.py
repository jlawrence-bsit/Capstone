"""Query-string values that every list page reads the same way: rows per page and a from/to date filter."""
from datetime import date

PAGE_SIZES = (10, 25, 50, 100)


def page_size(args, default=10):
    """Rows per page; anything that is not offered falls back to the default."""
    size = args.get("per_page", default, type=int)
    return size if size in PAGE_SIZES else default


def iso_date(value):
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def date_span(args, start_name="from", end_name="to"):
    """The two dates of a date filter, put in order; None for a side that is empty or not a date."""
    start, end = iso_date(args.get(start_name)), iso_date(args.get(end_name))
    if start and end and start > end:
        start, end = end, start
    return start, end
