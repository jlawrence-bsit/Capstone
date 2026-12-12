"""Event ID and PO ID shown as YEAR-NNNN.

Revision ID: d5a9c3e7f1b2
Revises: c4f8b2d6e9a1
"""

from alembic import op

revision = "d5a9c3e7f1b2"
down_revision = "c4f8b2d6e9a1"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS = (
    r"""ALTER TABLE institutional_calendar ADD COLUMN IF NOT EXISTS event_code VARCHAR(9);""",
    r"""ALTER TABLE procurement_proposals ADD COLUMN IF NOT EXISTS po_code VARCHAR(9);""",
    r"""CREATE OR REPLACE FUNCTION procurement_next_code(target_table TEXT, target_column TEXT, created TIMESTAMPTZ) RETURNS TEXT AS $fn$
DECLARE
    yr TEXT := to_char(created AT TIME ZONE 'Asia/Manila', 'YYYY');
    nxt INTEGER;
BEGIN
    -- One writer at a time per kind and year, so numbers follow each other with no repeats.
    PERFORM pg_advisory_xact_lock(hashtext(target_table || ':' || yr));
    EXECUTE format('SELECT COALESCE(MAX(RIGHT(%I, 4)::INTEGER), 0) + 1 FROM %I WHERE %I LIKE %L',
                   target_column, target_table, target_column, yr || '-%')
        INTO nxt;
    IF nxt > 9999 THEN
        RAISE EXCEPTION 'All 9999 IDs for % are used.', yr;
    END IF;
    RETURN yr || '-' || LPAD(nxt::TEXT, 4, '0');
END;
$fn$ LANGUAGE plpgsql;""",
    r"""CREATE OR REPLACE FUNCTION institutional_calendar_set_code() RETURNS trigger AS $fn$
BEGIN
    IF NEW.event_code IS NULL THEN
        NEW.event_code := procurement_next_code('institutional_calendar', 'event_code', NEW.created_at);
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;""",
    r"""CREATE OR REPLACE FUNCTION procurement_proposal_set_code() RETURNS trigger AS $fn$
BEGIN
    IF NEW.po_code IS NULL THEN
        NEW.po_code := procurement_next_code('procurement_proposals', 'po_code', NEW.created_at);
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;""",
    r"""DROP TRIGGER IF EXISTS trg_calendar_set_code ON institutional_calendar;""",
    r"""CREATE TRIGGER trg_calendar_set_code BEFORE INSERT ON institutional_calendar
    FOR EACH ROW EXECUTE FUNCTION institutional_calendar_set_code();""",
    r"""DROP TRIGGER IF EXISTS trg_proposal_set_code ON procurement_proposals;""",
    r"""CREATE TRIGGER trg_proposal_set_code BEFORE INSERT ON procurement_proposals
    FOR EACH ROW EXECUTE FUNCTION procurement_proposal_set_code();""",
    r"""-- Existing rows are numbered in the order they were created, restarting each year.
UPDATE institutional_calendar e SET event_code = n.code
FROM (SELECT event_id,
             to_char(created_at AT TIME ZONE 'Asia/Manila', 'YYYY') || '-' ||
             LPAD(ROW_NUMBER() OVER (PARTITION BY to_char(created_at AT TIME ZONE 'Asia/Manila', 'YYYY') ORDER BY created_at, event_id)::TEXT, 4, '0') AS code
      FROM institutional_calendar) n
WHERE e.event_id = n.event_id AND e.event_code IS NULL
  AND NOT EXISTS (SELECT 1 FROM institutional_calendar x WHERE x.event_code IS NOT NULL);""",
    r"""UPDATE procurement_proposals p SET po_code = n.code
FROM (SELECT proposal_id,
             to_char(created_at AT TIME ZONE 'Asia/Manila', 'YYYY') || '-' ||
             LPAD(ROW_NUMBER() OVER (PARTITION BY to_char(created_at AT TIME ZONE 'Asia/Manila', 'YYYY') ORDER BY created_at, proposal_id)::TEXT, 4, '0') AS code
      FROM procurement_proposals) n
WHERE p.proposal_id = n.proposal_id AND p.po_code IS NULL
  AND NOT EXISTS (SELECT 1 FROM procurement_proposals x WHERE x.po_code IS NOT NULL);""",
    r"""-- A re-run after new rows exist: number any row still missing a code, after the highest one of its year.
UPDATE institutional_calendar SET event_code = procurement_next_code('institutional_calendar', 'event_code', created_at) WHERE event_code IS NULL;""",
    r"""UPDATE procurement_proposals SET po_code = procurement_next_code('procurement_proposals', 'po_code', created_at) WHERE po_code IS NULL;""",
    r"""ALTER TABLE institutional_calendar ALTER COLUMN event_code SET NOT NULL;""",
    r"""ALTER TABLE procurement_proposals ALTER COLUMN po_code SET NOT NULL;""",
    r"""DO $mig$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_calendar_event_code') THEN
        ALTER TABLE institutional_calendar ADD CONSTRAINT uq_calendar_event_code UNIQUE (event_code);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_calendar_event_code') THEN
        ALTER TABLE institutional_calendar ADD CONSTRAINT ck_calendar_event_code CHECK (event_code ~ '^[0-9]{4}-[0-9]{4}$');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_proposal_po_code') THEN
        ALTER TABLE procurement_proposals ADD CONSTRAINT uq_proposal_po_code UNIQUE (po_code);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_proposal_po_code') THEN
        ALTER TABLE procurement_proposals ADD CONSTRAINT ck_proposal_po_code CHECK (po_code ~ '^[0-9]{4}-[0-9]{4}$');
    END IF;
END
$mig$;""",
)


def upgrade():
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_proposal_set_code ON procurement_proposals")
    op.execute("DROP TRIGGER IF EXISTS trg_calendar_set_code ON institutional_calendar")
    op.execute("DROP FUNCTION IF EXISTS procurement_proposal_set_code()")
    op.execute("DROP FUNCTION IF EXISTS institutional_calendar_set_code()")
    op.execute("DROP FUNCTION IF EXISTS procurement_next_code(TEXT, TEXT, TIMESTAMPTZ)")
    op.execute("ALTER TABLE procurement_proposals DROP COLUMN IF EXISTS po_code")
    op.execute("ALTER TABLE institutional_calendar DROP COLUMN IF EXISTS event_code")
