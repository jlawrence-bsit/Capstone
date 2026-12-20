"""Search boxes: what was typed becomes a LIKE pattern that matches it anywhere, taken literally.

Used with ILIKE, so case does not matter. % and _ typed by the user are matched as themselves, not as wildcards
(PostgreSQL's LIKE escapes with a backslash by default).
"""


def like_pattern(text):
    """'%' + text + '%', with \\, % and _ escaped."""
    text = (text or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{text}%"
