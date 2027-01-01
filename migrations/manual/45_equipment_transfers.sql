-- Transfer Report (Laboratory Custodian): each transfer of equipment from a laboratory to another, or to the Storage Room, with who released and
-- received it, and the items as they were on that day.
-- Adds two tables only; no existing record is changed. Safe to run more than once. Run after 44_condemned_equipment.sql.
BEGIN;

CREATE TABLE IF NOT EXISTS equipment_transfers (
    transfer_id BIGSERIAL PRIMARY KEY,
    report_number VARCHAR(20) NOT NULL UNIQUE,
    transferred_on DATE NOT NULL,
    from_place VARCHAR(255) NOT NULL,
    to_place VARCHAR(255) NOT NULL,
    reason TEXT NOT NULL,
    released_by VARCHAR(150) NOT NULL,
    received_by VARCHAR(150) NOT NULL,
    approved_by VARCHAR(150),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL,
    created_by_name VARCHAR(255) NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_equipment_transfers_date ON equipment_transfers (transferred_on DESC, transfer_id DESC);

CREATE TABLE IF NOT EXISTS equipment_transfer_items (
    transfer_item_id BIGSERIAL PRIMARY KEY,
    transfer_id BIGINT NOT NULL REFERENCES equipment_transfers (transfer_id) ON DELETE CASCADE,
    asset_id BIGINT REFERENCES it_assets (asset_id) ON DELETE SET NULL,
    property_number VARCHAR(255) NOT NULL,
    description TEXT,
    acquired VARCHAR(50),
    acquisition_cost NUMERIC(14, 2),
    condition VARCHAR(255),
    accountable_person VARCHAR(255),
    from_pc VARCHAR(50),
    to_pc VARCHAR(50)
);
CREATE INDEX IF NOT EXISTS idx_equipment_transfer_items_transfer ON equipment_transfer_items (transfer_id);
CREATE INDEX IF NOT EXISTS idx_equipment_transfer_items_asset ON equipment_transfer_items (asset_id);

ALTER TABLE equipment_transfers ENABLE ROW LEVEL SECURITY;
ALTER TABLE equipment_transfer_items ENABLE ROW LEVEL SECURITY;

COMMIT;
