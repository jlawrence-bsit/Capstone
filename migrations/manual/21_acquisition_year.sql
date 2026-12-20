-- IT assets keep only the year of acquisition, not a whole date.
-- Adds acquisition_year, fills it with the year of each asset's acquisition_date, then removes acquisition_date.
-- Safe to run more than once. Run after 20_laboratories.sql.
BEGIN;

ALTER TABLE it_assets ADD COLUMN IF NOT EXISTS acquisition_year SMALLINT;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'it_assets' AND column_name = 'acquisition_date') THEN
        UPDATE it_assets SET acquisition_year = EXTRACT(YEAR FROM acquisition_date)::SMALLINT
        WHERE acquisition_date IS NOT NULL AND acquisition_year IS NULL;
    END IF;
END $$;

ALTER TABLE it_assets DROP CONSTRAINT IF EXISTS ck_it_asset_acquisition_year;
ALTER TABLE it_assets ADD CONSTRAINT ck_it_asset_acquisition_year
    CHECK (acquisition_year IS NULL OR acquisition_year BETWEEN 1900 AND 2100);

DROP INDEX IF EXISTS idx_it_assets_acquisition;
ALTER TABLE it_assets DROP COLUMN IF EXISTS acquisition_date;
CREATE INDEX IF NOT EXISTS idx_it_assets_acquisition_year ON it_assets (acquisition_year);

COMMENT ON COLUMN it_assets.acquisition_date_text IS 'The value as written in the file when it is not a valid year';

COMMIT;
