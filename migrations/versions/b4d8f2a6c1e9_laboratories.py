"""Laboratories: the computer laboratories, their stations and the IT assets at each station.

Runs the same statements as migrations/manual/20_laboratories.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: b4d8f2a6c1e9
Revises: c7e2a9d4f1b8
"""

from pathlib import Path

from alembic import op

revision = "b4d8f2a6c1e9"
down_revision = "c7e2a9d4f1b8"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "20_laboratories.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute(
        "DROP INDEX IF EXISTS uq_it_assets_station_slot;"
        " ALTER TABLE it_assets DROP CONSTRAINT IF EXISTS ck_it_asset_station_slot;"
        " ALTER TABLE it_assets DROP COLUMN IF EXISTS station_slot;"
        " ALTER TABLE it_assets DROP COLUMN IF EXISTS station_id;"
        " DROP TABLE IF EXISTS lab_stations; DROP TABLE IF EXISTS laboratories;"
    )
