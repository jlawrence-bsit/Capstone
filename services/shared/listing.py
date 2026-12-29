"""What every list page does the same way: one page of its records, and a from/to date filter."""
from datetime import date

from flask import request
from flask_sqlalchemy.pagination import Pagination

ROWS_PER_PAGE = 25  # every list and table of the system; tables whose rows are all on the page: static/js/table_pages.js


class _RowPages(Pagination):
    """Pages of a list that is already loaded."""
    def _query_items(self):
        start = (self.page - 1) * self.per_page
        return self._query_args["rows"][start:start + self.per_page]

    def _query_count(self):
        return len(self._query_args["rows"])


def page_of(records):
    """The page of `records` (a query, or a list) that the address asks for: ?page=2. A page after the last one gives the
    last one, e.g. when its records were deleted."""
    def pages(number):
        if isinstance(records, (list, tuple)):
            return _RowPages(page=number, per_page=ROWS_PER_PAGE, error_out=False, rows=records)
        return records.paginate(page=number, per_page=ROWS_PER_PAGE, error_out=False)

    found = pages(min(request.args.get("page", 1, type=int), 1_000_000))
    return found if found.items or not found.total else pages(found.pages)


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
