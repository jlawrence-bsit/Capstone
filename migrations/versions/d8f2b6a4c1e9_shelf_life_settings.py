"""IT asset shelf life and its reminder are system settings.

Runs the same statements as migrations/manual/32_shelf_life_settings.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: d8f2b6a4c1e9
Revises: c4e8a2f6d1b9
"""

from pathlib import Path

from alembic import op

revision = "d8f2b6a4c1e9"
down_revision = "c4e8a2f6d1b9"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "32_shelf_life_settings.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("ALTER TABLE system_color DROP CONSTRAINT IF EXISTS ck_system_shelf_life_reminder_years")
    op.execute("ALTER TABLE system_color DROP CONSTRAINT IF EXISTS ck_system_shelf_life_years")
    op.execute("ALTER TABLE system_color DROP COLUMN IF EXISTS shelf_life_reminder_years")
    op.execute("ALTER TABLE system_color DROP COLUMN IF EXISTS shelf_life_years")
