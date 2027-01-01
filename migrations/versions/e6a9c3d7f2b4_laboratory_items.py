"""Laboratory Management: the equipment of a laboratory that is at no PC.

Runs the same statements as migrations/manual/46_laboratory_items.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: e6a9c3d7f2b4
Revises: d4f8b2c6e1a9
"""

from pathlib import Path

from alembic import op

revision = "e6a9c3d7f2b4"
down_revision = "d4f8b2c6e1a9"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "46_laboratory_items.sql"


def upgrade():
    op.execute("\n".join(line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
                         if line.strip().upper() not in ("BEGIN;", "COMMIT;")))


def downgrade():
    op.execute("DROP TABLE IF EXISTS laboratory_items")
