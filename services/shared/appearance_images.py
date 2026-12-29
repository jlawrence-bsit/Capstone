"""The uploaded system logo and login background (Appearance & Branding), kept in the database (appearance_images) so that
every device shows them.

Pages still open them as ordinary files of static/uploads, which each computer has for itself: shown() gets a file this
computer does not have from the database, and adds to the database a file only this computer has (uploaded before the table
was there). An image found nowhere gives None, and the page shows the default one.
"""
import os
import re
import time
import uuid
from pathlib import Path

from flask import current_app
from sqlalchemy import text

from database.connection import db

LOGO, BACKGROUND = "logo", "background"
# Where each one is: its folder in static/, and its column in system_color.
FOLDERS = {LOGO: "uploads/system-logos", BACKGROUND: "uploads/auth-backgrounds"}
_COLUMNS = {LOGO: "logo_image_path", BACKGROUND: "background_image_path"}
_NAME = re.compile(r"[a-f0-9]{32}\.(jpg|png|webp)")
_CHECK_AGAIN = {True: 600, False: 60}  # seconds, after an image was found or not: pages ask at every request
_checked = {}  # {(kind, path): (found, when to look again)}
_SAVE = text("""INSERT INTO appearance_images (kind, path, body) SELECT :kind, :path, :body
    ON CONFLICT (kind) DO UPDATE SET path = EXCLUDED.path, body = EXCLUDED.body, updated_at = CURRENT_TIMESTAMP""")


def _ready(connection):
    """Whether migrations/manual/40_appearance_images.sql was run. Without it an image is only on the computer it was uploaded on."""
    return connection.execute(text("SELECT to_regclass('appearance_images')")).scalar() is not None


# ------------------------------------------------------------------ keeping (the caller commits)
def keep(kind, path, body):
    """The image just uploaded, in place of the one before it."""
    if _ready(db.session):
        db.session.execute(_SAVE, {"kind": kind, "path": path, "body": body})


def remove(kind):
    """The default image is used again."""
    if _ready(db.session):
        db.session.execute(text("DELETE FROM appearance_images WHERE kind = :kind"), {"kind": kind})


# ------------------------------------------------------------------ showing
def shown(kind, path):
    """path, once its file is on this computer; None when there is no such image, for the default one."""
    if not path:
        return None
    file = Path(current_app.static_folder) / path
    here = file.is_file()
    if Path(path).parent.as_posix() != FOLDERS[kind] or not _NAME.fullmatch(Path(path).name):
        return path if here else None  # not an uploaded one

    found, until = _checked.get((kind, path), (here, 0))
    if time.monotonic() < until and found == here:
        return path if here else None
    try:
        # A connection of its own: the page being made keeps its own transaction.
        with db.engine.begin() as connection:
            if not _ready(connection):
                pass
            elif here:
                _share(connection, kind, path, file)
            else:
                here = _fetch(connection, kind, path, file)
    except Exception:  # noqa: BLE001 - a page is never refused because of its logo
        current_app.logger.exception("The %s image could not be read or kept.", kind)
    _checked[(kind, path)] = (here, time.monotonic() + _CHECK_AGAIN[here])
    return path if here else None


def _share(connection, kind, path, file):
    """Add the file of this computer, if the database does not have it and it is still the image in use."""
    needed = connection.execute(text(
        f"SELECT 1 FROM system_color WHERE id = 1 AND {_COLUMNS[kind]} = :path"
        " AND NOT EXISTS (SELECT 1 FROM appearance_images WHERE kind = :kind AND path = :path)"), {"kind": kind, "path": path}).scalar()
    if needed:
        connection.execute(_SAVE, {"kind": kind, "path": path, "body": file.read_bytes()})


def _fetch(connection, kind, path, file):
    body = connection.execute(text("SELECT body FROM appearance_images WHERE kind = :kind AND path = :path"),
                              {"kind": kind, "path": path}).scalar()
    if body is None:
        return False
    file.parent.mkdir(parents=True, exist_ok=True)
    partial = file.with_name(f"{uuid.uuid4().hex}.part")  # never half a file, even when two pages ask at once
    try:
        partial.write_bytes(bytes(body))
        os.replace(partial, file)
    finally:
        partial.unlink(missing_ok=True)
    return True
