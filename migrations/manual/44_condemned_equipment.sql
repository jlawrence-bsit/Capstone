-- Equipment Disposal (Laboratory Custodian): the equipment that was condemned, with the reason, the date, who condemned it and where it was,
-- so it can be restored to its place.
-- Adds one table only; no existing record is changed. Safe to run more than once. Run after 43_serviceable_life_items.sql.
BEGIN;

CREATE TABLE IF NOT EXISTS condemned_equipment (
    asset_id BIGINT PRIMARY KEY REFERENCES it_assets (asset_id) ON DELETE CASCADE,
    reason VARCHAR(150) NOT NULL,
    previous_location VARCHAR(255),
    place JSONB NOT NULL DEFAULT '{}'::jsonb,
    condemned_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    condemned_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL,
    condemned_by_name VARCHAR(255) NOT NULL,
    CONSTRAINT ck_condemned_equipment_reason CHECK (btrim(reason) <> ''),
    CONSTRAINT ck_condemned_equipment_place CHECK (jsonb_typeof(place) = 'object')
);
CREATE INDEX IF NOT EXISTS idx_condemned_equipment_date ON condemned_equipment (condemned_at DESC);
ALTER TABLE condemned_equipment ENABLE ROW LEVEL SECURITY;

COMMIT;
