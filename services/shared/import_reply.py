"""Answers of the import pages (static/js/import_send.js sends the file and Confirm in the background).

A refused import answers with its reason, shown as a notification on the page the person is on; an accepted one answers
with the page to open. Without JavaScript the same answers are an ordinary message and redirect."""
from flask import flash, jsonify, redirect, request


def _background():
    return request.headers.get("X-Requested-With") == "import"


def refused(message, url):
    """The import did not go through: `message` on the page that is open (`url` without JavaScript)."""
    if _background():
        return jsonify(error=message), 422
    flash(message, "error")
    return redirect(url)


def opened(url):
    """The page that comes next; messages flashed before this are shown there."""
    return jsonify(url=url) if _background() else redirect(url)
