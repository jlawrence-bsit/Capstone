-- Renames the events table institutional_calendar to program_events, with its constraints, indexes,
-- sequence, Event ID trigger and trigger function. Data, ids and links are unchanged.
-- Safe to run more than once. Run after 11_remove_calendar_reference.sql.
BEGIN;

-- 1. Table
DO $$
BEGIN
    IF to_regclass('public.institutional_calendar') IS NOT NULL AND to_regclass('public.program_events') IS NULL THEN
        ALTER TABLE institutional_calendar RENAME TO program_events;
    END IF;
END $$;

-- 2. Identity sequence
DO $$
BEGIN
    IF to_regclass('public.institutional_calendar_event_id_seq') IS NOT NULL
       AND to_regclass('public.program_events_event_id_seq') IS NULL THEN
        ALTER SEQUENCE institutional_calendar_event_id_seq RENAME TO program_events_event_id_seq;
    END IF;
END $$;

-- 3. Constraints (renaming a primary key or unique constraint renames its index too)
DO $$
DECLARE
    pair RECORD;
BEGIN
    FOR pair IN
        SELECT * FROM (VALUES
            ('ck_calendar_deleted', 'ck_program_event_deleted'),
            ('uq_calendar_event_code', 'uq_program_event_code'),
            ('ck_calendar_event_code', 'ck_program_event_code'),
            ('ck_calendar_dates', 'ck_program_event_dates'),
            ('ck_calendar_lead_days', 'ck_program_event_lead_days'),
            ('ck_calendar_submission_status', 'ck_program_event_submission_status'),
            ('ck_calendar_submitted_at', 'ck_program_event_submitted_at')
        ) AS v(old_name, new_name)
    LOOP
        IF EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'program_events'::regclass AND conname = pair.old_name)
           AND NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'program_events'::regclass AND conname = pair.new_name) THEN
            EXECUTE format('ALTER TABLE program_events RENAME CONSTRAINT %I TO %I', pair.old_name, pair.new_name);
        END IF;
    END LOOP;

    -- Automatically named ones: institutional_calendar_pkey, institutional_calendar_*_fkey, ...
    FOR pair IN
        SELECT conname AS old_name, 'program_events' || substr(conname, length('institutional_calendar') + 1) AS new_name
        FROM pg_constraint
        WHERE conrelid = 'program_events'::regclass AND conname LIKE 'institutional\_calendar\_%'
    LOOP
        EXECUTE format('ALTER TABLE program_events RENAME CONSTRAINT %I TO %I', pair.old_name, pair.new_name);
    END LOOP;
END $$;

-- 4. Indexes
ALTER INDEX IF EXISTS idx_calendar_dates RENAME TO idx_program_events_dates;
ALTER INDEX IF EXISTS idx_calendar_submission_status RENAME TO idx_program_events_submission_status;
ALTER INDEX IF EXISTS idx_calendar_deleted RENAME TO idx_program_events_deleted;

-- 5. Event ID trigger: the function names the table, so it is replaced, then the old one removed.
CREATE OR REPLACE FUNCTION program_events_set_code() RETURNS trigger AS $fn$
BEGIN
    IF NEW.event_code IS NULL THEN
        NEW.event_code := procurement_next_code('program_events', 'event_code', NEW.created_at);
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_calendar_set_code ON program_events;
DROP TRIGGER IF EXISTS trg_program_events_set_code ON program_events;
CREATE TRIGGER trg_program_events_set_code BEFORE INSERT ON program_events
    FOR EACH ROW EXECUTE FUNCTION program_events_set_code();

DROP FUNCTION IF EXISTS institutional_calendar_set_code();

COMMIT;
