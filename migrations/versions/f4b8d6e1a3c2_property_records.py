"""Property and MOOE and Common-Use Supplies: the records imported from files.

Runs the same statements as migrations/manual/34_property_records.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: f4b8d6e1a3c2
Revises: e2a7c5d9f3b1
"""

from pathlib import Path

from alembic import op

revision = "f4b8d6e1a3c2"
down_revision = "e2a7c5d9f3b1"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "34_property_records.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("DROP TABLE IF EXISTS property_records")
