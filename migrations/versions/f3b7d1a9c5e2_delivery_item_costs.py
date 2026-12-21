"""Delivery items get Unit Cost and AIP Ref. No.

Runs the same statements as migrations/manual/22_delivery_item_costs.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: f3b7d1a9c5e2
Revises: d5a9e3b7c2f4
"""

from pathlib import Path

from alembic import op

revision = "f3b7d1a9c5e2"
down_revision = "d5a9e3b7c2f4"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "22_delivery_item_costs.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute(
        "ALTER TABLE delivery_items DROP CONSTRAINT IF EXISTS ck_delivery_item_unit_cost;"
        " ALTER TABLE delivery_items DROP COLUMN IF EXISTS aip_ref_no;"
        " ALTER TABLE delivery_items DROP COLUMN IF EXISTS unit_cost;"
    )
