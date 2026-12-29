-- Event IDs get a prefix, like Delivery IDs: 2026-0001 becomes EVT-2026-0001. The numbers stay the same and PROP IDs
-- do not change. Safe to run more than once. Run after 16_supplier_deliveries.sql.
BEGIN;

ALTER TABLE program_events DROP CONSTRAINT IF EXISTS ck_program_event_code;
ALTER TABLE program_events ALTER COLUMN event_code TYPE VARCHAR(20);
UPDATE program_events SET event_code = 'EVT-' || event_code WHERE event_code ~ '^[0-9]{4}-[0-9]{4}$';
ALTER TABLE program_events ADD CONSTRAINT ck_program_event_code CHECK (event_code ~ '^(EVT-[0-9]{4}-[0-9]{4}|[0-9]{4}-EVT-[0-9]{2,})$');  -- the second form: after 41_event_id_format.sql

-- Next Event ID of the year (Manila time): EVT-2026-0001, EVT-2026-0002, ...
CREATE OR REPLACE FUNCTION event_next_code(created TIMESTAMPTZ) RETURNS TEXT AS $fn$
DECLARE
    prefix TEXT := 'EVT-' || to_char(created AT TIME ZONE 'Asia/Manila', 'YYYY') || '-';
    nxt INTEGER;
BEGIN
    -- One writer at a time per year, so numbers follow each other with no repeats.
    PERFORM pg_advisory_xact_lock(hashtext('program_events:' || prefix));
    SELECT COALESCE(MAX(RIGHT(event_code, 4)::INTEGER), 0) + 1 INTO nxt
        FROM program_events WHERE event_code LIKE prefix || '%';
    IF nxt > 9999 THEN
        RAISE EXCEPTION 'All 9999 Event IDs of % are used.', prefix;
    END IF;
    RETURN prefix || LPAD(nxt::TEXT, 4, '0');
END;
$fn$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION program_events_set_code() RETURNS trigger AS $fn$
BEGIN
    IF NEW.event_code IS NULL THEN
        NEW.event_code := event_next_code(NEW.created_at);
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;

COMMIT;
