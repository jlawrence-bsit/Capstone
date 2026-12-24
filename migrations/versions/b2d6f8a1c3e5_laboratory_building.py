"""Laboratories: the room and the building are kept apart.

Runs the same statements as migrations/manual/30_laboratory_building.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: b2d6f8a1c3e5
Revises: a9c4e2f7b1d3
"""

from pathlib import Path

from alembic import op

revision = "b2d6f8a1c3e5"
down_revision = "a9c4e2f7b1d3"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "30_laboratory_building.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("ALTER TABLE laboratories DROP COLUMN IF EXISTS building")
