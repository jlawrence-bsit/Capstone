"""Laboratories: each laboratory keeps its own station columns; a station slot is any of them.

Runs the same statements as migrations/manual/29_lab_station_columns.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: a9c4e2f7b1d3
Revises: f3a8d1c5b7e2
"""

from pathlib import Path

from alembic import op

revision = "a9c4e2f7b1d3"
down_revision = "f3a8d1c5b7e2"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "29_lab_station_columns.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    # Only when every asset at a station is in one of the five usual slots.
    op.execute("ALTER TABLE it_assets DROP CONSTRAINT IF EXISTS ck_it_asset_station_slot")
    op.execute("ALTER TABLE it_assets ADD CONSTRAINT ck_it_asset_station_slot CHECK ("
               "(station_id IS NULL AND station_slot IS NULL) OR (station_id IS NOT NULL AND station_slot IN "
               "('system_unit', 'monitor', 'keyboard', 'mouse', 'ups')))")
    op.execute("ALTER TABLE laboratories DROP CONSTRAINT IF EXISTS ck_laboratory_station_columns")
    op.execute("ALTER TABLE laboratories DROP COLUMN IF EXISTS station_columns")
