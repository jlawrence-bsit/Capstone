"""Equipment Disposal: the equipment that was condemned.

Runs the same statements as migrations/manual/44_condemned_equipment.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: c1e7a5b9d3f2
Revises: b9d5f3a7c2e4
"""

from pathlib import Path

from alembic import op

revision = "c1e7a5b9d3f2"
down_revision = "b9d5f3a7c2e4"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "44_condemned_equipment.sql"


def upgrade():
    op.execute("\n".join(line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
                         if line.strip().upper() not in ("BEGIN;", "COMMIT;")))


def downgrade():
    op.execute("DROP TABLE IF EXISTS condemned_equipment")
