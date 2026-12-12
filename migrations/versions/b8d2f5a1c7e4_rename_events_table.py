"""Rename the events table institutional_calendar to program_events.

Runs the same statements as migrations/manual/12_rename_events_table.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: b8d2f5a1c7e4
Revises: a7c4e2b9d6f3
"""

from pathlib import Path

from alembic import op

revision = "b8d2f5a1c7e4"
down_revision = "a7c4e2b9d6f3"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "12_rename_events_table.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("""
        CREATE OR REPLACE FUNCTION institutional_calendar_set_code() RETURNS trigger AS $fn$
        BEGIN
            IF NEW.event_code IS NULL THEN
                NEW.event_code := procurement_next_code('institutional_calendar', 'event_code', NEW.created_at);
            END IF;
            RETURN NEW;
        END;
        $fn$ LANGUAGE plpgsql;
        DROP TRIGGER IF EXISTS trg_program_events_set_code ON program_events;
        ALTER TABLE program_events RENAME TO institutional_calendar;
        ALTER SEQUENCE program_events_event_id_seq RENAME TO institutional_calendar_event_id_seq;
        ALTER TABLE institutional_calendar RENAME CONSTRAINT program_events_pkey TO institutional_calendar_pkey;
        ALTER TABLE institutional_calendar RENAME CONSTRAINT program_events_department_id_fkey TO institutional_calendar_department_id_fkey;
        ALTER TABLE institutional_calendar RENAME CONSTRAINT program_events_submitted_by_fkey TO institutional_calendar_submitted_by_fkey;
        ALTER TABLE institutional_calendar RENAME CONSTRAINT program_events_deleted_by_fkey TO institutional_calendar_deleted_by_fkey;
        ALTER TABLE institutional_calendar RENAME CONSTRAINT ck_program_event_deleted TO ck_calendar_deleted;
        ALTER TABLE institutional_calendar RENAME CONSTRAINT uq_program_event_code TO uq_calendar_event_code;
        ALTER TABLE institutional_calendar RENAME CONSTRAINT ck_program_event_code TO ck_calendar_event_code;
        ALTER TABLE institutional_calendar RENAME CONSTRAINT ck_program_event_dates TO ck_calendar_dates;
        ALTER TABLE institutional_calendar RENAME CONSTRAINT ck_program_event_lead_days TO ck_calendar_lead_days;
        ALTER TABLE institutional_calendar RENAME CONSTRAINT ck_program_event_submission_status TO ck_calendar_submission_status;
        ALTER TABLE institutional_calendar RENAME CONSTRAINT ck_program_event_submitted_at TO ck_calendar_submitted_at;
        ALTER INDEX idx_program_events_dates RENAME TO idx_calendar_dates;
        ALTER INDEX idx_program_events_submission_status RENAME TO idx_calendar_submission_status;
        ALTER INDEX idx_program_events_deleted RENAME TO idx_calendar_deleted;
        CREATE TRIGGER trg_calendar_set_code BEFORE INSERT ON institutional_calendar
            FOR EACH ROW EXECUTE FUNCTION institutional_calendar_set_code();
        DROP FUNCTION IF EXISTS program_events_set_code();
    """)
