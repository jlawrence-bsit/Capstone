"""IT assets keep only the year of acquisition: acquisition_date becomes acquisition_year.

Runs the same statements as migrations/manual/21_acquisition_year.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: d5a9e3b7c2f4
Revises: b4d8f2a6c1e9
"""

from pathlib import Path

from alembic import op

revision = "d5a9e3b7c2f4"
down_revision = "b4d8f2a6c1e9"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "21_acquisition_year.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    # The day and month are gone; January 1 of the year is put back.
    op.execute(
        "ALTER TABLE it_assets ADD COLUMN IF NOT EXISTS acquisition_date DATE;"
        " UPDATE it_assets SET acquisition_date = MAKE_DATE(acquisition_year, 1, 1) WHERE acquisition_year IS NOT NULL;"
        " CREATE INDEX IF NOT EXISTS idx_it_assets_acquisition ON it_assets (acquisition_date);"
        " DROP INDEX IF EXISTS idx_it_assets_acquisition_year;"
        " ALTER TABLE it_assets DROP CONSTRAINT IF EXISTS ck_it_asset_acquisition_year;"
        " ALTER TABLE it_assets DROP COLUMN IF EXISTS acquisition_year;"
    )
