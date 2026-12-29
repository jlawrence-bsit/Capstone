-- Event IDs: the year first and two digits. EVT-2026-0001 becomes 2026-EVT-01; the order of the events stays the same.
-- After 99 events in a year the number goes on with three digits (2026-EVT-100). Proposal Nos. do not change.
-- Safe to run more than once. Run after 40_appearance_images.sql.
BEGIN;

ALTER TABLE program_events DROP CONSTRAINT IF EXISTS ck_program_event_code;
UPDATE program_events
    SET event_code = SUBSTRING(event_code FROM 5 FOR 4) || '-EVT-'
        || LPAD(RIGHT(event_code, 4)::INTEGER::TEXT, GREATEST(2, LENGTH(RIGHT(event_code, 4)::INTEGER::TEXT)), '0')
    WHERE event_code ~ '^EVT-[0-9]{4}-[0-9]{4}$';
ALTER TABLE program_events ADD CONSTRAINT ck_program_event_code CHECK (event_code ~ '^[0-9]{4}-EVT-[0-9]{2,}$');

-- Next Event ID of the year (Manila time): 2026-EVT-01, 2026-EVT-02, ...
CREATE OR REPLACE FUNCTION event_next_code(created TIMESTAMPTZ) RETURNS TEXT AS $fn$
DECLARE
    prefix TEXT := to_char(created AT TIME ZONE 'Asia/Manila', 'YYYY') || '-EVT-';
    nxt INTEGER;
BEGIN
    -- One writer at a time per year, so numbers follow each other with no repeats.
    PERFORM pg_advisory_xact_lock(hashtext('program_events:' || prefix));
    SELECT COALESCE(MAX(SUBSTRING(event_code FROM 10)::INTEGER), 0) + 1 INTO nxt
        FROM program_events WHERE event_code LIKE prefix || '%';
    RETURN prefix || LPAD(nxt::TEXT, GREATEST(2, LENGTH(nxt::TEXT)), '0');
END;
$fn$ LANGUAGE plpgsql;

COMMIT;
