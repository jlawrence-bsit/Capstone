"""Laboratory Management: the list of components of a PC.

Runs the same statements as migrations/manual/47_pc_components.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: f1b7d4a8c3e5
Revises: e6a9c3d7f2b4
"""

from pathlib import Path

from alembic import op

revision = "f1b7d4a8c3e5"
down_revision = "e6a9c3d7f2b4"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "47_pc_components.sql"


def upgrade():
    op.execute("\n".join(line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
                         if line.strip().upper() not in ("BEGIN;", "COMMIT;")))


def downgrade():
    op.execute("DROP TABLE IF EXISTS pc_components")
