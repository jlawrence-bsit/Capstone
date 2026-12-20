-- Laboratories (Laboratory Custodian): the computer laboratories, their stations (PC-01, PC-02, ...) and which IT assets
-- of the inventory are at each station (System Unit, Monitor, Keyboard, Mouse, UPS).
-- Adds two tables and two columns to it_assets; no existing data is changed. Safe to run more than once.
-- Run after 19_it_assets.sql.
BEGIN;

CREATE TABLE IF NOT EXISTS laboratories (
    lab_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    room VARCHAR(255),                            -- room or building
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_laboratory_name CHECK (BTRIM(name) <> '')
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_laboratories_name ON laboratories (LOWER(name));

-- One computer station of a laboratory. Its condition is set by the Laboratory Custodian.
CREATE TABLE IF NOT EXISTS lab_stations (
    station_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lab_id BIGINT NOT NULL REFERENCES laboratories(lab_id) ON DELETE CASCADE,
    name VARCHAR(50) NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,          -- the order of the stations in the laboratory
    condition VARCHAR(100),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_lab_station_name CHECK (BTRIM(name) <> '')
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_lab_stations_name ON lab_stations (lab_id, LOWER(name));
CREATE INDEX IF NOT EXISTS idx_lab_stations_lab ON lab_stations (lab_id, position);

-- The station an asset is at, and what it is there (one asset per station and slot).
ALTER TABLE it_assets ADD COLUMN IF NOT EXISTS station_id BIGINT REFERENCES lab_stations(station_id) ON DELETE SET NULL;
ALTER TABLE it_assets ADD COLUMN IF NOT EXISTS station_slot VARCHAR(20);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_it_asset_station_slot') THEN
        ALTER TABLE it_assets ADD CONSTRAINT ck_it_asset_station_slot CHECK (
            (station_id IS NULL AND station_slot IS NULL)
            OR (station_id IS NOT NULL AND station_slot IN ('system_unit', 'monitor', 'keyboard', 'mouse', 'ups')));
    END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS uq_it_assets_station_slot ON it_assets (station_id, station_slot) WHERE station_id IS NOT NULL;

COMMIT;
