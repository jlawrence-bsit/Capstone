"""Delivery and Acquisition: drop the supplier; keep the columns of each record's items table.

Runs the same statements as migrations/manual/27_delivery_item_columns.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: e7b2c9d4a6f8
Revises: d4a8c6e2f1b3
"""

from pathlib import Path

from alembic import op

revision = "e7b2c9d4a6f8"
down_revision = "d4a8c6e2f1b3"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "27_delivery_item_columns.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("ALTER TABLE delivery_records DROP CONSTRAINT IF EXISTS ck_delivery_record_item_columns")
    op.execute("ALTER TABLE delivery_records DROP COLUMN IF EXISTS item_columns")
    op.execute("ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS supplier VARCHAR(200)")
