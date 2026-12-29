"""Import & Export History: the files themselves, to download on every device.

Runs the same statements as migrations/manual/39_transfer_files.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: a4e7c1f9b3d6
Revises: f6b3d9a5c8e2
"""

from pathlib import Path

from alembic import op

revision = "a4e7c1f9b3d6"
down_revision = "f6b3d9a5c8e2"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "39_transfer_files.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("DROP TABLE IF EXISTS transfer_files")
