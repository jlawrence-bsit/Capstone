"""Asset Maintenance: an interval in weeks or months.

Runs the same statements as migrations/manual/36_maintenance_weeks.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: d3f9b6c2e8a4
Revises: c1d7e3a9f5b2
"""

from pathlib import Path

from alembic import op

revision = "d3f9b6c2e8a4"
down_revision = "c1d7e3a9f5b2"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "36_maintenance_weeks.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    # Refused by the database while a schedule still has weeks.
    op.execute("ALTER TABLE maintenance_schedules DROP CONSTRAINT IF EXISTS ck_maintenance_schedule_interval")
    op.execute("ALTER TABLE maintenance_schedules ADD CONSTRAINT ck_maintenance_schedule_interval CHECK (interval_months BETWEEN 1 AND 60)")
