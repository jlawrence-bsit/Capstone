"""Supplier deliveries: one record per supplier and category, with many items.

Runs the same statements as migrations/manual/16_supplier_deliveries.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: c9d3f6b2e8a4
Revises: b4e7c1a9d2f5
"""

from pathlib import Path

from alembic import op

revision = "c9d3f6b2e8a4"
down_revision = "b4e7c1a9d2f5"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "16_supplier_deliveries.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    # The old one-item layout cannot hold these records. Restore a backup made before the upgrade instead.
    raise NotImplementedError("Restore a backup made before 16_supplier_deliveries.sql.")
