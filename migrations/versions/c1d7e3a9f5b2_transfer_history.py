"""Import & Export History: the files imported to and exported from the system.

Runs the same statements as migrations/manual/35_transfer_history.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: c1d7e3a9f5b2
Revises: f4b8d6e1a3c2
"""

from pathlib import Path

from alembic import op

revision = "c1d7e3a9f5b2"
down_revision = "f4b8d6e1a3c2"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "35_transfer_history.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("DROP TABLE IF EXISTS transfer_history")
