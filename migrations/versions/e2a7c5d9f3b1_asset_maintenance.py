"""IT asset maintenance: schedules, the items that follow them and the records.

Runs the same statements as migrations/manual/33_asset_maintenance.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: e2a7c5d9f3b1
Revises: d8f2b6a4c1e9
"""

from pathlib import Path

from alembic import op

revision = "e2a7c5d9f3b1"
down_revision = "d8f2b6a4c1e9"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "33_asset_maintenance.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    for table in ("maintenance_records", "asset_maintenance", "maintenance_schedules"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
