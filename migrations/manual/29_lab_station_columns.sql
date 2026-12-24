-- Laboratories: each laboratory keeps the equipment columns of its stations, in its own order and with its own
-- headings, as an imported file or the Edit Laboratory form gives them:
-- [{"key": "system_unit" | "monitor" | "keyboard" | "mouse" | "ups" | "c_<name>", "label": "..."}].
-- '[]': the usual System Unit, Monitor, Keyboard, Mouse and UPS. An asset at a station is in one of its
-- laboratory's columns (it_assets.station_slot = the column's key), so the slot is no longer one of five fixed names.
-- Nothing saved changes: the five usual keys still fit the new check.
BEGIN;

ALTER TABLE laboratories ADD COLUMN IF NOT EXISTS station_columns JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE laboratories DROP CONSTRAINT IF EXISTS ck_laboratory_station_columns;
ALTER TABLE laboratories ADD CONSTRAINT ck_laboratory_station_columns CHECK (jsonb_typeof(station_columns) = 'array');

ALTER TABLE it_assets DROP CONSTRAINT IF EXISTS ck_it_asset_station_slot;
ALTER TABLE it_assets ADD CONSTRAINT ck_it_asset_station_slot CHECK (
    (station_id IS NULL AND station_slot IS NULL)
    OR (station_id IS NOT NULL AND station_slot ~ '^[a-z0-9_]{1,20}$'));

COMMIT;
