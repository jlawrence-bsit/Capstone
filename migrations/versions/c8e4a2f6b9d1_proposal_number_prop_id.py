"""The official Proposal No. of a proposal document becomes its PROP ID.

Runs the same statements as migrations/manual/25_proposal_number_prop_id.sql (without its BEGIN/COMMIT, because
Alembic already runs each revision in a transaction).

Revision ID: c8e4a2f6b9d1
Revises: b7d3f9e1a5c8
"""

from pathlib import Path

from alembic import op

revision = "c8e4a2f6b9d1"
down_revision = "b7d3f9e1a5c8"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "25_proposal_number_prop_id.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    # Only possible while every PROP ID still has the automatic YYYY-NNNN form.
    op.execute("""
        DROP INDEX IF EXISTS uq_event_document_proposal_number;
        ALTER TABLE procurement_event_documents DROP CONSTRAINT IF EXISTS ck_event_document_proposal_number;
        ALTER TABLE procurement_event_documents DROP COLUMN IF EXISTS proposal_number;
        DROP INDEX IF EXISTS uq_proposal_code_upper;
        ALTER TABLE procurement_proposals DROP CONSTRAINT IF EXISTS ck_proposal_code;
        ALTER TABLE procurement_proposals ALTER COLUMN proposal_code TYPE VARCHAR(9);
        ALTER TABLE procurement_proposals ADD CONSTRAINT ck_proposal_code CHECK (proposal_code ~ '^[0-9]{4}-[0-9]{4}$');
        CREATE OR REPLACE FUNCTION procurement_next_code(target_table TEXT, target_column TEXT, created TIMESTAMPTZ)
        RETURNS TEXT AS $fn$
        DECLARE
            yr TEXT := to_char(created AT TIME ZONE 'Asia/Manila', 'YYYY');
            nxt INTEGER;
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtext(target_table || ':' || yr));
            EXECUTE format('SELECT COALESCE(MAX(RIGHT(%I, 4)::INTEGER), 0) + 1 FROM %I WHERE %I LIKE %L',
                           target_column, target_table, target_column, yr || '-%')
                INTO nxt;
            IF nxt > 9999 THEN
                RAISE EXCEPTION 'All 9999 IDs for % are used.', yr;
            END IF;
            RETURN yr || '-' || LPAD(nxt::TEXT, 4, '0');
        END;
        $fn$ LANGUAGE plpgsql;
    """)
