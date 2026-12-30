"""Items other than PCs can have a serviceable life.

Runs the same statements as migrations/manual/43_serviceable_life_items.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: b9d5f3a7c2e4
Revises: a8c4e2f6b9d1
"""

from pathlib import Path

from alembic import op

revision = "b9d5f3a7c2e4"
down_revision = "a8c4e2f6b9d1"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "43_serviceable_life_items.sql"


def upgrade():
    op.execute("\n".join(line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
                         if line.strip().upper() not in ("BEGIN;", "COMMIT;")))


def downgrade():
    op.execute("DROP TABLE IF EXISTS serviceable_life_items")
