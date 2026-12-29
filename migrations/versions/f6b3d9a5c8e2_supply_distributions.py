"""Supply Distribution: what was given out, when, and to how many people.

Runs the same statements as migrations/manual/38_supply_distributions.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: f6b3d9a5c8e2
Revises: e5a2c8d4f7b1
"""

from pathlib import Path

from alembic import op

revision = "f6b3d9a5c8e2"
down_revision = "e5a2c8d4f7b1"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "38_supply_distributions.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("DROP TABLE IF EXISTS supply_distribution_items, supply_distributions")
