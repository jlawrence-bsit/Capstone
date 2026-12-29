"""Event IDs: the year first and two digits. EVT-2026-0001 becomes 2026-EVT-01.

Runs the same statements as migrations/manual/41_event_id_format.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: c5e1a8d3f7b2
Revises: d6f1b4a9e3c7
"""

from pathlib import Path

from alembic import op

revision = "c5e1a8d3f7b2"
down_revision = "d6f1b4a9e3c7"
branch_labels = None
depends_on = None

_MANUAL = Path(__file__).resolve().parents[1] / "manual"


def _run(name):
    lines = [
        line for line in (_MANUAL / name).read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def upgrade():
    _run("41_event_id_format.sql")


def downgrade():
    op.execute("ALTER TABLE program_events DROP CONSTRAINT IF EXISTS ck_program_event_code")
    op.execute("UPDATE program_events SET event_code = 'EVT-' || LEFT(event_code, 4) || '-' "
               "|| LPAD(SUBSTRING(event_code FROM 10), 4, '0') WHERE event_code ~ '^[0-9]{4}-EVT-'")
    _run("17_event_id_prefix.sql")
