"""Archive of deleted laboratories, maintenance schedules and maintenance records.

Runs the same statements as migrations/manual/37_deleted_records.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: e5a2c8d4f7b1
Revises: d3f9b6c2e8a4
"""

from pathlib import Path

from alembic import op

revision = "e5a2c8d4f7b1"
down_revision = "d3f9b6c2e8a4"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "37_deleted_records.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("DROP TABLE IF EXISTS deleted_records")
