"""Inventory reports that were saved.

Runs the same statements as migrations/manual/50_inventory_reports.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: c6e1a9f4b2d7
Revises: b5d9f3c7a1e8
"""

from pathlib import Path

from alembic import op

revision = "c6e1a9f4b2d7"
down_revision = "b5d9f3c7a1e8"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "50_inventory_reports.sql"


def upgrade():
    op.execute("\n".join(line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
                         if line.strip().upper() not in ("BEGIN;", "COMMIT;")))


def downgrade():
    op.execute("DROP TABLE IF EXISTS inventory_reports")
