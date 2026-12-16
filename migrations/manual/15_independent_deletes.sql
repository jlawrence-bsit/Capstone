-- Deleting a record no longer changes the records related to it.
-- purged_at: permanently deleted by a person, but other records (proposals, deliveries, notifications) still refer
-- to the row. It is hidden everywhere and is only their reference; it is removed once nothing needs it.
-- Safe to run more than once.
BEGIN;

ALTER TABLE program_events ADD COLUMN IF NOT EXISTS purged_at TIMESTAMPTZ;
ALTER TABLE procurement_proposals ADD COLUMN IF NOT EXISTS purged_at TIMESTAMPTZ;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_program_event_purged') THEN
        ALTER TABLE program_events ADD CONSTRAINT ck_program_event_purged CHECK (purged_at IS NULL OR is_deleted);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_proposal_purged') THEN
        ALTER TABLE procurement_proposals ADD CONSTRAINT ck_proposal_purged CHECK (purged_at IS NULL OR is_deleted);
    END IF;
END $$;

COMMIT;
