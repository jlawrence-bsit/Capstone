-- Laboratories: the values of an imported stations file that are not IT assets (CLEAN, PERIPHERALS, ISSUES, ...) are
-- kept on each station, by column key ({"c_clean": "/", ...}), so a laboratory shows its file's own columns.
BEGIN;

ALTER TABLE lab_stations ADD COLUMN IF NOT EXISTS details JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE lab_stations DROP CONSTRAINT IF EXISTS ck_lab_station_details;
ALTER TABLE lab_stations ADD CONSTRAINT ck_lab_station_details CHECK (jsonb_typeof(details) = 'object');

COMMIT;
