"""Transfer Report numbers with two digits.

Runs the same statements as migrations/manual/49_transfer_report_numbers.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: b5d9f3c7a1e8
Revises: a2c8e5b9d4f6
"""

from pathlib import Path

from alembic import op

revision = "b5d9f3c7a1e8"
down_revision = "a2c8e5b9d4f6"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "49_transfer_report_numbers.sql"


def upgrade():
    op.execute("\n".join(line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
                         if line.strip().upper() not in ("BEGIN;", "COMMIT;")))


def downgrade():
    """The numbers stay as they are."""
