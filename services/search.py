"""Search boxes: what was typed becomes LIKE patterns that match it anywhere, taken literally.

Used with ILIKE, so case does not matter. % and _ typed by the user are matched as themselves, not as wildcards
(PostgreSQL's LIKE escapes with a backslash by default).
"""
from sqlalchemy import and_, or_


def like_pattern(text):
    """'%' + text + '%', with \\, % and _ escaped."""
    text = (text or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{text}%"


def matches(text, *places):
    """Query condition: every word typed is in one of the places, in any order ("acer monitor" finds "Monitor, Acer").
    A place is a column, or a function that gives the condition for one word: place(LIKE pattern, word)."""
    return and_(*(or_(*(place(like_pattern(word), word) if callable(place) else place.ilike(like_pattern(word))
                        for place in places)) for word in (text or "").split()))
