"""Event IDs get a prefix: 2026-0001 becomes EVT-2026-0001.

Runs the same statements as migrations/manual/17_event_id_prefix.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: e1f4a7c2d9b6
Revises: c9d3f6b2e8a4
"""

from pathlib import Path

from alembic import op

revision = "e1f4a7c2d9b6"
down_revision = "c9d3f6b2e8a4"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "17_event_id_prefix.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("""
        CREATE OR REPLACE FUNCTION program_events_set_code() RETURNS trigger AS $fn$
        BEGIN
            IF NEW.event_code IS NULL THEN
                NEW.event_code := procurement_next_code('program_events', 'event_code', NEW.created_at);
            END IF;
            RETURN NEW;
        END;
        $fn$ LANGUAGE plpgsql;
        DROP FUNCTION IF EXISTS event_next_code(TIMESTAMPTZ);
        ALTER TABLE program_events DROP CONSTRAINT IF EXISTS ck_program_event_code;
        UPDATE program_events SET event_code = RIGHT(event_code, 9);
        ALTER TABLE program_events ALTER COLUMN event_code TYPE VARCHAR(9);
        ALTER TABLE program_events ADD CONSTRAINT ck_program_event_code CHECK (event_code ~ '^[0-9]{4}-[0-9]{4}$');
    """)
