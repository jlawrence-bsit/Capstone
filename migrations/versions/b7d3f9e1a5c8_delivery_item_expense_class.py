"""Delivery items keep the expense class (MOOE, PS, CO) of the proposal they were imported from.

Runs the same statements as migrations/manual/24_delivery_item_expense_class.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: b7d3f9e1a5c8
Revises: a6c2e8d4b1f7
"""

from pathlib import Path

from alembic import op

revision = "b7d3f9e1a5c8"
down_revision = "a6c2e8d4b1f7"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "24_delivery_item_expense_class.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("ALTER TABLE delivery_items DROP COLUMN IF EXISTS expense_class;")
