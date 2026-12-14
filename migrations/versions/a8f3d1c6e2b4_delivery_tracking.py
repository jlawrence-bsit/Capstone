"""Delivery tracking: quantities, receiving details, confirmation and delivery history.

Runs the same statements as migrations/manual/14_delivery_tracking.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: a8f3d1c6e2b4
Revises: c2e8f4a6b9d1
"""

from pathlib import Path

from alembic import op

revision = "a8f3d1c6e2b4"
down_revision = "c2e8f4a6b9d1"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "14_delivery_tracking.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("DROP TABLE IF EXISTS delivery_transactions")
    for constraint in ("ck_delivery_item_delivered", "ck_delivery_item_final", "ck_delivery_item_delay_reason"):
        op.execute(f"ALTER TABLE delivery_items DROP CONSTRAINT IF EXISTS {constraint}")
    for column in ("delivered_quantity", "proposal_id", "receiving_office", "delay_reason", "revised_expected_date",
                   "actual_delivery_date", "received_by", "reference_no", "confirmed_at", "confirmed_by"):
        op.execute(f"ALTER TABLE delivery_items DROP COLUMN IF EXISTS {column}")
