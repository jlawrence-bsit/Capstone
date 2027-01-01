"""What several parts of one page read from the database, read once for that page."""
from flask import has_request_context, request


def _kept():
    asked = request._get_current_object()  # not g: nothing is ever carried to another page
    if not hasattr(asked, "page_cache"):
        asked.page_cache = {}
    return asked.page_cache


def once(name, find):
    """find(), kept with this one request when it only shows a page (GET). One that saves reads the database each time."""
    if not has_request_context() or request.method != "GET":
        return find()
    kept = _kept()
    if name not in kept:
        kept[name] = find()
    return kept[name]


def forget():
    if has_request_context():
        _kept().clear()
