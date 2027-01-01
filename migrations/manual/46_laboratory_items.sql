-- Laboratory Management (Laboratory Custodian): the equipment of a laboratory that is at no PC (an air conditioner, a printer, ...), assigned by a person.
-- Adds one table only; no existing record is changed. Safe to run more than once. Run after 45_equipment_transfers.sql.
BEGIN;

CREATE TABLE IF NOT EXISTS laboratory_items (
    asset_id BIGINT PRIMARY KEY REFERENCES it_assets (asset_id) ON DELETE CASCADE,
    lab_id BIGINT NOT NULL REFERENCES laboratories (lab_id) ON DELETE CASCADE,
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    assigned_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_laboratory_items_lab ON laboratory_items (lab_id);

ALTER TABLE laboratory_items ENABLE ROW LEVEL SECURITY;

COMMIT;
