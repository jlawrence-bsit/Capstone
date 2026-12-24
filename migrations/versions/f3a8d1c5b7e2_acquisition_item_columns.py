"""Delivery and Acquisition: keep the columns of each acquisition's Delivered Items List.

Runs the same statements as migrations/manual/28_acquisition_item_columns.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: f3a8d1c5b7e2
Revises: e7b2c9d4a6f8
"""

from pathlib import Path

from alembic import op

revision = "f3a8d1c5b7e2"
down_revision = "e7b2c9d4a6f8"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "28_acquisition_item_columns.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("ALTER TABLE delivery_acquisitions DROP CONSTRAINT IF EXISTS ck_delivery_acquisition_item_columns")
    op.execute("ALTER TABLE delivery_acquisitions DROP COLUMN IF EXISTS item_columns")
