"""Independent deletes: a permanently deleted row stays, hidden, while other records refer to it.

Runs the same statements as migrations/manual/15_independent_deletes.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: b4e7c1a9d2f5
Revises: a8f3d1c6e2b4
"""

from pathlib import Path

from alembic import op

revision = "b4e7c1a9d2f5"
down_revision = "a8f3d1c6e2b4"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "15_independent_deletes.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("ALTER TABLE procurement_proposals DROP COLUMN IF EXISTS purged_at")
    op.execute("ALTER TABLE program_events DROP COLUMN IF EXISTS purged_at")
