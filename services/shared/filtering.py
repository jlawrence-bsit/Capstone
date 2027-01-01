"""The filter dropdowns of the list pages: their choices, and how many records each one has.

A list describes its filters as {name: SQL condition} (only those in use). The number beside a choice follows every other
filter and the search, but not its own filter, so it is what choosing it would show. One query counts a whole page.

A filter can have several choices at once (Laboratory 1 and Laboratory 3): a record with any of them is shown. They are kept as one
text, in the address too: "1||3". picks() gives them one by one.
"""
from collections import Counter

from sqlalchemy import String, and_, cast, func, literal, or_, union_all

from database.connection import db

BLANK = "none"  # the value of "No Office", "No Condition", ... (never a real value: services.lab_custodian.it_assets.BLANK_WORDS)

SEPARATOR = "||"  # between the choices of one filter (static/js/app.js chosenOf)
MOST = 100  # choices of one filter


def picks(value):
    """The choices a filter has in use, one by one: "1||3" -> ["1", "3"]; none -> []."""
    return [one.strip() for one in str(value or "").split(SEPARATOR) if one.strip()]


def picked(args, name, allowed=None, longest=255, read=str):
    """The choices of a filter in the address, as one text. allowed: the values there are, or a test of one; any other is left out.
    read: how a value is understood (str.upper, ...)."""
    sent = args.getlist(name) if hasattr(args, "getlist") else [args.get(name)]
    values = [read(one[:longest].strip()) for text in sent for one in picks(text)]
    fits = allowed if callable(allowed) else (lambda value: allowed is None or value in allowed)
    return SEPARATOR.join(list(dict.fromkeys(value for value in values if value and fits(value)))[:MOST])


def is_id(value):
    """For picked(): the number of a record, or a year."""
    return value.isascii() and value.isdigit() and len(value) < 10 and int(value) > 0


def any_of(condition, value):
    """The records of any of the chosen values. condition(one value) gives those of one."""
    return or_(*(condition(one) for one in picks(value)))


def words(value):
    """The chosen values in one line, for the heading of an export."""
    return ", ".join(picks(value))


def names(choices, value):
    """The same by the names the dropdown gives them. choices: those of listed() or found()."""
    known = {str(choice[0]).lower(): choice[1] for choice in choices}
    return ", ".join(str(known.get(one.lower(), one)) for one in picks(value))


def fold(value):
    """What a value counts as: "IRENE  Pineda " and "Irene Pineda" are the same choice, whatever the capitals and spaces."""
    return " ".join(str(value).split()).lower()


def equals(column, value):
    """The records with this text (or any of several), whatever its capitals and spaces; BLANK: those without any."""
    if SEPARATOR in value:
        return any_of(lambda one: equals(column, one), value)
    if value.lower() == BLANK:
        return func.coalesce(func.btrim(column), "") == ""
    return func.lower(func.btrim(func.regexp_replace(column, r"\s+", " ", "g"))) == fold(value)


def count(base, conditions, groups):
    """{filter: {value: records}} in one query.

    base: the query of every record of the list (with select_from, no filters or sort). groups: {filter: a column (each
    value found in it), or {value: SQL condition}}. A value without any record in the whole list is left out."""
    base, parts = base.order_by(None), []
    for name, group in groups.items():
        others = [condition for key, condition in conditions.items() if key != name]
        shown = func.count().filter(and_(*others)) if others else func.count()
        if isinstance(group, dict):
            parts += [base.filter(condition).with_entities(literal(name), literal(str(value)), shown, func.count())
                      for value, condition in group.items()]
        else:
            parts.append(base.with_entities(literal(name), cast(group, String), shown, func.count()).group_by(group))
    found = {name: {} for name in groups}
    if parts:
        for name, value, matching, every in db.session.execute(union_all(*(part.statement for part in parts))):
            if every:
                value = (value or "").strip()
                found[name][value] = found[name].get(value, 0) + matching
    return found


def listed(every, labels, counted):
    """Choices with fixed names: [("", every), (value, text, records), ...]. labels: {value: text}, or the names alone."""
    known = Counter()
    for value, n in counted.items():
        known[fold(value)] += n
    pairs = labels.items() if isinstance(labels, dict) else [(name, name) for name in labels]
    return [("", every)] + [(value, text, known[fold(value)]) for value, text in pairs]


def found(every, counted, chosen="", blank=None, key=str.lower, reverse=False, text=str):
    """Choices from the values in use, each once whatever its capitals and spaces. blank: the name of the choice for the records
    without a value; it is there only when some have one. chosen: kept in the list even when no record has it any more."""
    merged = {}
    for value, n in counted.items():
        if str(value or "").strip():
            value = " ".join(str(value).split())
            spelling, total = merged.get(fold(value), (value, 0))
            merged[fold(value)] = (min(spelling, value), total + n)
    choices = [("", every)] + [(value, text(value), n) for value, n in
                               sorted(merged.values(), key=lambda pair: key(pair[0]), reverse=reverse)]
    if blank and merged and "" in counted:
        choices.append((BLANK, blank, counted[""]))
    for one in picks(chosen):
        if fold(one) not in {fold(choice[0]) for choice in choices}:
            choices.append((one, blank if blank and one.lower() == BLANK else text(one), 0))
    return choices


def numbers(options):
    """What a page with live filters sends with its results: {filter: {value: records}} (macros.html, filter_counts)."""
    return {name: {str(choice[0]): choice[2] for choice in choices if len(choice) > 2} for name, choices in options.items()}
