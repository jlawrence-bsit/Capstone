"""Transfer Report: the proof of a transfer.

Runs the same statements as migrations/manual/48_equipment_transfer_files.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: a2c8e5b9d4f6
Revises: f1b7d4a8c3e5
"""

from pathlib import Path

from alembic import op

revision = "a2c8e5b9d4f6"
down_revision = "f1b7d4a8c3e5"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "48_equipment_transfer_files.sql"


def upgrade():
    op.execute("\n".join(line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
                         if line.strip().upper() not in ("BEGIN;", "COMMIT;")))


def downgrade():
    op.execute("DROP TABLE IF EXISTS equipment_transfer_files")
