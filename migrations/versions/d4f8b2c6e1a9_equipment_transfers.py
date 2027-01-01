"""Transfer Report: each transfer of equipment between laboratories.

Runs the same statements as migrations/manual/45_equipment_transfers.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: d4f8b2c6e1a9
Revises: c1e7a5b9d3f2
"""

from pathlib import Path

from alembic import op

revision = "d4f8b2c6e1a9"
down_revision = "c1e7a5b9d3f2"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "45_equipment_transfers.sql"


def upgrade():
    op.execute("\n".join(line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
                         if line.strip().upper() not in ("BEGIN;", "COMMIT;")))


def downgrade():
    op.execute("DROP TABLE IF EXISTS equipment_transfer_items; DROP TABLE IF EXISTS equipment_transfers")
