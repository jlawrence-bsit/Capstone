"""Laboratories: the text values of a stations file are kept on each station.

Runs the same statements as migrations/manual/31_lab_station_details.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: c4e8a2f6d1b9
Revises: b2d6f8a1c3e5
"""

from pathlib import Path

from alembic import op

revision = "c4e8a2f6d1b9"
down_revision = "b2d6f8a1c3e5"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "31_lab_station_details.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("ALTER TABLE lab_stations DROP CONSTRAINT IF EXISTS ck_lab_station_details")
    op.execute("ALTER TABLE lab_stations DROP COLUMN IF EXISTS details")
