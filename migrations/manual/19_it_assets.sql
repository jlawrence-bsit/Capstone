-- IT Asset Management (Laboratory Custodian): one master inventory of laboratory IT equipment, filled only from
-- official Excel or CSV property records, and the history of those imports with the files themselves.
-- Adds two tables; nothing existing is changed. Safe to run more than once. Run after 18_delivery_archive_po_files.sql.
BEGIN;

-- One row per imported file: who imported it, how its columns were read and what it changed.
CREATE TABLE IF NOT EXISTS it_asset_imports (
    import_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_name VARCHAR(255) NOT NULL,
    stored_name VARCHAR(255) NOT NULL,            -- the original file, kept in uploads/it_asset_imports
    file_size BIGINT,
    sheet_name VARCHAR(150),
    column_map TEXT,                              -- JSON: inventory field -> column name in the file
    total_rows INTEGER NOT NULL DEFAULT 0,
    added_count INTEGER NOT NULL DEFAULT 0,
    updated_count INTEGER NOT NULL DEFAULT 0,
    unchanged_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    report TEXT,                                  -- JSON: the added, updated and skipped rows
    imported_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    imported_by_name VARCHAR(255),
    imported_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_it_asset_import_stored UNIQUE (stored_name),
    CONSTRAINT ck_it_asset_import_name CHECK (BTRIM(file_name) <> '')
);
CREATE INDEX IF NOT EXISTS idx_it_asset_imports_at ON it_asset_imports (imported_at DESC);

-- The master inventory. The Property Number identifies an asset (one row per number, whatever its capitals).
-- Official fields come only from imports; condition, location, accountable person, assigned user and remarks can also
-- be edited by the Laboratory Custodian. Assets are never deleted.
CREATE TABLE IF NOT EXISTS it_assets (
    asset_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    property_number VARCHAR(100) NOT NULL,
    old_property_code VARCHAR(100),
    new_property_code VARCHAR(100),
    description TEXT,
    acquisition_date DATE,
    acquisition_date_text VARCHAR(100),           -- the value as written in the file when it is not a valid date
    acquisition_cost NUMERIC(14, 2),
    accountable_person VARCHAR(255),
    assigned_to VARCHAR(255),
    office VARCHAR(255),
    location VARCHAR(255),
    condition VARCHAR(100),
    remarks TEXT,
    first_import_id BIGINT REFERENCES it_asset_imports(import_id) ON DELETE SET NULL,
    last_import_id BIGINT REFERENCES it_asset_imports(import_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_it_asset_property_number CHECK (BTRIM(property_number) <> ''),
    CONSTRAINT ck_it_asset_cost CHECK (acquisition_cost IS NULL OR acquisition_cost >= 0)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_it_assets_property_number ON it_assets (LOWER(property_number));
CREATE INDEX IF NOT EXISTS idx_it_assets_acquisition ON it_assets (acquisition_date);
CREATE INDEX IF NOT EXISTS idx_it_assets_office ON it_assets (office);
CREATE INDEX IF NOT EXISTS idx_it_assets_location ON it_assets (location);

COMMIT;
