"""Appearance & Branding: the uploaded logo and login background themselves, shown on every device.

Runs the same statements as migrations/manual/40_appearance_images.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: d6f1b4a9e3c7
Revises: a4e7c1f9b3d6
"""

from pathlib import Path

from alembic import op

revision = "d6f1b4a9e3c7"
down_revision = "a4e7c1f9b3d6"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "40_appearance_images.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("DROP TABLE IF EXISTS appearance_images")
