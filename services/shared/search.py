"""Search boxes: what was typed becomes LIKE patterns that match it anywhere, taken literally.

Used with ILIKE, so case does not matter. % and _ typed by the user are matched as themselves, not as wildcards
(PostgreSQL's LIKE escapes with a backslash by default).

Two ways: matches, every word typed must be there (users, sessions, logs and histories: "Juan Cruz" is one person); and matches_any,
for the lists of items and records: "floor cpu" finds the floor mounted air conditioners and the CPUs. static/js/table_filter.js
searches the tables whose rows are all on the page the second way too.
"""
from sqlalchemy import and_, case, or_

from services.shared import event_ids


def like_pattern(text):
    """'%' + text + '%', with \\, % and _ escaped."""
    text = (text or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{text}%"


def _spellings(word):
    """The word, and for an Event ID the way older records and links write it (event_ids.py)."""
    return {word, event_ids.current(word.upper()) if word.upper().startswith("EVT-") else word, event_ids.former(word) or word}


def matches(text, *places):
    """Query condition: every word typed is in one of the places, in any order ("acer monitor" finds "Monitor, Acer").
    A place is a column, or a function that gives the condition for one word: place(LIKE pattern, word)."""
    return and_(*(_has(word, places) for word in (text or "").split()))


def _has(word, places):
    return or_(*(place(like_pattern(one), one) if callable(place) else place.ilike(like_pattern(one))
                 for one in sorted(_spellings(word)) for place in places))


_LITTLE = {"a", "an", "and", "at", "for", "in", "of", "on", "or", "the", "to", "with"}


def telling(words):
    """The words that find a record on their own. Little ones, single characters and numbers of one or two digits are in nearly every
    record: beside other words they only bring the better matches to the top."""
    return [word for word in words if len(word) > 1 and word.lower() not in _LITTLE and not (word.isdigit() and len(word) < 3)] or list(words)


def matches_any(text, *places, among):
    """Query condition: the words as they are typed ("Laboratory 1") when a record of `among`, the query of the whole list, has them so;
    otherwise at least one of the words. best_first() puts the records with more of the words at the top."""
    words = (text or "").split()
    if len(words) < 2:
        return matches(text, *places)
    together = " ".join(words)
    has_it = among.order_by(None).filter(_has(together, places)).exists().correlate(None)
    condition = or_(_has(together, places), and_(~has_it, or_(*(_has(word, places) for word in telling(words)))))
    condition.words_found = sum(case((_has(word, places), 1), else_=0) for word in words)
    return condition


def best_first(conditions):
    """For order_by, before the list's own order: [how many of the words typed a record has, the most first], or [] when it does not matter.
    conditions: {filter: condition}, the search as "q"."""
    found = getattr(conditions.get("q"), "words_found", None)
    return [] if found is None else [found.desc()]


def scorer(text, texts):
    """matches_any and best_first for a list that is already loaded: a function that gives how well a text of `texts` (in small letters)
    matches, 0 when it does not."""
    words = text.lower().split()
    together = " ".join(words)
    if len(words) < 2 or any(together in one for one in texts):
        return lambda one: int(together in one)
    needed = telling(words)
    return lambda one: sum(word in one for word in words) if any(word in one for word in needed) else 0
