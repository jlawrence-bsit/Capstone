"""When a serviceable life ends, by the full acquisition date: PCs acquired on 05/01/2023 with 5 years end on 05/01/2028.

Only the acquisition year of an asset is saved with it; the full date is in the file it was imported from (asset_imports.acquired_on shows the
same one). Of an asset whose day is not known, the last year counts as a whole: it ends on December 31, in whole years only. Used by it_assets.serviceable_life,
the Serviceable Life filter, the reminders (serviceable_life_reminders) and the figures of the dashboards, so they always agree."""
from collections import namedtuple
from datetime import date, timedelta

from flask import has_app_context
from sqlalchemy import func

from database.connection import db
from database.models import ItAssetImport

Term = namedtuple("Term", "start end exact")  # exact: the full acquisition date is known
_READ = {}  # {import id: (what it was read from, {asset id: day})}: a saved file is read once, not for every page


# ------------------------------------------------------------------ the dates
def _find_days():
    from services.lab_custodian import pc_distribution
    R, found = ItAssetImport, {}
    marks = db.session.query(R.import_id, func.md5(R.report), func.md5(R.column_map)).order_by(R.imported_at.desc(), R.import_id.desc()).all()
    old = [number for number, *mark in marks if _READ.get(number, (None,))[0] != mark]
    saved = {number: mark for number, *mark in marks}
    for record in db.session.query(R.import_id, R.report, R.column_map).filter(R.import_id.in_(old)) if old else ():
        _READ[record.import_id] = saved[record.import_id], pc_distribution.import_dates(record)
    for number in set(_READ) - set(saved):
        _READ.pop(number, None)
    for number, *_ in marks:
        for asset_id, day in _READ.get(number, (None, {}))[1].items():
            found.setdefault(asset_id, []).append(day)
    return found


def days():
    """{asset id: the acquisition dates its files have, the newest file first}."""
    from services.lab_custodian import serviceable_life_items
    return serviceable_life_items._once("_serviceable_life_days", _find_days, {})


def day_of(asset_id, year):
    """The full acquisition date of an asset, of its saved year, or None."""
    if not asset_id or not year or not has_app_context():
        return None
    return next((day for day in days().get(asset_id, ()) if day.year == year), None)


# ------------------------------------------------------------------ counting
def add_years(day, years):
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # February 29
        return day.replace(year=day.year + years, day=28)


def term(year, life, day=None):
    """The serviceable life of what was acquired in a year, on a day of it when that is known."""
    return Term(day, add_years(day, life), True) if day else Term(date(year, 1, 1), date(year + life, 12, 31), False)


def whole_years(since, until):
    """Full years between two dates, the earlier first."""
    years = until.year - since.year
    return years - (add_years(since, years) > until)


def _months(since, until):
    months = (until.year - since.year) * 12 + until.month - since.month
    last = (date(until.year + until.month // 12, until.month % 12 + 1, 1) - timedelta(days=1)).day
    return months - (min(since.day, last) > until.day)


def _count(n, word):
    return f"{n} {word}{'s' if n != 1 else ''}"


def span(since, until, exact=True):
    """The time between two dates in words: "1 year, 4 months", "12 days". Not exact: in whole years."""
    if not exact:
        years = whole_years(since, until)
        return _count(years, "year") if years else "less than a year"
    years, months = divmod(_months(since, until), 12)
    if years or months:
        return ", ".join(_count(n, word) for n, word in ((years, "year"), (months, "month")) if n)
    return _count((until - since).days, "day")


def passed(term, on):
    return on > term.end


def left(term, on):
    """The full years left; -1 once it ended."""
    return -1 if passed(term, on) else whole_years(on, term.end)


def left_words(term, on):
    """What is left of it: "1 year, 4 months left", "Ends today", "Ended 3 months ago"."""
    if passed(term, on):
        return f"Ended {span(term.end, on, term.exact)} ago"
    if term.exact and term.end == on:
        return "Ends today"
    words = span(on, term.end, term.exact)
    return words[0].upper() + words[1:] + " left"


def status(term, on):
    """within, ending (less than a year left) or beyond."""
    years = left(term, on)
    return "beyond" if years < 0 else "within" if years else "ending"


def reached(term, on):
    """Whether its end has come: the day itself counts, and the whole last year when only the year is known."""
    return term.end <= on if term.exact else term.end.year <= on.year


def near(term, on, years):
    """Whether this many years are left, or fewer."""
    return term.end <= add_years(on, years) if term.exact else term.end.year - on.year <= years
