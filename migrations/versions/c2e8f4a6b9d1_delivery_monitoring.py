"""Delivery Monitoring items (Bidding / On Delivery).

Runs the same statements as migrations/manual/13_delivery_monitoring.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: c2e8f4a6b9d1
Revises: b8d2f5a1c7e4
"""

from pathlib import Path

from alembic import op

revision = "c2e8f4a6b9d1"
down_revision = "b8d2f5a1c7e4"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "13_delivery_monitoring.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("DROP TABLE IF EXISTS delivery_items")
